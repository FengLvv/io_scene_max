# Autodesk MAX Importer for Blender

[简体中文](README.zh-CN.md)

Import meshes, materials, cameras, lights and animation directly from a `.max` file. The extension reads the scene data saved by 3ds Max and loads referenced images from disk. Blender is the only application required for import.

This fork ships version **1.9.5**, based on upstream **1.9.4**. The extension manifest declares **Blender 4.2.0** as its minimum version. Import and installation have been tested on **Blender 5.2 LTS and 5.3**. [Extension manifest](source/blender_manifest.toml) · [Upstream repository](https://github.com/nrgsille76/io_scene_max)

## Install and import

1. From the root of this repository, run the following commands to build and validate the installable ZIP. Use the path to your Blender executable if `blender` is not on your PATH.

   ```sh
   blender --background --factory-startup -c extension build --source-dir=./source
   blender --background --factory-startup -c extension validate ./io_scene_max-1.9.5.zip
   ```

2. In Blender, open **Edit → Preferences → Get Extensions**. From the menu at the top right, choose **Install from Disk**, select `io_scene_max-1.9.5.zip` and enable the extension.
3. Choose **File → Import → Autodesk MAX (.max)** and select your scene. If Blender reports warnings, open the **Text Editor** and select **MAX Import Report** from the text datablock menu to see skipped objects, missing textures and approximations.

## Supported assets

| Asset | What Blender imports |
| --- | --- |
| Meshes | Editable Mesh and Editable Poly topology, saved polygon edges, UVW, vertex color, alpha and illumination, smoothing groups, per-face material IDs and explicit corner normals. Other geometry classes can be recovered when they store the same complete mesh layout directly. |
| Primitives | Boxes, planes, spheres, cones, cylinders, tori, capsules, tubes and geospheres from recognized parameter blocks. Reconstructed topology and UVs can differ from the original. |
| Scene organization | Parent links, object offsets, group heads, layers as collections, compatible instances that share mesh data, and static affine transforms. |
| Curves, cameras and lights | Saved Bézier splines, basic shapes, text outlines and editable TextPlus characters. Perspective and orthographic cameras, Physical Camera lens settings, standard and supported photometric lights, and look-at targets. |
| Materials and textures | Principled BSDF inputs and image maps from recognized layouts, including Bitmap tiling, explicit UV channels and UDIM paths. Asset tables preserve Unicode paths. The import report identifies missing or ambiguous images and unsupported material slots. |
| Rigs and animation | Generic bones, supported Skin weights and position, rotation and scale tracks. Ordinary Morpher channels become editable shape keys. Bezier and TCB position, rotation and scale keys follow their saved tangents and TCB parameters, including 3ds Max 3 Bezier layouts. Euler XYZ, Position XYZ and Morpher weight tracks use linear interpolation between saved values. |

Vertex alpha is stored per face corner in `max_vertex_alpha` and in the alpha component of the `Color` layer when present. Vertex illumination uses `Illumination`. Nonzero UVW depth is available in a companion attribute such as `UVMap_W`. Channels beyond Blender’s UV layer limit use named three-component face-corner attributes.

### Import limits

For recognized modifier stacks, Blender imports the saved base mesh when available. The result can differ from the final 3ds Max viewport. Particle Flow, Biped solvers and procedural objects such as Loft and Teapot may contain only the instructions for generating a result. A finished mesh must be stored in a recognized layout to recover that geometry directly.

Animated shear, progressive morph targets, font layout, advanced optics, renderer-specific shaders and undocumented binary layouts have limited support. Photometric lights retain their saved units and values as custom properties. Their power in Blender is approximate.

## Verification

Blender 5.2 LTS and 5.3 each processed the same **119 real MAX files**. On each version, **117 files** produced scene objects, with zero file or object import exceptions. The two remaining files were Particle Flow presets, `air_Fire Flies.max` and `air_Magic Dust.max`. Some imported scenes also contained unsupported objects. Both versions installed the extension ZIP in a temporary profile and imported **87 objects** from the Studio template.

| Fixture | Values checked in Blender |
| --- | --- |
| `Arm-skinned.max` | Four bones in a chain, three vertex groups and weights on all 154 mesh vertices. |
| `morph-completed.max` | Nine morph channels on 6,292 vertices, with expression weights checked at selected animation times. |
| `earth_Man Turn To Sand.max` | All 14,428 face-corner alpha values matched the source, including values above one. |
| Studio template | Shared wheel geometry, a 40 mm lens on a 36 mm sensor, three rectangular photometric lights with their stored dimensions, and glass transmission and index of refraction. |
| `air_Bubble Pin Burst.max` | A geosphere at its stored radius with 162 vertices, 320 triangles, smooth shading and UVs. |

Synthetic tests cover additional cases, including an unknown geometry class with a standard mesh layout and a tube with zero height. These checks cover object structure and selected values. Final rendered appearance depends on the Blender materials and lighting.

### Run the checks

Run the smoke test from the repository root.

```sh
blender --background --factory-startup --python-exit-code 1 --python tests/smoke_import.py
blender --background --factory-startup --python-exit-code 1 --python tests/check_key_curves.py
```

To check real scenes, supply your own Studio template and presets, or audit a directory of `.max` files. The fixture files are distributed separately.

```sh
blender --background --factory-startup --python-exit-code 1 --python tests/smoke_import.py -- --studio "/path/to/Studio.template/scene.max" --presets "/path/to/presets"
blender --background --factory-startup --python-exit-code 1 --python tests/audit_corpus.py -- --all-skipped "/path/to/fixtures"
```

## Credits and upstream

The upstream project credits Sebastian Schrand, Jens M. Plonka and Philippe Lagadec. Sebastian Sille (NRGSille) maintains the upstream extension, which incorporates code from FreeCAD Importer3D and olefile. [Importer3D](https://github.com/jmplonka/Importer3D) · [olefile](https://github.com/decalage2/olefile)

[Upstream extension on Blender Extensions](https://extensions.blender.org/add-ons/io-scene-max) · [Upstream issue tracker](https://github.com/nrgsille76/io_scene_max/issues) · [About Blender Extensions](https://extensions.blender.org/about) · [Repository license](LICENSE)
