# SPDX-License-Identifier: GPL-2.0-or-later
"""Rebuild a geodesic primitive from its saved scalar parameters."""

import math
import struct

import bmesh
import bpy

from .import_max import adjust_material, get_node_name, get_primitive_float, get_primitive_parameters


GEOSPHERE = 0x7F9E00000000


def subdivide_base(mesh, base_type, segments):
    if base_type == 2:
        bmesh.ops.create_icosphere(mesh, subdivisions=1, radius=1.0)
    else:
        # A regular tetrahedron has one north pole and three vertices at z=-1/3.
        # For the octahedron the intermediate ring lies on the equator.
        z = -1 / 3 if base_type == 0 else 0.0
        count = 3 if base_type == 0 else 4
        r = math.sqrt(1 - z * z)
        mesh.verts.new((0, 0, 1))
        for i in range(count):
            angle = math.tau * i / count
            mesh.verts.new((r * math.cos(angle), r * math.sin(angle), z))
        if base_type == 1:
            mesh.verts.new((0, 0, -1))
        bmesh.ops.convex_hull(mesh, input=list(mesh.verts))
    if segments > 1:
        bmesh.ops.subdivide_edges(mesh, edges=list(mesh.edges), cuts=segments - 1, use_grid_fill=True)
    for vertex in mesh.verts:
        vertex.co.normalize()


def cut_hemisphere(mesh):
    bmesh.ops.bisect_plane(mesh, geom=[*mesh.verts, *mesh.edges, *mesh.faces],
                           dist=1e-6, plane_co=(0, 0, 0), plane_no=(0, 0, 1), clear_inner=True)
    rim = [vertex for vertex in mesh.verts if vertex.is_boundary]
    for vertex in rim:
        vertex.co.z = 0.0
        vertex.co.normalize()
    quads = [face for face in mesh.faces if len(face.verts) > 3]
    if quads:
        bmesh.ops.triangulate(mesh, faces=quads)
    # Looking from above, a downward-facing cap winds clockwise.
    rim.sort(key=lambda v: math.atan2(v.co.y, v.co.x), reverse=True)
    return mesh.faces.new(rim)


def spherical_uvs(mesh, cap):
    uv_layer = mesh.loops.layers.uv.new("UVMap")
    for face in mesh.faces:
        if face == cap:
            for loop in face.loops:
                x, y, _ = loop.vert.co
                loop[uv_layer].uv = ((x + 1) / 2, (y + 1) / 2)
            continue
        corners = [loop.vert.co for loop in face.loops]
        longitudes = [math.atan2(co.y, co.x) / math.tau + 0.5 if math.hypot(co.x, co.y) > 1e-6
                      else None for co in corners]
        valid = [u for u in longitudes if u is not None]
        if max(valid) - min(valid) > 0.5:
            longitudes = [u + 1 if u is not None and u < 0.5 else u for u in longitudes]
            valid = [u for u in longitudes if u is not None]
        for loop, co, u in zip(face.loops, corners, longitudes):
            v = 0.5 + math.asin(max(-1.0, min(1.0, co.z))) / math.pi
            loop[uv_layer].uv = (sum(valid) / len(valid) if u is None else u, v)


def create_geosphere(context, settings, node, source, material):
    # SDK GEOSPHERE_RADIUS through GEOSPHERE_GENUVS, confirmed in a native PB2 block.
    params = get_primitive_parameters(source)
    if not all(index in params for index in range(7)):
        return []
    radius = get_primitive_float(params, 0)
    segments, base_type, hemisphere, smooth, base_pivot, mapping = (
        struct.unpack("<i", params[i])[0] for i in range(1, 7)
    )
    if radius <= 0 or not 1 <= segments <= 200 or base_type not in (0, 1, 2):
        return []
    if any(flag not in (0, 1) for flag in (hemisphere, smooth, base_pivot, mapping)):
        return []
    name = get_node_name(node)
    mesh = bmesh.new()
    try:
        subdivide_base(mesh, base_type, segments)
        cap = cut_hemisphere(mesh) if hemisphere else None
        for face in mesh.faces:
            face.smooth = bool(smooth) and face != cap
        filename, options, search = settings
        if mapping and 'UV' in options:
            spherical_uvs(mesh, cap)
        offset = -min(v.co.z for v in mesh.verts) if base_pivot and not hemisphere else 0.0
        for vertex in mesh.verts:
            vertex.co.z += offset
            vertex.co *= radius
        shape = bpy.data.meshes.new(name)
        mesh.to_mesh(shape)
    finally:
        mesh.free()
    obj = bpy.data.objects.new(name, shape)
    context.view_layer.active_layer_collection.collection.objects.link(obj)
    if 'MATERIAL' in options:
        adjust_material(filename, search, obj, material)
    note = "Geodesic topology was reconstructed from the saved primitive parameters"
    if mapping and 'UV' in options:
        note += " with generated spherical UVs"
    obj["max_import_note"] = "\n".join(filter(None, (obj.get("max_import_note"), note)))
    return [obj]
