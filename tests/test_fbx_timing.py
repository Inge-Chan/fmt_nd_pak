import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from support import runtime_fixture  # noqa: F401 - puts tools/ on sys.path
import check_fbx_animation as checker
import export_animation as exporter


TICKS = checker.TICKS_PER_SECOND


def node(name, *values, children=()):
    """One FBX 7.5+ node as a function of its absolute file offset."""
    def encode(value):
        kind, payload = value
        if kind == 'L':
            return b'L' + struct.pack('<q', payload)
        if kind == 'S':
            return b'S' + struct.pack('<I', len(payload)) + payload
        count, raw = len(payload), struct.pack('<%d%s' % (len(payload), 'q' if kind == 'l' else 'f'), *payload)
        packed = zlib.compress(raw)
        return kind.encode() + struct.pack('<III', count, 1, len(packed)) + packed

    def build(offset):
        properties = b''.join(encode(value) for value in values)
        body = b''
        start = offset + 25 + len(name) + len(properties)
        for child in children:
            body += child(start + len(body))
        if children:
            body += bytes(25)
        header = struct.pack('<QQQB', start + len(body), len(values), len(properties), len(name))
        return header + name.encode() + properties + body
    return build


def write_fbx(path, takes):
    """takes: [(name, [key frames per curve], fps, take end in seconds)]"""
    objects, links, ranges = [], [], []
    identifier = 1
    for name, curves, rate, end in takes:
        stack, layer, group = identifier, identifier + 1, identifier + 2
        identifier += 3
        label = ('S', name.encode() + b'\x00\x01AnimStack')
        objects += [node('AnimationStack', ('L', stack), label, ('S', b'')),
                    node('AnimationLayer', ('L', layer), ('S', b''), ('S', b'')),
                    node('AnimationCurveNode', ('L', group), ('S', b''), ('S', b''))]
        links += [(layer, stack), (group, layer)]
        for frames in curves:
            objects.append(node('AnimationCurve', ('L', identifier), ('S', b''), ('S', b''), children=(
                node('KeyTime', ('l', [round(frame * TICKS / rate) for frame in frames])),
                node('KeyValueFloat', ('f', [0.0] * len(frames))))))
            links.append((identifier, group))
            identifier += 1
        ranges.append(node('Take', ('S', name.encode()), children=(
            node('LocalTime', ('L', 0), ('L', round(end * TICKS))),)))
    data = b'Kaydara FBX Binary  \x00\x1a\x00' + struct.pack('<I', 7700)
    for section in (node('Objects', children=objects),
                    node('Connections', children=[node('C', ('S', b'OO'), ('L', child), ('L', parent))
                                                  for child, parent in links]),
                    node('Takes', children=ranges)):
        data += section(len(data))
    Path(path).write_bytes(data + bytes(25))


class TimingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'takes.fbx'

    def timing(self, *takes):
        write_fbx(self.path, takes)
        return checker.inspect_fbx(self.path)['timing']

    def test_each_take_reports_its_own_curves_and_range(self):
        timing = self.timing(('short', [range(21), (0, 20)], 30.0, 20 / 30), ('slow', [range(25)], 15.0, 1.6))
        self.assertEqual((timing['short']['keys'], timing['slow']['keys']), (21, 25))
        self.assertAlmostEqual(timing['short']['last'], 20 / 30)
        self.assertAlmostEqual(timing['slow']['last'], 1.6)
        self.assertAlmostEqual(timing['short']['take'][1], 20 / 30)
        exporter.check_timing({'short': (21, 30.0), 'slow': (25, 15.0)}, timing)

    def test_a_missing_final_frame_is_rejected(self):
        timing = self.timing(('stumble', [range(48)], 30.0, 47 / 30))
        with self.assertRaisesRegex(ValueError, 'source ends at 1.600000 s in 49 frames'):
            exporter.check_timing({'stumble': (49, 30.0)}, timing)

    def test_a_take_range_inherited_from_a_longer_take_is_rejected(self):
        timing = self.timing(('long', [range(69)], 30.0, 68 / 30), ('short', [range(21)], 30.0, 68 / 30))
        with self.assertRaisesRegex(ValueError, '1 of 2 source clips: short: take range'):
            exporter.check_timing({'long': (69, 30.0), 'short': (21, 30.0)}, timing)

    def test_a_single_frame_pose_may_keep_the_nominal_take(self):
        timing = self.timing(('pose', [(0,)], 30.0, 1.0))
        exporter.check_timing({'pose': (1, 30.0)}, timing)

    def test_a_clip_without_curves_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'no exported curves'):
            exporter.check_timing({'missing': (10, 30.0)}, self.timing(('other', [(0,)], 30.0, 1.0)))

    def test_source_timing_is_read_from_the_plugin_log(self):
        log = ('[NDAnim] source timing: 49 frames @ 30.0 fps: stumble-90-l-2m\r\n'
               '[NDAnim] source timing: 25 frames @ 15.0 fps: pose^with: odd name\n[NDAnim] attached 2 animation(s)\n')
        self.assertEqual(exporter.source_timing(log), {'stumble-90-l-2m': (49, 30.0), 'pose^with: odd name': (25, 15.0)})


if __name__ == '__main__':
    unittest.main(verbosity=2)
