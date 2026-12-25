"""Hand-made joint programs in the container layout of the Part I skeletons.

Every number in a fixture is made up by the test that uses it."""
import struct


FIRST = 8               # starts a weighted sum instead of adding to it
KEEPS_OWN_SIZE = 8      # a child that ignores the scale of its parent


def parameter(joint, lane=0):
    """Lanes 0-2 scale, 4-7 rotation, 8-10 translation."""
    return 4 * (12 * joint + lane)


def matrix(joint):
    """World matrix of a joint; -1 is the identity."""
    return 64 * (joint + 1) | 1


def scratch(index):
    return 4 * index | 2


def padded(entries):
    """Tables are filled up to a multiple of four with copies of an entry."""
    entries = list(entries)
    return entries + entries[-1:] * (-len(entries) % 4)


def columns(rows):
    """Four rows at a time, stored one component after the other."""
    data = b''
    for start in range(0, len(rows), 4):
        for lane in zip(*rows[start:start + 4]):
            data += struct.pack('<4f', *lane)
    return data


class RigFixture:
    """One joint group; the commands run in the order in which they are added."""

    def __init__(self, joints, animated, scratch_count=48, channels=()):
        """channels lists the scratch index that each float channel feeds."""
        self.joints = joints
        self.animated = animated
        self.scratchCount = scratch_count
        self.channels = list(channels)
        self.commands = []

    def command(self, opcode, payload, count=1, second=0, extra=0):
        self.commands.append((opcode, count, second, extra, payload))

    def constants(self, vectors=(), words=()):
        vectors, words = padded(vectors), padded(words)
        table, pool = b'', b''
        for target, value in vectors:
            table += struct.pack('<2I', target, len(pool))
            pool += struct.pack('<4f', *value)
        for target, value in words:
            table += struct.pack('<2I', target, len(pool))
            pool += struct.pack('<f', value)
        self.command(0x34, table + pool, len(vectors) // 4, len(words) // 4)

    def copy(self, pairs, width=1):
        pairs = padded(pairs)
        self.command(0x36 if width == 1 else 0x35, b''.join(struct.pack('<2I', *pair) for pair in pairs), len(pairs))

    def parent(self, entries):
        """(joint, parent) or (joint, parent, flags)."""
        entries = padded(entries)
        data = b''
        for entry in entries:
            flags = entry[2] if len(entry) > 2 else 0
            data += struct.pack('<2H', 16 * (entry[0] + 1), matrix(entry[1]) | flags)
        self.command(0x28, data, len(entries) // 4)

    def rotationTable(self, opcode, entries):
        """(order, quaternion reference, three angle references)."""
        table = b''.join(struct.pack('<4H4I', order, 0, 0, 0, quaternion, *angles)
                         for order, quaternion, angles in entries)
        self.command(opcode, table + struct.pack('<4f', 0, 0, 0, 1), len(entries))

    def curves(self, entries):
        """(source, target, low, high, [(start, (a, b, c, d)), ...]); every
        entry needs the same number of pieces."""
        entries = padded(entries)
        pieces = len(entries[0][4])
        data = b''.join(struct.pack('<2I', *entry[:2]) for entry in entries)
        rows = [[entry[2] for entry in entries], [entry[3] for entry in entries]]
        rows += [[entry[4][piece][0] for entry in entries] for piece in range(1, pieces)]
        data += b''.join(struct.pack('<%df' % len(row), *row) for row in rows)
        for start in range(0, len(entries), 4):
            for power in range(4):
                for piece in range(pieces):
                    data += struct.pack('<4f', *[entry[4][piece][1][power] for entry in entries[start:start + 4]])
        self.command(0x2F, data, len(entries), 0, pieces)

    def points(self, entries, parent, target, offset):
        """entries: (joint, weight reference). The result is entered into the
        space of parent and moved by three offset references."""
        data = b''.join(struct.pack('<2I', matrix(joint) | (0 if index else FIRST), target)
                        for index, (joint, weight) in enumerate(entries))
        data += b''.join(struct.pack('<I', weight) for joint, weight in entries)
        data += struct.pack('<4I', 0, 16, 1, 0) + struct.pack('<2I', matrix(parent), target)
        data += struct.pack('<3I', *offset)
        self.command(0x30, data, len(entries))

    def rotations(self, source_parent, source, parent, target, offset, weight):
        """Turn target like source, whose rotation is given in source_parent."""
        entry = struct.pack('<4I', matrix(source_parent), matrix(parent), source | FIRST, target)
        data = entry * 4 + columns([offset] * 4) + struct.pack('<4I', *[weight] * 4)
        data += struct.pack('<4I', 1, 0, 0, 0) + struct.pack('<4I', *[target] * 4)
        data += columns([(0.0, 0.0, 0.0, 1.0)] * 4)
        self.command(0x32, data, 4)

    def patch(self, corners, uv, joint, parent, targets):
        """Pin a point to a patch that follows a single joint. targets lists
        scratch references for the position and the angles."""
        head = struct.pack('<4I', 0x98138, 6, 0, 0) + struct.pack('<9f', uv[0], uv[1], 0, 0, 0, 0, 0, 0, 0)
        head += struct.pack('<I3f', 1, 0, 0, 0)
        head = head.ljust(0x50, b'\0')
        references = struct.pack('<2I', matrix(joint), matrix(parent)).ljust(16, b'\0')
        outputs = b''.join(struct.pack('<2I', kind, target) for kind, target in enumerate(targets))
        points = b''.join(struct.pack('<4f', *(tuple(corner) + (1.0,))) for corner in corners)
        bind = struct.pack('<16f', 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
        weights = struct.pack('<4f', 1, 1, 1, 1)
        offsets, data = [], head
        for part in (references, outputs, points, bind, weights):
            offsets.append(len(data))
            data += part
        data = data[:0x44] + struct.pack('<6H', *(offsets + [0])) + data[0x50:]
        self.command(0x84, data)

    def follow(self, driver, space, parent, offset, targets):
        """targets: references for three angles, the scale and the position."""
        data = struct.pack('<8I', 0xD6847, matrix(driver), matrix(space), matrix(driver), matrix(parent), 0, 0, 0)
        data += struct.pack('<16f', 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, offset[0], offset[1], offset[2], 1)
        data = data.ljust(0x94, b'\0') + struct.pack('<10I', *([1] + list(targets)))
        self.command(0x86, data)

    def build(self):
        block = b''
        position = 12 * len(self.commands) + 4
        payloads = b''
        for opcode, count, second, extra, payload in self.commands:
            offset = position + len(payloads)
            aligned = (offset + 15) & ~15
            payloads += bytes(aligned - offset) + payload
            block += struct.pack('<H5H', opcode | 5 << 8, count, second, extra, aligned & 0xFFFF, aligned >> 16)
        block += bytes(4) + payloads
        inputs = b''.join(struct.pack('<2I', scratch(target), 4 * channel)
                          for channel, target in enumerate(self.channels))
        header = bytearray(64)
        struct.pack_into('<I', header, 0, 0x41480105)
        struct.pack_into('<3H', header, 0x10, self.joints, self.animated, len(self.channels))
        struct.pack_into('<B', header, 0x16, 1)
        records = len(header)
        blocks = records + 32 + len(inputs)
        struct.pack_into('<I', header, 0x2C, records)
        struct.pack_into('<I', header, 0x34, blocks)
        record = [0] * 16
        record[5], record[6], record[7] = len(self.channels), 32, 1 << 8 | 1
        record[8], record[9], record[10], record[11] = self.joints, self.animated, self.scratchCount, len(self.channels)
        start = (blocks + 8 + 15) & ~15
        data = bytes(header) + struct.pack('<16H', *record) + inputs + struct.pack('<2I', len(block), start)
        return data.ljust(start, b'\0') + block
