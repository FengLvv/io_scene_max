# Run with: blender --background --factory-startup --python-exit-code 1 --python tests/check_rig.py
import bpy
from math import sqrt
from mathutils import Matrix, Vector
from struct import pack
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source import rig

class Chunk:
    def __init__(self, types, data=None, children=(), refs=(), name="", superclass=0):
        self.types = types
        self.data = data
        self.children = list(children)
        self.refs = list(refs)
        self.name = name
        self.superclass = superclass
        self.parent = None
        self.prs = self.mesh = None
    def get_first(self, tag):
        return next((item for item in self.children if item.types == tag), None)

def leaf(tag, fmt, *values):
    return Chunk(tag, pack(fmt, *values))

def bind_matrix(tag, x):
    return Chunk(tag, children=(leaf(0x03E8, "<12f", 1, 0, 0, 0, 1, 0, 0, 0, 1, x, 0, 0),))

def guid(node):
    return node.types if node else None

def refs(node):
    return node.refs if node else []

def prs(origin, end):
    key = Chunk(0x2513, pack("<iI3f", 0, 0, *origin) + pack("<iI3f", 4800, 0, *end))
    return Chunk(rig.PRS, refs=(Chunk(0x2002, children=(key,)), None, None))

rotation_controller = Chunk(0x2003, children=(leaf(0x2504, "<4f", 0, 0, sqrt(0.5), sqrt(0.5)),))
scale_controller = Chunk(0x2004, children=(leaf(0x2505, "<7f", 2, 3, 1, 0, 0, 0, 1),))
rotated = Chunk(rig.PRS, refs=(None, rotation_controller, scale_controller))
matrix = rig.read_prs_matrix(rotated, guid, refs, lambda _: Matrix.Identity(4))
assert (matrix @ Vector((1, 0, 0)) - Vector((0, -3, 0))).length < 1e-5

bpy.ops.wm.read_factory_settings(use_empty=True)
context = bpy.context
collection = context.view_layer.active_layer_collection.collection
base = Chunk(1, name="ParentBone")
base.mesh = Chunk(rig.BONE)
base.prs = prs((0, 0, 0), (3, 0, 0))
child = Chunk(1, name="ChildBone")
child.mesh = Chunk(rig.BONE)
child.prs = Chunk(0x717F99A40E6F5815, refs=(None, prs((1, 0, 0), (1, 1, 0))))
child.parent = base
obj = Chunk(1, name="Skinned")
records = []
for index in (0, 1, 1):
    records.append(pack("<iIif36x", 1, 2, index, 1.))
bone_table = pack("<iBBiii", 0, 0, 0, 0, 0, 0) + pack("<iBBiii", 0, 0, 0, 1, 0, 0)
modifier = Chunk(rig.SKIN, refs=(base, child), superclass=0x810,
                 children=(leaf(0x0020, "<I", 2), Chunk(0x0030, bone_table),
                           bind_matrix(0x0025, 1), bind_matrix(0x0025, -1),
                           bind_matrix(0x0480, -1), bind_matrix(0x0480, 1)))
skin_data = Chunk(0x2512, children=(bind_matrix(0x0010, 0), leaf(0x0040, "<I", 3),
                                    Chunk(0x0490, b"".join(records))))
obj.mesh = Chunk(0x2032, children=(Chunk(0x2500, children=(skin_data,)),),
                 refs=(modifier, Chunk(0x100)))
data = bpy.data.meshes.new("M")
data.from_pydata([(0, 0, 0), (1, 0, 0), (1, 0, 1)], [], [(0, 1, 2)])
mesh_obj = bpy.data.objects.new("Skinned", data)
collection.objects.link(mesh_obj)
face = Chunk(1, name="Face")
modifier = Chunk(
    rig.MORPHER,
    children=(Chunk(0x0200, children=(
        leaf(0x0101, "<I", 3), Chunk(0x0120, "Smile".encode("utf-16-le")),
        leaf(0x0130, "<4I2fI", 1, 1, 0, 0, 0.0, 100.0, 1),
        leaf(0x0160, "<9f", 0, 0.01, 0, 0, 0.01, 0, 0, 0.01, 0),
        leaf(0x0180, "<I", 0),
    )),),
)
face.mesh = Chunk(0x2032, refs=(modifier, Chunk(0x100)))
controller = Chunk(
    0x2001,
    children=(Chunk(0x2511, pack("<iIf", 0, 0, 0.0) + pack("<iIf", 4800, 0, 100.0)),),
)
param = Chunk(0, refs=(controller,))
face_obj = bpy.data.objects.new("Face", data.copy())
collection.objects.link(face_obj)
base_transform = Matrix.Identity(4)
child_transform = Matrix.Translation((1, 0, 0))
reports = []
imported = {base: [], child: [], obj: [mesh_obj], face: [face_obj]}
rig.import_rig_and_animation(context, ("synthetic", {"ARMATURE", "ANIMATION"}, False), imported, Matrix.Identity(4),
                            world_matrices={base: base_transform, child: child_transform, obj: Matrix.Identity(4)},
                            get_references=refs, get_guid=guid, get_super_id=lambda node: node.superclass if node else 0,
                            get_node_parent=lambda node: node.parent, get_node_name=lambda node: node.name,
                            get_matrix_mesh_material=lambda node: (node.prs, node.mesh, None, None),
                            create_matrix=lambda prs: Matrix.Identity(4), report=lambda node, note: reports.append(note),
                            get_reference=lambda node: {1: param} if node is modifier else {},
                            object_offset=lambda node: Matrix.Diagonal((1, 2, 1, 1)))
assert imported[base], reports
arm = imported[base][0]
assert mesh_obj.modifiers[0].object == arm, reports
assert arm.data.bones["ChildBone"].parent.name == "ParentBone"
assert abs(arm.data.bones["ParentBone"].head_local.x + 1.) < 1e-4
fps = context.scene.render.fps
context.scene.frame_set(0)
assert abs(arm.pose.bones["ParentBone"].head.x) < 1e-4
context.scene.frame_set(fps)
assert (arm.pose.bones["ChildBone"].head - (arm.pose.bones["ParentBone"].head + Vector((1, 1, 0)))).length < 1e-4
assert abs(arm.pose.bones["ParentBone"].head.x - 3.) < 1e-4
depsgraph = context.evaluated_depsgraph_get()
assert abs(mesh_obj.evaluated_get(depsgraph).data.vertices[0].co.x - 4.) < 1e-4
assert abs(mesh_obj.evaluated_get(depsgraph).data.vertices[1].co.y - 1.) < 1e-4
assert face_obj.data.shape_keys.key_blocks["Smile"].value == 1.0
assert abs(face_obj.evaluated_get(depsgraph).data.vertices[0].co.y - 2.0) < 1e-4
print("SYNTHETIC_BONE_SKIN_PRS_OK", reports)
