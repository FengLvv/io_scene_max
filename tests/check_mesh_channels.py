# SPDX-License-Identifier: GPL-2.0-or-later
"""Run in headless Blender. Optionally pass -- /path/to/earth_Man Turn To Sand.max."""

import math
from pathlib import Path
import struct
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import source
from source import import_max


def check_corner_maps_and_wire():
    mesh = import_max.Mesh3d()
    mesh.verts = [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 2, 0]
    mesh.faces = [(0, 1, 2), (1, 1, 2)]
    # A polygon edge, a wire edge and its duplicate, a dead edge and a bad endpoint.
    records = [(0, 0, 1), (1, 2, 3), (0, 3, 2), (2, 0, 3), (0, 88, 3)]
    mesh.edge_records = b"".join(struct.pack("<3I", *record) for record in records)
    data, source_indices = import_max.draw_shape("Corner maps", mesh)
    assert source_indices == [0] and len(data.edges) == 4
    assert [set(edge.vertices) for edge in data.edges if edge.is_loose] == [{2, 3}]

    corners = [(2, 0, 1), (0, 1, 2)]
    mesh.maps[-2] = [0.25, 0.25, 0.25, 1.75, 1.75, 1.75, 0.5, 0.5, 0.5], corners
    for channel in range(-1, 10):
        mesh.maps[channel] = [1, 0, 0, 0, 1, 0, 0, 0, 1], corners
    for channel in sorted(mesh.maps):
        import_max.draw_map(data, mesh, channel, source_indices)
    alpha = [x.value for x in data.attributes["max_vertex_alpha"].data]
    assert alpha == [0.5, 0.25, 1.75]
    assert [tuple(x.color) for x in data.color_attributes["Color"].data] == [
        (0, 0, 1, 0.5), (1, 0, 0, 0.25), (0, 1, 0, 1.75)]
    assert data.color_attributes.active_color.name == "Color"
    assert data.color_attributes[data.color_attributes.render_color_index].name == "Color"
    assert tuple(data.color_attributes["Illumination"].data[0].color) == (0, 0, 1, 1)
    assert [x.value for x in data.attributes["UVMap_W"].data] == [1, 0, 0]
    assert [tuple(x.vector) for x in data.attributes["UVMap_9"].data] == [(0, 0, 1), (1, 0, 0), (0, 1, 0)]
    bpy.data.meshes.remove(data)


def check_saved_alpha(path):
    with import_max.ImportMaxFile(str(path)) as document:
        import_max.read_directory(document, str(path))
        import_max.read_class_directory(document, str(path))
        import_max.SCENE_LIST = import_max.read_chunks(document, "Scene", import_max.SceneChunk)
        node = next(n for n in import_max.SCENE_LIST[0].children
                    if import_max.get_guid(n) == 1 and import_max.get_node_name(n) == "WARRIOR")
        base = import_max.saved_base_object(import_max.get_matrix_mesh_material(node)[1])
        channel = None
        expected = []
        for chunk in base.get_first(0x08FE).children:
            if chunk.types == 0x0124:
                channel, = struct.unpack("<i", chunk.data)
            elif chunk.types == 0x0128 and channel == -2:
                alpha = [rgb[0] for rgb in struct.iter_unpack("<3f", chunk.data[4:])]
            elif chunk.types == 0x012B and channel == -2:
                offset = 0
                while offset < len(chunk.data):
                    count, = struct.unpack_from("<I", chunk.data, offset)
                    indices = struct.unpack_from(f"<{count}I", chunk.data, offset + 4)
                    expected.extend(alpha[i] for i in indices)
                    offset += 4 + 4 * count
    source.register()
    assert bpy.ops.import_scene.max(filepath=str(path)) == {'FINISHED'}
    mesh = bpy.data.objects["WARRIOR"].data
    actual = [item.value for item in mesh.attributes["max_vertex_alpha"].data]
    assert expected == actual and len(expected) == len(mesh.loops)
    assert min(actual) == 0.0 and max(actual) > 1.0
    assert all(math.isclose(item.color[3], a, abs_tol=1e-5)
               for item, a in zip(mesh.color_attributes["Color"].data, actual))
    assert mesh.color_attributes["Illumination"].domain == 'CORNER'
    print("WARRIOR per-corner alpha:", len(actual), min(actual), max(actual))


check_corner_maps_and_wire()
if "--" in sys.argv:
    check_saved_alpha(Path(sys.argv[sys.argv.index("--") + 1]))
print("Mesh channel and loose-edge checks passed")
