# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender background regression checks. Pass --native PATH after -- to include the Bubble Pin Burst preset."""

import argparse
import math
from pathlib import Path
import struct
import sys
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import source
from source import geosphere, import_max


class Chunk:
    def __init__(self, kind, data=None, children=()):
        self.types, self.data, self.children = kind, data, children

    def get_first(self, kind):
        return next((c for c in self.children if c.types == kind), None)


def create(base, segments, hemisphere=0, pivot=0, mapping=1, smooth=1, options=None, missing=None):
    values = (2.0, segments, base, hemisphere, smooth, pivot, mapping)
    records = [Chunk(0x100E, struct.pack('<H13x', i) + struct.pack('<i' if i else '<f', value))
               for i, value in enumerate(values) if i != missing]
    node = Chunk(1, children=[Chunk(0x0962, "GeoSphere test")])
    opts = {'UV', 'PRIMITIVE'} if options is None else options
    with patch.object(import_max, "get_references", return_value=[Chunk(8, children=records)]), \
            patch.object(import_max, "get_guid", return_value=geosphere.GEOSPHERE):
        return import_max.create_mesh(bpy.context, ("test.max", opts, False), node, Chunk(0), None, None)[0]


def check_synthetic():
    for base, faces in enumerate((4, 8, 20)):
        for segments in (1, 3, 4):
            obj, = create(base, segments)
            mesh = obj.data
            assert len(mesh.polygons) == faces * segments**2
            assert len(mesh.vertices) - len(mesh.edges) + len(mesh.polygons) == 2
            assert all(math.isclose(v.co.length, 2.0, abs_tol=1e-5) for v in mesh.vertices)
            assert all(p.use_smooth and p.normal.dot(p.center) > 0 for p in mesh.polygons)
            assert mesh.uv_layers.active
        full, = create(base, 3, pivot=1, smooth=0, mapping=0)
        assert abs(min(v.co.z for v in full.data.vertices)) < 1e-5
        assert not full.data.uv_layers and not any(p.use_smooth for p in full.data.polygons)
        hemi, = create(base, 3, hemisphere=1, pivot=1)
        mesh = hemi.data
        assert len(mesh.vertices) - len(mesh.edges) + len(mesh.polygons) == 2
        assert math.isclose(max(v.co.z for v in mesh.vertices), 2.0, abs_tol=1e-5)
        assert abs(min(v.co.z for v in mesh.vertices)) < 1e-5
        cap, = [p for p in mesh.polygons if not p.use_smooth]
        assert math.isclose(cap.normal.z, -1, abs_tol=1e-5)
    obj, = create(2, 2, options={'PRIMITIVE'})
    assert not obj.data.uv_layers
    for shapes in (create(2, 2, options={'UV'}), create(3, 2), create(1, 201), create(2, 2, missing=0)):
        assert not shapes


def check_native(path):
    assert path.is_file(), path
    source.register()
    assert bpy.ops.import_scene.max(filepath=str(path)) == {'FINISHED'}
    mesh = bpy.data.objects["GeoSphere01"].data
    assert len(mesh.vertices) == 162 and len(mesh.polygons) == 320
    assert all(math.isclose(v.co.length, 5.6903667, abs_tol=1e-4) for v in mesh.vertices)
    assert mesh.uv_layers.active and all(p.use_smooth for p in mesh.polygons)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument('--native', type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    check_synthetic()
    if args.native:
        check_native(args.native)
    print("GeoSphere parameter, topology, hemisphere, pivot, smoothing and UV checks passed")
