# Autodesk MAX Importer (.max)


---  


**Category**  
&nbsp;&nbsp; Import-Export  

**Menu**  
&nbsp;&nbsp; `File --> Import/Export --> Autodesk MAX (.max)`  

**Version**  
&nbsp;&nbsp; 1.9.5 (local direct-import build)

**Authors**  
&nbsp;&nbsp; Sebastian Schrand, Jens M. Plonka, Philippe Lagadec,  

**Maintainer**  
&nbsp;&nbsp; Sebastian Sille (NRGSille)  

---  

This add-on is used as [Blender](https://www.blender.org) extension and is hosted on the [Blender Extensions Platform](https://extensions.blender.org/add-ons/io-scene-max).  
It was written and is maintained by [NRG Sille](https://github.com/nrgsille76) with code used from FreeCAD [Importer3D](https://github.com/jmplonka/Importer3D) and the [olefile](https://github.com/decalage2/olefile) parser. 
Bug reports can be reported and will be tracked on the [Issue page](https://github.com/nrgsille76/io_scene_max/issues) on this website. 
<br>


From the repository root, build the extension with Blender's factory startup settings:
* `blender --background --factory-startup -c extension build --source-dir=./source`

---

For more information about Blender extensions refer to the [documentation](https://extensions.blender.org/about).

## Direct import of common assets

In Blender, choose **File → Import → Autodesk MAX (.max)**. The importer reads the data saved in the file and loads
external images from disk. Blender is the only application required at import time.

| Asset | Imported data |
| --- | --- |
| Meshes | Editable Mesh and Editable Poly topology, including saved polygon edges, UVW, vertex color, alpha and illumination, smoothing groups, per-face material IDs and explicit corner normals. Geometry from another class can also be recovered when it stores the same complete mesh layout directly. |
| Primitives | Supported parameter blocks for boxes, planes, spheres, cones, cylinders, tori, capsules, tubes and geospheres. Generated topology and UV coordinates can differ from the original primitive. |
| Scene organization | Parent links by source node, object offsets, group heads, layers as collections, compatible instances and static affine transforms. |
| Curves and scene objects | Saved Bézier splines, basic shape parameters, text outlines and editable TextPlus characters. Standard perspective and orthographic cameras, Physical Camera lens settings, standard lights, supported photometric lights and look-at targets. |
| Materials | Basic Principled values and maps from recognized layouts, including standard Bitmap tiling, explicit UV channel selection and UDIM paths. File asset tables retain Unicode paths. Missing or ambiguous images and unsupported material slots are reported. |
| Rig and animation | Generic Bone objects, recognized Skin records, supported PRS tracks and ordinary Morpher channels as editable shape keys. Imported tracks can use linear interpolation. |

The importer uses the saved base mesh for recognized modifier stacks when available. Results can differ from the final
Max viewport shape. The **MAX Import Report** text datablock lists skipped types, fallbacks and missing resources.
Vertex alpha is available as the `max_vertex_alpha` face-corner attribute and in the alpha component of an imported
`Color` layer. Vertex lighting uses `Illumination`. Nonzero UVW depth uses a companion attribute such as `UVMap_W`.
Mapping channels beyond Blender's native UV layer limit use named three-component face-corner attributes.

Known limits include unknown binary layouts, animated shear, progressive morph targets, font layout, advanced optics
and renderer-specific shading. Photometric lights retain saved units and values as properties. Blender light power is
approximate. Particle Flow, Biped solvers, and procedural objects such as Loft and Teapot can lack a finished mesh in
the file. The import report identifies skipped objects and approximations.

Run the integration smoke checks inside an isolated Blender session. Fixture arguments are optional and point to a local
Studio template file or presets directory. Fixture files are supplied separately from the extension.

```sh
blender --background --factory-startup --python-exit-code 1 --python tests/smoke_import.py -- --studio "/path/to/Studio.template/scene.max" --presets "/path/to/presets"
```

Run the corpus audit with one or more fixture files or directories.

```sh
blender --background --factory-startup --python-exit-code 1 --python tests/audit_corpus.py -- --all-skipped "/path/to/fixtures"
```

### Verification of the 1.9.5 local build

Blender 5.2 LTS and 5.3 each imported the same 119 real MAX files. Each run produced scene objects in 117 files
and recorded zero file or object import exceptions. Two Particle Flow presets, `air_Fire Flies.max` and
`air_Magic Dust.max`, produced no supported objects. Some files that did import also contained skipped objects.
Both Blender versions installed the built extension in a temporary profile and imported 87 objects from the Studio template.

| Fixture | Values checked in Blender |
| --- | --- |
| `Arm-skinned.max` | Four bones in a chain, three vertex groups, weights on all 154 mesh vertices. |
| `morph-completed.max` | Nine morph channels on 6,292 vertices, with saved expression weights at selected animation times. |
| `earth_Man Turn To Sand.max` | All 14,428 face-corner alpha values matched the source, including values above one. |
| Studio template | Shared wheel geometry, a 40 mm lens on a 36 mm sensor, three rectangular photometric lights with their stored dimensions, and glass transmission and IOR. |
| `air_Bubble Pin Burst.max` | Geosphere restored at its stored radius with 162 vertices, 320 triangular faces, smooth shading and UVs. |

Synthetic cases cover data layouts absent from the corpus, including the standard mesh fallback for an unknown geometry
class and a tube with zero height. These checks verify selected values and object structure. Renderer appearance and
undocumented third-party formats have separate compatibility limits.
