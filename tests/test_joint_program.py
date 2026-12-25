import contextlib
import io
import math
import os
import unittest

from support import rig_fixture as fixture
from support.rig_fixture import RigFixture, parameter, scratch
import inc_nd_rig as rig
import inc_nd_skeleton as skeleton


NO_TURN = (0.0, 0.0, 0.0, 1.0)
UNIT = (1.0, 1.0, 1.0)
XYZ = 4                 # rotation order number of driven keys


def turn(axis, degrees):
    half = math.radians(degrees) / 2
    return tuple(math.sin(half) if lane == axis else 0.0 for lane in range(3)) + (math.cos(half),)


def rest(*positions):
    return [(position, NO_TURN, UNIT) for position in positions]


def pose(program, joint, position=None, rotation=None, scale=None):
    at = program.parameterIndex(joint)
    for start, value in ((at, scale), (at + 4, rotation), (at + 8, position)):
        if value is not None:
            program.memory[start:start + len(value)] = value


def world(program, joint):
    """World matrix of a joint, including its own scale."""
    at = program.matrixIndex(joint)
    m = program.memory[at:at + 15]
    return tuple(m[index] * (m[12 + index % 4] if index % 4 < 3 else 1.0) for index in range(12))


class ProgramTests(unittest.TestCase):
    def assertClose(self, actual, expected, places=6):
        self.assertEqual(len(actual), len(expected))
        for left, right in zip(actual, expected):
            self.assertAlmostEqual(left, right, places=places)

    def scratch(self, program, *indices):
        base = program.groups[0].base[2]
        return [program.memory[base + index] for index in indices]

    def test_children_inherit_or_ignore_the_scale_of_their_parent(self):
        data = RigFixture(3, 3)
        data.parent([(0, -1)])
        data.parent([(1, 0), (2, 0, fixture.KEEPS_OWN_SIZE)])
        program = rig.JointProgram(data.build(), 0, rest((0, 1, 0), (1, 0, 0), (1, 0, 0)))
        pose(program, 0, rotation=turn(2, 90), scale=(2.0, 3.0, 1.0))
        program.run()
        parent = skeleton.matrixFromTRS((0, 1, 0), turn(2, 90), (2.0, 3.0, 1.0))
        self.assertClose(world(program, 1), skeleton.matrixMultiply(parent, skeleton.matrixFromTRS((1, 0, 0), NO_TURN)))
        # The position is stretched either way, the size only for the first child.
        self.assertClose(world(program, 2), skeleton.matrixFromTRS((0, 3, 0), turn(2, 90)))

    def test_driven_helper_takes_half_of_a_joint_rotation(self):
        data = RigFixture(3, 2)
        data.constants([(parameter(2), UNIT + (1.0,)), (parameter(2, 8), (0, 1, 0, 1))],
                       [(scratch(index), 0.0) for index in (3, 4, 5)])
        data.rotationTable(0x29, [(XYZ, parameter(1, 4), [scratch(0), scratch(1), scratch(2)])])
        data.curves([(scratch(2), scratch(5), -180.0, 180.0, [(-180.0, (0.0, 0.0, 0.5, -90.0))])])
        data.rotationTable(0x2C, [(XYZ, parameter(2, 4), [scratch(3), scratch(4), scratch(5)])])
        data.parent([(0, -1)])
        data.parent([(1, 0), (2, 0)])
        program = rig.JointProgram(data.build(), 0, rest((0, 0, 0), (0, 1, 0)))
        for degrees in (80, -30, 80):
            pose(program, 1, rotation=turn(2, degrees))
            program.run()
            self.assertClose(world(program, 2), skeleton.matrixFromTRS((0, 1, 0), turn(2, degrees / 2)))

    def test_curves_clamp_add_up_and_count_padding_once(self):
        data = RigFixture(1, 1, 8, channels=[0])
        data.constants(words=[(scratch(index), 0.5) for index in (1, 2)])
        # x below 2 follows 3x, then falls off quadratically.
        bent = [(0.0, (0.0, 0.0, 3.0, 0.0)), (2.0, (0.0, -1.0, 0.0, 6.0))]
        data.curves([(scratch(0), scratch(1), 0.0, 4.0, bent)])
        data.curves([(scratch(0), scratch(2), 0.0, 4.0, bent), (scratch(0), scratch(2), 0.0, 4.0, bent),
                     (scratch(0), scratch(3), 0.0, 4.0, bent), (scratch(0), scratch(4), 0.0, 4.0, bent)])
        program = rig.JointProgram(data.build(), 0, rest((0, 0, 0)))
        for value, expected in ((-5.0, 0.0), (1.0, 3.0), (3.0, 5.0), (9.0, 2.0)):
            program.memory[program.channelIndex(0, 0)] = value
            program.run()
            self.assertClose(self.scratch(program, 1, 2), [0.5 + expected] * 2)

    def test_clip_channels_feed_the_program_and_default_to_harmless_values(self):
        data = RigFixture(1, 1, 8, channels=[2, 5])
        program = rig.JointProgram(data.build(), 0, rest((0, 0, 0)), ['|rig|size_loc.scaleX', '|rig|weight'])
        self.assertEqual(self.scratch(program, 2, 5), [1.0, 0.0])
        base = program.groups[0].base[2]
        self.assertEqual((program.channelIndex(0, 0), program.channelIndex(0, 1)), (base + 2, base + 5))
        self.assertIsNone(program.channelIndex(0, 2))
        self.assertIsNone(program.channelIndex(1, 0))
        self.assertEqual(rig.channelCount(data.build(), 0), 2)

    def test_point_constraint_blends_joints_in_the_parent_space(self):
        data = RigFixture(4, 3)
        data.constants([(parameter(3), UNIT + (1.0,)), (parameter(3, 4), NO_TURN)],
                       [(scratch(0), 1.0), (scratch(1), 3.0), (scratch(2), 0.0), (scratch(3), 0.5)])
        data.parent([(0, -1)])
        data.parent([(1, 0), (2, 0)])
        data.points([(1, scratch(0)), (2, scratch(1))], 0, parameter(3, 8), [scratch(2), scratch(3), scratch(2)])
        data.parent([(3, 0)])
        program = rig.JointProgram(data.build(), 0, rest((5, 0, 0), (0, 0, 0), (0, 4, 0)))
        pose(program, 0, rotation=turn(2, 90))
        program.run()
        self.assertClose(skeleton.matrixPosition(world(program, 3)), (5 - 3.5, 0, 0))

    def test_rotation_constraint_copies_a_rotation_from_another_space(self):
        data = RigFixture(4, 3)
        data.constants([(parameter(3), UNIT + (1.0,)), (parameter(3, 8), (0, 0, 0, 1))], [(scratch(0), 1.0)])
        data.parent([(0, -1)])
        data.parent([(1, 0), (2, 0)])
        data.rotations(1, parameter(2, 4), 0, parameter(3, 4), turn(0, 10), scratch(0))
        data.parent([(3, 0)])
        program = rig.JointProgram(data.build(), 0, rest((0, 0, 0), (0, 0, 0), (0, 0, 0)))
        pose(program, 0, rotation=turn(1, 30))
        pose(program, 1, rotation=turn(2, 40))
        pose(program, 2, rotation=turn(0, 50))
        program.run()
        expected = skeleton.quatMultiply(turn(1, 30), skeleton.quatMultiply(turn(2, 40), turn(0, 60)))
        self.assertClose(world(program, 3), skeleton.matrixFromTRS((0, 0, 0), expected))

    def patchProgram(self):
        data = RigFixture(3, 2)
        data.constants([(parameter(2), UNIT + (1.0,))])
        data.parent([(0, -1)])
        data.parent([(1, 0)])
        corners = [(-1, 2, 1), (1, 2, 1), (-1, 2, -1), (1, 2, -1)]
        data.patch(corners, (0.5, 0.5), 1, 0, [scratch(index) for index in range(6)])
        data.copy([(parameter(2, 8 + axis), scratch(axis)) for axis in range(3)])
        data.rotationTable(0x2C, [(XYZ, parameter(2, 4), [scratch(3), scratch(4), scratch(5)])])
        data.parent([(2, 0)])
        return rig.JointProgram(data.build(), 0, rest((0, 1, 0), (0, 0, 0)))

    def test_surface_patch_carries_a_joint_like_the_skin(self):
        program = self.patchProgram()
        pose(program, 0, rotation=turn(1, 25))
        program.run()
        start = world(program, 2)
        pose(program, 1, position=(0, 0.5, 0), rotation=turn(2, 35))
        program.run()
        moved = skeleton.matrixMultiply(skeleton.matrixFromTRS((0, 1, 0), turn(1, 25)),
                                        skeleton.matrixFromTRS((0, 0.5, 0), turn(2, 35)))
        still = skeleton.matrixInverse(skeleton.matrixFromTRS((0, 1, 0), turn(1, 25)))
        self.assertClose(world(program, 2), skeleton.matrixMultiply(skeleton.matrixMultiply(moved, still), start))

    def test_commands_behind_a_collapsed_patch_are_not_dropped(self):
        # The rest pose hides the patch, so tracing it cannot see what it writes.
        program = self.patchProgram()
        hidden = rig.JointProgram(program.data, 0, [((0, 1, 0), NO_TURN, (0, 0, 0)), ((0, 0, 0), NO_TURN, UNIT)])
        self.assertEqual(hidden.limit([2], []), [0, 1])
        for entry in (program, hidden):
            pose(entry, 0, scale=UNIT)
            pose(entry, 1, rotation=turn(2, 35))
            entry.run()
        at = program.parameterIndex(2)
        self.assertClose(hidden.memory[at:at + 12], program.memory[at:at + 12])

    def test_follower_sits_on_its_driver_and_scales_its_offset(self):
        targets = [scratch(index) for index in range(9)]
        data = RigFixture(3, 3)
        data.follow(0, 1, 2, (0, 0, 0.01), targets)
        program = rig.JointProgram(data.build(), 0, rest((0, 0, 0), (0, 0, 0), (0, 0, 0)))

        def place(joint, position, rotation=NO_TURN, size=1.0):
            at = program.matrixIndex(joint)
            program.memory[at:at + 12] = skeleton.matrixFromTRS(position, rotation, (size,) * 3)
        for joint in range(3):
            place(joint, (0, 0, 0))
        place(0, (4, 5, 6), turn(2, 30))
        place(2, (1, 2, 3))
        program.run()
        self.assertClose(self.scratch(program, *range(9)), [0, 0, 30, 1, 1, 1, 3, 3, 3.01], 5)
        # A size inherited by both drops out; one that only the driver has
        # also moves it, seen from the second joint.
        place(1, (0, 0, 0), size=0.5)
        place(0, (4, 5, 6), size=0.5)
        place(2, (1, 2, 3), size=0.5)
        program.run()
        self.assertClose(self.scratch(program, *range(9)), [0, 0, 0, 1, 1, 1, 6, 6, 6.01], 5)
        place(1, (0, 0, 0))
        program.run()
        self.assertClose(self.scratch(program, *range(9)), [0, 0, 0, 1, 1, 1, 2, 1, 0.01], 5)

    def test_limit_drops_what_the_helpers_do_not_need(self):
        data = RigFixture(5, 3)
        data.constants([(parameter(3), UNIT + (1.0,)), (parameter(4), UNIT + (1.0,)),
                        (parameter(3, 8), (0, 1, 0, 1)), (parameter(4, 8), (0, 2, 0, 1))])
        data.copy([(parameter(3, 4), parameter(1, 4))], 4)
        data.copy([(parameter(4, 4), parameter(2, 4))], 4)
        data.parent([(0, -1)])
        data.parent([(1, 0), (2, 0), (3, 0), (4, 0)])
        make = lambda: rig.JointProgram(data.build(), 0, rest((0, 0, 0), (1, 0, 0), (2, 0, 0)))
        full, limited = make(), make()
        self.assertEqual(limited.limit([], [3]), [0, 1])
        self.assertLess(len(limited.steps), len(full.steps))
        for program in (full, limited):
            pose(program, 0, position=(0, 3, 0))
            pose(program, 1, rotation=turn(0, 70))
            program.run()
        self.assertClose(world(limited, 3), world(full, 3))

    def test_unknown_and_damaged_programs_are_refused(self):
        data = RigFixture(1, 1)
        data.command(0x92, bytes(64))
        with self.assertRaisesRegex(rig.RigProgramError, 'unknown joint command 0x92'):
            rig.JointProgram(data.build(), 0, rest((0, 0, 0)))
        data = RigFixture(1, 1)
        data.command(0x82, bytes(64))
        with self.assertRaisesRegex(rig.RigProgramError, 'belongs to another rig node'):
            rig.JointProgram(data.build(), 0, rest((0, 0, 0)))
        data = RigFixture(2, 2)
        data.parent([(0, -1)])
        for bad in (data.build()[:-8], data.build()[:40], b''):
            with self.assertRaises(rig.RigProgramError):
                rig.JointProgram(bad, 0, rest((0, 0, 0), (0, 0, 0)))
        with self.assertRaisesRegex(rig.RigProgramError, 'do not match the skeleton'):
            rig.JointProgram(data.build(), 0, rest((0, 0, 0)))
        data.parent([(1, 40)])
        with self.assertRaisesRegex(rig.RigProgramError, 'outside its block'):
            rig.JointProgram(data.build(), 0, rest((0, 0, 0), (0, 0, 0)))


class HelperRigTests(unittest.TestCase):
    """A skeleton whose helpers are posed by its own program."""
    names = ['root', 'l_elbow', 'l_twist_05', 'l_fold', 'l_fold_tip']
    parents = [-1, 0, 0, 2, 3]

    def program(self):
        """The twist takes half of the elbow's turn about z. The fold is built
        mirrored and gets thinner, then turns inside out, as the elbow bends."""
        data = RigFixture(5, 2)
        data.constants([(parameter(2), UNIT + (1.0,)), (parameter(2, 8), (0, 1, 0, 1)),
                        (parameter(3), (1, 1, 0, 1)), (parameter(3, 4), turn(0, 20)), (parameter(3, 8), (0.5, 0, 0, 1)),
                        (parameter(4), UNIT + (1.0,)), (parameter(4, 4), NO_TURN), (parameter(4, 8), (0, 0, 0.25, 1))],
                       [(scratch(index), 0.0) for index in (3, 4, 5)])
        data.rotationTable(0x29, [(XYZ, parameter(1, 4), [scratch(0), scratch(1), scratch(2)])])
        line = lambda slope, start: [(-180.0, (0.0, 0.0, slope, start - 180.0 * slope))]
        data.curves([(scratch(2), scratch(5), -180.0, 180.0, line(0.5, 0.0)),
                     (scratch(2), parameter(3, 2), -180.0, 180.0, line(0.02, -1.0))])
        data.rotationTable(0x2C, [(XYZ, parameter(2, 4), [scratch(3), scratch(4), scratch(5)])])
        for joint, parent in enumerate(self.parents):
            data.parent([(joint, parent)])
        return data.build()

    def native(self, degrees):
        """World matrices the game would use."""
        program = rig.JointProgram(self.program(), 0, rest((0, 0, 0), (0, 1, 0)))
        pose(program, 1, rotation=turn(2, degrees))
        program.run()
        return [world(program, joint) for joint in range(5)]

    def rig(self, data=None):
        inverse = [skeleton.matrixInverse(matrix) for matrix in self.native(0)]
        result = skeleton.DeformationRig(self.names, self.parents, [0, 1], inverse)
        accepted = result.useProgram(self.program() if data is None else data, 0)
        return result, accepted, inverse

    def skin(self, rig_, tracks, frame, bone):
        """Movement of the skin of one bone, as the host computes it."""
        def place(bone):
            local = rig_.localBind[bone]
            if bone in tracks:
                values = [tracks[bone][channel] for channel in ('translation', 'rotation', 'scale')]
                local = skeleton.matrixFromTRS(*[value[min(frame, len(value) - 1)] for value in values])
            parent = rig_.parents[bone]
            return skeleton.matrixMultiply(place(parent), local) if parent >= 0 else local
        return skeleton.matrixMultiply(place(bone), rig_.inverseBind[bone])

    def bake(self, rig_, degrees):
        keys = [(frame / 30, turn(2, angle)) for frame, angle in enumerate(degrees)]
        tracks = rig_.bake(len(degrees), 30, {1: {'rotation': keys}})
        tracks[1] = {'translation': [(0, 1, 0)], 'rotation': [value for time, value in keys], 'scale': [UNIT]}
        return tracks

    def test_skin_moves_as_in_the_game_without_negative_scale(self):
        rig_, accepted, inverse = self.rig()
        self.assertTrue(accepted)
        self.assertEqual((rig_.constraints, rig_.programInputs), ({}, [0, 1]))
        self.assertEqual(rig_.flips, {3: (1.0, 1.0, -1.0), 4: (1.0, 1.0, -1.0)})
        angles = [0, 20, 40]
        tracks = self.bake(rig_, angles)
        for frame, degrees in enumerate(angles):
            for bone, posed in enumerate(self.native(degrees)):
                expected = skeleton.matrixMultiply(posed, inverse[bone])
                for left, right in zip(self.skin(rig_, tracks, frame, bone), expected):
                    self.assertAlmostEqual(left, right, places=6)
        for bone in (2, 3, 4):
            self.assertGreater(min(min(size) for size in tracks[bone]['scale']), 0.0)
        self.assertEqual(len(tracks[3]['translation']), 1)

    def test_inside_out_correctives_are_flattened(self):
        rig_, accepted, inverse = self.rig()
        thickness = [size[2] for size in self.bake(rig_, [0, 80])[3]['scale']]
        self.assertAlmostEqual(thickness[0], 1.0, places=6)
        self.assertEqual(thickness[1], skeleton.MIN_HOST_SCALE)

    def test_children_of_stretched_helpers_hang_off_the_next_steady_joint(self):
        rig_, accepted, inverse = self.rig()
        # The twist belongs to the elbow, the tip of the fold skips the fold.
        self.assertEqual(rig_.parents, [-1, 0, 0, 2, 2])
        self.assertEqual((rig_.posedHelpers, rig_.placedHelpers), ([3], [2, 4]))

    def test_unusable_program_keeps_the_constraints(self):
        broken = RigFixture(5, 2)
        broken.command(0x92, bytes(64))
        rig_, accepted, inverse = self.rig(broken.build())
        self.assertFalse(accepted)
        self.assertEqual(rig_.programIssue, 'unknown joint command 0x92')
        self.assertIsNone(rig_.program)
        self.assertEqual(rig_.bake(2, 30, {}), {})

    def test_program_that_misses_the_bind_pose_is_refused(self):
        other = RigFixture(5, 2)
        other.constants([(parameter(joint), UNIT + (1.0,)) for joint in (2, 3, 4)] +
                        [(parameter(joint, 4), NO_TURN) for joint in (2, 3, 4)])
        for joint, parent in enumerate(self.parents):
            other.parent([(joint, parent)])
        rig_, accepted, inverse = self.rig(other.build())
        self.assertFalse(accepted)
        self.assertEqual(rig_.programIssue, '3 of 3 helpers miss their bind pose')

    def test_broken_values_never_reach_the_host(self):
        row = [1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
        for bad in (float('nan'), float('inf'), 1e9):
            with self.assertRaisesRegex(ValueError, 'left the scene'):
                skeleton.helperTracks([7], [row, row[:8] + [bad] + row[9:]])


@unittest.skipUnless(os.environ.get('ND_ANIM_TEST_ROOT'), 'real sample root not configured')
class RealProgramTests(unittest.TestCase):
    root = os.environ.get('ND_ANIM_TEST_ROOT')

    def load(self, filename):
        from support.skeleton_reader import read_skeleton, read_skel_bonemap
        path = os.path.join(self.root, filename)
        source, mapping = read_skeleton(path), read_skel_bonemap(path)
        package = source['pak']
        start, item = next((start, start + offset) for start, offset, identifier, unused in package.items()
                           if identifier == skeleton.JOINT_HIERARCHY)
        header = package.ptr(item + 20 + package.padSz + 12)
        table = package.ptr(item + 20 + package.padSz + 44)
        channels = [package.cstr(start + package.u64(table + 16 * index + 8))
                    for index in range(rig.channelCount(package.d, header))]
        bind = dict((bone, (record['pos'], record['quat'])) for bone, record in zip(mapping, source['xforms']))
        return source, mapping, skeleton.readDeformationRig(
            package.d, header, source['names'], [entry[1] for entry in source['parents']], mapping, bind, channels)

    def exported(self, source, mapping, rig_, package, wanted):
        from support import noesis_stub as harness
        import inc_nd_anim as animation
        reader = animation.NDAnimReader(harness.FakePak(os.path.join(self.root, package)))
        clips = [clip for clip in reader.read() if wanted(clip)]
        with contextlib.redirect_stdout(io.StringIO()):
            return clips, animation.buildNoesisAnims(clips, [harness.FakeBone(name) for name in source['names']],
                                                     mapping, scale=100, deformationRig=rig_)

    def test_character_skeletons_bind_where_their_program_puts_them(self):
        for filename, helpers, mirrored in (('t1x-ellie-skel.pak', 618, 0), ('t1x-joel-skel.pak', 611, 52),
                                            ('base-male-skel.pak', 413, 26), ('infected-skel.pak', 77, 0)):
            source, mapping, rig_ = self.load(filename)
            self.assertIsNone(rig_.programIssue, filename)
            self.assertEqual(len(rig_.posedHelpers) + len(rig_.placedHelpers), helpers)
            self.assertEqual(sum(1 for signs in rig_.flips.values() if signs[0] * signs[1] * signs[2] < 0), mirrored)
            self.assertFalse([bone for bone in range(len(rig_.names)) if skeleton.isMirrored(rig_.worldBind[bone])])
            strays = 0
            for bone, values in rig_.bake(1, 30, {}).items():
                offset = [left - right for left, right in zip(values['translation'][0],
                                                              skeleton.matrixPosition(rig_.localBind[bone]))]
                strays += skeleton.dot(offset, offset) > 0.01 ** 2
            self.assertLess(strays, 0.03 * helpers, filename)

    def test_unsupported_skeletons_say_so_and_keep_working(self):
        for filename, command in (('dog-skel.pak', '0x92'), ('abby-skel.pak', '0x93')):
            source, mapping, rig_ = self.load(filename)
            self.assertIsNone(rig_.program)
            self.assertEqual(rig_.programIssue, 'unknown joint command ' + command)

    def test_every_helper_is_posed_in_motion_and_single_poses(self):
        from support import noesis_stub as harness
        source, mapping, rig_ = self.load('t1x-ellie-skel.pak')
        moving = ('ellie-inspect-comic-ground-turn-back', 'ellie-inspect-recorder-ground-enter')
        clips, exported = self.exported(source, mapping, rig_, 'anim-t1x-ellie-inspect.pak',
                                        lambda clip: clip.skelId == 0x1AE94937 and
                                        (clip.name in moving or clip.numFrames == 1))
        self.assertEqual(len(exported), len(clips))
        self.assertGreater(len(exported), 90)
        for clip in exported:
            helpers = [bone for bone in clip.kfBones if bone.boneIndex not in rig_.mainBones]
            self.assertEqual(len(helpers), 618, clip.name)
            for bone in helpers:
                # The plain vector type scales along the axes of the parent.
                self.assertEqual(bone.scaleType, harness.noesis.NOEKF_SCALE_TRANSPOSED_VECTOR_3)
                for keys in (bone.translationKeys, bone.rotationKeys, bone.scaleKeys):
                    self.assertIn(len(keys), (1, clip.sourceFrames))
                self.assertGreater(min(min(key.value) for key in bone.scaleKeys), 0.0)
                for first, second in zip(bone.rotationKeys, bone.rotationKeys[1:]):
                    self.assertGreater(skeleton.dot(first.value, second.value), 0.8, source['names'][bone.boneIndex])

    def test_raised_shoulder_swells_instead_of_folding(self):
        # The arm reaches forward here. Without the program these correctives
        # kept their bind transform and the sleeve collapsed.
        source, mapping, rig_ = self.load('t1x-ellie-skel.pak')
        clips, exported = self.exported(source, mapping, rig_, 'anim-t1x-ellie-inspect.pak',
                                        lambda clip: clip.name == 'ellie-inspect-comic-ground-turn-back')
        bones = dict((source['names'][bone.boneIndex], bone) for bone in exported[0].kfBones)
        for name, size in (('r_deltoid_helper', (1.973, 1.406, 1.703)), ('r_shoulder_front_helper', (1.640, 1.328, 1.156))):
            for actual, expected in zip(bones[name].scaleKeys[47].value, size):
                self.assertAlmostEqual(actual, expected, delta=0.002)


if __name__ == '__main__':
    unittest.main(verbosity=2)
