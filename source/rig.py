# SPDX-License-Identifier: GPL-2.0-or-later

"""Blender conversion of saved generic bone, Skin, and PRS data."""

from bisect import bisect_right
from dataclasses import dataclass
from math import isfinite
from struct import Struct, iter_unpack, unpack_from

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from .key_curves import CONTROLLER_KEY_CHUNKS, parse_keys, sample_ticks


BONE = 0x2ECCA84028BF6E8D
SKIN = 0x000156660095C723
MORPHER = 0xA5CBA2A317BB6854
PRS = 0x2005
IK_WRAPPERS = {0x717F99A40E6F5815, 0x8A4FD978724378}
TICKS_PER_SECOND = 4800

# Stored key layouts and controller IDs checked against the Ryzom Max corpus.
# https://github.com/ryzom/ryzomcore/blob/a60e78c573b44855d57a50b165bd9397897bd29b/nel/tools/3d/pipeline_max/builtin/control_keyframer.h
KEY_LAYOUTS = {
    0x2001: (0x2511, 0x2501, 1, 12),
    0x2002: (0x2513, 0x2503, 3, 20),
    0x2003: (0x2514, 0x2504, 4, 24),
    0x2004: (0x2515, 0x2505, 7, 36),
    0x2007: (0x2525, 0x2501, 1, 28),
    0x2008: (0x2526, 0x2503, 3, 80),
    0x2010: (0x2528, 0x2505, 7, 148),
    0x442312: (0x2521, 0x2503, 3, 64),
    0x442313: (0x2522, 0x2504, 4, 92),
    0x442315: (0x2523, 0x2505, 7, 112),
}
TRACK_CLASSES = (
    {0x2002, 0x2008, 0x442312, 0xFFEE238A118F7E02},
    {0x2003, 0x442313, 0x2012},
    {0x2004, 0x2010, 0x442315, 0xFEEE238B118F7C01},
)
DEFAULT_TRACK_VALUES = ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0),
                        (1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 1.0))


def _chunk_bytes(container, chunk_id):
    chunk = container.get_first(chunk_id) if container is not None else None
    if chunk is not None:
        value = getattr(chunk, "raw_data", chunk.data)
        if isinstance(value, bytes):
            return value
    return None


def _default_value(controller, chunk_id, count, default):
    data = _chunk_bytes(controller, chunk_id)
    if data is not None and len(data) >= 4 * min(count, 3):
        size = min(len(data) // 4, count)
        value = unpack_from(f"<{size}f", data) + default[size:]
    else:
        chunk = controller.get_first(chunk_id)
        value = chunk.data if chunk is not None else ()
        if not isinstance(value, tuple) or len(value) < min(count, 3):
            return default
        value = value[:count] + default[len(value):]
    return value if all(map(isfinite, value)) else default


def _quaternion(values):
    x, y, z, w = values
    return Quaternion((w, x, y, z)).normalized()


def _blender_orientation(value):
    # Max Matrix3 uses row vectors. Its expanded stored quaternion uses the
    # opposite sign for the rotation when expressed in Blender's column convention.
    if len(value) == 4:
        x, y, z, w = value
        return -x, -y, -z, w
    if len(value) == 7:
        sx, sy, sz, x, y, z, w = value
        return sx, sy, sz, -x, -y, -z, w
    return value


@dataclass
class _Track:
    default: tuple
    times: tuple = ()
    values: tuple = ()
    approximate: bool = False
    rotation: bool = False
    curve: object = None

    @property
    def curved(self):
        return self.curve is not None and self.curve.curved

    def sample(self, tick):
        if not self.times:
            return self.default
        if self.curve is not None:
            return self.curve.sample(tick)
        index = bisect_right(self.times, tick)
        if index == 0:
            return self.values[0]
        before = self.values[index - 1]
        if index == len(self.times):
            return before
        after = self.values[index]
        start, end = self.times[index - 1:index + 1]
        factor = (tick - start) / (end - start)
        if self.rotation:
            w, x, y, z = _quaternion(before).slerp(_quaternion(after), factor)
            return x, y, z, w
        if len(before) == 7:
            scale = tuple(a + (b - a) * factor for a, b in zip(before[:3], after[:3]))
            w, x, y, z = _quaternion(before[3:]).slerp(_quaternion(after[3:]), factor)
            return (*scale, x, y, z, w)
        return tuple(a + (b - a) * factor for a, b in zip(before, after))


def _read_track(controller, class_id, default, rotation=False):
    chunk_id, default_id, count, stride = KEY_LAYOUTS[class_id]
    initial = _blender_orientation(_default_value(controller, default_id, count, default))
    # Position, rotation and scale keys are evaluated with their saved
    # Bezier tangents or TCB parameters, including the 3ds Max 3 layouts.
    for curve_id in CONTROLLER_KEY_CHUNKS.get(class_id, ()):
        payload = _chunk_bytes(controller, curve_id)
        if payload is not None:
            curve = parse_keys(curve_id, payload, _blender_orientation, rotation)
            if not curve.times:
                return _Track(initial, rotation=rotation)
            return _Track(initial, curve.times, curve.values, False, rotation, curve)
    payload = _chunk_bytes(controller, chunk_id)
    if payload is None:
        return _Track(initial, rotation=rotation)
    if len(payload) % stride:
        raise ValueError(f"unsupported key layout in chunk 0x{chunk_id:x}")
    key = Struct(f"<iI{count}f{stride - 8 - 4 * count}x")
    values = {}
    for tick, _flags, *components in key.iter_unpack(payload):
        if not all(map(isfinite, components)):
            raise ValueError(f"non-finite key in chunk 0x{chunk_id:x}")
        values[tick] = _blender_orientation(tuple(components))
    times = tuple(sorted(values))
    return _Track(initial, times, tuple(values[tick] for tick in times),
                  bool(times) and class_id > 0x2004, rotation)


@dataclass
class _Axes:
    tracks: tuple
    index: int

    @property
    def times(self):
        return set().union(*(track.times for track in self.tracks))

    @property
    def approximate(self):
        return self.index == 1 and bool(self.times) or any(track.approximate for track in self.tracks)

    @property
    def curved(self):
        return False

    def sample(self, tick):
        xyz = tuple(track.sample(tick)[0] for track in self.tracks)
        if self.index == 1:
            w, x, y, z = Euler(xyz, "XYZ").to_quaternion()
            return x, y, z, w
        if self.index == 2:
            return (*xyz, 0.0, 0.0, 0.0, 1.0)
        return xyz


@dataclass
class _Transform:
    tracks: tuple

    @property
    def times(self):
        return set().union(*(track.times for track in self.tracks))

    @property
    def approximate(self):
        return any(track.approximate for track in self.tracks)

    @property
    def curved(self):
        return any(track.curved for track in self.tracks)

    def matrix(self, tick):
        location, rotation, scale = (track.sample(tick) for track in self.tracks)
        scale_axes = _quaternion(scale[3:]).to_matrix().to_4x4()
        # Max scales in the parent frame, after rotating a point.
        stretch = scale_axes @ Matrix.Diagonal((*scale[:3], 1.0)) @ scale_axes.inverted()
        return Matrix.Translation(location) @ stretch @ _quaternion(rotation).to_matrix().to_4x4()


def saved_prs_controller(controller, get_guid, get_references):
    # IK wrapper reference 1 is an ordinary PRS controller in Autodesk's
    # Arm-skinned.max. Its saved values are readable without a solver.
    if controller is not None and get_guid(controller) in IK_WRAPPERS:
        references = get_references(controller)
        if len(references) > 1 and get_guid(references[1]) == PRS:
            return references[1]
    return controller


def _decode_prs(prs, get_guid, get_references, fallback):
    prs = saved_prs_controller(prs, get_guid, get_references)
    if prs is None or get_guid(prs) != PRS:
        return None
    references = get_references(prs)
    if len(references) < 3:
        return None
    loc, rot, scl = fallback(prs).decompose()
    defaults = (tuple(loc), (rot.x, rot.y, rot.z, rot.w), (*scl, 0.0, 0.0, 0.0, 1.0))
    tracks = []
    for index, controller in enumerate(references[:3]):
        class_id = get_guid(controller)
        if controller is None or class_id not in TRACK_CLASSES[index]:
            tracks.append(_Track(defaults[index]))
        elif class_id in KEY_LAYOUTS:
            tracks.append(_read_track(controller, class_id, DEFAULT_TRACK_VALUES[index], index == 1))
        else:
            axes = get_references(controller)
            if len(axes) < 3 or any(get_guid(axis) not in {0x2001, 0x2007} for axis in axes[:3]):
                tracks.append(_Track(defaults[index]))
                continue
            axis_defaults = (1.0, 1.0, 1.0) if index == 2 else (0.0, 0.0, 0.0)
            tracks.append(_Axes(tuple(_read_track(axis, get_guid(axis), (value,))
                                      for axis, value in zip(axes, axis_defaults)), index))
    return _Transform(tuple(tracks))


def read_prs_matrix(prs, get_guid, get_references, fallback):
    """Read the tick-zero PRS pose using saved keyframes and defaults."""
    try:
        transform = _decode_prs(prs, get_guid, get_references, fallback)
        if transform is not None:
            return transform.matrix(0)
    except (AttributeError, IndexError, TypeError, ValueError):
        pass
    return fallback(prs)


def _skin_bone_slots(modifier, references):
    # Bone slots, context chunks and per-vertex weights from the Ryzom corpus.
    # https://github.com/ryzom/ryzomcore/blob/a60e78c573b44855d57a50b165bd9397897bd29b/nel/tools/3d/pipeline_max_export_common/physique_skin.cpp
    count = _chunk_bytes(modifier, 0x0020)
    table = _chunk_bytes(modifier, 0x0030)
    if count is None or len(count) != 4 or table is None:
        raise ValueError("Skin bone table is missing")
    bone_count = unpack_from("<I", count)[0]
    if bone_count > len(table) // 18:
        raise ValueError("Skin bone table is truncated")
    bones = []
    offset = 0
    for bone_index in range(bone_count):
        if offset + 4 > len(table):
            raise ValueError(f"Skin bone {bone_index} is truncated")
        sections = unpack_from("<i", table, offset)[0]
        record = offset + 4 + 12 * sections
        offset = record + 14
        if sections < 0 or offset > len(table):
            raise ValueError(f"Skin bone {bone_index} has an invalid section table")
        deleted = table[record] & 64
        slot = unpack_from("<i", table, record + 2)[0]
        bones.append(references[slot] if not deleted and 0 <= slot < len(references) else None)
    if offset != len(table):
        raise ValueError("Skin bone table has a different record format")

    return bones


def _read_skin_weights(modifier, application, references):
    bones = _skin_bone_slots(modifier, references)
    local = application.get_first(0x2512) if application is not None else None
    count = _chunk_bytes(local, 0x0040)
    records = _chunk_bytes(local, 0x0490)
    closest = _chunk_bytes(local, 0x0540)
    if count is None or len(count) != 4 or records is None:
        raise ValueError("Skin vertex-weight layout is unsupported")
    vertex_count = unpack_from("<I", count)[0]
    if vertex_count > len(records) // 8:
        raise ValueError("Skin vertex table is truncated")
    rows = []
    offset = 0
    for vertex in range(vertex_count):
        if offset + 8 > len(records):
            raise ValueError(f"Skin vertex {vertex} is truncated")
        influence_count, _flags = unpack_from("<iI", records, offset)
        offset += 8
        if influence_count < 0 or offset + 44 * influence_count > len(records):
            raise ValueError(f"Skin vertex {vertex} has a truncated influence table")
        weights = {}
        for position in range(offset, offset + 44 * influence_count, 44):
            bone_index, weight = unpack_from("<if", records, position)
            if not isfinite(weight) or weight < 0.0:
                raise ValueError(f"Skin vertex {vertex} has an invalid weight")
            if weight == 0.0:
                continue
            if not 0 <= bone_index < len(bones) or bones[bone_index] is None:
                raise ValueError(f"Skin vertex {vertex} refers to a missing bone")
            bone = bones[bone_index]
            weights[bone] = weights.get(bone, 0.0) + weight
        if not weights and closest is not None and 4 * (vertex + 1) <= len(closest):
            index = unpack_from("<i", closest, 4 * vertex)[0]
            if 0 <= index < len(bones) and bones[index] is not None:
                weights[bones[index]] = 1.0
        total = sum(weights.values())
        rows.append({bone: weight / total for bone, weight in weights.items()})
        offset += 44 * influence_count
    if offset != len(records):
        raise ValueError("Skin vertex table has a different record format")
    return rows


def _matrix_close(first, second, tolerance=1e-4):
    return all(abs(a - b) <= tolerance for left, right in zip(first, second) for a, b in zip(left, right))


def _stored_matrix(container):
    data = _chunk_bytes(container, 0x03E8)
    if data is None or len(data) != 48:
        return None
    values = unpack_from("<12f", data)
    if not all(map(isfinite, values)):
        return None
    return Matrix([(*values[index:index + 3], float(index == 9)) for index in range(0, 12, 3)]).transposed()


def _read_skin_binding(modifier, application, references, used, matrix, global_matrix):
    bones = _skin_bone_slots(modifier, references)
    local = application.get_first(0x2512)
    # Both mesh records occur in the Autodesk fixture. Only bind when a
    # recorded transform agrees with the space of the imported mesh.
    mesh_poses = [_stored_matrix(local.get_first(chunk_id)) for chunk_id in (0x0010, 0x0500)]
    if not any(pose is not None and _matrix_close(global_matrix @ pose, matrix) for pose in mesh_poses):
        return {}
    inverses = [chunk for chunk in modifier.children if chunk.types == 0x0025]
    poses = [chunk for chunk in modifier.children if chunk.types == 0x0480]
    if len(bones) != len(poses) or len(bones) != len(inverses):
        return {}
    result = {}
    for node, direct, inverse in zip(bones, poses, inverses):
        if node not in used:
            continue
        bind = _stored_matrix(direct)
        inverse_bind = _stored_matrix(inverse)
        if bind is None or inverse_bind is None:
            return {}
        if not _matrix_close(bind @ inverse_bind, Matrix.Identity(4), tolerance=5e-4):
            return {}
        rotation = bind.to_quaternion().to_matrix()
        if not _matrix_close(bind.to_3x3(), rotation):
            return {}
        result[node] = global_matrix @ bind
    return result if result.keys() >= used else {}


def _derived_objects(wrapper, get_guid, get_references):
    visited = set()
    while wrapper is not None and get_guid(wrapper) in {0x2032, 0x2033} and wrapper not in visited:
        visited.add(wrapper)
        refs = get_references(wrapper)
        yield wrapper, refs
        wrapper = refs[-1] if refs else None


def _find_skin(wrapper, get_guid, get_super_id, get_references):
    for wrapper, refs in _derived_objects(wrapper, get_guid, get_references):
        modifiers = [ref for ref in refs if get_super_id(ref) in {0x810, 0x820}]
        applications = [chunk for chunk in wrapper.children if chunk.types == 0x2500]
        for index, modifier in enumerate(modifiers):
            if get_guid(modifier) == SKIN:
                application = applications[index] if len(applications) == len(modifiers) else None
                return modifier, application
    return None, None


def _read_morph_channels(modifier, vertex_count, get_guid, get_references, get_reference, report):
    # Autodesk morph-completed.max stores target points and per-percent deltas.
    # Deltas preserve the saved neutral shape of each stacked modifier.
    refs = get_reference(modifier) or dict(enumerate(get_references(modifier)))
    for channel in modifier.children:
        index = channel.types - 0x0200
        count = _chunk_bytes(channel, 0x0101) if 0 <= index < 100 else None
        if count is None or len(count) != 4:
            continue
        size = unpack_from("<I", count)[0]
        if not size:
            continue
        label = _chunk_bytes(channel, 0x0120)
        name = label.decode("utf-16-le", errors="replace").rstrip("\x00") if label else f"Morph {index + 1}"
        deltas = _chunk_bytes(channel, 0x0160)
        progress = _chunk_bytes(channel, 0x0180)
        state = _chunk_bytes(channel, 0x0130)
        if size != vertex_count or deltas is None or len(deltas) != 12 * size:
            report(f"Shape key {name!r} skipped: stored Morpher vertex layout does not match the imported mesh")
            continue
        if progress and (len(progress) != 4 or unpack_from("<I", progress)[0]):
            report(f"Shape key {name!r} skipped: progressive targets are unsupported")
            continue
        active = True
        if state is not None and len(state) == 28:
            enabled, modded, _, selection, _, _, override = unpack_from("<4I2fI", state)
            if selection:
                report(f"Shape key {name!r} skipped: Morpher vertex selection is unsupported")
                continue
            active = bool(enabled and modded and override)
        else:
            report(f"Shape key {name!r}: Morpher enable flags could not be read")
        if not all(isfinite(value) for (value,) in iter_unpack("<f", deltas)):
            report(f"Shape key {name!r} skipped: Morpher deltas contain invalid coordinates")
            continue
        block = refs.get(index + 1)
        controllers = get_references(block)
        controller = controllers[0] if len(controllers) == 1 else None
        track = _Track((0.0,))
        if active:
            class_id = get_guid(controller)
            if class_id in {0x2001, 0x2007}:
                try:
                    track = _read_track(controller, class_id, (0.0,))
                except ValueError as exc:
                    report(f"Shape key {name!r} weight skipped: {exc}")
            else:
                report(f"Shape key {name!r} weight skipped: unsupported Morpher controller")
        yield name, deltas, track


def _import_shape_keys(node, source, objects, rate, use_animation, object_offset,
                       get_guid, get_references, get_reference, report):
    modifiers = [ref for _, refs in _derived_objects(source, get_guid, get_references)
                 for ref in refs if get_guid(ref) == MORPHER]
    if not modifiers:
        return None
    meshes = [obj for obj in objects if obj.type == 'MESH']
    if len(meshes) != 1:
        report(node, "Morpher skipped: requires one imported mesh")
        return None
    obj = meshes[0]
    channels = [channel for modifier in reversed(modifiers)
                for channel in _read_morph_channels(
                    modifier, len(obj.data.vertices), get_guid, get_references, get_reference,
                    lambda note: report(node, note),
                )]
    if not channels:
        return None
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    offset = object_offset(node).to_3x3() if object_offset is not None else Matrix.Identity(3)
    basis = obj.shape_key_add(name="Basis", from_mix=False)
    animated = False
    for name, deltas, track in channels:
        key = obj.shape_key_add(name=name, from_mix=False)
        for index, delta in enumerate(iter_unpack("<3f", deltas)):
            key.data[index].co = basis.data[index].co + offset @ (Vector(delta) * 100.0)
        values = [track.default[0] * 0.01, *(point[0] * 0.01 for point in track.values)]
        key.slider_min = max(-10.0, min(0.0, *values))
        key.slider_max = min(10.0, max(1.0, *values))
        if any(not -10.0 <= value <= 10.0 for value in values):
            report(node, f"Shape key {name!r}: strengths outside Blender's range were clamped")
        key.value = track.sample(0)[0] * 0.01
        if use_animation and track.times:
            for tick, (value,) in zip(track.times, track.values):
                key.value = value * 0.01
                key.keyframe_insert(data_path="value", frame=tick * rate)
            animated = True
    if len(modifiers) > 1:
        report(node, "Stacked Morpher channels were combined as relative shape keys")
    if animated and any(track.approximate for _, _, track in channels):
        report(node, "Animated shape key strengths use linear interpolation between saved values")
    return obj.data.shape_keys if animated else None


def _create_armature(context, bones, matrices, parent_by_bone, get_node_name):
    if context.mode != 'OBJECT':
        raise ValueError("Armature creation requires Blender Object Mode")
    collection = context.view_layer.active_layer_collection.collection
    data = bpy.data.armatures.new("MAX Armature")
    armature = bpy.data.objects.new(data.name, data)
    collection.objects.link(armature)
    armature.show_in_front = True
    children = {}
    for node, parent in parent_by_bone.items():
        if parent is not None:
            children.setdefault(parent, []).append(node)
    names = {}
    view_layer = context.view_layer
    active = view_layer.objects.active
    selected = list(context.selected_objects)
    try:
        for obj in selected:
            obj.select_set(False)
        armature.select_set(True)
        view_layer.objects.active = armature
        try:
            bpy.ops.object.mode_set(mode='EDIT')
            try:
                edit_bones = {}
                for node in bones:
                    matrix = matrices[node]
                    rotation = matrix.to_quaternion()
                    head = matrix.translation
                    axis = rotation @ Vector((1, 0, 0))
                    distances = [(matrices[child].translation - head).dot(axis)
                                 for child in children.get(node, ())]
                    length = min((value for value in distances if value > 1e-5), default=0.0)
                    if not length:
                        parent = parent_by_bone[node]
                        length = (head - matrices[parent].translation).length * 0.25 if parent else 0.0
                    bone = data.edit_bones.new(get_node_name(node) or "Bone")
                    bone.head = head
                    bone.tail = head + axis * max(length, 0.01)
                    bone.align_roll(rotation @ Vector((0, 0, 1)))
                    edit_bones[node] = bone
                    names[node] = bone.name
                for node, parent in parent_by_bone.items():
                    if parent is not None:
                        edit_bones[node].parent = edit_bones[parent]
            finally:
                bpy.ops.object.mode_set(mode='OBJECT')
        finally:
            armature.select_set(False)
            for obj in selected:
                obj.select_set(True)
            view_layer.objects.active = active
    except (RuntimeError, ValueError):
        bpy.data.objects.remove(armature, do_unlink=True)
        bpy.data.armatures.remove(data)
        raise
    return armature, names


def _apply_skin(obj, armature, names, weights):
    if len(weights) != len(obj.data.vertices):
        raise ValueError("Skin vertex count does not match the imported mesh")
    used = set().union(*(row.keys() for row in weights))
    if not used or not used <= names.keys():
        raise ValueError("Skin references bones outside the imported generic armature")
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    groups = {node: obj.vertex_groups.new(name=name) for node, name in names.items() if node in used}
    for index, row in enumerate(weights):
        for node, weight in row.items():
            groups[node].add([index], weight, 'REPLACE')
    modifier = obj.modifiers.new(name="MAX Skin", type='ARMATURE')
    modifier.object = armature


def _key_matrix(target, matrix, frame, previous):
    location, rotation, scale = matrix.decompose()
    if previous is not None:
        rotation.make_compatible(previous)
    target.location = location
    target.rotation_quaternion = rotation
    target.scale = scale
    target.keyframe_insert(data_path="location", frame=frame)
    target.keyframe_insert(data_path="rotation_quaternion", frame=frame)
    target.keyframe_insert(data_path="scale", frame=frame)
    return rotation


def _set_linear_action(obj):
    animation = obj.animation_data
    if animation is None or animation.action is None:
        return
    action = animation.action
    if hasattr(action, "layers") and animation.action_slot is not None:
        curves = [curve for layer in action.layers for strip in layer.strips
                  if (bag := strip.channelbag(animation.action_slot)) is not None for curve in bag.fcurves]
    else:
        curves = action.fcurves
    for curve in curves:
        for key in curve.keyframe_points:
            key.interpolation = 'LINEAR'


def _pose_basis(pose, desired, rest, node, parent):
    parent_args = {} if parent is None else {
        "parent_matrix": desired[parent], "parent_matrix_local": rest[parent],
    }
    return pose.bone.convert_local_to_pose(desired[node], rest[node], invert=True, **parent_args)


def import_rig_and_animation(context, settings, imported, global_matrix, *, world_matrices,
                             get_references, get_guid, get_super_id, get_node_parent,
                             get_matrix_mesh_material, get_node_name, create_matrix, report,
                             use_transform=True, get_reference=None, object_offset=None):
    filters = settings[1]
    bone_nodes = []
    sources = {}
    transforms = {}
    for node in imported:
        prs, mesh, *_ = get_matrix_mesh_material(node)
        sources[node] = prs, mesh
        if 'ARMATURE' in filters and get_guid(mesh) == BONE and node in world_matrices:
            bone_nodes.append(node)
        if use_transform and 'ANIMATION' in filters:
            try:
                transform = _decode_prs(prs, get_guid, get_references, create_matrix)
                if transform is not None:
                    transforms[node] = transform
            except (AttributeError, IndexError, TypeError, ValueError) as error:
                report(node, f"Animation skipped: {error}")

    armature, names = None, {}
    skins = {}
    bone_bindings = {}
    conflicting_bindings = set()
    if use_transform and 'ARMATURE' in filters:
        generic_bones = set(bone_nodes)
        for node, objects in imported.items():
            modifier, application = _find_skin(sources[node][1], get_guid, get_super_id, get_references)
            if modifier is None:
                continue
            try:
                refs = get_references(modifier)
                weights = _read_skin_weights(modifier, application, refs)
                meshes = [obj for obj in objects if obj.type == 'MESH']
                if len(meshes) != 1 or len(weights) != len(meshes[0].data.vertices):
                    raise ValueError("Skin vertex count does not match a single imported mesh")
                used = set().union(*(row.keys() for row in weights))
                if not used or not used <= generic_bones:
                    raise ValueError("Skin references bones outside the imported generic armature")
                bind = _read_skin_binding(modifier, application, refs, used, world_matrices[node], global_matrix)
                for bone, matrix in bind.items():
                    previous = bone_bindings.setdefault(bone, matrix)
                    if not _matrix_close(previous, matrix):
                        conflicting_bindings.add(bone)
                skins[node] = (meshes[0], weights, bind)
            except (RuntimeError, ValueError) as error:
                report(node, f"Skin skipped: {error}")

    for bone in conflicting_bindings:
        del bone_bindings[bone]
    rest_inputs = world_matrices | bone_bindings
    parents = {node: get_node_parent(node) for node in imported}
    if bone_nodes:
        bone_set = set(bone_nodes)
        bone_parents = {}
        for node in bone_nodes:
            parent = parents[node]
            seen = {node}
            while parent is not None and parent not in bone_set and parent not in seen:
                seen.add(parent)
                parent = parents.get(parent)
            bone_parents[node] = parent if parent in bone_set and parent not in seen else None
        try:
            armature, names = _create_armature(context, bone_nodes, rest_inputs, bone_parents, get_node_name)
        except (RuntimeError, ValueError) as error:
            for node in bone_nodes:
                report(node, f"Bone skipped: {error}")
        else:
            for node in bone_nodes:
                imported[node].append(armature)

    if armature is not None:
        for node, (mesh, weights, bind) in skins.items():
            try:
                _apply_skin(mesh, armature, names, weights)
                if not bind or conflicting_bindings.intersection(bind):
                    report(node, "Skin weights imported. Bind pose uses the tick-zero skeleton where saved matrices could not be verified")
            except (RuntimeError, ValueError) as error:
                report(node, f"Skin skipped: {error}")
    else:
        for node in skins:
            report(node, "Skin skipped: generic armature creation failed")

    rate = context.scene.render.fps / context.scene.render.fps_base / TICKS_PER_SECOND
    ticks_per_frame = 1.0 / rate
    animated = set()
    if get_reference is not None and object_offset is not None:
        for node, (_, source) in sources.items():
            try:
                shapes = _import_shape_keys(node, source, imported[node], rate, 'ANIMATION' in filters,
                                            object_offset if use_transform else None,
                                            get_guid, get_references, get_reference, report)
                if shapes is not None:
                    animated.add(shapes)
            except (RuntimeError, ValueError) as error:
                report(node, f"Morpher import error: {error}")
    source_by_object = {obj: node for node, objects in imported.items() if node not in names for obj in objects}
    for node, transform in transforms.items():
        if not transform.times or node in names:
            continue
        for obj in imported[node]:
            source_parent = source_by_object.get(obj.parent)
            source_basis = world_matrices[node]
            if source_parent in world_matrices:
                source_basis = world_matrices[source_parent].inverted_safe() @ source_basis
            source_front = source_basis @ transform.matrix(0).inverted_safe()
            intrinsic = source_basis.inverted_safe() @ obj.matrix_basis
            obj.rotation_mode = 'QUATERNION'
            previous = None
            for tick in sample_ticks(transform.times, ticks_per_frame, transform.curved):
                basis = source_front @ transform.matrix(tick) @ intrinsic
                previous = _key_matrix(obj, basis, tick * rate, previous)
            if transform.approximate:
                report(node, "PRS keys imported with linear interpolation between saved values")
            animated.add(obj)

    if armature is not None:
        bone_tracks = set()
        bones_curved = False
        for node in bone_nodes:
            seen = set()
            while node is not None and node not in seen:
                seen.add(node)
                if node in transforms:
                    bone_tracks.update(transforms[node].times)
                    bones_curved |= transforms[node].curved
                node = parents.get(node)
        if bone_tracks or bone_bindings:
            rest = {node: armature.data.bones[name].matrix_local.copy() for node, name in names.items()}
            correction = {node: rest_inputs[node].inverted_safe() @ matrix for node, matrix in rest.items()}
            previous = {}
            for tick in sample_ticks(bone_tracks, ticks_per_frame, bones_curved) or [0]:
                worlds = {}

                def world_at(node, ancestors=frozenset()):
                    if node is None or node not in world_matrices or node in ancestors:
                        return global_matrix
                    if node in worlds:
                        return worlds[node]
                    parent = parents.get(node)
                    parent_rest = world_matrices.get(parent, global_matrix)
                    local = parent_rest.inverted_safe() @ world_matrices[node]
                    transform = transforms.get(node)
                    if transform is not None and transform.times:
                        local = local @ transform.matrix(0).inverted_safe() @ transform.matrix(tick)
                    worlds[node] = world_at(parent, ancestors | {node}) @ local
                    return worlds[node]

                desired = {node: world_at(node) @ correction[node] for node in bone_nodes}
                for node, name in names.items():
                    pose = armature.pose.bones[name]
                    pose.rotation_mode = 'QUATERNION'
                    basis = _pose_basis(pose, desired, rest, node, bone_parents[node])
                    if bone_tracks:
                        previous[node] = _key_matrix(pose, basis, tick * rate, previous.get(node))
                    else:
                        pose.matrix_basis = basis
            if bone_tracks:
                animated.add(armature)
            for node in bone_nodes:
                if node in transforms and transforms[node].approximate:
                    report(node, "Bone PRS keys imported with linear interpolation between saved values")

    for obj in animated:
        _set_linear_action(obj)
    if animated:
        context.scene.frame_set(context.scene.frame_current, subframe=context.scene.frame_subframe)
