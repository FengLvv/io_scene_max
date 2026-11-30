# SPDX-FileCopyrightText: 2026 Blender MAX Importer contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Decode the saved Max mesh normal specification without evaluating modifiers."""

import math
import struct

from mathutils import Vector

from .import_max import EDIT_POLY, POLY_MESH, get_guid, get_references


EDIT_NORMALS = 0x35CA1CDE4AA52AE3
DERIVED_CLASSES = {0x2032, 0x2033}
POLY_CLASSES = {EDIT_POLY, POLY_MESH}
ZERO_NORMAL = (0.0, 0.0, 0.0)


def get_modifier_spec(source, base, poly):
    """Find the last Edit Normals instance that can use the saved base topology."""
    wrappers = []
    seen = set()
    current = source
    while current is not base and get_guid(current) in DERIVED_CLASSES and current not in seen:
        seen.add(current)
        references = get_references(current)
        if not references:
            break
        applications = [child for child in current.children if child.types == 0x2500]
        wrappers.append((references[:-1], applications))
        current = references[-1]

    skipped_lower_modifier = False
    specification = None
    note = None
    for references, applications in reversed(wrappers):
        for slot, reference in enumerate(references):
            if get_guid(reference) != EDIT_NORMALS:
                skipped_lower_modifier = True
                continue
            if skipped_lower_modifier:
                note = "Edit Normals follows unsupported modifiers and could not be matched to the saved mesh"
                continue
            if len(applications) != len(references):
                note = "Edit Normals local modifier data could not be matched to its stack position"
                continue
            app = applications[slot]
            local = app.get_first(0x2512)
            candidate = local.get_first(0x0240 if poly else 0x0250) if local else None
            if candidate is None:
                note = "Edit Normals has no saved normal specification for this mesh type"
            else:
                specification = candidate
                note = None
    return specification, note


def read_integer(chunk):
    if chunk is None or not isinstance(chunk.data, bytes) or len(chunk.data) != 4:
        raise ValueError("invalid integer field")
    return struct.unpack("<I", chunk.data)[0]


def read_mask(chunk, expected_size):
    if chunk is None:
        return b""
    bits = chunk.get_first(0x2700)
    if bits is None or not isinstance(bits.data, bytes) or len(bits.data) < 4:
        raise ValueError("missing normal bit array")
    data = memoryview(bits.data)
    count = struct.unpack_from("<I", data)[0]
    byte_count = (count + 7) // 8
    # Older writers can pad the bit payload to machine-word boundaries.
    lengths = {byte_count, (byte_count + 3) & ~3, (byte_count + 7) & ~7}
    if count != expected_size or len(data) - 4 not in lengths:
        raise ValueError("invalid normal bit array size")
    return data[4:4 + byte_count]


def read_face_normal_ids(face, degree, poly):
    corner = face.get_first(0x0200)
    if corner is None or not isinstance(corner.data, bytes):
        raise ValueError("missing face-corner normal indices")
    data = memoryview(corner.data)
    if poly:
        if len(data) < 4 or struct.unpack_from("<I", data)[0] != degree:
            raise ValueError("normal face degree differs from the imported mesh")
        data = data[4:]
    elif degree != 3:
        raise ValueError("triangle normal specification on a non-triangle mesh")
    if len(data) != degree * 4:
        raise ValueError("incomplete face-corner normal indices")
    return struct.unpack(f"<{degree}i", data)


def get_loop_normals(mesh, spec, poly, offset, source_face_count, face_map=None):
    if read_integer(spec.get_first(0x0130)) != 1:
        raise ValueError("unsupported saved normal specification version")
    vector_chunk = spec.get_first(0x0110)
    if vector_chunk is None:
        return (), False
    if not isinstance(vector_chunk.data, bytes) or len(vector_chunk.data) < 4:
        raise ValueError("missing saved normal vectors")
    data = memoryview(vector_chunk.data)
    vector_count = struct.unpack_from("<I", data)[0]
    if len(data) != 4 + vector_count * 12:
        raise ValueError("incomplete saved normal vectors")
    if read_integer(spec.get_first(0x0120)) != source_face_count:
        raise ValueError("normal face count differs from the imported mesh")

    # Built and computed normals can be restored as stored. If the cached directions
    # were invalidated before saving, only the explicitly authored vectors are reliable.
    flags = spec.get_first(0x0100)
    all_directions_valid = flags is not None and read_integer(flags) & 0x03 == 0x03
    explicit = read_mask(spec.get_first(0x0114), vector_count)
    normal_matrix = offset.to_3x3().inverted().transposed()
    vectors = []
    for index, xyz in enumerate(struct.iter_unpack("<3f", data[4:])):
        if not all_directions_valid and not (explicit and explicit[index // 8] & (1 << (index % 8))):
            vectors.append(ZERO_NORMAL)
            continue
        direction = normal_matrix @ Vector(xyz)
        if direction.length_squared and all(map(math.isfinite, direction)):
            vectors.append(tuple(direction.normalized()))
        else:
            vectors.append(ZERO_NORMAL)

    loop_normals = [ZERO_NORMAL] * len(mesh.loops)
    seen_faces = set()
    face_index = None
    found = False
    for chunk in spec.children:
        if chunk.types == 0x0124:
            if face_index is not None:
                raise ValueError("normal face index is missing its corner list")
            face_index = read_integer(chunk)
        elif chunk.types == 0x0128:
            if face_index is None or face_index >= source_face_count or face_index in seen_faces:
                raise ValueError("invalid or duplicate normal face index")
            seen_faces.add(face_index)
            imported_index = face_index if face_map is None else face_map.get(face_index)
            face_index = None
            if imported_index is None:
                continue
            polygon = mesh.polygons[imported_index]
            normal_ids = read_face_normal_ids(chunk, polygon.loop_total, poly)
            for loop_index, normal_id in zip(polygon.loop_indices, normal_ids):
                if normal_id == -1:
                    continue
                if not 0 <= normal_id < vector_count:
                    raise ValueError("out-of-range face-corner normal index")
                vector = vectors[normal_id]
                loop_normals[loop_index] = vector
                found |= vector != ZERO_NORMAL
    if face_index is not None:
        raise ValueError("normal face index is missing its corner list")
    return loop_normals, found


def apply_saved_normals(mesh, source, base, offset, stored_poly=False):
    source_face_count = len(mesh.polygons)
    face_map = None
    if "_max_import_face_map" in mesh:
        source_face_count, *indices = mesh["_max_import_face_map"]
        face_map = {index: imported for imported, index in enumerate(indices)}
        del mesh["_max_import_face_map"]
    if base is None:
        return False, None
    geometry = base.get_first(0x08FE)
    if geometry is None:
        return False, None

    poly = stored_poly or get_guid(base) in POLY_CLASSES
    edit_spec, note = get_modifier_spec(source, base, poly)
    base_spec = geometry.get_first(0x0300 if poly else 0x23A0)
    for spec in (edit_spec, base_spec):
        if spec is None:
            continue
        try:
            normals, apply = get_loop_normals(mesh, spec, poly, offset, source_face_count, face_map)
        except (ValueError, struct.error) as exc:
            note = f"Could not restore saved normals: {exc}"
            continue
        if apply:
            mesh.normals_split_custom_set(normals)
            return True, note
    return False, note
