# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with: blender -b --factory-startup --python-exit-code 1 --python tests/check_camera.py."""

import argparse
from math import isclose, pi, tan
from pathlib import Path
from struct import pack
import sys
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import source
from source import import_max, scene_objects


class Chunk:
    def __init__(self, tag, data=None, children=()):
        self.types = tag
        self.data = data
        self.children = children

    def get_first(self, tag):
        return next((child for child in self.children if child.types == tag), None)


def camera_parameter(index, value):
    return Chunk(2, children=(Chunk(3, pack('<I', index)), Chunk(0x100, pack('<f', value))))


def check_camera_parameters():
    parameter_block = Chunk(8, children=tuple(
        camera_parameter(index, value) for index, value in enumerate((pi / 4, 20, 1, 1000))
    ))
    with patch.object(import_max, 'get_super_id', return_value=8), patch.object(
        scene_objects, '_references', return_value={0: parameter_block}
    ):
        for uid, distance in ((0x1001, None), (0x1002, 45)):
            data = bpy.data.cameras.new('Camera test')
            data.sensor_fit = 'HORIZONTAL'
            obj = bpy.data.objects.new('Camera test', data)
            flags = (Chunk(0x2686, b''), Chunk(0x268C, b''))
            scene_objects.finalize_camera(obj, Chunk(uid, children=flags), distance, 2)
            assert data.type == 'ORTHO'
            assert isclose(data.ortho_scale, 2 * (distance or 40) * tan(pi / 8), rel_tol=1e-6)
            assert isclose(data.clip_start, 2) and isclose(data.clip_end, 2000)
            bpy.data.objects.remove(obj)
            bpy.data.cameras.remove(data)


def check_native_camera(path):
    assert path.is_file(), path
    assert bpy.ops.import_scene.max(filepath=str(path)) == {'FINISHED'}
    camera = bpy.data.objects['Camera01'].data
    assert camera.type == 'ORTHO'
    # The installed earth_Canons scene uses FOV 1.8906223774 rad and distance 160.
    assert isclose(camera.ortho_scale, 320 * tan(1.8906223774 / 2), rel_tol=1e-6)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--native', type=Path, help='Optional path to earth_Canons.max')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    check_camera_parameters()
    if args.native:
        source.register()
        check_native_camera(args.native)
    print('Camera projection and clipping checks passed')
