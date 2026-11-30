# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional end-to-end checks for locally available, genuine MAX fixtures."""

import argparse
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import source
from source import import_max


def import_fixture(path):
    assert path.is_file(), path
    result = bpy.ops.import_scene.max(filepath=str(path), use_collection=True)
    assert result == {'FINISHED'}, (path, result)


def check_studio(path):
    import_fixture(path)
    wheels = [bpy.data.objects[f"Template_Wheel{index:02}"] for index in range(4)]
    mesh = wheels[0].data
    assert all(wheel.data == mesh for wheel in wheels)
    assert all(wheel.parent == wheels[0].parent for wheel in wheels)
    assert wheels[0].parent.get("max_group_head")
    assert all("Template_Assets" in {c.name for c in wheel.users_collection} for wheel in wheels)
    assert len(mesh.vertices) == 432 and len(mesh.polygons) == 386
    assert mesh.uv_layers and mesh.materials
    report = bpy.data.texts["MAX Import Report"].as_string()
    assert "Imported the saved base object" in report
    camera = bpy.data.objects["Template-Camera-Close"]
    assert camera.type == 'CAMERA' and camera.data.lens == 40.0 and camera.data.sensor_width == 36.0


def check_curves_and_cameras(presets):
    import_fixture(presets / "Particle Flow" / "air_Galaxy Explosion.max")
    camera = bpy.data.objects["Camera01"]
    spot = bpy.data.objects["Spot01"]
    assert camera.type == 'CAMERA' and math.isclose(camera.data.angle, math.pi / 4, abs_tol=1e-5)
    assert spot.type == 'LIGHT' and spot.data.type == 'SPOT'
    for obj in (camera, spot):
        target = obj.constraints[0].target
        forward = (obj.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()
        direction = (target.matrix_world.translation - obj.matrix_world.translation).normalized()
        assert forward.dot(direction) > 0.999999

    import_fixture(presets / "Particle Flow" / "fire_Flame Shape.max")
    assert any(
        spline.use_cyclic_u and len(spline.bezier_points) == 13
        for obj in bpy.data.objects if obj.type == 'CURVE'
        for spline in obj.data.splines
    )


def check_legacy_plane(path):
    import_fixture(path)
    plane = bpy.data.objects["Ground plane"]
    assert plane.type == 'MESH'
    dimensions = [max(v.co[axis] for v in plane.data.vertices) - min(v.co[axis] for v in plane.data.vertices)
                  for axis in (0, 1)]
    assert math.isclose(dimensions[0], 32.410045624, abs_tol=1e-4)
    assert math.isclose(dimensions[1], 34.741706848, abs_tol=1e-4)


def check_invalid_input():
    with tempfile.TemporaryDirectory(prefix="io-scene-max-smoke-") as directory:
        path = Path(directory, "invalid.max")
        path.write_bytes(b"not a MAX file")
        count = len(bpy.data.objects)
        assert bpy.ops.import_scene.max(filepath=str(path), use_collection=True) == {'CANCELLED'}
        assert len(bpy.data.objects) == count
        assert bpy.data.collections.get("invalid") is None
        assert any("Not a MAX compound file" in report.as_string() for report in bpy.data.texts)


def check_object_offset():
    half_turn = math.sqrt(0.5)
    chunks = {
        0x096A: SimpleNamespace(data=(5.0, 2.0, 0.0)),
        0x096B: SimpleNamespace(data=(0.0, 0.0, half_turn, half_turn)),
        0x096C: SimpleNamespace(data=(2.0, 3.0, 1.0)),
    }
    offset = import_max.object_offset(SimpleNamespace(get_first=chunks.get))
    assert (offset @ Vector((1, 0, 0)) - Vector((5, -1, 0))).length < 1e-5


def check_static_affine():
    collection = bpy.context.collection
    parent = bpy.data.objects.new("Affine test parent", None)
    child = bpy.data.objects.new("Affine test child", None)
    root = bpy.data.objects.new("Affine test root", None)
    for obj in (parent, child, root):
        collection.objects.link(obj)
    parent.location = (1, 2, 3)
    child.parent = parent
    matrix = Matrix(((1, 0.5, 0, -2), (0, 2, 0, 3), (0, 0, 1, 0), (0, 0, 0, 1)))
    assert import_max.apply_node_matrix(child, matrix, collection)
    assert import_max.apply_node_matrix(root, matrix, collection)
    bpy.context.view_layer.update()
    for actual, expected in ((child.matrix_world, parent.matrix_world @ matrix), (root.matrix_world, matrix)):
        assert all(abs(a - b) < 1e-5 for lhs, rhs in zip(actual, expected) for a, b in zip(lhs, rhs))
    assert root.parent.get("max_transform_carrier")
    bpy.data.batch_remove(ids=(parent, child, root, root.parent))


def check_incomplete_import_rollback():
    view_layer = bpy.context.view_layer
    previous = bpy.data.objects["Cube"]
    bpy.ops.object.select_all(action='DESELECT')
    previous.select_set(True)
    view_layer.objects.active = previous
    active_collection = view_layer.active_layer_collection

    def mock_read(context, filename, *_args):
        if Path(filename).name == "broken.max":
            bpy.ops.mesh.primitive_cube_add()
            cube = context.object
            cube.name = cube.data.name = "Incomplete MAX mesh"
            cube.data.materials.append(bpy.data.materials.new("Incomplete MAX material"))
            raise ValueError("failed after creating Blender data")
        assert view_layer.active_layer_collection.collection.name == "working"
        obj = bpy.data.objects.new("Complete MAX object", None)
        view_layer.active_layer_collection.collection.objects.link(obj)
        return 1

    with patch.object(import_max, "read", side_effect=mock_read):
        result = bpy.ops.import_scene.max(
            files=[{"name": "broken.max"}, {"name": "working.max"}], use_collection=True,
        )
    assert result == {'FINISHED'}
    assert bpy.data.objects.get("Incomplete MAX mesh") is None
    assert bpy.data.meshes.get("Incomplete MAX mesh") is None
    assert bpy.data.materials.get("Incomplete MAX material") is None
    assert bpy.data.collections.get("broken") is None
    assert bpy.data.objects.get("Complete MAX object") is not None
    assert previous.select_get() and view_layer.objects.active == previous
    assert view_layer.active_layer_collection == active_collection
    assert any("failed after creating Blender data" in report.as_string() for report in bpy.data.texts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studio", type=Path)
    parser.add_argument("--presets", type=Path)
    parser.add_argument("--legacy-plane", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else ())
    source.register()
    check_object_offset()
    check_static_affine()
    if args.studio:
        check_studio(args.studio)
    if args.presets:
        check_curves_and_cameras(args.presets)
    if args.legacy_plane:
        check_legacy_plane(args.legacy_plane)
    check_invalid_input()
    check_incomplete_import_rollback()
    print("MAX import smoke checks passed")
