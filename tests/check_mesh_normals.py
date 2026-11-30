"""Run with Blender in background mode, using --python-exit-code 1."""

from pathlib import Path
import struct
import sys

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source.import_max import EDIT_POLY
from source.mesh_normals import apply_saved_normals


class Chunk:
    def __init__(self, types, data=b"", children=()):
        self.types = types
        self.data = data
        self.children = children

    def get_first(self, kind):
        return next((child for child in self.children if child.types == kind), None)


def field(kind, value):
    return Chunk(kind, struct.pack("<I", value))


def face(index, ids):
    values = Chunk(0x0200, struct.pack("<I3i", 3, *ids))
    return field(0x0124, index), Chunk(0x0128, children=(values,))


mesh = bpy.data.meshes.new("Saved normals")
mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (2, 0, 0), (3, 0, 0), (2, 1, 0)],
                 [], [(0, 1, 2), (3, 4, 5)])
for polygon in mesh.polygons:
    polygon.use_smooth = True
mesh["_max_import_face_map"] = [3, 0, 2]
vectors = Chunk(0x0110, struct.pack("<I6f", 2, 0, 1, 1, 1, 0, 1))
# The saved bit array is word-padded. Only the first saved vector is explicit.
mask = Chunk(0x0114, children=(Chunk(0x2700, struct.pack("<IQ", 2, 1)),))
spec = Chunk(0x0300, children=(field(0x0130, 1), vectors, mask, field(0x0120, 3),
                                *face(0, (0, 1, 1)), *face(1, (-2, -2, -2)), *face(2, (1, 0, 1))))
base = Chunk(EDIT_POLY, children=(Chunk(0x08FE, children=(spec,)),))
ok, note = apply_saved_normals(mesh, base, base, Matrix.Diagonal((2.0, 1.0, 0.5, 1.0)))
assert ok and note is None and mesh.has_custom_normals, note
assert "_max_import_face_map" not in mesh
expected = Vector((0, 1, 2)).normalized()
for index, normal in enumerate(mesh.corner_normals):
    target = expected if index in {0, 4} else Vector((0, 0, 1))
    assert normal.vector.dot(target) > 0.9999, (index, normal.vector, target)
print("Saved normals: aligned explicit mask, filtered-face mapping and inverse transpose passed")
