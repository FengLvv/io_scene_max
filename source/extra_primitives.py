# SPDX-FileCopyrightText: 2026 Blender MAX Importer contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Rebuild supported extended primitives from their saved parameter blocks."""

import math
import struct

from .import_max import (
    Mesh3d,
    create_shape,
    get_primitive_float,
    get_primitive_parameters,
    get_primitive_segments,
    get_references,
)


CAPSULE = 0x79C939A96D3D77AC
TUBE = 0x7B21


def get_flag(parameters, index, default):
    data = parameters.get(index)
    return struct.unpack("<I", data)[0] != 0 if data is not None else default


def create_capsule(context, settings, node, source, material):
    # Autodesk's CAPSULE_* parameter IDs match both the old block and the class definition.
    parameters = get_primitive_parameters(source)
    if not {0, 1} <= parameters.keys():
        return []
    radius = abs(get_primitive_float(parameters, 0))
    height = get_primitive_float(parameters, 1)
    if not radius:
        return []
    sides = get_primitive_segments(parameters, 3, 24, minimum=3)
    height_segments = get_primitive_segments(parameters, 4, 1)
    smooth = get_flag(parameters, 5, True)
    sliced = get_flag(parameters, 6, False)
    build_uvs = 'UV' in settings[1] and get_flag(parameters, 9, False)
    center_height = abs(height) if get_flag(parameters, 2, False) else max(0.0, abs(height) - 2 * radius)
    total_height = center_height + 2 * radius
    cap_segments = max(2, sides // 4)
    direction = -1.0 if height < 0.0 else 1.0

    # Store the radial profile as (distance from the axis, height from the base).
    profile = [(0.0, 0.0)]
    for index in range(1, cap_segments + 1):
        angle = math.pi / 2 * (index / cap_segments - 1)
        profile.append((radius * math.cos(angle), radius * (1 + math.sin(angle))))
    if center_height > 0:
        profile.extend((radius, radius + center_height * index / height_segments)
                       for index in range(1, height_segments + 1))
    for index in range(1, cap_segments):
        angle = math.pi / 2 * index / cap_segments
        profile.append((radius * math.cos(angle), radius + center_height + radius * math.sin(angle)))
    profile.append((0.0, total_height))

    mesh = Mesh3d()
    rows = []
    for r, z in profile:
        count = sides if r else 1
        start = len(mesh.verts) // 3
        rows.append(range(start, start + count))
        for column in range(count):
            angle = math.tau * column / sides
            mesh.verts.extend((r * math.cos(angle), r * math.sin(angle), direction * z))

    uv_coords, uv_faces = [], []
    for row, (lower, upper) in enumerate(zip(rows, rows[1:])):
        low_v, high_v = profile[row][1] / total_height, profile[row + 1][1] / total_height
        for column in range(sides):
            following = (column + 1) % sides
            u, next_u = column / sides, (column + 1) / sides
            if len(lower) == 1:
                face = [lower[0], upper[following], upper[column]]
                uv = [((u + next_u) / 2, low_v), (next_u, high_v), (u, high_v)]
            elif len(upper) == 1:
                face = [lower[column], lower[following], upper[0]]
                uv = [(u, low_v), (next_u, low_v), ((u + next_u) / 2, high_v)]
            else:
                face = [lower[column], lower[following], upper[following], upper[column]]
                uv = [(u, low_v), (next_u, low_v), (next_u, high_v), (u, high_v)]
            if direction < 0.0:
                face.reverse()
                uv.reverse()
            mesh.faces.append(face)
            mesh.smoothing.append(int(smooth))
            if build_uvs:
                start = len(uv_coords) // 3
                uv_faces.append(range(start, start + len(uv)))
                for u_coord, v_coord in uv:
                    uv_coords.extend((u_coord, v_coord, 0.0))
    if build_uvs:
        mesh.maps[1] = uv_coords, uv_faces
    if sliced:
        mesh.notes.append("Capsule was rebuilt without slicing")
    return create_shape(context, settings, node, mesh, material)


def create_tube(context, settings, node, source, material):
    references = get_references(source)
    block = references[0] if references else None
    if block is None or not any(child.types == 0x100E for child in block.children):
        return []
    parameters = get_primitive_parameters(source)
    if not {0, 1, 2} <= parameters.keys():
        return []
    inner, outer = sorted(abs(get_primitive_float(parameters, i)) for i in (0, 1))
    if outer == 0:
        return []
    signed_height = get_primitive_float(parameters, 2)
    height = abs(signed_height)
    # These are the indices in the saved ParamBlock2 records, not the SDK
    # constants used to call the object's parameter interface.
    sides = get_primitive_segments(parameters, 3, 24, minimum=3)
    cap_segments = get_primitive_segments(parameters, 4, 1)
    height_segments = get_primitive_segments(parameters, 5, 1)
    smooth = get_flag(parameters, 6, True)
    sliced = get_flag(parameters, 7, False)
    mapping = 'UV' in settings[1] and get_flag(parameters, 10, False)

    width = outer - inner
    if not height and not width:
        return []
    profile = []
    if height:
        profile.extend((outer, height * i / height_segments, True) for i in range(height_segments))
    if width:
        profile.extend((outer - width * i / cap_segments, height, False) for i in range(cap_segments))
        profile.append((inner, height, True))
    else:
        profile.append((outer, height, True))
    if height and width:
        if inner:
            profile.extend((inner, height * (1 - i / height_segments), True)
                           for i in range(1, height_segments))
        profile.extend((inner + width * i / cap_segments, 0.0, False) for i in range(cap_segments))
    circle = [(math.cos(math.tau * i / sides), math.sin(math.tau * i / sides)) for i in range(sides)]

    mesh = Mesh3d()
    rings = []
    for radius, z, _wall in profile:
        count = sides if radius else 1
        start = len(mesh.verts) // 3
        rings.append(range(start, start + count))
        for x, y in circle[:count]:
            mesh.verts.extend((radius * x, radius * y, -z if signed_height < 0 else z))
    uv_coords, uv_faces = [], []
    closed = bool(height and width)
    for row in range(len(profile) if closed else len(profile) - 1):
        _radius, z, wall = profile[row]
        next_row = (row + 1) % len(profile)
        next_z = profile[next_row][1]
        lower, upper = rings[row], rings[next_row]
        if len(lower) == len(upper) == 1:
            continue
        for column in range(sides):
            following = (column + 1) % sides
            face = ([lower[0]] if len(lower) == 1 else [lower[column], lower[following]])
            face.extend([upper[0]] if len(upper) == 1 else [upper[following], upper[column]])
            if mapping and wall:
                u, next_u = column / sides, (column + 1) / sides
                v, next_v = (z / height, next_z / height) if height else (0.0, 0.0)
                uv = [(u, v), (next_u, v), (next_u, next_v), (u, next_v)]
            elif mapping:
                uv = [(0.5 + mesh.verts[3 * i] / (2 * outer),
                       0.5 + mesh.verts[3 * i + 1] / (2 * outer)) for i in face]
            if signed_height < 0:
                face.reverse()
                if mapping:
                    uv.reverse()
            mesh.faces.append(face)
            mesh.smoothing.append(int(smooth and wall))
            if mapping:
                start = len(uv_coords) // 3
                uv_faces.append(range(start, start + len(uv)))
                for u, v in uv:
                    uv_coords.extend((u, v, 0.0))
    if mapping:
        mesh.maps[1] = uv_coords, uv_faces
    if sliced:
        mesh.notes.append("Tube was rebuilt without slicing")
    return create_shape(context, settings, node, mesh, material)
