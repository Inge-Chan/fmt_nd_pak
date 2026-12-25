import contextlib
import io
import math
import os
import struct
import types
import unittest
from unittest import mock

from support import noesis_stub as harness
from support.skeleton_reader import read_skeleton
import inc_nd_anim as animation


class ByteReader:
    def __init__(self, data):
        self.data = data

    def u8(self, offset):
        return self.data[offset] if 0 <= offset < len(self.data) else None

    def u16(self, offset):
        if offset < 0 or offset + 2 > len(self.data):
            return None
        return struct.unpack_from('<H', self.data, offset)[0]

    def u32(self, offset):
        return struct.unpack_from('<I', self.data, offset)[0]


def packed_range(base, step):
    def bits(value):
        return struct.unpack('<I', struct.pack('<f', value))[0]

    step_word = ((bits(step[0]) & 0x7FFFFE00) << 33)
    step_word |= (bits(step[1]) & 0x7FFFFC00) << 11
    step_word |= (bits(step[2]) & 0x7FFFFC00) >> 10
    base_word = (bits(base[0]) & 0xFFFFFC00) << 32
    base_word |= (bits(base[1]) & 0xFFFFF800) << 10
    base_word |= (bits(base[2]) & 0xFFFFF800) >> 11
    return struct.pack('<QQ', step_word, base_word)


def host_samples(last_key_time, frame_rate):
    """Frame count and sample times Noesis 4.474 derives from the last key.

    Measured on real FBX exports of the 22 lose-balance clips (22/22).
    """
    end = struct.unpack('<f', struct.pack('<f', last_key_time))[0]
    count = int(end * frame_rate)
    return count, [index * end / count for index in range(count)]


def fixture_clip(name='test', skeleton_id=1):
    clip = animation.NDAnimClip(name, animation.fnv1a64(name))
    clip.skelId = skeleton_id
    clip.numFrames = 1
    clip.clipOffset = 0
    clip._reader = ByteReader(bytes(16))
    segment = animation.NDAnimSegment(0, 1)
    clip.segments = [segment]
    return clip, segment


class CodecTests(unittest.TestCase):
    def test_uncompressed_constant_vec3_and_quaternion_layouts(self):
        data = bytearray(512)
        struct.pack_into('<4I', data, 0x30, 128, 2 << 16, 0, 0)
        commands = (0x0315, 8, 0, 64, 0x0317, 8, 0, 192, 0)
        struct.pack_into('<9H', data, 128, *commands)
        struct.pack_into('<8H', data, 192, 0, 32, 80, 96, 96, 96, 96, 96)
        vectors = [(0.5, 0.5, 0.5), (1.0, 2.0, 3.0), (4.0, 5.0, 6.0)]
        vectors.extend([(0.0, 0.0, 0.0)] * 5)
        for index, value in enumerate(vectors):
            struct.pack_into('<3f', data, 208 + 12 * index, *value)
        struct.pack_into('<8H', data, 320, 16, 64, 112, 112, 112, 112, 112, 112)
        for index in range(8):
            struct.pack_into('<4f', data, 336 + 16 * index, 0.0, 0.0, 0.0, 1.0)
        package = types.SimpleNamespace(bs=harness.FakeBitStream(bytes(data)))
        reader = animation.NDAnimReader(package)
        clip, unused = fixture_clip()
        clip.numSlots = 1
        segment = reader.readSegments(clip, 0)[0]
        self.assertFalse(segment.unsupportedOpcodes)
        self.assertEqual(segment.constPositions, [(0, (1.0, 2.0, 3.0)),
                                                 (1, (4.0, 5.0, 6.0))])
        self.assertEqual(segment.constScales, [(0, (0.5, 0.5, 0.5))])
        self.assertEqual(segment.constRots, [(0, (0.0, 0.0, 0.0, 1.0)),
                                           (1, (0.0, 0.0, 0.0, 1.0))])

    def test_float_channels_of_a_segment(self):
        """Constant channels, plus moving ones that sit behind other data in
        every frame."""
        data = bytearray(512)
        struct.pack_into('<4I', data, 0x30, 128, 2 << 16, 384, 16)
        # (opcode, operand count), operands: count, unused, table, KeyCache, frame offset, frame size
        commands = (0x0319, 2, 0, 64, 0x060C, 0x8000 | 2, 0, 96, 32, 4, 16, 0x0411, 2, 0, 112, 32, 0)
        struct.pack_into('<%dH' % len(commands), data, 128, *commands)
        struct.pack_into('<2H2f', data, 128 + 64, 4 * 3, 4 * 9, 0.25, -2.0)
        struct.pack_into('<2B', data, 128 + 96, 32, 32)
        struct.pack_into('<2H', data, 128 + 112, 4 * 5, 4 * 6)
        for frame in range(3):
            struct.pack_into('>2f', data, 384 + 16 * frame + 4, frame + 0.5, 10.0 - frame)
        package = types.SimpleNamespace(bs=harness.FakeBitStream(bytes(data)))
        reader = animation.NDAnimReader(package)
        clip, unused = fixture_clip()
        clip.numSlots, clip.numFrames = 1, 3
        segment = reader.readSegments(clip, 0)[0]
        self.assertFalse(segment.unsupportedOpcodes)
        self.assertEqual(animation.decodeFloatChannels(reader, clip), {
            (0, 3): [0.25], (0, 9): [-2.0], (0, 5): [0.5, 1.5, 2.5], (0, 6): [10.0, 9.0, 8.0]})
        clip.numFrames = 100    # runs past the end of the file
        self.assertEqual(animation.decodeFloatChannels(reader, clip), {(0, 3): [0.25], (0, 9): [-2.0]})

    def test_range_record_matches_native_xyz_lane_order(self):
        base = (1.0, 2.0, 4.0)
        step = (0.5, 0.25, 0.125)
        actual = animation.decodeVec3Range(ByteReader(packed_range(base, step)), 0)
        self.assertEqual(actual, (base, step))

    def test_independent_component_widths(self):
        descriptor = 0x070F0807
        self.assertEqual(animation.vec3DescriptorWidths(descriptor), (7, 8, 7))
        window = ((3 << 15) | (129 << 7) | 7) << 42
        actual = animation.decodeRangeWindow(
            window, descriptor, ((1.0, 2.0, 3.0), (0.1, 0.01, 0.2)),
            (0.0, 0.0, 0.0))
        for value, expected in zip(actual, (1.3, 3.29, 4.4)):
            self.assertAlmostEqual(value, expected)

    def test_zero_width_components_use_previous_vector(self):
        descriptor = (2 << 6) | (1 << 14) | (3 << 30)
        actual = animation.decodeRangeWindow(
            0, descriptor, ((1.0, 2.0, 3.0), (0.0, 0.0, 0.0)),
            (10.0, 20.0, 30.0))
        self.assertEqual(actual, (21.0, 12.0, 33.0))

    def test_invalid_descriptor_is_not_silently_decoded(self):
        with self.assertRaises(ValueError):
            animation.vec3DescriptorWidths(0x07000807)

    def test_bit_runs_include_zero_and_cross_byte_fields(self):
        reader = ByteReader(bytes.fromhex('ab cd ef 12 34 56 78 90 11'))
        self.assertEqual(animation.readBitRun(reader, 0, 0, 0), 0)
        self.assertEqual(animation.readBitRun(reader, 0, 4, 12), 0xBCD)
        self.assertEqual(animation.readBitRun(reader, 0, 0, 64), 0xABCDEF1234567890)
        self.assertIsNone(animation.readBitRun(reader, 1, 4, 64))

    def test_smallest_three_uses_swap_not_insertion(self):
        window = ((512 << 20) | (640 << 10) | 768) << 34
        quaternion = animation.decodeQuatSmallestThree(window, (10, 10, 10), 0)
        self.assertAlmostEqual(quaternion[3], 0.0)
        self.assertAlmostEqual(quaternion[1], math.sqrt(2.0) / 8.0)
        self.assertAlmostEqual(quaternion[2], math.sqrt(2.0) / 4.0)

    def test_pca_applies_left_and_right_references_in_order(self):
        clip, segment = fixture_clip()
        component = math.sqrt(0.5)
        references = ((component, 0.0, 0.0, component),
                      (0.0, component, 0.0, component))
        segment.decodeOperations = [
            ('range', [(0, 0, ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))]),
            ('pca', [(0, references)]),
            ('rotation', [(0, 0)]),
        ]
        positions, rotations = animation.decodeSegmentFrames(clip._reader, clip, segment)
        self.assertFalse(positions)
        for component in rotations[0][0][1]:
            self.assertAlmostEqual(component, 0.5)

    def test_uncompressed_keycache_restores_native_word_order(self):
        clip, segment = fixture_clip()
        clip._reader = ByteReader(struct.pack('>7f', 4.0, 2.0, 1.0,
                                             1.0, 0.0, 0.0, 0.0))
        segment.bytesPerFrame = 28
        segment.decodeOperations = [('load', [(0, 0, 96), (1, 96, 128)]),
                                    ('translation', [(0, 0)]),
                                    ('rotation', [(1, 0)])]
        positions, rotations = animation.decodeSegmentFrames(clip._reader, clip, segment)
        self.assertEqual(positions[0][0][1], (1.0, 2.0, 4.0))
        self.assertEqual(rotations[0][0][1], (0.0, 0.0, 0.0, 1.0))

    def test_range_prediction_resets_between_blocks(self):
        clip, segment = fixture_clip()
        segment.decodeOperations = [
            ('range', [(0, 0, ((10.0, 20.0, 30.0), (0.0, 0.0, 0.0)))]),
            ('range', [(1, 1 << 6, ((1.0, 2.0, 3.0), (0.0, 0.0, 0.0)))]),
            ('translation', [(1, 0)]),
        ]
        positions, rotations = animation.decodeSegmentFrames(clip._reader, clip, segment)
        self.assertEqual(positions[0][0][1], (1.0, 2.0, 3.0))

    def test_second_copy_reloads_the_same_slots(self):
        """Facial layout: translations first, then the slots are filled again
        from further into the frame and hold rotations."""
        data = bytearray(1024)
        struct.pack_into('<4I', data, 0x30, 128, 2 << 16, 768, 40)
        # (opcode, operand count), operands: count, unused, table, KeyCache, frame offset, frame size
        commands = (0x060B, 0x8000 | 2, 0, 96, 0, 0, 40, 0x040F, 2, 0, 104, 0,
                    0x060B, 0x8000 | 1, 0, 112, 0, 24, 40, 0x0410, 1, 0, 120, 0, 0)
        struct.pack_into('<%dH' % len(commands), data, 128, *commands)
        struct.pack_into('<2B', data, 128 + 96, 96, 96)
        struct.pack_into('<2H', data, 128 + 104, 32, 48 + 32)
        struct.pack_into('<B', data, 128 + 112, 128)
        struct.pack_into('<H', data, 128 + 120, 48 + 16)
        for frame in range(2):
            struct.pack_into('>10f', data, 768 + 40 * frame, 3.0, 2.0, frame + 1.0, 6.0, 5.0, frame + 4.0,
                             0.0, 0.0, 1.0, 0.0)
        package = types.SimpleNamespace(bs=harness.FakeBitStream(bytes(data)))
        reader = animation.NDAnimReader(package)
        clip, unused = fixture_clip()
        clip.numSlots, clip.numFrames = 1, 2
        segment = reader.readSegments(clip, 0)[0]
        self.assertFalse(segment.unsupportedOpcodes)
        self.assertEqual([name for name, entries in segment.decodeOperations],
                         ['load', 'translation', 'load', 'rotation'])
        positions, rotations = animation.decodeSegmentFrames(reader, clip, segment)
        self.assertEqual(positions, {0: [(0, (1.0, 2.0, 3.0)), (1, (2.0, 2.0, 3.0))],
                                     1: [(0, (4.0, 5.0, 6.0)), (1, (5.0, 5.0, 6.0))]})
        self.assertEqual(rotations, {1: [(0, (0.0, 1.0, 0.0, 0.0)), (1, (0.0, 1.0, 0.0, 0.0))]})

    def test_second_copy_also_moves_the_compressed_window(self):
        clip, segment = fixture_clip()
        clip._reader = ByteReader(bytes((5, 9)))
        segment.bytesPerFrame = 2
        eight_bits = [(0, 0x00080008, ((0.0, 0.0, 0.0), (1.0, 1.0, 1.0)))]
        segment.decodeOperations = [('load', [(0, 0, 8)]), ('range', eight_bits), ('translation', [(0, 0)]),
                                    ('load', [(0, 8, 8)]), ('range', eight_bits), ('translation', [(0, 1)])]
        positions, rotations = animation.decodeSegmentFrames(clip._reader, clip, segment)
        self.assertEqual(positions, {0: [(0, (5.0, 0.0, 0.0))], 1: [(0, (9.0, 0.0, 0.0))]})

    def test_values_from_before_a_copy_are_not_reused(self):
        clip, segment = fixture_clip()
        still = ((1.0, 2.0, 3.0), (0.0, 0.0, 0.0))
        segment.decodeOperations = [('load', [(0, 0, 0)]), ('range', [(0, 0, still)]), ('translation', [(0, 0)]),
                                    ('load', [(0, 0, 0)]), ('translation', [(0, 0)])]
        with self.assertRaisesRegex(ValueError, 'no valid translation'):
            animation.decodeSegmentFrames(clip._reader, clip, segment)

    def test_group_that_never_moves_needs_no_width_table(self):
        clip, segment = fixture_clip()
        clip.numFrames = 3
        segment.decodeOperations = [('range', [(0, 0, ((1.0, 2.0, 3.0), (0.0, 0.0, 0.0)))]), ('translation', [(0, 0)])]
        positions, rotations = animation.decodeSegmentFrames(clip._reader, clip, segment)
        self.assertEqual(positions[0], [(frame, (1.0, 2.0, 3.0)) for frame in range(3)])
        moving = 0x070F0807
        segment.decodeOperations = [('range', [(0, moving, ((1.0, 2.0, 3.0), (0.1, 0.1, 0.1)))]), ('translation', [(0, 0)])]
        with self.assertRaisesRegex(ValueError, 'has no width'):
            animation.decodeSegmentFrames(clip._reader, clip, segment)

    def test_copy_beyond_the_frame_is_rejected(self):
        clip, segment = fixture_clip()
        segment.bytesPerFrame = 4
        segment.decodeOperations = [('load', [(0, 0, 32), (1, 32, 1)])]
        with self.assertRaisesRegex(ValueError, 'exceed the frame stride'):
            animation.decodeSegmentFrames(clip._reader, clip, segment)

    def test_rotating_a_vector_by_a_quaternion(self):
        half = math.sqrt(0.5)
        for quaternion, expected in (((0.0, 0.0, 0.0, 1.0), (1.0, 2.0, 3.0)), ((0.0, 0.0, half, half), (-2.0, 1.0, 3.0)),
                                     ((half, 0.0, 0.0, half), (1.0, -3.0, 2.0)), ((0.0, 1.0, 0.0, 0.0), (-1.0, 2.0, -3.0))):
            for value, wanted in zip(animation.quatRotate(quaternion, (1.0, 2.0, 3.0)), expected):
                self.assertAlmostEqual(value, wanted)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.bones = [harness.FakeBone('root')]

    def build(self, clips, **options):
        with contextlib.redirect_stdout(io.StringIO()):
            return animation.buildNoesisAnims(clips, self.bones, [0], **options)

    def test_different_skeleton_is_excluded(self):
        first, first_segment = fixture_clip('ellie', 1)
        second, second_segment = fixture_clip('other_actor', 2)
        first_segment.constPositions = [(0, (1.0, 2.0, 3.0))]
        second_segment.constPositions = [(0, (4.0, 5.0, 6.0))]
        result = self.build([first, second], targetSkelId=1)
        self.assertEqual([clip.name for clip in result], ['ellie'])

    def test_bad_clip_does_not_discard_valid_clip(self):
        first, first_segment = fixture_clip('unsupported')
        second, second_segment = fixture_clip('valid')
        first_segment.unsupportedOpcodes.add(26)
        second_segment.constPositions = [(0, (1.0, 2.0, 3.0))]
        result = self.build([first, second])
        self.assertEqual([clip.name for clip in result], ['valid'])

    def test_constant_scale_and_duration_are_preserved(self):
        clip, segment = fixture_clip()
        clip.numFrames = 31
        segment.constScales = [(0, (0.5, 1.5, -2.0))]
        result = self.build([clip])
        keys = result[0].kfBones[0].scaleKeys
        self.assertEqual(keys[0].value, (0.5, 1.5, -2.0))
        self.assertEqual(keys[-1].value, (0.5, 1.5, -2.0))
        self.assertEqual(host_samples(keys[-1].time, 30.0)[0], 31)

    def test_keys_look_like_host_keys(self):
        clip, segment = fixture_clip()
        segment.constPositions = [(0, (1.0, 2.0, 3.0))]
        segment.constRots = [(0, (0.1, 0.2, 0.3, 0.9))]
        bone = self.build([clip], scale=100.0)[0].kfBones[0]
        moved, turned = bone.translationKeys[0], bone.rotationKeys[0]
        self.assertEqual((moved.time, moved.value, moved.componentIndex, moved.flags), (0.0, (100.0, 200.0, 300.0), 0, 0))
        self.assertEqual(turned.value, (-0.1, -0.2, -0.3, 0.9))

    def test_zero_scale_stays_invertible_for_the_host(self):
        clip, segment = fixture_clip()
        segment.constScales = [(0, (0.0, 1.0, -1e-9))]
        low = animation.MIN_HOST_SCALE
        self.assertEqual(self.build([clip])[0].kfBones[0].scaleKeys[0].value, (low, 1.0, low))

    def test_host_samples_every_source_frame_without_drift(self):
        for rate in (15.0, 30.0, 60.0):
            for frames in list(range(2, 400)) + [1000, 5000, 9999]:
                count, times = host_samples(animation.hostClipEnd(frames, rate), rate)
                self.assertEqual(count, frames, (frames, rate))
                self.assertLess(max(abs(time * rate - index) for index, time in enumerate(times)), 0.0011)

    def test_ending_on_the_last_source_frame_would_lose_frames(self):
        # The rule this guards against, as measured on the pinned host.
        lost = {frames: frames - host_samples((frames - 1) / 30.0, 30.0)[0] for frames in (31, 49, 50, 51, 64)}
        self.assertEqual(lost, {31: 1, 49: 1, 50: 2, 51: 2, 64: 2})

    def test_moving_clip_holds_its_final_pose_after_the_last_frame(self):
        clip, segment = fixture_clip()
        clip.numFrames = 51
        poses = {0: [(frame, (float(frame), 0.0, 0.0)) for frame in range(51)]}
        with mock.patch.object(animation, 'decodeSegmentFrames', return_value=(poses, {})):
            keys = self.build([clip])[0].kfBones[0].translationKeys
        self.assertEqual([round(key.time * 30) for key in keys[:51]], list(range(51)))
        self.assertEqual((len(keys), keys[-1].value), (52, (50.0, 0.0, 0.0)))
        self.assertEqual(host_samples(keys[-1].time, 30.0)[0], 51)

    def test_single_frame_pose_gets_no_extra_key(self):
        clip, segment = fixture_clip()
        segment.constPositions = [(0, (1.0, 2.0, 3.0))]
        self.assertEqual(len(self.build([clip])[0].kfBones[0].translationKeys), 1)

    def test_clips_are_ordered_by_duration_across_frame_rates(self):
        clips = []
        for name, frames, rate in (('long', 69, 30.0), ('slow', 25, 15.0), ('short', 21, 30.0), ('pose', 1, 30.0)):
            clip, segment = fixture_clip(name)
            clip.numFrames, clip.frameRate = frames, rate
            segment.constPositions = [(0, (1.0, 2.0, 3.0))]
            clips.append(clip)
        result = self.build(clips)
        self.assertEqual([entry.name for entry in result], ['pose', 'short', 'slow', 'long'])
        self.assertEqual([entry.sourceFrames for entry in result], [1, 21, 25, 69])

    def test_additive_preview_requires_explicit_enable_when_disabled(self):
        clip, segment = fixture_clip('pose-add')
        segment.constPositions = [(0, (0.0, 0.0, 0.0))]
        self.assertEqual(self.build([clip], allowAdditive=False), [])
        bind_pose = [((1.0, 2.0, 3.0), (0.0, 0.0, 0.0, 1.0))]
        result = self.build([clip], allowAdditive=True, bindPose=bind_pose)
        self.assertEqual(result[0].kfBones[0].translationKeys[0].value, (1.0, 2.0, 3.0))

    def test_additive_offsets_follow_the_bind_rotation(self):
        """The offset is written in the joint's frame, which the bind pose
        turns a quarter around Z here."""
        half = math.sqrt(0.5)
        clip, segment = fixture_clip('emotional-pose')
        clip.flags = animation.ANIM_FLAG_ADDITIVE
        segment.constPositions = [(0, (0.5, 0.0, 0.25))]
        segment.constRots = [(0, (half, 0.0, 0.0, half))]
        bone = self.build([clip], allowAdditive=True, scale=100.0,
                          bindPose=[((1.0, 2.0, 3.0), (0.0, 0.0, half, half))])[0].kfBones[0]
        for value, expected in zip(bone.translationKeys[0].value, (100.0, 250.0, 325.0)):
            self.assertAlmostEqual(value, expected)
        for value, expected in zip(bone.rotationKeys[0].value, (-0.5, -0.5, -0.5, 0.5)):
            self.assertAlmostEqual(value, expected)

    def test_header_flag_decides_additive_over_the_guess(self):
        # Facial deltas are not near zero, and real poses can be.
        delta, delta_segment = fixture_clip('emotional-pose')
        delta_segment.constPositions = [(0, (0.3, 0.0, 0.2))] * 10
        pose, pose_segment = fixture_clip('look--add-set')
        pose_segment.constPositions = [(0, (0.0, 0.0, 0.0))] * 10
        self.assertEqual([animation.clipIsAdditive(clip) for clip in (delta, pose)], [False, True])
        for flags in (8, 9, 12, 24, 25, 40, 41):
            delta.flags, pose.flags = flags | animation.ANIM_FLAG_ADDITIVE, flags
            self.assertEqual([animation.clipIsAdditive(clip) for clip in (delta, pose)], [True, False], flags)
        self.assertEqual([entry.name for entry in self.build([delta, pose])], ['look--add-set'])

    def test_streamed_clip_is_reported_instead_of_vanishing(self):
        clip, unused = fixture_clip('stream-facial-uneasy')
        clip.segments = []
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(animation.buildNoesisAnims([clip], self.bones, [0]), [])
        self.assertIn('skipped stream-facial-uneasy: streamed', output.getvalue())

    def test_clip_filter_and_deduplication(self):
        clip, segment = fixture_clip('wanted')
        other, other_segment = fixture_clip('other')
        segment.constPositions = [(0, (1.0, 2.0, 3.0))]
        other_segment.constPositions = [(0, (1.0, 2.0, 3.0))]
        result = self.build([clip, clip, other], clipName='wanted')
        self.assertEqual([entry.name for entry in result], ['wanted'])


@unittest.skipUnless(os.environ.get('ND_ANIM_TEST_ROOT'), 'real sample root not configured')
class RealSampleTests(unittest.TestCase):
    def test_native_t1x_inspect_regular_clips_decode(self):
        path = os.path.join(os.environ['ND_ANIM_TEST_ROOT'],
                            'anim-t1x-ellie-inspect.pak')
        reader = animation.NDAnimReader(harness.FakePak(path))
        clips = [clip for clip in reader.read()
                 if clip.skelId == 0x1AE94937 and not animation.clipIsAdditive(clip)]
        self.assertEqual(len(clips), 157)
        for clip in clips:
            self.assertFalse(clip.decodeIssues, clip.name)
            for segment in clip.segments:
                animation.decodeSegmentFrames(reader, clip, segment)

    def test_facial_additive_poses_are_recognised_from_the_header(self):
        path = os.path.join(os.environ['ND_ANIM_TEST_ROOT'], 'anim-ellie-t1x-facial.pak')
        clips = {clip.name: clip for clip in animation.NDAnimReader(harness.FakePak(path)).read()}
        clip = clips['emotional-pose-anger-02']
        self.assertEqual((clip.skelId, clip.flags), (0x1AE94937, 10))
        self.assertTrue(animation.clipIsAdditive(clip))
        clip.flags = None
        self.assertFalse(animation.clipIsAdditive(clip), 'the old guess no longer misses this clip')

    def face(self, pak, skeleton):
        """Clips of a facial pak as {name: (clip, first poses per joint)}, plus
        the bind pose in joint order."""
        root = os.environ['ND_ANIM_TEST_ROOT']
        reader = animation.NDAnimReader(harness.FakePak(os.path.join(root, pak)))
        bind = [(xform['pos'], xform['quat']) for xform in read_skeleton(os.path.join(root, skeleton))['xforms']]
        clips = {}
        for clip in reader.read():
            if not clip.segments:
                continue
            self.assertFalse(clip.decodeIssues, clip.name)
            clip.numFrames = min(clip.numFrames, 5)
            places, turns = {}, {}
            for segment in clip.segments:
                positions, rotations = animation.decodeSegmentFrames(reader, clip, segment)
                places.update(positions)
                turns.update(rotations)
                for joint, value in segment.constPositions:
                    places.setdefault(joint, [(0, value)])
            clips[clip.name] = (clip, places, turns)
        return clips, bind

    def test_facial_clips_stay_near_the_bind_pose(self):
        """Their segments copy frame data twice. A wrong slot or offset would
        throw face joints far away instead of moving them by millimetres."""
        clips, bind = self.face('anim-ellie-t1x-facial.pak', 't1x-ellie-skel.pak')
        full = [entry for entry in clips.values() if not animation.clipIsAdditive(entry[0])]
        self.assertEqual((len(clips), len(full)), (98, 38))
        copies = 0
        for clip, places, turns in full:
            copies = max(copies, max(sum(name == 'load' for name, entries in segment.decodeOperations)
                                     for segment in clip.segments))
            self.assertGreater(len(places), 100, clip.name)
            for joint, keys in places.items():
                for frame, value in keys:
                    self.assertLess(math.dist(value, bind[joint][0]), 0.015, (clip.name, joint))
            for keys in turns.values():
                for frame, value in keys:
                    self.assertAlmostEqual(math.hypot(*value), 1.0, delta=0.001, msg=clip.name)
        self.assertEqual(copies, 2)

    def test_additive_face_matches_the_performance_of_the_same_mood(self):
        """Tommy has his tense face both as an offset and as a performance."""
        clips, bind = self.face('anim-tommy-t1x-facial.pak', 't1x-tommy-skel.pak')
        clip, offsets, turns = clips['emotional-pose-tense-01']
        self.assertTrue(animation.clipIsAdditive(clip))
        wanted = clips['stream-facial-tense-b-chunk-0'][1]
        joints = [joint for joint in offsets if joint in wanted]
        self.assertGreater(len(joints), 300)

        def distance(place):
            return sum(math.dist(place(joint), wanted[joint][0][1]) for joint in joints) / len(joints)

        def composed(joint):
            place, turn = bind[joint]
            return [a + b for a, b in zip(place, animation.quatRotate(turn, offsets[joint][0][1]))]
        self.assertLess(distance(composed), 0.0013)
        self.assertGreater(distance(lambda joint: bind[joint][0]), 0.003)
        self.assertGreater(distance(lambda joint: [a + b for a, b in zip(bind[joint][0], offsets[joint][0][1])]), 0.004)

    def test_lose_balance_decodes_every_declared_motion_channel(self):
        path = os.path.join(os.environ['ND_ANIM_TEST_ROOT'],
                            'anim-ellie-lose-balance.pak')
        reader = animation.NDAnimReader(harness.FakePak(path))
        clips = reader.read()
        self.assertEqual(len(clips), 22)
        for clip in clips:
            self.assertFalse(clip.decodeIssues, clip.name)
            for segment in clip.segments:
                positions, rotations = animation.decodeSegmentFrames(reader, clip, segment)
                for entries, decoded in ((segment.posEntries, positions),
                                         (segment.rotEntries, rotations)):
                    for slot, joint in entries:
                        self.assertIn(joint, decoded, clip.name)
                        self.assertEqual(len(decoded[joint]), clip.numFrames, clip.name)
                for keys in rotations.values():
                    for frame, quaternion in keys:
                        norm = sum(component * component for component in quaternion)
                        self.assertAlmostEqual(norm, 1.0, delta=0.001, msg=clip.name)


if __name__ == '__main__':
    unittest.main(verbosity=2)
