# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the standard mesh fallback using an otherwise unknown geometry class."""
from pathlib import Path
import struct
import sys
from unittest.mock import patch

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source import import_max


class Chunk:
    def __init__(self, kind, data=b"", children=()):
        self.types, self.data, self.children = kind, data, children

    def get_first(self, kind):
        return next((child for child in self.children if child.types == kind), None)


def field(kind, fmt, *values):
    return Chunk(kind, struct.pack("<" + fmt, *values))


def geometry(poly):
    vertices = (0, 0, 0, 1, 0, 0, 0, 1, 0)
    if poly:
        positions = field(0x0100, "II3fI3fI3f", 3, 0, *vertices[:3], 0, *vertices[3:6], 0, *vertices[6:])
        faces = field(0x011A, "5I2HI", 1, 3, 0, 1, 2, 0x18, 7, 1)
        maps = (field(0x0124, "i", 1), field(0x0128, "I9f", 3, *vertices), field(0x012B, "4I", 3, 0, 1, 2))
        corners = field(0x0200, "I3i", 3, 0, 0, 0)
    else:
        positions = field(0x0914, "I9f", 3, *vertices)
        faces = field(0x0912, "6I", 1, 0, 1, 2, 1, 7 << 16)
        maps = (field(0x0916, "I9f", 3, *vertices), field(0x0918, "4I", 1, 0, 1, 2))
        corners = field(0x0200, "3i", 0, 0, 0)
    normals = Chunk(0x0300 if poly else 0x23A0, children=(
        field(0x0130, "I", 1), field(0x0100, "I", 3), field(0x0110, "I3f", 1, 1, 0, 1),
        field(0x0120, "I", 1), field(0x0124, "I", 0), Chunk(0x0128, children=(corners,)),
    ))
    return Chunk(0x08FE, children=(positions, faces, *maps, normals))


def check(poly):
    geo = geometry(poly)
    source = Chunk(0xC0DE, children=(geo,))
    node = Chunk(1, children=(Chunk(0x0962, "Stored mesh"),))
    settings = ("test.max", {"UV"}, False)
    instances = {}
    def create():
        return import_max.create_object(bpy.context, settings, node, source, None, True,
                                        instances, lambda *_: None)
    with patch.object(import_max, "get_super_id", return_value=0x10):
        first, = create()
        second, = create()
        assert second.data == first.data
        assert "standard saved mesh" in first["max_import_note"]
        mesh = first.data
        assert len(mesh.vertices) == 3 and len(mesh.polygons) == 1
        assert mesh.attributes["max_material_id"].data[0].value == 7
        assert mesh.uv_layers["UVMap"].uv[1].vector.x == 1
        assert mesh.has_custom_normals
        target = Vector((1, 0, 1)).normalized()
        assert all(corner.vector.dot(target) > .9999 for corner in mesh.corner_normals)
        # Both records must form a complete, top-level mesh on the geometry object.
        source.children = (Chunk(1, children=(geo,)),)
        assert create() == []
        source.children = (geo,)
        geo.children[0].data += b"x"
        assert create() == []
    source.children = (geometry(poly),)
    with patch.object(import_max, "get_super_id", return_value=0x50):
        assert create() == []


check(False)
check(True)
print("Saved mesh fallback passed: triangle, polygon, maps, normals, instances, rejected helper and malformed data")
