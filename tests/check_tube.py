"""Verify native Tube topology in a background Blender process."""

import math
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source import import_max
from source.extra_primitives import create_tube


def check_tube(inner, outer, height, vertices, faces):
    # Use the saved PB2 record layout and the normal Blender mesh builder.
    values = (inner, outer, height, 12, 2, 3, 1, 0, 0, 0, 1)
    block = SimpleNamespace(children=[
        SimpleNamespace(types=0x100E, data=struct.pack("<H5x" + ("f" if i < 3 else "i"), i, value))
        for i, value in enumerate(values)
    ])
    source = SimpleNamespace(get_first=lambda typ: SimpleNamespace(data=[0]) if typ == 0x2034 else None)
    with patch.object(import_max, "get_node", return_value=block):
        objects = create_tube(bpy.context, ("tube.max", {"UV"}, False), None, source, None)
    assert len(objects) == 1
    mesh = objects[0].data
    assert (len(mesh.vertices), len(mesh.polygons)) == (vertices, faces)
    assert all(face.area > 0 for face in mesh.polygons)
    assert len(mesh.uv_layers) == 1 and len(mesh.uv_layers[0].uv) == len(mesh.loops)
    coords = [v.co for v in mesh.vertices]
    assert len({tuple(v) for v in coords}) == vertices
    radii = [math.hypot(v.x, v.y) for v in coords]
    assert math.isclose(min(radii), inner, abs_tol=1e-6)
    assert math.isclose(max(radii), outer, abs_tol=1e-6)
    assert (min(v.z for v in coords), max(v.z for v in coords)) == (min(0, height), max(0, height))
    for face in mesh.polygons:
        if height == 0 or face.center.z == max(0, height):
            assert face.normal.z > 0.99
        elif face.center.z == min(0, height):
            assert face.normal.z < -0.99


check_tube(1, 3, 6, 120, 120)
check_tube(1, 3, 0, 36, 24)
check_tube(0, 3, 0, 25, 24)
check_tube(0, 3, -6, 74, 84)
check_tube(3, 3, 6, 48, 36)
print("Tube radius, height, caps, normals, UVs and topology passed")
