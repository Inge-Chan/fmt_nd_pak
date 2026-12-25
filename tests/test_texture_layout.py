import ast
import contextlib
import io
import re
import struct
import types
import unittest

from support import PLUGIN


def load_layout_functions():
    source = PLUGIN / "fmt_nd_pak.py"
    names = ("alignUp", "textureBlockLayout", "textureLevels", "linearTextureSize", "linearLayoutEvidence", "packTextureRows",
             "TextureRowAlignment", "TextureLevelAlignment", "dxFormat", "hasTiledTextures", "loadVRAM")
    tree = ast.parse(source.read_text(encoding="utf-8"))
    package = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "PakFile")
    body = [node for node in tree.body + package.body
            if getattr(node, "name", None) in names
            or isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in names]
    namespace = {"re": re}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), namespace)
    return namespace


FUNCTIONS = load_layout_functions()


def stored(width, height, mips, side, block):
    """A texture the way Part I stores it: numbered blocks, 0xEE as padding."""
    levels = []
    for mip in range(mips):
        columns = (max(width >> mip, 1) + side - 1) // side
        rows = (max(height >> mip, 1) + side - 1) // side
        packed = [bytes([(mip * 64 + row * columns + column) % 200] * block)
                  for row in range(rows) for column in range(columns)]
        lines = [b"".join(packed[row * columns:(row + 1) * columns]) for row in range(rows)]
        data = b"".join(line + b"\xee" * (-len(line) % 256) for line in lines)
        levels.append((b"".join(lines), data + b"\xee" * (-len(data) % 512)))
    return levels[0][0], b"".join(data for packed, data in levels)


class TextureLayoutTests(unittest.TestCase):
    def pack(self, data, width, height, mips, name, count=1):
        return FUNCTIONS["packTextureRows"](data, width, height, mips, count, name)

    def test_block_sizes(self):
        layout = FUNCTIONS["textureBlockLayout"]
        for name, expected in (("Bc1_Unorm", (4, 8)), ("Bc4_Unorm", (4, 8)), ("Bc3_Unorm", (4, 16)), ("Bc5_Snorm", (4, 16)),
                               ("Bc6H_Uf16", (4, 16)), ("Bc7_UnormSrgb", (4, 16)), ("R8G8B8A8_Unorm", (1, 4)),
                               ("R16G16B16A16_Float", (1, 8)), ("R11G11B10_Float", (1, 4)), ("R8_Unorm", (1, 1)), ("", (1, 0))):
            self.assertEqual(layout(name), expected, name)

    def test_padding_of_narrow_textures_is_removed(self):
        # Sizes are the ones recorded in the game files. The first entry is
        # what most textures inside model paks look like.
        for name, width, height, mips, side, block, size in (
                ("Bc1_Unorm", 64, 64, 7, 4, 8, 9216), ("Bc5_Unorm", 32, 32, 6, 4, 16, 5120), ("Bc1_Unorm", 4, 4, 3, 4, 8, 1536),
                ("Bc3_Unorm", 32, 128, 8, 4, 16, 17408), ("R8G8B8A8_Unorm", 300, 275, 1, 1, 4, 352256)):
            packed, data = stored(width, height, mips, side, block)
            self.assertEqual(len(data), size, name)
            self.assertEqual(data[:len(packed)] == packed, height <= side, name)    # a single row hides it
            self.assertEqual(self.pack(data, width, height, mips, name), packed, name)

    def test_wide_rows_have_no_padding_to_remove(self):
        for name, width, height, mips, side, block, size in (
                ("Bc1_Unorm", 256, 64, 9, 4, 8, 14336), ("Bc7_Unorm", 64, 64, 7, 4, 16, 9216), ("R8_Unorm", 512, 512, 10, 1, 1, 393216)):
            packed, data = stored(width, height, mips, side, block)
            self.assertEqual(len(data), size, name)
            self.assertIs(self.pack(data, width, height, mips, name), data, name)
            self.assertEqual(data[:len(packed)], packed)

    def test_first_face_of_a_cube_map(self):
        packed, face = stored(64, 64, 7, 4, 8)
        self.assertEqual(self.pack(face * 6, 64, 64, 7, "Bc1_Unorm", 6), packed)
        self.assertEqual(len(face * 6), 55296)

    def test_size_tells_linear_from_tiled_data(self):
        evidence = FUNCTIONS["linearLayoutEvidence"]
        # The tiled sizes follow from tiles of 8 by 8 blocks; there is no PS4 sample.
        for name, width, height, mips, linear, tiled in (
                ("Bc1_Unorm", 64, 64, 7, 9216, 5120), ("Bc1_Unorm", 1024, 1024, 11, 705536, 701440),
                ("Bc7_Unorm", 64, 64, 7, 9216, 10240)):
            self.assertEqual(evidence(linear, width, height, mips, 1, name), 1, name)
            self.assertEqual(evidence(tiled, width, height, mips, 1, name), -1, name)
        self.assertEqual(evidence(14336, 256, 64, 9, 1, "Bc1_Unorm"), 0)
        self.assertEqual(evidence(2048 * 2048, 2048, 2048, 1, 1, "Bc7_Unorm"), 0)
        self.assertEqual(evidence(55296, 64, 64, 7, 6, "Bc1_Unorm"), 1)
        self.assertEqual(evidence(9216, 64, 64, 7, 6, "Bc1_Unorm"), -1)
        self.assertEqual(evidence(9216, 64, 64, 7, 1, ""), 0)

    def test_other_layouts_are_left_alone(self):
        packed, data = stored(64, 64, 7, 4, 8)
        tight = bytes(sum(max(64 >> mip >> 2, 1) ** 2 * 8 for mip in range(7)))
        for value in (packed, tight, data[:-1], data * 6, b""):
            self.assertIs(self.pack(value, 64, 64, 7, "Bc1_Unorm"), value)
        self.assertIs(self.pack(data, 64, 64, 7, ""), data)
        self.assertIs(self.pack(data, 64, 64, 0, "Bc1_Unorm"), data)


class Stream:
    """The few NoeBitStream calls that loading a texture needs."""

    def __init__(self, data):
        self.data, self.place = data, 0

    def tell(self):
        return self.place

    def seek(self, place):
        self.place = place

    def readBytes(self, count):
        self.place += count
        return self.data[self.place - count:self.place]

    def readUInt(self):
        return struct.unpack("<I", self.readBytes(4))[0]

    def readUInt64(self):
        return struct.unpack("<Q", self.readBytes(8))[0]


class TextureLoadingTests(unittest.TestCase):
    """loadVRAM on a synthetic pak: records of 128 bytes, then the pixel data."""

    def load(self, textures, part2, index=0):
        records, pixels, vrams = b"", b"", {}
        for number, (format_id, width, height, mips, data) in enumerate(textures):
            vrams[number] = [128 * number, "texture-%d.tga" % number, [], None]
            records += struct.pack("<40x4IQ9I28x", len(pixels), 0, len(data), 0, number, 0, 1, format_id,
                                   0x01000001, mips, width, height, 0, 0)
            pixels += data
        stream = Stream(records + pixels)
        calls = []

        def read_uint(source, place):
            return struct.unpack_from("<I", source.data, place)[0]

        def untile(name, data, width, height, bits, flag):
            calls.append(name)
            return data

        def decode(data, width, height, code):
            calls.append(bytes(data))
            return data

        namespace = dict(FUNCTIONS, readUIntAt=read_uint, gameName="TLOU2" if part2 else "TLOUP1",
                         readStringAt=lambda source, place: "", BaseDirectories={},
                         dialogOptions=types.SimpleNamespace(isTLOU2=part2, doConvertTex=False),
                         getDXTFormat=lambda name: (1, None, 0),
                         rapi=types.SimpleNamespace(callExtensionMethod=untile, imageDecodeDXT=decode),
                         noesis=types.SimpleNamespace(FOURCC_BC7=7, NOESISTEX_RGBA32=0),
                         NoeTexture=lambda *values: values)
        package = types.SimpleNamespace(bs=stream, vrams=vrams, texDict={}, tiledTextures=None,
                                        pakPageEntries=[(0, len(records), 0)])
        for name in ("hasTiledTextures", "loadVRAM"):
            function = types.FunctionType(FUNCTIONS[name].__code__, namespace, name, FUNCTIONS[name].__defaults__)
            setattr(package, name, types.MethodType(function, package))
        # A record offset of zero means "where the stream is", which is zero here.
        with contextlib.redirect_stdout(io.StringIO()):
            package.loadVRAM(128 * index)
        return calls

    def test_padding_is_removed_before_decoding(self):
        packed, data = stored(64, 64, 7, 4, 8)
        self.assertEqual(self.load([(71, 64, 64, 7, data)], part2=False), [packed])

    def test_pc_part_two_is_not_untiled(self):
        packed, data = stored(64, 64, 7, 4, 8)
        # The second one has the same size in both layouts, so its neighbours decide.
        wide, same_size = stored(256, 64, 9, 4, 8)
        textures = [(71, 64, 64, 7, data), (71, 256, 64, 9, same_size)]
        self.assertEqual(self.load(textures, part2=True), [packed])
        self.assertEqual(self.load(textures, part2=True, index=1), [same_size])

    def test_tiled_part_two_still_is(self):
        tiled, same_size = bytes(5120), bytes(14336)
        textures = [(71, 64, 64, 7, tiled), (71, 256, 64, 9, same_size)]
        self.assertEqual(self.load(textures, part2=True), ["untile_1dthin", tiled])
        self.assertEqual(self.load(textures, part2=True, index=1), ["untile_1dthin", same_size])
        # One odd texture does not outvote the others.
        packed, data = stored(64, 64, 7, 4, 8)
        self.assertEqual(self.load(textures + [(71, 64, 64, 7, data)], part2=True), ["untile_1dthin", tiled])

    def test_part_two_without_evidence_keeps_the_old_behaviour(self):
        same_size = bytes(14336)
        self.assertEqual(self.load([(71, 256, 64, 9, same_size)], part2=True), ["untile_1dthin", same_size])


if __name__ == "__main__":
    unittest.main(verbosity=2)
