# SPDX-License-Identifier: GPL-2.0-or-later
"""Material checks executed inside an isolated Blender process."""

import argparse
from math import isclose
from pathlib import Path
from struct import pack
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bpy
from bpy_extras.node_shader_utils import PrincipledBSDFWrapper

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source import import_max


def check_asset_paths():
    def field(value):
        raw = value.encode('utf-16-le')
        return pack('<I', len(raw) // 2) + raw + b'\0\0'

    with TemporaryDirectory(prefix='max-asset-paths-') as directory:
        root = Path(directory)
        relative = '图片/明暗🌙.png'
        paths = (root / relative, root / 'resolved.png')
        paths[0].parent.mkdir()
        for path in paths:
            path.touch()
        keys = (bytes(range(16)), bytes(range(12, 24)) + bytes(range(12, 16)))
        record = field('Bitmap') + field(relative)
        backup = field(str(paths[1]))
        assert import_max.read_asset_paths(keys[0] + record, 2, root) == {keys[0]: relative}
        records = keys[0] + record + backup + keys[1] + field('Bitmap') + field('missing.png') + backup
        table = import_max.read_asset_paths(records, 3, root)
        assert table == {keys[0]: relative, keys[1]: str(paths[1])}
        previous = import_max.META_DATA
        try:
            import_max.META_DATA = table
            assert import_max.get_metadata(keys[0]) == relative
            assert import_max.get_metadata(keys[1]) == str(paths[1])
            assert import_max.get_metadata(keys[0][-4:]) is None
            assert import_max.get_metadata(keys[0][:4]) == relative
        finally:
            import_max.META_DATA = previous
        try:
            import_max.read_asset_paths(records[:-2], 3, root)
        except ValueError:
            pass
        else:
            raise AssertionError("Truncated asset path table accepted")


def check_image_colorspace():
    with TemporaryDirectory(prefix="io-scene-max-material-") as directory:
        bitmap = Path(directory, "shared.png")
        maxfile = bitmap.with_suffix(".max")
        fixture = bpy.data.images.new("Fixture", 2, 2)
        fixture.filepath_raw = str(bitmap)
        fixture.file_format = "PNG"
        fixture.save()
        bpy.data.images.remove(fixture)

        def shader_for(property_name):
            values = import_max.Material()
            values.set(property_name, bitmap.name)
            material = bpy.data.materials.new(property_name)
            shader = PrincipledBSDFWrapper(material, is_readonly=False)
            notes = []
            import_max.apply_material(shader, values, maxfile, False, notes)
            assert not notes, notes
            return shader

        # The source image must keep its colorspace when a data slot loads it first.
        roughness = shader_for("shinmap").roughness_texture.image
        color = shader_for("bitmap").base_color_texture.image
        second_roughness = shader_for("shinmap").roughness_texture.image
        assert roughness != color and roughness == second_roughness
        assert roughness.colorspace_settings.is_data
        assert color.colorspace_settings.name == "sRGB"
    import_max.reset_material_import()


def check_bitmap_channels():
    class Chunk:
        def __init__(self, kind, data=b"", children=()):
            self.types, self.data, self.children = kind, data, children

        def get_first(self, kind):
            return next((c for c in self.children if c.types == kind), None)

    def descriptor(channel, scale):
        params = Chunk(8, children=[Chunk(5, b'\x06\x00')] + [
            Chunk(2, children=(Chunk(3, pack('<I', index)), Chunk(0x0100, pack('<f', value))))
            for index, value in enumerate(scale, 2)
        ])
        uv = Chunk(0, children=[Chunk(0x900B, pack('<I', channel))] if channel else [])
        with patch.object(import_max, 'get_super_id', return_value=0x0C20), \
                patch.object(import_max, 'get_references', return_value=[params]):
            return import_max.bitmap_texture('texture.png', Chunk(0x0240), uv)

    with TemporaryDirectory(prefix='max-map-channels-') as directory:
        bitmap = Path(directory, 'texture.png')
        image = bpy.data.images.new('Channels fixture', 1, 1, alpha=True)
        image.filepath_raw = str(bitmap)
        image.file_format = 'PNG'
        image.save()
        bpy.data.images.remove(image)

        def shader_for(color_source, opacity_source):
            values = import_max.Material()
            values.set('bitmap', color_source)
            values.set('transmap', opacity_source)
            values.set('normalmap', color_source)
            shader = PrincipledBSDFWrapper(bpy.data.materials.new('UV channels'), is_readonly=False)
            notes = []
            import_max.apply_material(shader, values, bitmap.with_suffix('.max'), False, notes)
            assert not notes, notes
            return shader

        color, opacity = descriptor(2, (2.5, 1.5)), descriptor(9, (2.5, 1.5))
        shader = shader_for(color, opacity)
        base_node = shader.base_color_texture.node_image
        alpha = shader.node_principled_bsdf.inputs['Alpha'].links[0]
        assert alpha.from_socket.name == 'Alpha' and alpha.from_node != base_node
        assert shader.node_normalmap.uv_map == 'UVMap_2'
        for image_node, name in ((base_node, 'UVMap_2'), (alpha.from_node, 'UVMap_9')):
            mapping = image_node.inputs['Vector'].links[0].from_node
            link = mapping.inputs['Vector'].links[0]
            assert tuple(mapping.inputs['Scale'].default_value) == (2.5, 1.5, 1)
            assert link.from_socket.name == 'Vector' and link.from_node.attribute_name == name
        assert len([n for n in shader.material.node_tree.nodes if n.type == 'ATTRIBUTE']) == 2
        implicit = descriptor(None, (1, 1))
        shader = shader_for(implicit, descriptor(1, (1, 1)))
        base_node = shader.base_color_texture.node_image
        assert not base_node.inputs['Vector'].is_linked
        alpha = shader.node_principled_bsdf.inputs['Alpha'].links[0]
        assert alpha.from_node == base_node and alpha.from_socket.name == 'Alpha'
    import_max.reset_material_import()


def check_studio_physical_materials(path):
    expected = {
        # Metallic, transmission, IOR, roughness and specular IOR level.
        "Car Paint": (1.0, 0.0, 1.52, 0.4, 0.5),
        "Solid Glass": (0.0, 1.0, 1.5, 0.0, 0.5),
        "Template - 01 - Wall": (0.0, 0.0, 1.4, 0.649519, 0.25),
    }
    filename = str(path)
    with import_max.ImportMaxFile(filename) as maxfile:
        import_max.read_directory(maxfile, filename)
        import_max.read_class_directory(maxfile, filename)
        import_max.META_DATA = import_max.read_meta_data(maxfile, filename)
        assert any('Concrete.Precast Structural Concrete.Smooth.jpg' in path
                   for path in import_max.META_DATA.values())
        import_max.SCENE_LIST = import_max.read_chunks(maxfile, "Scene", import_max.SceneChunk)
        bitmaps = [import_max.get_bitmap(node) for node in import_max.SCENE_LIST[0].children
                   if import_max.get_guid(node) == 0x240]
        assert any(bitmap and bitmap.path.endswith('Concrete.Precast Structural Concrete.Smooth.jpg')
                   for bitmap in bitmaps)
        tested = set()
        for node in import_max.SCENE_LIST[0].children:
            if import_max.get_guid(node) != import_max.PHYS_MTL:
                continue
            _, name = import_max.parse_material(node)
            if name not in expected:
                continue
            material = import_max.create_imported_material(filename, False, node)
            shader = PrincipledBSDFWrapper(material)
            actual = (shader.metallic, shader.transmission, shader.ior, shader.roughness, shader.specular)
            assert all(isclose(a, b, abs_tol=1e-4) for a, b in zip(actual, expected[name])), (name, actual)
            assert shader.alpha == 1.0 and shader.emission_strength == 0.0
            tested.add(name)
        assert tested == expected.keys(), tested


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studio", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else ())
    check_asset_paths()
    check_image_colorspace()
    check_bitmap_channels()
    if args.studio:
        check_studio_physical_materials(args.studio)
    print("MAX material checks passed")
