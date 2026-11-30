# SPDX-License-Identifier: GPL-2.0-or-later
"""Check photometric light decoding and optional native Studio rectangle lights."""

from math import isclose, radians
from pathlib import Path
from struct import pack
import sys
from types import SimpleNamespace
from unittest.mock import patch

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import source
from source import scene_objects


def block(*records):
    children = []
    for index, kind, fmt, *value in records:
        raw = pack('<HI', index, kind) + bytes(9) + pack(fmt, *value)
        children.append(SimpleNamespace(types=0x100E, data=raw))
    return SimpleNamespace(children=children)


def check_synthetic():
    general = block((1, 1, '<i', 1), (2, 4, '<i', 0), (4, 2, '<3f', 1, 0.5, 0.25),
                    (5, 2, '<3f', 0.5, 1, 1), (6, 0, '<f', 30), (14, 1, '<i', 1))
    cone = block((0, 0, '<f', 15), (1, 0, '<f', 30))
    with patch.object(scene_objects, '_references', return_value={0: general, 2: cone}):
        light, _ = scene_objects._photometric_light('Photometric point', None, 'POINT')
    assert light.type == 'SPOT' and light.energy == 0
    assert tuple(light.color) == (0.5, 0.5, 0.25)
    assert isclose(light.spot_size, radians(30), rel_tol=1e-6)
    assert isclose(light.spot_blend, 0.5)
    assert light['max_intensity_unit'] == 'CANDELAS' and light['max_intensity'] == 30

    with patch.object(scene_objects, '_references', return_value={
        0: block((1, 1, '<i', 3)), 5: block((13, 7, '<f', 4)),
    }):
        disk, note = scene_objects._photometric_light('Photometric disc', None, 'DISK')
    assert disk.shape == 'DISK' and disk.size == 8 and 'IES' in note


def check_studio(path):
    source.register()
    assert bpy.ops.import_scene.max(filepath=str(path)) == {'FINISHED'}
    sizes = {'002': (1066.80005, 577.84998), '003': (1679.56995, 577.84998),
             'Top': (3638.04004, 671.0)}
    # Reference sizes independently measured from the four local corner
    # vectors in each light's mesh-outline chunk 0x0858.
    for suffix, (width, length) in sizes.items():
        light = bpy.data.objects[f'Template PhotometricLight{suffix}'].data
        assert light.type == 'AREA' and light.shape == 'RECTANGLE'
        assert isclose(light.size, width, abs_tol=1e-4)
        assert isclose(light.size_y, length, abs_tol=1e-4)
        assert light['max_temperature_kelvin'] == 6500 and light.use_shadow
        if hasattr(light, 'use_temperature'):
            assert light.use_temperature and light.temperature == 6500
        assert light['max_intensity_unit'] == 'CANDELAS' and light['max_intensity'] == 1500


if __name__ == '__main__':
    check_synthetic()
    if '--' in sys.argv:
        check_studio(Path(sys.argv[sys.argv.index('--') + 1]))
    print('Photometric light checks passed')
