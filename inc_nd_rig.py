"""Run the joint program stored with a The Last of Us Part I skeleton.

Clips only animate part of a skeleton. The remaining joints - twist, muscle and
cloth correctives, backpack straps, holsters - are posed by a small rig that
the skeleton carries next to its hierarchy: driven keys, constraints, pose
interpolation and joints pinned to skinned surface patches. This module decodes
that program once and runs it for every frame.

The program works on four memory blocks, addressed by the low two bits of a
reference:

    0  joint parameters, 12 floats each: scale, rotation, translation
    1  world matrices, 16 floats each: three rows, then the joint's own scale.
       Entry 0 is the identity, so joint j sits at j + 1
    2  scratch floats, starting with the clip's float channels
    3  results shared between the joint groups

Matrices are rows of a column-vector transform and leave out the joint's own
scale, which only its children and the skin see.

Python 3.2 compatible: this runs inside Noesis.
"""
import math
import struct
from operator import mul


HEADER_MAGIC = 0x41480105
RADIANS = math.pi / 180.0
DEGREES = 180.0 / math.pi
IDENTITY_ENTRY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                  0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0]
# Rotation orders as (first, second, third) applied axis. Driven keys and rig
# nodes number them differently.
XYZ = (0, 1, 2)
CURVE_ORDERS = ((2, 0, 1), (2, 1, 0), (1, 0, 2), (1, 2, 0), (0, 1, 2), (0, 2, 1))
NODE_ORDERS = ((0, 1, 2), (1, 2, 0), (2, 0, 1), (0, 2, 1), (1, 0, 2), (2, 1, 0))
# Commands 0x80 and up store the id of the rig node they came from: (offset, id).
# A different id means a different command set.
NODE_IDS = {0x80: (32, 0x10A581), 0x81: (32, 0x10A582), 0x82: (0, 0x103FD9), 0x83: (0, 0x89104),
            0x84: (0, 0x98138), 0x85: (0, 0x82107), 0x86: (0, 0xD6847), 0x8A: (0, 0x4441444C),
            0x8B: (0, 0x444D444C), 0x8D: (0, 0x11BF62), 0x8E: (0, 0x11BF63), 0x94: (0, 0x11BF69)}


class RigProgramError(ValueError):
    """The program is damaged or uses a command this module does not know."""


def quatMultiply(first, second):
    x1, y1, z1, w1 = first
    x2, y2, z2, w2 = second
    return (w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
            w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2)


def quatConjugate(quaternion):
    return (-quaternion[0], -quaternion[1], -quaternion[2], quaternion[3])


def quatNormalize(quaternion):
    x, y, z, w = quaternion
    length = math.sqrt(x * x + y * y + z * z + w * w)
    if length < 1e-15:
        return (0.0, 0.0, 0.0, 1.0)
    return (x / length, y / length, z / length, w / length)


def quatRows(quaternion):
    """Rows of the rotation matrix for column vectors."""
    x, y, z, w = quaternion
    x2, y2, z2 = x + x, y + y, z + z
    xx, yy, zz = x * x2, y * y2, z * z2
    xy, xz, yz = x * y2, x * z2, y * z2
    wx, wy, wz = w * x2, w * y2, w * z2
    return (1.0 - yy - zz, xy - wz, xz + wy,
            xy + wz, 1.0 - xx - zz, yz - wx,
            xz - wy, yz + wx, 1.0 - xx - yy)


def quatFromRows(m):
    m00, m01, m02, m10, m11, m12, m20, m21, m22 = m
    trace = m00 + m11 + m22
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        return ((m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s, 0.25 * s)
    if m00 >= m11 and m00 >= m22:
        s = math.sqrt(max(0.0, 1.0 + m00 - m11 - m22)) * 2.0
        return (0.25 * s, (m01 + m10) / s, (m02 + m20) / s, (m21 - m12) / s)
    if m11 >= m22:
        s = math.sqrt(max(0.0, 1.0 + m11 - m00 - m22)) * 2.0
        return ((m01 + m10) / s, 0.25 * s, (m12 + m21) / s, (m02 - m20) / s)
    s = math.sqrt(max(0.0, 1.0 + m22 - m00 - m11)) * 2.0
    return ((m02 + m20) / s, (m12 + m21) / s, 0.25 * s, (m10 - m01) / s)


def quatFromEuler(order, x, y, z):
    """x, y and z in radians."""
    parts = ((math.sin(x * 0.5), 0.0, 0.0, math.cos(x * 0.5)),
             (0.0, math.sin(y * 0.5), 0.0, math.cos(y * 0.5)),
             (0.0, 0.0, math.sin(z * 0.5), math.cos(z * 0.5)))
    first, second, third = order
    return quatMultiply(quatMultiply(parts[third], parts[second]), parts[first])


def eulerFromQuat(order, quaternion):
    """Angles about x, y and z in radians."""
    first, second, third = order
    parity = 1.0 if (second - first) % 3 == 1 else -1.0
    m = quatRows(quaternion)
    sine = -parity * m[3 * third + first]
    angles = [0.0, 0.0, 0.0]
    if abs(sine) < 0.99999:
        angles[first] = math.atan2(parity * m[3 * third + second], m[4 * third])
        angles[second] = math.asin(sine)
        angles[third] = math.atan2(parity * m[3 * second + first], m[4 * first])
    else:
        angles[second] = math.asin(max(-1.0, min(1.0, sine)))
        angles[third] = math.atan2(-parity * m[3 * first + second], m[4 * second])
    return angles


def quatBetween(first, second):
    """Shortest rotation that turns one direction into another."""
    ax, ay, az = first
    bx, by, bz = second
    cross = (ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx)
    dot = ax * bx + ay * by + az * bz
    length = math.sqrt(cross[0] * cross[0] + cross[1] * cross[1] + cross[2] * cross[2])
    if length <= 1e-15:
        if dot >= 0.0:
            return (0.0, 0.0, 0.0, 1.0)
        axis = (az, 0.0, -ax) if abs(ax) > abs(ay) else (0.0, az, -ay)
        length = math.sqrt(sum(value * value for value in axis)) or 1.0
        return (axis[0] / length, axis[1] / length, axis[2] / length, 0.0)
    half = 0.5 * math.atan2(length, dot)
    scale = math.sin(half) / length
    return (cross[0] * scale, cross[1] * scale, cross[2] * scale, math.cos(half))


def quatBlend(first, second, weight):
    """Spherical interpolation along the shorter arc."""
    dot = sum(map(mul, first, second))
    if dot < 0.0:
        dot = -dot
        second = tuple(-value for value in second)
    if dot < 0.999:
        angle = math.acos(dot)
        scale = 1.0 / math.sin(angle)
        near, far = math.sin((1.0 - weight) * angle) * scale, math.sin(weight * angle) * scale
    else:
        near, far = 1.0 - weight, weight
    return tuple(near * a + far * b for a, b in zip(first, second))


def inverseScaled(m, at, own=True):
    """Inverse of the world matrix stored at m[at], including its own scale
    unless told otherwise.

    A joint hidden with zero scale has no inverse; the engine carries infinities
    into its equally hidden children. Ignoring that scale keeps them finite."""
    sx, sy, sz = m[at + 12:at + 15] if own else (1.0, 1.0, 1.0)
    if not (sx and sy and sz):
        sx, sy, sz = sx or 1.0, sy or 1.0, sz or 1.0
    a, b, c, tx = m[at] * sx, m[at + 1] * sy, m[at + 2] * sz, m[at + 3]
    d, e, f, ty = m[at + 4] * sx, m[at + 5] * sy, m[at + 6] * sz, m[at + 7]
    g, h, i, tz = m[at + 8] * sx, m[at + 9] * sy, m[at + 10] * sz, m[at + 11]
    ca, cb, cc = e * i - f * h, f * g - d * i, d * h - e * g
    determinant = a * ca + b * cb + c * cc
    if not determinant:
        return (1.0, 0.0, 0.0, -tx, 0.0, 1.0, 0.0, -ty, 0.0, 0.0, 1.0, -tz)
    s = 1.0 / determinant
    r = (ca * s, (c * h - b * i) * s, (b * f - c * e) * s,
         cb * s, (a * i - c * g) * s, (c * d - a * f) * s,
         cc * s, (b * g - a * h) * s, (a * e - b * d) * s)
    return (r[0], r[1], r[2], -(r[0] * tx + r[1] * ty + r[2] * tz),
            r[3], r[4], r[5], -(r[3] * tx + r[4] * ty + r[5] * tz),
            r[6], r[7], r[8], -(r[6] * tx + r[7] * ty + r[8] * tz))


def mergeRuns(pairs, width):
    """Join copies whose source and target both continue: (target, source, length)."""
    runs = []
    for target, source in pairs:
        if runs:
            last = runs[-1]
            if target == last[0] and source == last[1] and last[2] == width:
                continue
            if target == last[0] + last[2] and source == last[1] + last[2] \
                    and not last[1] <= target < source + width:
                last[2] += width
                continue
        runs.append([target, source, width])
    return [tuple(run) for run in runs]


def channelCount(data, header):
    """Number of float channels a skeleton names, or 0 for an unknown layout."""
    if header < 0 or header + 64 > len(data) or struct.unpack_from('<I', data, header)[0] != HEADER_MAGIC:
        return 0
    records = header + struct.unpack_from('<I', data, header + 0x2C)[0]
    groups = struct.unpack_from('<B', data, header + 0x16)[0]
    if records + 32 * groups > len(data):
        return 0
    return sum(struct.unpack_from('<H', data, records + 32 * index + 10)[0] for index in range(groups))


class _Recorder(list):
    """Program memory that notes which entries a command reads and writes."""

    def __init__(self):
        list.__init__(self)
        self.reads = set()
        self.writes = set()

    def _entries(self, key):
        return range(*key.indices(len(self))) if isinstance(key, slice) else (key,)

    def __getitem__(self, key):
        self.reads.update(self._entries(key))
        return list.__getitem__(self, key)

    def __setitem__(self, key, value):
        self.writes.update(self._entries(key))
        list.__setitem__(self, key, value)


class JointGroup:
    """One block of consecutive joints with its own parameters and matrices."""

    def __init__(self, record, block, end):
        self.firstJoint = record[0]
        self.channelCount = record[5]
        self.segmentCount = record[7] & 0xFF
        self.jointCount = record[8]
        self.animatedCount = record[9]
        self.scratchCount = record[10]
        self.block = block
        self.end = end
        self.base = None
        self.sizes = None
        self.channels = []

    def parameters(self, slot):
        return self.base[0] + 12 * slot

    def matrix(self, slot):
        return self.base[1] + 16 * (slot + 1)


class JointProgram:
    """The decoded program. memory is one flat list of floats; every command
    is a function without arguments that updates it in place.

    rest holds (position, quaternion, scale) of every animated joint and is the
    pose the program starts from. channel_names lists the skeleton's float
    channels in order; they are only needed for sensible default values.
    """

    def __init__(self, data, header, rest, channel_names=()):
        self.data = data
        self.header = header
        size = len(data)
        if header < 0 or header + 64 > size or self._u32(header) != HEADER_MAGIC:
            raise RigProgramError('not a supported joint hierarchy')
        self.jointCount = self._u16(header + 0x10)
        self.sharedCount = self._u16(header + 0x1A) // 4
        records = header + self._u32(header + 0x2C)
        blocks = header + self._u32(header + 0x34)
        self.groups = []
        self._records = []
        for index in range(self._unpack('<B', header + 0x16)[0]):
            record = self._unpack('<16H', records + 32 * index)
            if record[7] >> 8 != 1:
                raise RigProgramError('joint group %d has %d command blocks' % (index, record[7] >> 8))
            length, offset = self._unpack('<2I', blocks + 8 * record[3])
            group = JointGroup(record, header + offset, header + offset + length)
            if group.end > size or group.animatedCount > group.jointCount:
                raise RigProgramError('joint group %d is out of range' % index)
            self.groups.append(group)
            self._records.append((record[11], records + record[6]))
        joint = 0
        self.animatedJoints = []
        for group in self.groups:
            if group.firstJoint != joint:
                raise RigProgramError('the joint groups are not consecutive')
            self.animatedJoints.extend(range(joint, joint + group.animatedCount))
            joint += group.jointCount
        if joint != self.jointCount or len(rest) != len(self.animatedJoints):
            raise RigProgramError('the joint groups do not match the skeleton')
        self.rest = list(rest)
        self._readChannels(list(channel_names))
        self._trace()
        self._build([])
        self.reset()

    def _readChannels(self, names):
        """Clip channels feed the first scratch floats of their group."""
        first = 0
        for group, (count, table) in zip(self.groups, self._records):
            for target, source in self._pairs('<2I', table, count):
                channel = source // 4
                if target & 3 != 2 or target // 4 >= group.scratchCount or channel >= group.channelCount:
                    raise RigProgramError('invalid float channel table')
                name = names[first + channel] if first + channel < len(names) else ''
                attribute = name.rsplit('.', 1)[-1]
                default = 1.0 if attribute in ('scaleX', 'scaleY', 'scaleZ') else 0.0
                group.channels.append((channel, target // 4, default))
            first += group.channelCount

    def _build(self, memory):
        """Lay out the memory and decode every command against it."""
        self.memory = memory
        memory.extend([0.0] * self.sharedCount)
        self.steps = []
        self._skins = {}
        for group in self.groups:
            sizes = (12 * group.jointCount, 16 * (group.jointCount + 1), group.scratchCount)
            base = []
            for count in sizes:
                base.append(len(memory))
                memory.extend([0.0] * count)
            group.base = tuple(base) + (0,)
            group.sizes = sizes + (self.sharedCount,)
            memory[base[1]:base[1] + 16] = IDENTITY_ENTRY
        for group in self.groups:
            self._decode(group)

    def _trace(self):
        """Learn what each command touches by running the rest pose once."""
        recorder = _Recorder()
        self._build(recorder)
        self.reset()
        self._usage = []
        for step in self.steps:
            # A command that may stop early declares what it touches otherwise.
            reads, writes = getattr(step, 'touches', ((), ()))
            recorder.reads, recorder.writes = set(reads), set(writes)
            step()
            self._usage.append((recorder.reads, recorder.writes))
        self.scaledJoints = set()
        for group in self.groups:
            for slot in range(group.animatedCount, group.jointCount):
                at = group.parameters(slot)
                if list(recorder[at:at + 3]) != [1.0, 1.0, 1.0] or \
                        sum(1 for reads, writes in self._usage if at in writes or at + 1 in writes) > 1:
                    self.scaledJoints.add(group.firstJoint + slot)

    # Posing ----------------------------------------------------------------

    def _slot(self, joint):
        for group in self.groups:
            if joint < group.firstJoint + group.jointCount:
                return group, joint - group.firstJoint
        raise IndexError(joint)

    def parameterIndex(self, joint):
        """Memory index of a joint's scale, rotation and translation."""
        group, slot = self._slot(joint)
        return group.parameters(slot)

    def matrixIndex(self, joint):
        group, slot = self._slot(joint)
        return group.matrix(slot)

    def reset(self):
        """Back to the rest pose and the default channel values."""
        m = self.memory
        for joint, (position, rotation, scale) in zip(self.animatedJoints, self.rest):
            at = self.parameterIndex(joint)
            m[at:at + 12] = list(scale) + [1.0] + list(rotation) + list(position) + [1.0]
        for group in self.groups:
            for channel, target, default in group.channels:
                m[group.base[2] + target] = default

    def channelIndex(self, segment, channel):
        """Memory index fed by a float channel of one clip segment, or None."""
        for group in self.groups:
            if segment < group.segmentCount:
                for source, target, default in group.channels:
                    if source == channel:
                        return group.base[2] + target
                return None
            segment -= group.segmentCount
        return None

    def limit(self, posed, placed):
        """Keep only the commands needed for the parameters of the posed joints
        and the matrices of the placed ones. Returns the animated joints that
        have an influence."""
        needed = set()
        for joint in posed:
            at = self.parameterIndex(joint)
            needed.update(range(at, at + 12))
        for joint in placed:
            at = self.matrixIndex(joint)
            needed.update(range(at, at + 16))
        steps = []
        for step, (reads, writes) in reversed(list(zip(self.steps, self._usage))):
            if needed.isdisjoint(writes):
                continue
            if hasattr(step, 'prune'):
                step.prune(needed)
            else:
                needed |= reads
            steps.append((step, (reads, writes)))
        steps.reverse()
        self.steps = [step for step, usage in steps]
        self._usage = [usage for step, usage in steps]
        # Constants stay in place unless another command writes over them.
        changed = set()
        for step, (reads, writes) in steps:
            if not hasattr(step, 'refresh'):
                changed |= writes
        for step in self.steps:
            if hasattr(step, 'refresh'):
                step()
                step.refresh(needed & changed)
        inputs = []
        for joint in self.animatedJoints:
            at = self.parameterIndex(joint)
            if not needed.isdisjoint(range(at, at + 12)):
                inputs.append(joint)
        return inputs

    # Reading ---------------------------------------------------------------

    def _unpack(self, layout, offset):
        if offset < 0 or offset + struct.calcsize(layout) > len(self.data):
            raise RigProgramError('truncated joint program')
        return struct.unpack_from(layout, self.data, offset)

    def _u16(self, offset):
        return self._unpack('<H', offset)[0]

    def _u32(self, offset):
        return self._unpack('<I', offset)[0]

    def _index(self, reference, width=1):
        """Memory index of a reference to `width` floats."""
        block = reference & 3
        offset = (reference & ~3 if width == 1 else reference & ~15) >> 2
        if offset + width > self._group.sizes[block]:
            raise RigProgramError('a command addresses memory outside its block')
        return self._group.base[block] + offset

    def _indices(self, references):
        return tuple(self._index(reference) for reference in references)

    def _decode(self, group):
        self._group = group
        position = group.block
        while True:
            word = self._u16(position)
            command, count = word & 0xFF, word >> 8
            if command == 0:
                return
            builder = self.BUILDERS.get(command)
            if builder is None or count != 5:
                raise RigProgramError('unknown joint command 0x%02X' % command)
            operands = self._unpack('<5H', position + 2)
            at = group.block + (operands[3] | operands[4] << 16)
            expected = NODE_IDS.get(command)
            if expected and self._u32(at + expected[0]) != expected[1]:
                raise RigProgramError('joint command 0x%02X belongs to another rig node' % command)
            self.steps.extend(builder(self, at, operands))
            position += 2 + 2 * count

    def run(self):
        for step in self.steps:
            step()

    # Commands --------------------------------------------------------------

    def _parenting(self, at, operands):
        entries = []
        seen = set()
        for target, reference in self._pairs('<2H', at, 4 * operands[0]):
            if (target, reference) in seen:
                continue
            seen.add((target, reference))
            slot = target // 16 - 1
            if target & 15 or not 0 <= slot < self._group.jointCount:
                raise RigProgramError('a joint outside the group is parented')
            start = self._group.parameters(slot)
            # The last two fields cache the local rotation of unchanged joints.
            entries.append([start, start + 11, self._group.matrix(slot), self._index(reference, 16),
                            not reference & 8, None, None])
        m = self.memory

        def step():
            for entry in entries:
                p, end, w, parent, scaled, known, local = entry
                values = m[p:end]
                if values != known:
                    unused, unused, unused, unused, x, y, z, s, unused, unused, unused = values
                    x2 = x + x
                    y2 = y + y
                    z2 = z + z
                    xx = x * x2
                    yy = y * y2
                    zz = z * z2
                    xy = x * y2
                    xz = x * z2
                    yz = y * z2
                    wx = s * x2
                    wy = s * y2
                    wz = s * z2
                    entry[5] = values
                    entry[6] = local = (1.0 - yy - zz, xy - wz, xz + wy, xy + wz, 1.0 - xx - zz, yz - wx,
                                        xz - wy, yz + wx, 1.0 - xx - yy)
                r00, r01, r02, r10, r11, r12, r20, r21, r22 = local
                a, b, c, d, e, f, g, h, i, j, k, l, px, py, pz = m[parent:parent + 15]
                tx = values[8] * px
                ty = values[9] * py
                tz = values[10] * pz
                if scaled:
                    r00 *= px
                    r01 *= px
                    r02 *= px
                    r10 *= py
                    r11 *= py
                    r12 *= py
                    r20 *= pz
                    r21 *= pz
                    r22 *= pz
                m[w:w + 15] = (a * r00 + b * r10 + c * r20, a * r01 + b * r11 + c * r21,
                               a * r02 + b * r12 + c * r22, a * tx + b * ty + c * tz + d,
                               e * r00 + f * r10 + g * r20, e * r01 + f * r11 + g * r21,
                               e * r02 + f * r12 + g * r22, e * tx + f * ty + g * tz + h,
                               i * r00 + j * r10 + k * r20, i * r01 + j * r11 + k * r21,
                               i * r02 + j * r12 + k * r22, i * tx + j * ty + k * tz + l,
                               values[0], values[1], values[2])

        def prune(needed):
            kept = []
            for entry in reversed(entries):
                if not needed.isdisjoint(range(entry[2], entry[2] + 16)):
                    kept.append(entry)
                    needed.update(range(entry[0], entry[1]))
                    needed.update(range(entry[3], entry[3] + 16))
            entries[:] = kept[::-1]
        step.prune = prune
        return [step]

    def _pairs(self, layout, at, count):
        size = struct.calcsize(layout)
        return [self._unpack(layout, at + size * index) for index in range(count)]

    def _copyConstants(self, at, operands):
        vectors, words = 4 * operands[0], 4 * operands[1]
        pool = at + 8 * (vectors + words)
        values = {}
        for target, offset in self._pairs('<2I', at, vectors):
            index = self._index(target, 4)
            for lane, value in enumerate(self._unpack('<4f', pool + (offset & ~15))):
                values[index + lane] = value
        for target, offset in self._pairs('<2I', at + 8 * vectors, words):
            values[self._index(target)] = self._unpack('<f', pool + (offset & ~3))[0]
        m = self.memory
        slices = []

        def step():
            for start, end, run in slices:
                m[start:end] = run

        def refresh(cells):
            """Rewrite only these cells. Constants in between come along when
            that joins two runs."""
            del slices[:]
            pending = []
            for index in sorted(values):
                if slices and index == slices[-1][0] + len(slices[-1][1]) + len(pending):
                    pending.append(values[index])
                    if index in cells:
                        slices[-1][1].extend(pending)
                        pending = []
                elif index in cells:
                    slices.append((index, [values[index]]))
                    pending = []
            slices[:] = [(start, start + len(run), run) for start, run in slices]
        refresh(values)
        step.constants = values
        step.refresh = refresh
        return [step]

    def _copy(self, at, count, width):
        runs = mergeRuns([(self._index(target, width), self._index(source, width))
                          for target, source in self._pairs('<2I', at, (count + 3) & ~3)], width)
        singles = [(target, source) for target, source, length in runs if length == 1]
        slices = [(target, target + length, source, source + length)
                  for target, source, length in runs if length > 1]
        m = self.memory

        def copySlices():
            for start, end, source, last in slices:
                m[start:end] = m[source:last]

        def copySingles():
            for target, source in singles:
                m[target] = m[source]
        return ([copySlices] if slices else []) + ([copySingles] if singles else [])

    def _copyVectors(self, at, operands):
        return self._copy(at, operands[0], 4)

    def _copyWords(self, at, operands):
        return self._copy(at, operands[0], 1)

    def _drivenCurves(self, at, operands):
        """Piecewise cubic curves; every result is added to its target."""
        count, segments = operands[0], operands[2]
        if not count or count & 3 or not segments:
            raise RigProgramError('invalid driven-key table')
        if segments <= 4:
            references = self._pairs('<2I', at, count)
            cursor = at + 8 * count
        else:
            references = self._pairs('<2H', at, count)
            cursor = at + 4 * count
        rows = self._unpack('<%df' % ((segments + 1) * count), cursor)
        cursor += 4 * (segments + 1) * count
        plain, flat, bent = [], [], []
        for index, (source, target) in enumerate(references):
            # The engine works on four curves at once and writes them together,
            # so an entry repeated to fill a block of four counts only once.
            if target in [entry[1] for entry in references[index + 1:(index | 3) + 1]]:
                continue
            block = cursor + 64 * segments * (index // 4) + 4 * (index % 4)
            curves = [tuple(self._unpack('<f', block + 16 * (segments * power + segment))[0]
                            for power in range(4)) for segment in range(segments)]
            if not any(any(curve) for curve in curves):
                continue
            source, target = self._index(source), self._index(target)
            low, high = rows[index], rows[count + index]
            starts = [low] + [rows[count * (2 + segment) + index] for segment in range(segments - 1)]
            if self._passesThrough(low, high, starts, curves):
                plain.append((source, target))
            elif segments == 1:
                flat.append((source, target, low, high) + curves[0])
            else:
                bent.append((source, target, low, high, curves[0], list(zip(starts, curves))[1:]))
        m = self.memory

        def copy():
            for source, target in plain:
                m[target] += m[source]

        def single():
            for source, target, low, high, a, b, c, d in flat:
                x = m[source]
                x = 0.0 if x <= low else (x if x < high else high) - low
                m[target] += ((a * x + b) * x + c) * x + d

        def several():
            for source, target, low, high, curve, pieces in bent:
                x = m[source]
                if x < low:
                    x = low
                elif x > high:
                    x = high
                start = low
                for knot, piece in pieces:
                    if knot < x:
                        start = knot
                        curve = piece
                x -= start
                a, b, c, d = curve
                m[target] += ((a * x + b) * x + c) * x + d

        steps = []
        for step, entries in ((copy, plain), (single, flat), (several, bent)):
            if entries:
                step.prune = self._pruneTargets(entries)
                steps.append(step)
        return steps

    @staticmethod
    def _passesThrough(low, high, starts, curves):
        """True for a curve over a wide range that returns its input. Evaluating
        it with rounded coefficients would only add noise."""
        if low > -100.0 or high < 100.0:
            return False
        for index, (start, (a, b, c, d)) in enumerate(zip(starts, curves)):
            end = starts[index + 1] if index + 1 < len(starts) else high
            for part in range(9):
                x = (end - start) * part / 8.0
                if abs(((a * x + b) * x + c) * x + d - start - x) > 1e-6 * (high - low):
                    return False
        return True

    @staticmethod
    def _pruneTargets(entries):
        def prune(needed):
            entries[:] = [entry for entry in entries if entry[1] in needed]
            needed.update(entry[0] for entry in entries)
        return prune

    def _rotationTable(self, at, count):
        pool = at + 24 * count
        entries = []
        for index in range(count):
            order, unused, before, after, quaternion, x, y, z = self._unpack('<4H4I', at + 24 * index)
            if order >= len(CURVE_ORDERS):
                raise RigProgramError('invalid rotation order')
            entries.append((CURVE_ORDERS[order], self._unpack('<4f', pool + before), self._unpack('<4f', pool + after),
                            quaternion, (x, y, z)))
        return entries

    def _driversFromRotation(self, at, operands):
        """Euler angles in degrees of a joint rotation, as driven-key inputs."""
        entries = []
        for order, before, after, quaternion, targets in self._rotationTable(at, operands[0]):
            targets = [(axis, self._index(target)) for axis, target in enumerate(targets)
                       if target != 0xFFFFFFFF]
            if targets:
                source = self._index(quaternion, 4)
                entry = [order, quatConjugate(before) if self._turns(before) else None,
                         quatConjugate(after) if self._turns(after) else None, source, source + 4, targets, None, None]
                if entry not in entries:
                    entries.append(entry)
        m = self.memory

        def step():
            for entry in entries:
                order, before, after, source, end, targets, known, angles = entry
                rotation = m[source:end]
                if rotation != known:
                    entry[6] = rotation
                    if before:
                        rotation = quatMultiply(before, rotation)
                    if after:
                        rotation = quatMultiply(rotation, after)
                    entry[7] = angles = [angle * DEGREES for angle in eulerFromQuat(order, rotation)]
                for axis, target in targets:
                    m[target] = angles[axis]

        def prune(needed):
            entries[:] = [entry for entry in entries if any(target in needed for axis, target in entry[5])]
            for entry in entries:
                needed.update(range(entry[3], entry[4]))
        step.prune = prune
        return [step]

    @staticmethod
    def _turns(quaternion):
        return any(abs(value) > 1e-7 for value in quaternion[:3])

    def _rotationFromDriven(self, at, operands):
        entries = []
        for order, before, after, quaternion, sources in self._rotationTable(at, operands[0]):
            target = self._index(quaternion, 4)
            entry = [order, before if self._turns(before) else None, after if self._turns(after) else None,
                     target, target + 4] + list(self._indices(sources)) + [None, None]
            if entry not in entries:
                entries.append(entry)
        m = self.memory

        def step():
            for entry in entries:
                order, before, after, target, end, x, y, z, known, rotation = entry
                angles = (m[x], m[y], m[z])
                if angles != known:
                    x, y, z = angles
                    rotation = quatFromEuler(order, x * RADIANS, y * RADIANS, z * RADIANS)
                    if before:
                        rotation = quatMultiply(before, rotation)
                    if after:
                        rotation = quatMultiply(rotation, after)
                    entry[8] = angles
                    entry[9] = rotation
                m[target:end] = rotation

        def prune(needed):
            entries[:] = [entry for entry in entries if not needed.isdisjoint(range(entry[3], entry[4]))]
            for entry in entries:
                needed.update(entry[5:8])
        step.prune = prune
        return [step]

    def _weightedPoints(self, at, count, offsets, weights):
        """Weighted sums of points fixed to joints, one per target."""
        entries = []
        for index in range(count):
            matrix, target = self._unpack('<2I', at + 8 * index)
            if not matrix:
                continue
            offset = self._indices(offsets[index]) if offsets else None
            entries.append((self._index(matrix, 16), self._index(target, 4), bool(matrix & 8),
                            offset, self._index(weights[index])))
        m = self.memory

        def step():
            for matrix, target, first, offset, weight in entries:
                weight = m[weight]
                a, b, c, d, e, f, g, h, i, j, k, l, sx, sy, sz = m[matrix:matrix + 15]
                if offset:
                    x, y, z = m[offset[0]] * sx, m[offset[1]] * sy, m[offset[2]] * sz
                    d += a * x + b * y + c * z
                    h += e * x + f * y + g * z
                    l += i * x + j * y + k * z
                if first:
                    m[target:target + 4] = (d * weight, h * weight, l * weight, weight)
                else:
                    x, y, z, w = m[target:target + 4]
                    m[target:target + 4] = (x + d * weight, y + h * weight, z + l * weight, w + weight)
        return step

    def _finishPoints(self, free, spaced):
        """Divide by the total weight, enter the parent space, add the offset."""
        m = self.memory

        def step():
            for target, offset in free:
                x, y, z, w = m[target:target + 4]
                scale = 1.0 / w if w else 0.0
                x, y, z = x * scale, y * scale, z * scale
                if offset:
                    x, y, z = x + m[offset[0]], y + m[offset[1]], z + m[offset[2]]
                m[target:target + 4] = (x, y, z, 1.0)
            for parent, target, offset in spaced:
                x, y, z, w = m[target:target + 4]
                scale = 1.0 / w if w else 0.0
                x, y, z = x * scale, y * scale, z * scale
                r = inverseScaled(m, parent)
                x, y, z = (r[0] * x + r[1] * y + r[2] * z + r[3],
                           r[4] * x + r[5] * y + r[6] * z + r[7],
                           r[8] * x + r[9] * y + r[10] * z + r[11])
                if offset:
                    x, y, z = x + m[offset[0]], y + m[offset[1]], z + m[offset[2]]
                m[target:target + 4] = (x, y, z, 1.0)
        return step

    def _parentPosition(self, at, operands):
        count = operands[0]
        controls = self._pairs('<4I', at + 8 * count, count)
        step = self._weightedPoints(at, count, [control[:3] for control in controls],
                                    [control[3] for control in controls])
        trailer = at + 24 * count
        free_count, spaced_at, spaced_count = self._unpack('<3I', trailer)
        free = [(self._index(target, 4), None) for target in
                self._unique(self._unpack('<%dI' % free_count, trailer + 16))]
        spaced = [(self._index(parent, 16), self._index(target, 4), None) for parent, target in
                  self._unique(self._pairs('<2I', trailer + spaced_at, spaced_count))]
        return [step, self._finishPoints(free, spaced)]

    def _pointConstraint(self, at, operands):
        count = operands[0]
        step = self._weightedPoints(at, count, None, self._unpack('<%dI' % count, at + 8 * count))
        trailer = at + 12 * count
        free_count, spaced_at, spaced_count = self._unpack('<3I', trailer)
        targets = self._unpack('<%dI' % free_count, trailer + 16)
        offsets = self._pairs('<3I', trailer + 16 + 4 * free_count, free_count)
        free = [(self._index(target, 4), self._indices(offset)) for target, offset in
                self._unique(zip(targets, offsets))]
        table = trailer + spaced_at
        entries = self._pairs('<2I', table, spaced_count)
        offsets = self._pairs('<3I', table + 8 * spaced_count, spaced_count)
        spaced = [(self._index(parent, 16), self._index(target, 4), self._indices(offset))
                  for (parent, target), offset in self._unique(zip(entries, offsets))]
        return [step, self._finishPoints(free, spaced)]

    @staticmethod
    def _unique(entries):
        """Tables are padded to a multiple of four by repeating an entry."""
        result = []
        for entry in entries:
            if entry not in result:
                result.append(entry)
        return result

    def _rotationConstraint(self, at, operands):
        count = operands[0]
        if count & 3:
            raise RigProgramError('invalid rotation constraint table')
        offsets, weights = at + 16 * count, at + 32 * count
        entries = []
        for index in range(count):
            space, parent, source, target = self._unpack('<4I', at + 16 * index)
            lane = offsets + 64 * (index // 4) + 4 * (index % 4)
            offset = tuple(self._unpack('<f', lane + 16 * axis)[0] for axis in range(4))
            entry = (self._index(space, 16), self._index(parent, 16), self._index(source, 4),
                     self._index(target, 4), bool(source & 8), offset if self._turns(offset) else None,
                     self._index(self._u32(weights + 4 * index)))
            if entry not in entries:
                entries.append(entry)
        trailer = weights + 4 * count
        final_count = self._u32(trailer)
        refs = trailer + 16
        finals = []
        for block in range(final_count):
            for lane, target in enumerate(self._unpack('<4I', refs + 16 * block)):
                values = refs + 16 * final_count + 64 * block + 4 * lane
                offset = tuple(self._unpack('<f', values + 16 * axis)[0] for axis in range(4))
                entry = (self._index(target, 4), offset if self._turns(offset) else None)
                if entry not in finals:
                    finals.append(entry)
        m = self.memory
        relative = self._relativeRotation

        def step():
            for space, parent, source, target, first, offset, weight in entries:
                rotation = m[source:source + 4]
                if offset:
                    rotation = quatMultiply(rotation, offset)
                x, y, z, w = quatMultiply(relative(space, parent), rotation)
                weight = m[weight]
                if first:
                    m[target:target + 4] = (x * weight, y * weight, z * weight, w * weight)
                    continue
                a, b, c, d = m[target:target + 4]
                if a * x + b * y + c * z + d * w < 0.0:
                    a, b, c, d = -a, -b, -c, -d
                m[target:target + 4] = (a + x * weight, b + y * weight, c + z * weight, d + w * weight)
            for target, offset in finals:
                rotation = quatNormalize(m[target:target + 4])
                m[target:target + 4] = quatMultiply(rotation, offset) if offset else rotation
        return [step]

    def _relativeRotation(self, space, parent):
        """Rotation of one world matrix as seen from another."""
        m = self.memory
        a, b, unused, unused, d, e, unused, unused, g, h = m[space:space + 10]
        p0, p1, p2, unused, p3, p4, p5, unused, p6, p7, p8, unused, sx, sy, sz = m[parent:parent + 15]
        # The engine scales the rows here, not the columns.
        sx, sy, sz = sx or 1.0, sy or 1.0, sz or 1.0
        a, b, d, e, g, h = a / sx, b / sx, d / sy, e / sy, g / sz, h / sz
        c0, c1, c2 = p4 * p8 - p5 * p7, p5 * p6 - p3 * p8, p3 * p7 - p4 * p6
        # Cofactors: the length does not matter, both vectors are normalized.
        r1, r2 = p2 * p7 - p1 * p8, p1 * p5 - p2 * p4
        r4, r5 = p0 * p8 - p2 * p6, p2 * p3 - p0 * p5
        r7, r8 = p1 * p6 - p0 * p7, p0 * p4 - p1 * p3
        x, y, z = c0 * a + r1 * d + r2 * g, c1 * a + r4 * d + r5 * g, c2 * a + r7 * d + r8 * g
        length = math.sqrt(x * x + y * y + z * z) or 1.0
        x, y, z = x / length, y / length, z / length
        u, v, w = c0 * b + r1 * e + r2 * h, c1 * b + r4 * e + r5 * h, c2 * b + r7 * e + r8 * h
        # Keep x, then the plane of x and y.
        u, v, w = y * w - z * v, z * u - x * w, x * v - y * u
        length = math.sqrt(u * u + v * v + w * w) or 1.0
        u, v, w = u / length, v / length, w / length
        return quatFromRows((x, v * z - w * y, u, y, w * x - u * z, v, z, u * y - v * x, w))

    def _aimConstraint(self, at, operands):
        count = operands[0]
        gather = self._weightedPoints(at, count, None, self._unpack('<%dI' % count, at + 8 * count))
        trailer = at + 12 * count
        blocks, matrices_at, vectors_at, modes_at = self._unpack('<4I', trailer)
        modes_at, vectors_at, matrices_at = trailer + modes_at, trailer + vectors_at, trailer + matrices_at
        constants = trailer + 16 + 32 * blocks
        entries = []
        for index in range(4 * blocks):
            target, parent = self._unpack('<2I', trailer + 16 + 8 * index)
            mode = self._u16(modes_at + 2 * index) & 3
            vector = matrix = None
            if mode & 1:
                vector = self._indices(self._unpack('<3I', vectors_at))
                vectors_at += 12
            if mode & 2:
                matrix = self._index(self._u32(matrices_at), 16)
                matrices_at += 4
            lane = constants + 64 * (index // 4) + 4 * (index % 4)
            offset = tuple(self._unpack('<f', lane + 16 * axis)[0] for axis in range(4))
            entry = (self._index(target, 12), self._index(parent, 16), mode, vector, matrix, offset)
            if entry not in entries:
                entries.append(entry)
        m = self.memory

        def step():
            for target, parent, mode, vector, matrix, offset in entries:
                # target holds the summed aim point, then the constrained position.
                ax, ay, az, weight, px, py, pz = m[target:target + 7]
                r = inverseScaled(m, parent)
                tx, ty, tz = m[parent + 3], m[parent + 7], m[parent + 11]
                x, y, z = ax - tx * weight, ay - ty * weight, az - tz * weight
                aim = (r[0] * x + r[1] * y + r[2] * z - px * weight,
                       r[4] * x + r[5] * y + r[6] * z - py * weight,
                       r[8] * x + r[9] * y + r[10] * z - pz * weight)
                up = (0.0, 1.0, 0.0)
                if mode & 1:
                    up = (m[vector[0]], m[vector[1]], m[vector[2]])
                if mode & 2:
                    a, b, c, d, e, f, g, h, i, j, k, l, sx, sy, sz = m[matrix:matrix + 15]
                    if mode & 1:
                        x, y, z = up[0] * sx, up[1] * sy, up[2] * sz
                        up = (a * x + b * y + c * z, e * x + f * y + g * z, i * x + j * y + k * z)
                    else:
                        up = (d - tx, h - ty, l - tz)
                x, y, z = up
                up = [r[0] * x + r[1] * y + r[2] * z, r[4] * x + r[5] * y + r[6] * z,
                      r[8] * x + r[9] * y + r[10] * z]
                if mode == 2:
                    up = [up[0] - px, up[1] - py, up[2] - pz]
                m[target:target + 4] = quatMultiply(aimRotation(aim, up), offset)
        return [gather, step]

    def _coneWeight(self, at, operands):
        """1 while a joint axis points along its rest direction, falling to 0
        between two angles."""
        rest, basis = self._unpack('<4f', at), self._unpack('<4f', at + 16)
        source, axis, basis_axis, angle = self._unpack('<4I', at + 0x24)
        near, far, target = self._unpack('<2fI', at + 0x34)
        source, target = self._index(source, 4), self._index(target)
        # The engine reads these rotations as row-vector matrices.
        spin = quatRows(basis)[basis_axis::3] if angle != 0xFFFFFFFF else None
        angle = self._index(angle) if spin else None
        rest_axis = quatRows(rest)[axis::3]
        m = self.memory

        def step():
            direction = rest_axis
            if spin:
                half = m[angle] * RADIANS * 0.5
                sine = math.sin(half)
                r = quatRows((spin[0] * sine, spin[1] * sine, spin[2] * sine, math.cos(half)))
                x, y, z = rest_axis
                direction = (r[0] * x + r[1] * y + r[2] * z, r[3] * x + r[4] * y + r[5] * z,
                             r[6] * x + r[7] * y + r[8] * z)
            x, y, z = quatRows(m[source:source + 4])[axis::3]
            cosine = direction[0] * x + direction[1] * y + direction[2] * z
            degrees = math.acos(max(-1.0, min(1.0, cosine))) * DEGREES
            if far > near:
                m[target] = max(0.0, min(1.0, 1.0 - (degrees - near) / (far - near)))
            else:
                m[target] = 1.0 if near >= degrees else 0.0
        return [step]

    def _twistAngle(self, at, operands):
        """Signed rotation about one joint axis, relative to a rest rotation."""
        rest = self._unpack('<4f', at)
        source, axis = self._unpack('<2I', at + 0x24)
        source, target = self._index(source, 4), self._index(self._u32(at + 0x3C))
        inverse_rest = quatConjugate(rest)
        rest_axis = quatRows(rest)[axis::3]
        m = self.memory

        def step():
            rotation = m[source:source + 4]
            if sum(map(mul, rotation, rest)) < 0.0:
                rotation = [-value for value in rotation]
            swing = quatBetween(rest_axis, quatRows(rotation)[axis::3])
            x, y, z, w = twist = quatMultiply(quatMultiply(inverse_rest, quatConjugate(swing)), rotation)
            angle = 2.0 * math.atan2(math.sqrt(x * x + y * y + z * z), w)
            if angle > math.pi:
                angle -= 2.0 * math.pi
            m[target] = (angle if twist[axis] >= 0.0 else -angle) * DEGREES
        return [step]

    def _poseInterpolation(self, at, operands):
        """Interpolate example poses by their distance to the current pose."""
        inputs, outputs, poses = self._unpack('<3I', at + 4)
        input_at, output_at, center_at, weight_at = self._unpack('<4H', at + 0x14)
        sources = self._indices(self._unpack('<%dI' % inputs, at + input_at))
        targets = self._indices(self._unpack('<%dI' % outputs, at + output_at))
        values = self._unpack('<%df' % (inputs * poses), at + center_at)
        centers = [values[inputs * pose:inputs * (pose + 1)] for pose in range(poses)]
        values = self._unpack('<%df' % (outputs * poses), at + weight_at)
        columns = [values[index::outputs] for index in range(outputs)]
        m = self.memory
        sqrt = math.sqrt
        cache = [None, None]

        def step():
            pose = [m[source] for source in sources]
            if pose != cache[0]:
                distances = []
                for center in centers:
                    total = 0.0
                    for value, rest in zip(pose, center):
                        value -= rest
                        total += value * value
                    distances.append(sqrt(total))
                cache[:] = (pose, [sum(map(mul, distances, column)) for column in columns])
            for target, value in zip(targets, cache[1]):
                m[target] = value
        return [step]

    def _matrixElements(self, at, operands):
        """Selected numbers of a joint's local matrix."""
        count, input_at, output_at = self._unpack('<I2H', at + 4)
        # Four references: translation x, y and z, then the rotation.
        rotation = self._index(self._u32(at + input_at + 12), 4)
        entries = []
        for kind, target in self._pairs('<2I', at + output_at, count):
            entries.append((kind, self._index(target)))
        m = self.memory

        def step():
            sx, sy, sz, unused, x, y, z, w, tx, ty, tz = m[rotation - 4:rotation + 7]
            a, b, c, d, e, f, g, h, i = quatRows((x, y, z, w))
            values = (tx, ty, tz, x, y, z, w, a * sx, d * sx, g * sx,
                      b * sy, e * sy, h * sy, c * sz, f * sz, i * sz)
            for kind, target in entries:
                m[target] = values[kind] if kind < 16 else 1.0
        return [step]

    def _surfacePatch(self, at, operands):
        """Pin a joint to a four-point patch that is skinned like the mesh."""
        outputs = self._u32(at + 4)
        live = self._u32(at + 12)
        u, v, keep_u, keep_v, shrink_u, shrink_v, grow_u, grow_v, lift = self._unpack('<9f', at + 0x10)
        joints = self._u32(at + 0x34)
        spin = self._unpack('<3f', at + 0x38)
        joint_at, output_at, point_at, bind_at, weight_at, scale_at = self._unpack('<6H', at + 0x44)
        references = self._unpack('<%dI' % (joints + (13 if live else 1)), at + joint_at)
        parent = self._index(references[-1], 16)
        weights = self._unpack('<%df' % (4 * joints), at + weight_at)
        binds = [self._unpack('<16f', at + bind_at + 64 * joint) for joint in range(joints)]
        scales = self._unpack('<%df' % joints, at + scale_at) if scale_at else (1.0,) * joints
        influences = []
        for joint in range(joints):
            row = [weights[joints * corner + joint] for corner in range(4)]
            if any(row):
                influences.append((self._index(references[joint], 16), row, binds[joint], scales[joint]))
        targets = []
        for kind, target in self._pairs('<2I', at + output_at, outputs):
            if kind < 8:
                targets.append((kind, self._index(target)))
        unspin = None
        if any(spin):
            x, y, z = (quatFromEuler(XYZ, spin[0], 0.0, 0.0), quatFromEuler(XYZ, 0.0, spin[1], 0.0),
                       quatFromEuler(XYZ, 0.0, 0.0, spin[2]))
            # Row-vector X * Y * Z is Z * Y * X here; take its inverse.
            unspin = quatRows(quatConjugate(quatMultiply(quatMultiply(z, y), x)))
        m = self.memory
        sqrt = math.sqrt

        def restSize(corners):
            p0, p1, p2, p3 = corners
            return (sqrt(sum((p2[axis] + v * (p0[axis] - p2[axis]) - p3[axis]
                              - v * (p1[axis] - p3[axis])) ** 2 for axis in range(3))),
                    sqrt(sum((p0[axis] + u * (p1[axis] - p0[axis]) - p2[axis]
                              - u * (p3[axis] - p2[axis])) ** 2 for axis in range(3))))

        if live:
            gather = self._livePatch(self._indices(references[joints:joints + 12]), influences, u, v, restSize)
        else:
            fixed = [self._unpack('<3f', at + point_at + 16 * corner) for corner in range(4)]
            gather = self._fixedPatch(fixed, influences, u, v, restSize(fixed))

        def step():
            ux, uy, uz, vx, vy, vz, px, py, pz, rest_u, rest_v = gather()
            length_u = sqrt(ux * ux + uy * uy + uz * uz)
            length_v = sqrt(vx * vx + vy * vy + vz * vz)
            nx, ny, nz = vy * uz - vz * uy, vz * ux - vx * uz, vx * uy - vy * ux
            length = sqrt(nx * nx + ny * ny + nz * nz)
            if not length or not length_u:
                return      # hidden with zero scale: the targets keep their constants
            nx, ny, nz = nx / length, ny / length, nz / length
            sx, sy, sz = ny * vz - nz * vy, nz * vx - nx * vz, nx * vy - ny * vx
            length = sqrt(sx * sx + sy * sy + sz * sz)
            sx, sy, sz = sx / length + ux / length_u, sy / length + uy / length_u, sz / length + uz / length_u
            length = sqrt(sx * sx + sy * sy + sz * sz)
            sx, sy, sz = sx / length, sy / length, sz / length
            wx, wy, wz = sy * nz - sz * ny, sz * nx - sx * nz, sx * ny - sy * nx
            # Stretching the patch sinks the joint, squeezing it lifts it.
            change_u, change_v = length_u - rest_u, length_v - rest_v
            # The engine starts both from rest_u.
            stretch_u = ((change_u if keep_u == 0.0 else 0.0) + rest_u) / rest_u
            stretch_v = ((change_v if keep_v == 0.0 else 0.0) + rest_u) / rest_v
            push = -change_u * shrink_u / rest_u if stretch_u < 1.0 else change_u * grow_u / rest_u
            push += -change_v * shrink_v / rest_v if stretch_v < 1.0 else change_v * grow_v / rest_v
            size = (rest_u + rest_v) * 0.5
            push = push * size + lift / size
            px, py, pz = px + push * nx, py + push * ny, pz + push * nz
            r = inverseScaled(m, parent)
            r0, r1, r2, r3, r4, r5, r6, r7, r8, r9, r10, r11 = r
            # Columns of the pinned frame in the parent space.
            m00, m10, m20 = (r0 * sx + r1 * sy + r2 * sz, r4 * sx + r5 * sy + r6 * sz,
                             r8 * sx + r9 * sy + r10 * sz)
            m01, m11, m21 = (r0 * nx + r1 * ny + r2 * nz, r4 * nx + r5 * ny + r6 * nz,
                             r8 * nx + r9 * ny + r10 * nz)
            m02, m12, m22 = (r0 * wx + r1 * wy + r2 * wz, r4 * wx + r5 * wy + r6 * wz,
                             r8 * wx + r9 * wy + r10 * wz)
            if unspin:
                o = unspin
                m00, m01, m02, m10, m11, m12, m20, m21, m22 = (
                    o[0] * m00 + o[1] * m10 + o[2] * m20, o[0] * m01 + o[1] * m11 + o[2] * m21,
                    o[0] * m02 + o[1] * m12 + o[2] * m22, o[3] * m00 + o[4] * m10 + o[5] * m20,
                    o[3] * m01 + o[4] * m11 + o[5] * m21, o[3] * m02 + o[4] * m12 + o[5] * m22,
                    o[6] * m00 + o[7] * m10 + o[8] * m20, o[6] * m01 + o[7] * m11 + o[8] * m21,
                    o[6] * m02 + o[7] * m12 + o[8] * m22)
            cosine = sqrt(m00 * m00 + m10 * m10)
            if cosine > 1e-6:
                angles = (math.atan2(m21, m22), math.atan2(-m20, cosine), math.atan2(m10, m00))
            else:
                angles = (math.atan2(-m12, m11), math.atan2(-m20, cosine), 0.0)
            values = (r0 * px + r1 * py + r2 * pz + r3, r4 * px + r5 * py + r6 * pz + r7,
                      r8 * px + r9 * py + r10 * pz + r11,
                      angles[0] * DEGREES, angles[1] * DEGREES, angles[2] * DEGREES, stretch_u, stretch_v)
            for kind, target in targets:
                m[target] = values[kind]
        step.touches = (range(parent, parent + 15), [target for kind, target in targets])
        return [step]

    def _fixedPatch(self, corners, influences, u, v, rest):
        """The two edge directions and the pinned point of a patch whose corners
        never move in bind space. All three are fixed blends of the corners, so
        they are blended once, before skinning."""
        blends = ((-v, v, v - 1.0, 1.0 - v), (1.0 - u, u, u - 1.0, -u),
                  ((1.0 - u) * v, u * v, (1.0 - u) * (1.0 - v), u * (1.0 - v)))
        skinned = []
        for matrix, row, bind, scale in influences:
            terms = []
            for (x, y, z), weight in zip(corners, row):
                weighted = weight * scale
                terms.append(((x * bind[0] + y * bind[4] + z * bind[8] + bind[12]) * weighted,
                              (x * bind[1] + y * bind[5] + z * bind[9] + bind[13]) * weighted,
                              (x * bind[2] + y * bind[6] + z * bind[10] + bind[14]) * weighted, weight))
            entry = [matrix, matrix + 12]
            for blend in blends:
                entry.extend(sum(map(mul, blend, lane)) for lane in zip(*terms))
            skinned.append(tuple(entry))
        m = self.memory

        def gather():
            ux = uy = uz = vx = vy = vz = px = py = pz = 0.0
            for start, end, x0, y0, z0, w0, x1, y1, z1, w1, x2, y2, z2, w2 in skinned:
                a, b, c, d, e, f, g, h, i, j, k, l = m[start:end]
                ux += a * x0 + b * y0 + c * z0 + d * w0
                uy += e * x0 + f * y0 + g * z0 + h * w0
                uz += i * x0 + j * y0 + k * z0 + l * w0
                vx += a * x1 + b * y1 + c * z1 + d * w1
                vy += e * x1 + f * y1 + g * z1 + h * w1
                vz += i * x1 + j * y1 + k * z1 + l * w1
                px += a * x2 + b * y2 + c * z2 + d * w2
                py += e * x2 + f * y2 + g * z2 + h * w2
                pz += i * x2 + j * y2 + k * z2 + l * w2
            return (ux, uy, uz, vx, vy, vz, px, py, pz) + rest
        return gather

    def _livePatch(self, sources, influences, u, v, restSize):
        """The same for corners that the rig moves every frame. Many of these
        patches share their joints, so they share the skinning matrices too."""
        parts = []
        for matrix, row, bind, scale in influences:
            key = (matrix, bind, scale)
            if key not in self._skins:
                self._skins[key] = [matrix, matrix + 12, bind, scale, None, None]
            parts.append((self._skins[key],) + tuple(row))
        m = self.memory
        cache = [None, None]

        def gather():
            corners = [m[index] for index in sources]
            x0, y0, z0, x1, y1, z1, x2, y2, z2, x3, y3, z3 = corners
            if corners != cache[0]:
                cache[:] = (corners, restSize(((x0, y0, z0), (x1, y1, z1), (x2, y2, z2), (x3, y3, z3))))
            ax = ay = az = bx = by = bz = cx = cy = cz = dx = dy = dz = 0.0
            for skin, w0, w1, w2, w3 in parts:
                start, end, bind, scale, known, matrix = skin
                values = m[start:end]
                if values != known:
                    a, b, c, d, e, f, g, h, i, j, k, l = values
                    matrix = []
                    for a, b, c, d in ((a, b, c, d), (e, f, g, h), (i, j, k, l)):
                        a, b, c = a * scale, b * scale, c * scale
                        matrix.extend((a * bind[0] + b * bind[1] + c * bind[2], a * bind[4] + b * bind[5] + c * bind[6],
                                       a * bind[8] + b * bind[9] + c * bind[10],
                                       a * bind[12] + b * bind[13] + c * bind[14] + d))
                    skin[4] = values
                    skin[5] = matrix
                a, b, c, d, e, f, g, h, i, j, k, l = matrix
                ax += (a * x0 + b * y0 + c * z0 + d) * w0
                ay += (e * x0 + f * y0 + g * z0 + h) * w0
                az += (i * x0 + j * y0 + k * z0 + l) * w0
                bx += (a * x1 + b * y1 + c * z1 + d) * w1
                by += (e * x1 + f * y1 + g * z1 + h) * w1
                bz += (i * x1 + j * y1 + k * z1 + l) * w1
                cx += (a * x2 + b * y2 + c * z2 + d) * w2
                cy += (e * x2 + f * y2 + g * z2 + h) * w2
                cz += (i * x2 + j * y2 + k * z2 + l) * w2
                dx += (a * x3 + b * y3 + c * z3 + d) * w3
                dy += (e * x3 + f * y3 + g * z3 + h) * w3
                dz += (i * x3 + j * y3 + k * z3 + l) * w3
            qx, qy, qz = cx + u * (dx - cx), cy + u * (dy - cy), cz + u * (dz - cz)
            vx, vy, vz = ax + u * (bx - ax) - qx, ay + u * (by - ay) - qy, az + u * (bz - az) - qz
            return (dx - cx + v * (bx - dx - ax + cx), dy - cy + v * (by - dy - ay + cy),
                    dz - cz + v * (bz - dz - az + cz), vx, vy, vz,
                    qx + v * vx, qy + v * vy, qz + v * vz) + cache[1]
        return gather

    def _linearBlend(self, at, operands):
        """Vectors weighted by clamped inputs."""
        inputs, outputs = self._unpack('<2I', at + 4)
        input_at, output_at, weight_at = self._unpack('<3H', at + 12)
        sources = self._indices(self._unpack('<%dI' % inputs, at + input_at))
        targets = self._unpack('<%dI' % (3 * outputs), at + output_at)
        values = self._unpack('<%df' % (4 * inputs * outputs), at + weight_at)
        targets = [self._index(target) for target in targets]
        lanes = [4 * output + axis for output in range(outputs) for axis in range(3)]
        rows = [tuple(values[4 * outputs * row + lane] for lane in lanes) for row in range(inputs)]
        m = self.memory
        cache = [None, None]

        def step():
            inputs = [m[source] for source in sources]
            if inputs != cache[0]:
                # Most inputs are facial controls that rest at zero.
                weights, used = [], []
                for value, row in zip(inputs, rows):
                    if value:
                        weights.append(1.0 if value > 1.0 else -1.0 if value < -1.0 else value)
                        used.append(row)
                cache[:] = (inputs, [sum(map(mul, weights, column)) for column in zip(*used)] or [0.0] * len(lanes))
            for target, value in zip(targets, cache[1]):
                m[target] = value
        return [step]

    def _laggingFollow(self, at, operands):
        """A joint that trails its driver in the running game. Without a play
        history it sits exactly on the driver.

        The lag works on the driver as seen from a third joint. The engine
        applies the size difference of those two on the outer side, so it moves
        the driver as well."""
        driver, space, unused, parent = self._unpack('<4I', at + 4)
        constant = self._unpack('<16f', at + 0x20)
        flags = self._u32(at + 0x94)
        if flags & 0x1E:
            raise RigProgramError('unsupported follow constraint')
        targets = self._indices(self._unpack('<9I', at + 0x98))
        driver, space, parent = self._index(driver, 16), self._index(space, 16), self._index(parent, 16)
        m = self.memory

        def product(r, rows):
            return [tuple(r[line] * x + r[line + 1] * y + r[line + 2] * z for x, y, z in zip(*rows))
                    for line in (0, 4, 8)]

        def lengths(columns):
            return [math.sqrt(x * x + y * y + z * z) or 1.0 for x, y, z in columns]

        def step():
            outer, inner = m[space:space + 12], m[driver:driver + 12]
            r = inverseScaled(m, space, False)
            local = product(r, (inner[0:4], inner[4:8], inner[8:12]))
            position = [row[3] + r[4 * line + 3] for line, row in enumerate(local)]
            axes = [[value / length for value in column] for column, length in
                    zip(zip(*local), lengths(list(zip(*local))[:3]))]
            rotation = quatRows(quatNormalize(quatFromRows(sum(zip(*axes), ()))))
            sizes = [length / reference for length, reference in zip(
                lengths(zip(inner[0:3], inner[4:7], inner[8:11])), lengths(zip(outer[0:3], outer[4:7], outer[8:11])))]
            rows = [tuple(value * size for value in rotation[3 * line:3 * line + 3] + (position[line],))
                    for line, size in enumerate(sizes)]
            (a, b, c, d), (e, f, g, h), (i, j, k, l) = product(outer, rows)
            d, h, l = d + outer[3], h + outer[7], l + outer[11]
            r = inverseScaled(m, parent, False)
            local = []
            for row in range(4):
                x, y, z, w = constant[4 * row:4 * row + 4]
                x, y, z = (a * x + b * y + c * z + d * w, e * x + f * y + g * z + h * w,
                           i * x + j * y + k * z + l * w)
                local.append((r[0] * x + r[1] * y + r[2] * z + r[3] * w, r[4] * x + r[5] * y + r[6] * z + r[7] * w,
                              r[8] * x + r[9] * y + r[10] * z + r[11] * w))
            (m00, m10, m20), (m01, m11, m21), (m02, m12, m22), position = local
            cosine = math.sqrt(m00 * m00 + m10 * m10)
            if cosine > 1e-6:
                angles = (math.atan2(m21, m22), math.atan2(-m20, cosine), math.atan2(m10, m00))
            else:
                angles = (math.atan2(-m12, m11), math.atan2(-m20, cosine), 0.0)
            values = tuple(angle * DEGREES for angle in angles) + tuple(lengths(local[:3])) + position
            for target, value in zip(targets, values):
                m[target] = value
        return [step]

    def _arithmetic(self, at, combine):
        entries = []
        for constant, first, second, target in self._pairs('<f3I', at + 8, self._u32(at + 4)):
            entries.append((constant, None if first == 0xFFFFFFFF else self._index(first),
                            None if second == 0xFFFFFFFF else self._index(second), self._index(target)))
        m = self.memory

        def step():
            for constant, first, second, target in entries:
                m[target] = combine(constant if first is None else m[first],
                                    constant if second is None else m[second])
        return [step]

    def _add(self, at, operands):
        return self._arithmetic(at, lambda first, second: first + second)

    def _multiply(self, at, operands):
        return self._arithmetic(at, mul)

    def _swingAndTwist(self, at, operands):
        """Split a joint rotation into two swing angles and a twist angle."""
        axis, bend, order = self._unpack('<3I', at + 4)
        rest = quatConjugate(quatFromEuler(XYZ, *self._unpack('<3f', at + 16)))
        source = self._index(self._u32(at + 28), 12) + 4
        targets = self._indices(self._unpack('<3I', at + 32))
        if axis > 2 or bend > 2 or axis == bend or order >= len(NODE_ORDERS):
            raise RigProgramError('invalid swing axes')
        side = 3 - axis - bend
        order = NODE_ORDERS[order]
        direction = tuple(1.0 if index == axis else 0.0 for index in range(3))
        m = self.memory

        def step():
            rotation = quatMultiply(rest, m[source:source + 4])
            swing = quatBetween(direction, quatRows(rotation)[axis::3])
            twist = eulerFromQuat(order, quatMultiply(quatConjugate(swing), rotation))
            if swing[3] < 0.0:
                swing = tuple(-value for value in swing)
            scale = 0.0
            if swing[3] <= 0.999999:
                half = math.acos(swing[3])
                scale = 2.0 * half / math.sin(half) * DEGREES
            m[targets[0]] = swing[bend] * scale
            m[targets[1]] = swing[side] * scale
            m[targets[2]] = twist[axis] * DEGREES
        return [step]

    def _partialRotation(self, at, operands):
        """Weighted swing and twist parts of a joint rotation."""
        mode, order = self._unpack('<2I', at + 4)
        weight = self._unpack('<f', at + 12)[0]
        axis = self._unpack('<3f', at + 16)
        rest = quatFromEuler(XYZ, *self._unpack('<3f', at + 28))
        source = self._index(self._u32(at + 40), 12) + 4
        targets = self._indices(self._unpack('<6I', at + 44))
        if order >= len(NODE_ORDERS):
            raise RigProgramError('invalid rotation order')
        order = NODE_ORDERS[order]
        inverse_rest = quatConjugate(rest)
        m = self.memory

        def step():
            rotation = quatMultiply(inverse_rest, m[source:source + 4])
            r = quatRows(rotation)
            x, y, z = axis
            swing = quatBetween(axis, (r[0] * x + r[1] * y + r[2] * z, r[3] * x + r[4] * y + r[5] * z,
                                       r[6] * x + r[7] * y + r[8] * z))
            twist = quatMultiply(quatConjugate(swing), rotation)
            if mode == 1:
                swing = quatMultiply(quatConjugate(twist), rotation)
                twist = quatMultiply(quatMultiply(rest, twist), inverse_rest)
            angles = eulerFromQuat(order, quatBlend(rotation, swing, weight))
            angles += eulerFromQuat(order, quatBlend((0.0, 0.0, 0.0, 1.0), twist, weight))
            for target, angle in zip(targets, angles):
                m[target] = angle * DEGREES
        return [step]

    def _transformBlend(self, at, operands):
        """Interpolate two positions and two Euler rotations."""
        values = self._unpack('<13f', at + 4)
        flags = self._u32(at + 0x38)
        cursor = at + 0x3C
        inputs = []
        for bit, size in ((1, 3), (2, 3), (4, 3), (8, 3), (16, 1)):
            start = sum(entry[1] for entry in inputs)
            if flags & bit:
                inputs.append((self._indices(self._unpack('<%dI' % size, cursor)), size, None))
                cursor += 4 * size
            else:
                inputs.append((None, size, values[start:start + size]))
        positions = rotations = None
        if flags & 32:
            positions = self._indices(self._unpack('<3I', cursor))
            cursor += 12
        if flags & 64:
            rotations = self._indices(self._unpack('<3I', cursor))
        m = self.memory

        def step():
            first, second, start, end, weight = [
                [m[index] for index in indices] if indices else constant
                for indices, size, constant in inputs]
            weight = weight[0]
            if positions:
                for target, a, b in zip(positions, first, second):
                    m[target] = a * (1.0 - weight) + b * weight
            if rotations:
                blended = quatBlend(quatFromEuler(XYZ, *[value * RADIANS for value in start]),
                                    quatFromEuler(XYZ, *[value * RADIANS for value in end]), weight)
                for target, angle in zip(rotations, eulerFromQuat(XYZ, blended)):
                    m[target] = angle * DEGREES
        return [step]

    BUILDERS = {0x28: _parenting, 0x29: _driversFromRotation, 0x2C: _rotationFromDriven,
                0x2F: _drivenCurves, 0x30: _pointConstraint, 0x31: _parentPosition,
                0x32: _rotationConstraint, 0x33: _aimConstraint, 0x34: _copyConstants,
                0x35: _copyVectors, 0x36: _copyWords, 0x80: _coneWeight, 0x81: _twistAngle,
                0x82: _poseInterpolation, 0x83: _matrixElements, 0x84: _surfacePatch,
                0x85: _linearBlend, 0x86: _laggingFollow, 0x8A: _add, 0x8B: _multiply,
                0x8D: _swingAndTwist, 0x8E: _partialRotation, 0x94: _transformBlend}


def aimRotation(aim, up):
    """Rotation whose x axis points along aim, with y as close to up as possible."""
    x, y, z = aim
    squared = x * x + y * y + z * z
    length = math.sqrt(squared)
    if length:
        x, y, z = x / length, y / length, z / length
    ux, uy, uz = up
    along = ux * x + uy * y + uz * z
    size = ux * ux + uy * uy + uz * uz
    if (size - along * along) * squared <= size * 1.1921e-07 * squared:
        # No usable up direction: turn the x axis the shortest way.
        return quatNormalize((0.0, -z, y, x + 1.0))
    ux, uy, uz = ux - along * x, uy - along * y, uz - along * z
    length = math.sqrt(ux * ux + uy * uy + uz * uz)
    ux, uy, uz = ux / length, uy / length, uz / length
    return quatFromRows((x, ux, y * uz - z * uy, y, uy, z * ux - x * uz, z, uz, x * uy - y * ux))
