import bisect
import math
import operator
import re
import struct

import inc_nd_rig


IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0)
JOINT_HIERARCHY = 0x50CAF5257D6A140B
ITEM_SENTINEL = 0x12345
# A joint authored with zero scale has no invertible bind matrix.
MIN_BIND_SCALE = 1e-6
# Noesis cannot split a zero-scale matrix back into TRS: it writes NaN rotation
# curves, which importers reject. This floor still hides the joint.
MIN_HOST_SCALE = 1e-5
# How far a helper may sit from its bind when the program runs the bind pose.
# Correctives move helpers by a few centimetres there; a misread program does not
# get close.
BIND_POSE_TOLERANCE = 0.05
# Metres, quaternion units and scale factors: smaller changes are noise.
STILL_TOLERANCE = 1e-6
# Joint parameters as the program stores them: scale, 1, rotation, translation, 1.
PARAMETER_COUNT = 12


def matrixMultiply(left, right):
    # Written out because the helper bake spends most of its time here. The
    # leading 0.0 keeps the signed zeros of the equivalent sum().
    (a0, a1, a2, a3, b0, b1, b2, b3, c0, c1, c2, c3) = left
    (x0, y0, z0, w0, x1, y1, z1, w1, x2, y2, z2, w2) = right
    return (0.0 + a0 * x0 + a1 * x1 + a2 * x2, 0.0 + a0 * y0 + a1 * y1 + a2 * y2,
            0.0 + a0 * z0 + a1 * z1 + a2 * z2, 0.0 + a0 * w0 + a1 * w1 + a2 * w2 + a3,
            0.0 + b0 * x0 + b1 * x1 + b2 * x2, 0.0 + b0 * y0 + b1 * y1 + b2 * y2,
            0.0 + b0 * z0 + b1 * z1 + b2 * z2, 0.0 + b0 * w0 + b1 * w1 + b2 * w2 + b3,
            0.0 + c0 * x0 + c1 * x1 + c2 * x2, 0.0 + c0 * y0 + c1 * y1 + c2 * y2,
            0.0 + c0 * z0 + c1 * z1 + c2 * z2, 0.0 + c0 * w0 + c1 * w1 + c2 * w2 + c3)


def transformPoint(matrix, point):
    """Position part of matrix * translation(point)."""
    x, y, z = point
    return (0.0 + matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3],
            0.0 + matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7],
            0.0 + matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11])


def matrixInverse(matrix):
    rows = [list(matrix[index:index + 3]) for index in (0, 4, 8)]
    inverse = [[float(row == column) for column in range(3)] for row in range(3)]
    for column in range(3):
        pivot = max(range(column, 3), key=lambda row: abs(rows[row][column]))
        if abs(rows[pivot][column]) < 1e-10:
            raise ValueError('singular skeleton bind matrix')
        rows[column], rows[pivot] = rows[pivot], rows[column]
        inverse[column], inverse[pivot] = inverse[pivot], inverse[column]
        divisor = rows[column][column]
        rows[column] = [value / divisor for value in rows[column]]
        inverse[column] = [value / divisor for value in inverse[column]]
        for row in range(3):
            if row == column:
                continue
            factor = rows[row][column]
            rows[row] = [value - factor * source
                         for value, source in zip(rows[row], rows[column])]
            inverse[row] = [value - factor * source
                            for value, source in zip(inverse[row], inverse[column])]
    result = []
    position = matrixPosition(matrix)
    for row in inverse:
        result.extend(row)
        result.append(-dot(row, position))
    return tuple(result)


def dot(first, second):
    return sum(left * right for left, right in zip(first, second))


def normalize(vector):
    length = math.sqrt(dot(vector, vector))
    if length < 1e-12:
        raise ValueError('zero-length skeleton vector')
    return tuple(value / length for value in vector)


def matrixPosition(matrix):
    return (matrix[3], matrix[7], matrix[11])


def isMirrored(matrix):
    a, b, c, unused, d, e, f, unused, g, h, i, unused = matrix
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g) < 0.0


def matrixScale(matrix):
    return tuple(math.sqrt(matrix[column] ** 2 + matrix[4 + column] ** 2 + matrix[8 + column] ** 2)
                 for column in range(3))


def quatMultiply(first, second):
    first_vector, second_vector = first[:3], second[:3]
    cross = (first[1] * second[2] - first[2] * second[1],
             first[2] * second[0] - first[0] * second[2],
             first[0] * second[1] - first[1] * second[0])
    return tuple(first[3] * second_vector[axis] + second[3] * first_vector[axis]
                 + cross[axis] for axis in range(3)) + (
                     first[3] * second[3] - dot(first_vector, second_vector),)


def quatInverse(quaternion):
    return tuple(-value for value in quaternion[:3]) + (quaternion[3],)


def matrixFromTRS(position, quaternion, scale=(1.0, 1.0, 1.0)):
    vector_x, vector_y, vector_z, scalar = normalize(quaternion)
    rotation = (
        1 - 2 * (vector_y * vector_y + vector_z * vector_z),
        2 * (vector_x * vector_y - vector_z * scalar),
        2 * (vector_x * vector_z + vector_y * scalar),
        2 * (vector_x * vector_y + vector_z * scalar),
        1 - 2 * (vector_x * vector_x + vector_z * vector_z),
        2 * (vector_y * vector_z - vector_x * scalar),
        2 * (vector_x * vector_z - vector_y * scalar),
        2 * (vector_y * vector_z + vector_x * scalar),
        1 - 2 * (vector_x * vector_x + vector_y * vector_y))
    return (rotation[0] * scale[0], rotation[1] * scale[1], rotation[2] * scale[2], position[0],
            rotation[3] * scale[0], rotation[4] * scale[1], rotation[5] * scale[2], position[1],
            rotation[6] * scale[0], rotation[7] * scale[1], rotation[8] * scale[2], position[2])


def matrixToTRS(matrix):
    scale = matrixScale(matrix)
    if min(scale) < 1e-10:
        raise ValueError('cannot decompose a zero-scale helper matrix')
    rotation = [matrix[row * 4 + column] / scale[column]
                for row in range(3) for column in range(3)]
    trace = rotation[0] + rotation[4] + rotation[8]
    if trace > 0:
        divisor = math.sqrt(trace + 1.0) * 2
        quaternion = ((rotation[7] - rotation[5]) / divisor,
                      (rotation[2] - rotation[6]) / divisor,
                      (rotation[3] - rotation[1]) / divisor, divisor / 4)
    else:
        axis = max(range(3), key=lambda index: rotation[index * 3 + index])
        next_axis, last_axis = (axis + 1) % 3, (axis + 2) % 3
        divisor = math.sqrt(max(0.0, 1.0 + rotation[axis * 3 + axis]
                               - rotation[next_axis * 3 + next_axis]
                               - rotation[last_axis * 3 + last_axis])) * 2
        quaternion = [0.0] * 4
        quaternion[axis] = divisor / 4
        quaternion[next_axis] = (rotation[axis * 3 + next_axis]
                                 + rotation[next_axis * 3 + axis]) / divisor
        quaternion[last_axis] = (rotation[axis * 3 + last_axis]
                                 + rotation[last_axis * 3 + axis]) / divisor
        quaternion[3] = (rotation[last_axis * 3 + next_axis]
                         - rotation[next_axis * 3 + last_axis]) / divisor
    return matrixPosition(matrix), normalize(quaternion), scale


def sampleKeys(keys, time, default, quaternion=False):
    if not keys:
        return default
    times, values = keys
    index = bisect.bisect_right(times, time + 1e-8) - 1
    if index < 0:
        return values[0]
    if index + 1 == len(times) or abs(time - times[index]) < 1e-8:
        return values[index]
    fraction = (time - times[index]) / (times[index + 1] - times[index])
    first, second = values[index], values[index + 1]
    if quaternion and dot(first, second) < 0:
        second = tuple(-value for value in second)
    result = tuple(left + (right - left) * fraction for left, right in zip(first, second))
    return normalize(result) if quaternion else result


class DeformationRig:
    """Native bind space plus whatever poses the joints that clips leave out.

    Part I skeletons bring their own joint program for that, see useProgram.
    The constraints set up here are a bind-preserving stand-in for skeletons
    whose program cannot be run.

    animation_bind maps each animated joint to its own (position, quaternion)
    bind. The native table normally wins, because that is what the meshes are
    bound with. Control joints authored with zero scale are the exception:
    their native matrix cannot be inverted, so they keep the animation bind.
    """

    def __init__(self, names, parents, bone_map, inverse_bind, animation_bind=None):
        if len(names) != len(parents) or len(names) != len(inverse_bind):
            raise ValueError('inconsistent skeleton table lengths')
        checked = set()
        for bone in range(len(names)):
            chain = set()
            current = bone
            while current >= 0 and current not in checked:
                if current >= len(names) or current in chain:
                    raise ValueError('invalid or cyclic source hierarchy')
                chain.add(current)
                current = parents[current]
                if current < -1:
                    raise ValueError('invalid source parent index')
            checked.update(chain)
        if len(set(bone_map)) != len(bone_map) or any(not 0 <= bone < len(names) for bone in bone_map):
            raise ValueError('invalid animation bone mapping')
        self.names = list(names)
        self.parents = list(parents)
        self.boneMap = list(bone_map)
        self.inverseBind = inverse_bind = list(inverse_bind)
        self.worldBind = [matrixInverse(matrix) for matrix in inverse_bind]
        self.degenerateJoints = self._repairDegenerateBinds(animation_bind or {})
        self.mainBones = set(bone_map)
        self.flips = {}
        for bone, matrix in enumerate(self.worldBind):
            if bone not in self.mainBones and isMirrored(matrix):
                self._flipAxes(bone, (1.0, 1.0, -1.0))
        self.program = None
        self.programIssue = None
        self.constraints = {}
        self.followers = {}
        main_names = {}
        ambiguous = set()
        for index in bone_map:
            if names[index] in main_names:
                ambiguous.add(names[index])
            main_names[names[index]] = index
        for name in ambiguous:
            # Two joints share this name, so it cannot identify a driver.
            del main_names[name]
        self.ambiguousNames = sorted(ambiguous)
        self.originalParents = list(parents)
        for bone, name in enumerate(names):
            if bone in self.mainBones:
                continue
            if name.endswith('_helper') and name[:-7] in main_names:
                source = main_names[name[:-7]]
                self.parents[bone] = source
                self.followers[bone] = source
            elif parents[bone] < 0:
                self.parents[bone] = main_names.get('root', -1)
            if re.match(r'^m_twist_\d+$', name):
                candidates = [index for key, index in main_names.items()
                              if key in ('spinea', 'spineb', 'spinec', 'spined',
                                         'neck', 'heada', 'headb')]
                if candidates:
                    source = min(candidates, key=lambda index: self._distance(bone, index))
                    if self._distance(bone, source) < 0.002:
                        self.parents[bone] = source
                        self.followers[bone] = source
        for side in ('l', 'r'):
            source = main_names.get(side + '_elbow')
            tip = main_names.get(side + '_wrist')
            if source is None or tip is None:
                continue
            relative = matrixMultiply(inverse_bind[source], self.worldBind[tip])
            endpoint = matrixPosition(relative)
            length_squared = dot(endpoint, endpoint)
            if length_squared < 1e-8:
                continue
            for bone, name in enumerate(names):
                if bone in self.mainBones or not re.match(r'^' + side + r'_twist_\d+$', name):
                    continue
                ancestor = self.originalParents[bone]
                visited = set()
                while ancestor >= 0 and ancestor not in visited:
                    visited.add(ancestor)
                    if names[ancestor] == side + '_elbow_helper':
                        break
                    ancestor = self.originalParents[ancestor]
                if ancestor < 0 or names[ancestor] != side + '_elbow_helper':
                    continue
                local = matrixPosition(matrixMultiply(inverse_bind[source], self.worldBind[bone]))
                fraction = dot(local, endpoint) / length_squared
                residual = tuple(local[axis] - fraction * endpoint[axis] for axis in range(3))
                if not 0 <= fraction <= 1.02 or dot(residual, residual) > length_squared * 0.001:
                    continue
                self.parents[bone] = source
                self.constraints[bone] = {'kind': 'twist', 'source': source, 'tip': tip,
                                          'axis': normalize(endpoint), 'fraction': min(1.0, fraction),
                                          'bindRotation': matrixToTRS(relative)[1]}
        for side in ('l', 'r'):
            # Upper-arm twist bones hang off the shoulder helper, so they would
            # inherit the full shoulder roll. Keep the part near the clavicle
            # unrolled and let the roll build up towards the elbow.
            source = main_names.get(side + '_shoulder')
            anchor = main_names.get(side + '_clavicle')
            tip = main_names.get(side + '_elbow')
            if source is None or anchor is None or tip is None:
                continue
            endpoint = matrixPosition(matrixMultiply(inverse_bind[source], self.worldBind[tip]))
            length_squared = dot(endpoint, endpoint)
            if length_squared < 1e-8:
                continue
            relative = matrixMultiply(inverse_bind[source], self.worldBind[anchor])
            for bone, name in enumerate(names):
                if bone in self.mainBones or bone in self.constraints \
                        or not re.match(r'^' + side + r'_twist_0[1-4]$', name):
                    continue
                if names[self.originalParents[bone]] != side + '_shoulder_helper':
                    continue
                local = matrixPosition(matrixMultiply(inverse_bind[source], self.worldBind[bone]))
                fraction = dot(local, endpoint) / length_squared
                residual = tuple(local[axis] - fraction * endpoint[axis] for axis in range(3))
                if not -0.05 <= fraction <= 1.02 or dot(residual, residual) > length_squared * 0.001:
                    continue
                self.parents[bone] = source
                self.constraints[bone] = {'kind': 'twist', 'source': source, 'tip': anchor,
                                          'axis': normalize(endpoint),
                                          'fraction': 1.0 - min(1.0, max(0.0, fraction)),
                                          'bindRotation': matrixToTRS(relative)[1]}
        for bone, name in enumerate(names):
            match = re.match(r'^([lr])_backpack_strap_\d+_base$', name)
            if not match or bone in self.mainBones:
                continue
            anchors = [main_names[key] for key in ('spinea', 'spineb', 'spinec', 'spined',
                       match.group(1) + '_clavicle') if key in main_names]
            if not anchors:
                continue
            anchors.sort(key=lambda source: self._distance(bone, source))
            anchors = anchors[:3]
            weights = [1.0 / max(self._distance(bone, source), 0.01) ** 2 for source in anchors]
            total = sum(weights)
            self.constraints[bone] = {'kind': 'strap', 'sources': anchors,
                                      'weights': [weight / total for weight in weights]}
        self._updateLocalBind()
        self.differingJoints = self._compareAnimationBind(animation_bind or {})
        self._buildOrder()

    def _flipAxes(self, bone, signs):
        """Negate some axes of a helper. Done to its bind and to every pose,
        that cancels out in the skin. Finger and wrist correctives are authored
        with negative scale, and Noesis loses the sign when it writes an FBX."""
        world, inverse = self.worldBind[bone], self.inverseBind[bone]
        self.worldBind[bone] = tuple(value * (signs + (1.0,))[index % 4] for index, value in enumerate(world))
        self.inverseBind[bone] = tuple(value * signs[index // 4] for index, value in enumerate(inverse))
        self.flips[bone] = tuple(map(operator.mul, signs, self.flips.get(bone, (1.0, 1.0, 1.0))))

    def _updateLocalBind(self):
        self.localBind = [matrixMultiply(self.inverseBind[parent], self.worldBind[bone])
                          if parent >= 0 else self.worldBind[bone]
                          for bone, parent in enumerate(self.parents)]

    def useProgram(self, data, header, channel_names=()):
        """Let the skeleton's own joint program pose the helpers. Returns False
        and keeps the constraints if there is no program this module can run."""
        helpers = [bone for bone in range(len(self.names)) if bone not in self.mainBones]
        if not helpers:
            return False
        rest = [matrixToTRS(self.localBind[bone]) for bone in self.boneMap]
        try:
            program = inc_nd_rig.JointProgram(data, header, rest, channel_names)
            if program.animatedJoints != self.boneMap:
                raise inc_nd_rig.RigProgramError('the program expects other animated joints')
            program.run()
            strays = [bone for bone in helpers if not self._nearBind(program, bone)]
            if len(strays) * 4 > len(helpers):
                raise inc_nd_rig.RigProgramError('%d of %d helpers miss their bind pose' %
                                                 (len(strays), len(helpers)))
        except (ValueError, ArithmeticError, IndexError) as error:
            self.programIssue = str(error)
            return False
        self.program = program
        self.constraints = {}
        mirrored = set(self.flips)
        for bone in helpers:
            at = program.matrixIndex(bone) + 12
            signs = tuple(-1.0 if value < 0.0 else 1.0 for value in program.memory[at:at + 3])
            present = self.flips.get(bone, (1.0, 1.0, 1.0))
            if signs != present and (signs[0] * signs[1] * signs[2] < 0.0) == (bone in mirrored):
                self._flipAxes(bone, tuple(map(operator.mul, signs, present)))
        # A child of a stretched helper would need a sheared local transform.
        for bone in helpers:
            parent = self.parents[bone]
            while parent in program.scaledJoints:
                parent = self.parents[parent]
            self.parents[bone] = parent
        self._updateLocalBind()
        self._buildOrder()
        # Helpers that kept their parent use the program's local transform as it
        # is. The others have to be converted from their world matrices, like
        # any child of a joint that a clip may scale: the game does not pass
        # that scale on, the host does.
        self.posedHelpers = [bone for bone in helpers if self.parents[bone] == self.originalParents[bone] >= 0
                             and self.parents[bone] not in self.mainBones]
        self.placedHelpers = [bone for bone in helpers if bone not in self.posedHelpers]
        spaces = set(self.parents[bone] for bone in self.placedHelpers if self.parents[bone] >= 0)
        self.programInputs = program.limit(self.posedHelpers, self.placedHelpers + sorted(spaces))
        return True

    def _nearBind(self, program, bone):
        at = program.matrixIndex(bone)
        world = program.memory[at:at + 12]
        offset = [value - rest for value, rest in zip(matrixPosition(world), matrixPosition(self.worldBind[bone]))]
        return dot(offset, offset) < BIND_POSE_TOLERANCE ** 2

    def _repairDegenerateBinds(self, animation_bind):
        repaired = []
        visited = set()
        for joint in sorted(animation_bind):
            chain = []
            while joint >= 0 and joint not in visited:
                visited.add(joint)
                chain.append(joint)
                joint = self.parents[joint]
            for bone in reversed(chain):
                if bone not in animation_bind or min(matrixScale(self.worldBind[bone])) >= MIN_BIND_SCALE:
                    continue
                world = matrixFromTRS(*animation_bind[bone])
                parent = self.parents[bone]
                if parent >= 0:
                    world = matrixMultiply(self.worldBind[parent], world)
                self.worldBind[bone] = world
                self.inverseBind[bone] = matrixInverse(world)
                repaired.append(bone)
        return sorted(repaired)

    def _compareAnimationBind(self, animation_bind):
        """Joints whose mesh bind differs from their animation bind. A few do so
        by design; most of them differing means the matrix convention is wrong."""
        differing = []
        for bone in sorted(animation_bind):
            expected = matrixFromTRS(*animation_bind[bone])
            for index, (native, value) in enumerate(zip(self.localBind[bone], expected)):
                if abs(native - value) > (1e-5 if index % 4 == 3 else 1e-3):
                    differing.append(bone)
                    break
        if len(differing) * 2 > len(animation_bind):
            raise ValueError('native bind convention does not match %d of %d animation joints'
                             % (len(differing), len(animation_bind)))
        return differing

    def _buildOrder(self):
        names = self.names
        self.order = []
        visited, visiting = set(), set()

        def visit(bone):
            if bone in visited:
                return
            if not 0 <= bone < len(names) or bone in visiting:
                raise ValueError('invalid or cyclic deformation hierarchy')
            visiting.add(bone)
            parent = self.parents[bone]
            if parent >= 0:
                visit(parent)
            constraint = self.constraints.get(bone, {})
            for source in constraint.get('sources', []):
                visit(source)
            for key in ('source', 'tip'):
                if key in constraint:
                    visit(constraint[key])
            visiting.remove(bone)
            visited.add(bone)
            self.order.append(bone)

        for bone in self.constraints:
            visit(bone)
        self.bindTRS = {bone: matrixToTRS(self.localBind[bone])
                        for bone in self.order if bone in self.mainBones}

    def useSkinStrapAnchors(self, vertices, max_vertices=12, max_sources=6, max_distance=0.05):
        """Re-anchor each strap base to the bones that skin the body surface
        under it. vertices: [(position, [(bone, weight), ...]), ...] in bind
        space, same units as the skeleton. Vertices weighted to the backpack
        itself or to bones outside this skeleton are ignored. Returns the
        number of straps re-anchored."""
        straps = [bone for bone, constraint in self.constraints.items()
                  if constraint['kind'] == 'strap']
        if not straps:
            return 0
        excluded = re.compile(r'backpack|strap|mover|_grp$')
        allowed = [not excluded.search(name) for name in self.names]
        anchors = [matrixPosition(self.worldBind[bone]) for bone in straps]
        low = [min(anchor[axis] for anchor in anchors) - max_distance for axis in range(3)]
        high = [max(anchor[axis] for anchor in anchors) + max_distance for axis in range(3)]
        body = [(position, influences) for position, influences in vertices
                if influences and all(low[axis] <= position[axis] <= high[axis] for axis in range(3))
                and all(0 <= source < len(allowed) and allowed[source]
                        for source, weight in influences)]
        limit = max_distance * max_distance
        updated = 0
        for bone in straps:
            anchor = matrixPosition(self.worldBind[bone])
            nearby = []
            for position, influences in body:
                offset = tuple(position[axis] - anchor[axis] for axis in range(3))
                distance = dot(offset, offset)
                if distance <= limit:
                    nearby.append((distance, influences))
            if len(nearby) < max_vertices:
                continue
            nearby.sort(key=lambda item: item[0])
            totals = {}
            for distance, influences in nearby[:max_vertices]:
                for source, weight in influences:
                    totals[source] = totals.get(source, 0.0) + weight
            ranked = sorted(totals.items(), key=lambda item: -item[1])[:max_sources]
            total = sum(weight for source, weight in ranked)
            if total <= 0:
                continue
            self.constraints[bone] = {'kind': 'strap', 'sources': [source for source, weight in ranked],
                                      'weights': [weight / total for source, weight in ranked]}
            updated += 1
        if updated:
            self._buildOrder()
        return updated

    def _distance(self, first, second):
        difference = tuple(left - right for left, right in zip(
            matrixPosition(self.worldBind[first]), matrixPosition(self.worldBind[second])))
        return math.sqrt(dot(difference, difference))

    def bake(self, num_frames, frame_rate, tracks, channels=None):
        """Local transforms of the helpers: {bone: {'translation': [...],
        'rotation': [...], 'scale': [...]}} with one value per frame, or a
        single one where nothing changes.

        tracks holds the clip's own keys as {bone: {channel: [(time, value),
        ...]}}. channels maps a (segment, channel) pair of the clip's float
        channels to one value per frame, or to a single constant value."""
        if self.program:
            return self._bakeProgram(num_frames, frame_rate, tracks, channels or {})
        output = self._bakeConstraints(num_frames, frame_rate, tracks)
        bones = sorted(output)
        return helperTracks(bones, [sum((output[bone][frame] for bone in bones), ())
                                    for frame in range(num_frames)])

    def _bakeConstraints(self, num_frames, frame_rate, tracks):
        prepared = {bone: {channel: ([key[0] for key in keys], [key[1] for key in keys])
                           for channel, keys in channels.items() if keys}
                    for bone, channels in tracks.items() if bone in self.bindTRS}
        output = {bone: [] for bone in self.constraints}
        previous_angles = {}
        # Constant channels give the same local matrix in every frame.
        static_local = {bone: self.localBind[bone] for bone in self.order if bone not in prepared}
        for bone, channels in prepared.items():
            if all(len(times) == 1 for times, values in channels.values()):
                position, rotation, scale = self.bindTRS[bone]
                static_local[bone] = matrixFromTRS(
                    sampleKeys(channels.get('translation'), 0.0, position),
                    sampleKeys(channels.get('rotation'), 0.0, rotation, True),
                    sampleKeys(channels.get('scale'), 0.0, scale))
        for frame in range(num_frames):
            time = frame / frame_rate
            world = {}
            inverse_cache = {}
            correction_cache = {}

            def inverseWorld(bone):
                if bone not in inverse_cache:
                    inverse_cache[bone] = matrixInverse(world[bone])
                return inverse_cache[bone]

            for bone in self.order:
                local = static_local.get(bone)
                if local is None:
                    position, rotation, scale = self.bindTRS[bone]
                    channels = prepared[bone]
                    position = sampleKeys(channels.get('translation'), time, position)
                    rotation = sampleKeys(channels.get('rotation'), time, rotation, True)
                    scale = sampleKeys(channels.get('scale'), time, scale)
                    local = matrixFromTRS(position, rotation, scale)
                parent = self.parents[bone]
                world[bone] = matrixMultiply(world[parent], local) if parent >= 0 else local
                constraint = self.constraints.get(bone)
                if not constraint:
                    continue
                if constraint['kind'] == 'twist':
                    source, tip = constraint['source'], constraint['tip']
                    relative = matrixMultiply(inverseWorld(source), world[tip])
                    delta = quatMultiply(matrixToTRS(relative)[1], quatInverse(constraint['bindRotation']))
                    angle = 2 * math.atan2(dot(delta[:3], constraint['axis']), delta[3])
                    previous = previous_angles.get(bone, 0.0)
                    angle += 2 * math.pi * round((previous - angle) / (2 * math.pi))
                    previous_angles[bone] = angle
                    half_angle = angle * constraint['fraction'] * 0.5
                    rotation = tuple(value * math.sin(half_angle) for value in constraint['axis']) + (math.cos(half_angle),)
                    correction = matrixMultiply(world[source], matrixFromTRS((0, 0, 0), rotation))
                    correction = matrixMultiply(correction, self.inverseBind[source])
                else:
                    for source in constraint['sources']:
                        if source not in correction_cache:
                            moved = matrixMultiply(world[source], self.inverseBind[source])
                            correction_cache[source] = (moved, matrixToTRS(moved)[1])
                    # Blend where each anchor carries the bind position, not the
                    # anchors' correction offsets: offsets taken about the origin
                    # drift far apart whenever the anchors rotate differently.
                    anchor = matrixPosition(self.worldBind[bone])
                    position = [0.0, 0.0, 0.0]
                    for source, weight in zip(constraint['sources'], constraint['weights']):
                        moved = transformPoint(correction_cache[source][0], anchor)
                        for axis in range(3):
                            position[axis] += moved[axis] * weight
                    rotations = [correction_cache[source][1] for source in constraint['sources']]
                    reference = rotations[0]
                    rotations = [tuple(-value for value in rotation)
                                 if dot(rotation, reference) < 0 else rotation for rotation in rotations]
                    rotation = normalize(tuple(sum(quaternion[axis] * weight for quaternion, weight in
                                         zip(rotations, constraint['weights'])) for axis in range(4)))
                    correction = matrixFromTRS((0, 0, 0), rotation)
                    rotated = transformPoint(correction, anchor)
                    correction = matrixFromTRS(tuple(position[axis] - rotated[axis] for axis in range(3)), rotation)
                world[bone] = matrixMultiply(correction, self.worldBind[bone])
                local = matrixMultiply(inverseWorld(parent), world[bone]) if parent >= 0 else world[bone]
                position, rotation, scale = matrixToTRS(local)
                output[bone].append(scale + (1.0,) + rotation + position + (1.0,))
        return output

    def _bakeProgram(self, num_frames, frame_rate, tracks, channels):
        program = self.program
        m = program.memory
        program.reset()
        moving = []

        def feed(start, width, values):
            if len(values) == 1:
                m[start:start + width] = values[0]
            else:
                moving.append((start, start + width, values))

        for bone in self.programInputs:
            at = program.parameterIndex(bone)
            for channel, start, width in (('scale', at, 3), ('rotation', at + 4, 4), ('translation', at + 8, 3)):
                keys = tracks.get(bone, {}).get(channel)
                if keys:
                    feed(start, width, frameValues(keys, num_frames, frame_rate, channel == 'rotation'))
        for (segment, channel), values in channels.items():
            index = program.channelIndex(segment, channel)
            if index is not None:
                feed(index, 1, [(value,) for value in values])
        # Without scaled joints the inverse of a main joint is its transpose.
        sizes = [program.parameterIndex(bone) for bone in self.boneMap]
        rigid = all(list(m[at:at + 3]) == [1.0, 1.0, 1.0] for at in sizes) and \
            not set(sizes).intersection(start for start, end, values in moving)
        parents = [(parent, program.matrixIndex(parent), rigid and parent in self.mainBones) for parent in
                   sorted(set(self.parents[bone] for bone in self.placedHelpers if self.parents[bone] >= 0))]
        placed = []
        for bone in self.placedHelpers:
            position, rotation, scale = matrixToTRS(self.localBind[bone])
            scale = tuple(map(operator.mul, scale, self.flips.get(bone, (1.0, 1.0, 1.0))))
            placed.append([program.matrixIndex(bone), self.parents[bone],
                           scale + (1.0,) + rotation + position + (1.0,)])
        cells = [program.parameterIndex(bone) + offset for bone in self.posedHelpers
                 for offset in range(PARAMETER_COUNT)]
        gather = operator.itemgetter(*cells) if cells else lambda memory: ()
        rows = []
        for frame in range(num_frames):
            for start, end, values in moving:
                m[start:end] = values[frame]
            program.run()
            row = list(gather(m))
            inverse = {-1: IDENTITY}
            for parent, at, simple in parents:
                if simple:
                    a, b, c, tx, d, e, f, ty, g, h, i, tz = m[at:at + 12]
                    inverse[parent] = (a, d, g, -(a * tx + d * ty + g * tz), b, e, h, -(b * tx + e * ty + h * tz),
                                       c, f, i, -(c * tx + f * ty + i * tz))
                else:
                    inverse[parent] = inc_nd_rig.inverseScaled(m, at)
            for entry in placed:
                at, parent, previous = entry
                # A collapsed joint keeps its last transform.
                entry[2] = local = localTransform(m[at:at + 15], inverse[parent]) or previous
                row += local
            rows.append(row)
        return helperTracks(self.posedHelpers + self.placedHelpers, rows, self.flips)


def localTransform(world, inverse):
    """Parameters (scale, 1, rotation, translation, 1) of a program matrix in
    the space given by its inverse, or None if the joint is collapsed."""
    a, b, c, tx, d, e, f, ty, g, h, i, tz, sx, sy, sz = world
    r0, r1, r2, r3, r4, r5, r6, r7, r8, r9, r10, r11 = inverse
    x0, x1, x2 = r0 * a + r1 * d + r2 * g, r4 * a + r5 * d + r6 * g, r8 * a + r9 * d + r10 * g
    y0, y1, y2 = r0 * b + r1 * e + r2 * h, r4 * b + r5 * e + r6 * h, r8 * b + r9 * e + r10 * h
    z0, z1, z2 = r0 * c + r1 * f + r2 * i, r4 * c + r5 * f + r6 * i, r8 * c + r9 * f + r10 * i
    x = math.sqrt(x0 * x0 + x1 * x1 + x2 * x2)
    y = math.sqrt(y0 * y0 + y1 * y1 + y2 * y2)
    z = math.sqrt(z0 * z0 + z1 * z1 + z2 * z2)
    if not 0.0 < x * y * z < 1e9:
        return None
    if x0 * (y1 * z2 - y2 * z1) - y0 * (x1 * z2 - x2 * z1) + z0 * (x1 * y2 - x2 * y1) < 0.0:
        z = -z      # mirrored by the scale of a parent
    return (x * sx, y * sy, z * sz, 1.0) + \
        inc_nd_rig.quatFromRows((x0 / x, y0 / y, z0 / z, x1 / x, y1 / y, z1 / z, x2 / x, y2 / y, z2 / z)) + \
        (r0 * tx + r1 * ty + r2 * tz + r3, r4 * tx + r5 * ty + r6 * tz + r7, r8 * tx + r9 * ty + r10 * tz + r11, 1.0)


def helperTracks(bones, rows, flips=None):
    """Values per bone and channel, checked for the host. Each row holds the
    parameters of all these bones for one frame.

    A corrective may turn itself inside out for a moment. That needs a negative
    scale, which the host would misread, so it is flattened instead."""
    for row in rows:
        # False for NaN as well.
        if not sum(map(abs, row)) < 1e6:
            raise ValueError('a helper bone left the scene')
    flips = flips or {}
    lanes = list(zip(*rows))
    low = list(map(min, lanes))
    moves = [last - first > STILL_TOLERANCE for first, last in zip(low, map(max, lanes))]
    result = {}
    for index, bone in enumerate(bones):
        at = PARAMETER_COUNT * index
        result[bone] = tracks = {}
        for channel, start, end in (('scale', at, at + 3), ('rotation', at + 4, at + 8), ('translation', at + 8, at + 11)):
            if True in moves[start:end]:
                values = list(zip(*lanes[start:end]))
            else:
                values = [tuple(rows[0][start:end])]
            if channel == 'rotation':
                values = continuousRotations(values)
            elif channel == 'scale' and (bone in flips or min(low[start:end]) < MIN_HOST_SCALE):
                x, y, z = flips.get(bone, (1.0, 1.0, 1.0))
                values = [(max(a * x, MIN_HOST_SCALE), max(b * y, MIN_HOST_SCALE), max(c * z, MIN_HOST_SCALE))
                          for a, b, c in values]
            tracks[channel] = values
    return result


def continuousRotations(values):
    """Unit quaternions without sign changes from one frame to the next."""
    result = []
    a = b = c = d = 0.0
    for x, y, z, w in values:
        length = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
        if a * x + b * y + c * z + d * w < 0.0:
            length = -length
        a, b, c, d = x / length, y / length, z / length, w / length
        result.append((a, b, c, d))
    return result


def frameValues(keys, num_frames, frame_rate, quaternion=False):
    """One value per frame from (time, value) keys, or a single constant one."""
    if len(keys) == 1:
        return [keys[0][1]]
    values = [value for time, value in keys]
    if len(keys) >= num_frames and abs(keys[num_frames - 1][0] - (num_frames - 1) / frame_rate) < 1e-6:
        return values[:num_frames]
    times = [time for time, value in keys]
    return [sampleKeys((times, values), frame / frame_rate, None, quaternion) for frame in range(num_frames)]


def readSkeletonId(source):
    """SkelID of a skeleton pak opened in binary mode, or None.

    The id is the u32 at +0x34 of the JOINT_HIERARCHY item. It is reached
    through the pak's own page and login tables: large skeletons keep the item
    well past the start of the file, and Part II names item types by string
    where Part I uses a hash.
    """
    def read(offset, layout):
        source.seek(offset)
        data = source.read(struct.calcsize(layout))
        if len(data) != struct.calcsize(layout):
            raise ValueError('truncated skeleton pak')
        return struct.unpack(layout, data)

    magic, unused, login_page, login_offset, page_count, page_table = read(0, '<6I')
    if magic not in (2681, 2685) or not login_page < page_count <= 0x10000:
        return None

    def pageStart(page):
        if page >= page_count:
            raise ValueError('skeleton pak page index is out of range')
        return read(page_table + 12 * page, '<I')[0]

    login = pageStart(login_page) + login_offset
    if magic == 2681 and read(login + 32, '<I')[0] != ITEM_SENTINEL:
        return None
    count = read(login + 48, '<I')[0]
    if count > 0x10000:
        raise ValueError('invalid skeleton pak login table')
    for index in range(count):
        page, offset = read(login + 56 + 8 * index, '<2I')
        start = pageStart(page)
        if magic == 2685:
            found = read(start + offset + 32, '<Q')[0] == JOINT_HIERARCHY
        else:
            source.seek(start + read(start + offset + 8, '<Q')[0])
            found = source.read(16) == b'JOINT_HIERARCHY\0'
        if found:
            return read(start + offset + 0x34, '<I')[0]
    return None


def readDeformationRig(data, header, names, parents, bone_map, animation_bind=None,
                       channel_names=(), use_program=True):
    if header < 0 or header + 64 > len(data):
        raise ValueError('invalid skeleton header offset')
    if struct.unpack_from('<I', data, header)[0] != 0x41480105:
        return None
    count = struct.unpack_from('<H', data, header + 16)[0]
    offset = header + struct.unpack_from('<I', data, header + 40)[0]
    hierarchy = header + struct.unpack_from('<I', data, header + 60)[0]
    if count != len(names) or offset < header + 64 or offset + 48 * count > min(hierarchy, len(data)):
        raise ValueError('invalid native inverse-bind table')
    inverse_bind = [struct.unpack_from('<12f', data, offset + 48 * bone) for bone in range(count)]
    if any(not math.isfinite(value) for matrix in inverse_bind for value in matrix):
        raise ValueError('non-finite native inverse-bind matrix')
    rig = DeformationRig(names, parents, bone_map, inverse_bind, animation_bind)
    if use_program:
        rig.useProgram(data, header, channel_names)
    return rig
