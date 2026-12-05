"""Q-style low-poly farmhouse — Blender 5 headless build.

    blender -b --python build.py -- --out-dir /tmp/farmhouse

Outputs in --out-dir:
    model.glb            self-contained GLB for the web viewer
    farmhouse.blend      editable source file
    front.png side.png three-quarter.png back.png   preview renders
"""
from __future__ import annotations

import argparse
import math
import os
import sys

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
HERE = os.path.dirname(os.path.abspath(__file__))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--out-dir", default=HERE)
parser.add_argument("--quick", action="store_true", help="small, fast preview renders")
args = parser.parse_args(argv)
OUT = os.path.abspath(args.out_dir)
os.makedirs(OUT, exist_ok=True)

import bpy  # noqa: E402
import mathutils  # noqa: E402

# ── scene reset ─────────────────────────────────────────────────────────────

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"

# ── materials ───────────────────────────────────────────────────────────────


def new_mat(name, color, roughness=0.9, metallic=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        nodes.clear()
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        out = nodes.new("ShaderNodeOutputMaterial")
        links.new(bsdf.outputs[0], out.inputs[0])
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return mat


MAT = {
    "wall":      new_mat("Wall",      (0.90, 0.83, 0.69), 0.95),
    "wall_dark": new_mat("WallDark",  (0.72, 0.62, 0.48), 0.95),
    "roof":      new_mat("Roof",      (0.47, 0.15, 0.10), 0.88),
    "roof_dark": new_mat("RoofDark",  (0.32, 0.10, 0.07), 0.90),
    "trim":      new_mat("Trim",      (0.47, 0.33, 0.20), 0.85),
    "door":      new_mat("Door",      (0.33, 0.20, 0.11), 0.80),
    "glass":     new_mat("Glass",     (0.62, 0.80, 0.90), 0.10),
    "brick":     new_mat("Brick",     (0.55, 0.28, 0.21), 0.95),
    "brick_top": new_mat("BrickTop",  (0.22, 0.19, 0.17), 0.98),
    "wood":      new_mat("Wood",      (0.62, 0.44, 0.26), 0.92),
    "leaf":      new_mat("Leaf",      (0.22, 0.50, 0.20), 0.95),
    "leaf_dark": new_mat("LeafDark",  (0.13, 0.34, 0.14), 0.95),
    "grass":     new_mat("Grass",     (0.33, 0.50, 0.24), 1.00),
    "path":      new_mat("Path",      (0.62, 0.55, 0.42), 0.98),
    "smoke":     new_mat("Smoke",     (0.88, 0.89, 0.92), 1.00),
}


# ── primitive helpers ───────────────────────────────────────────────────────


def _finish(obj, name, mat):
    obj.name = name
    obj.data.name = name
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return obj


def box(name, loc, size, mat, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    return _finish(obj, name, mat)


def cyl(name, loc, size, mat, verts=12):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=0.5, depth=1.0, location=loc)
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return _finish(obj, name, mat)


def cone(name, loc, size, mat, verts=10):
    bpy.ops.mesh.primitive_cone_add(vertices=verts, radius1=0.5, radius2=0.0, depth=1.0, location=loc)
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return _finish(obj, name, mat)


def blob(name, loc, size, mat, subdiv=2, smooth=True):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=subdiv, radius=0.5, location=loc)
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if smooth:
        bpy.ops.object.shade_smooth()
    else:
        bpy.ops.object.shade_flat()
    return _finish(obj, name, mat)


def poly(name, verts, faces, mat):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.validate()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return _finish(obj, name, mat)


def slab(name, quad, thickness, mat):
    """Thicken a quad into a solid slab, centred on the surface."""
    obj = poly(name, quad, [(0, 1, 2, 3)], mat)
    mod = obj.modifiers.new("Solidify", "SOLIDIFY")
    mod.thickness = thickness
    mod.offset = 0.0
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=mod.name)
    return obj


# ── dimensions ──────────────────────────────────────────────────────────────

W, D = 4.0, 3.0          # wall footprint
H = 2.15                 # wall height
RIDGE = 1.10             # roof rise above wall top
OVER = 0.26              # eave overhang
half_w, half_d = W / 2, D / 2

# ── ground & path ───────────────────────────────────────────────────────────

box("Ground", (0, 0, -0.10), (9.0, 9.0, 0.20), MAT["grass"])
box("Path", (0, -1.85, 0.005), (0.86, 1.90, 0.06), MAT["path"])
for i in range(5):
    box(f"Step{i}", (0.05 if i % 2 else -0.05, -1.10 - i * 0.34, 0.035),
        (0.52, 0.26, 0.05), MAT["path"])

# ── walls ───────────────────────────────────────────────────────────────────

box("HouseWalls", (0, 0, H / 2), (W, D, H), MAT["wall"])
box("Foundation", (0, 0, 0.10), (W + 0.16, D + 0.16, 0.20), MAT["wall_dark"])
for sx in (-1, 1):
    for sy in (-1, 1):
        box(f"CornerPost{'L' if sx < 0 else 'R'}{'F' if sy < 0 else 'B'}",
            (sx * (half_w - 0.03), sy * (half_d - 0.03), H / 2),
            (0.15, 0.15, H), MAT["trim"])
# horizontal band under the eaves
for sy in (-1, 1):
    box(f"Band{'F' if sy < 0 else 'B'}", (0, sy * (half_d + 0.02), H - 0.10),
        (W + 0.04, 0.08, 0.16), MAT["trim"])

# ── gable walls ─────────────────────────────────────────────────────────────

for tag, sy in (("Front", -1), ("Back", 1)):
    y = sy * half_d
    yi = y - sy * 0.06
    verts = [(-half_w, y, H), (half_w, y, H), (0, y, H + RIDGE),
             (-half_w, yi, H), (half_w, yi, H), (0, yi, H + RIDGE)]
    faces = [(0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (1, 4, 5, 2), (2, 5, 3, 0)]
    poly(f"Gable{tag}", verts, faces, MAT["wall"])

# attic window in the gable
for tag, sy in (("Front", -1), ("Back", 1)):
    y = sy * (half_d + 0.005)
    box(f"AtticFrame{tag}", (0, y, H + RIDGE * 0.42), (0.44, 0.10, 0.44), MAT["trim"])
    box(f"AtticGlass{tag}", (0, y + sy * 0.04, H + RIDGE * 0.42), (0.30, 0.06, 0.30), MAT["glass"])

# ── roof ────────────────────────────────────────────────────────────────────

y_f, y_b = -(half_d + OVER), half_d + OVER
eave_z = H - 0.02
ridge_z = H + RIDGE
for sign, name in ((-1, "RoofLeft"), (1, "RoofRight")):
    ex = sign * (half_w + OVER)
    ix = -sign * 0.10          # overshoot past the ridge to close the seam
    slab(name, [(ex, y_f, eave_z), (ix, y_f, ridge_z),
                (ix, y_b, ridge_z), (ex, y_b, eave_z)], 0.15, MAT["roof"])
box("RoofRidge", (0, 0, ridge_z + 0.02), (0.46, y_b - y_f + 0.08, 0.20), MAT["roof_dark"])
for sign, name in ((-1, "EaveL"), (1, "EaveR")):
    box(name, (sign * (half_w + OVER - 0.03), 0, eave_z - 0.09),
        (0.10, y_b - y_f - 0.02, 0.14), MAT["roof_dark"])
# ── chimney + smoke ─────────────────────────────────────────────────────────

CHX, CHY = 1.15, 0.60
CH_BASE = H + RIDGE * 0.30
box("Chimney", (CHX, CHY, CH_BASE + 0.42), (0.48, 0.48, 1.55), MAT["brick"])
box("ChimneyBand", (CHX, CHY, CH_BASE + 0.94), (0.56, 0.56, 0.10), MAT["brick_top"])
box("ChimneyCap", (CHX, CHY, CH_BASE + 1.18), (0.60, 0.60, 0.14), MAT["brick_top"])
for i, (dx, dy, dz, s) in enumerate([
    (0.00, 0.00, 0.14, 0.24),
    (0.12, 0.06, 0.36, 0.19),
    (-0.03, 0.11, 0.55, 0.14),
]):
    blob(f"Smoke{i}", (CHX + dx, CHY + dy, CH_BASE + 1.30 + dz),
         (s, s, s * 0.9), MAT["smoke"], subdiv=2)

# ── door ────────────────────────────────────────────────────────────────────

DOOR_Y = -half_d
box("Door", (0, DOOR_Y - 0.03, 0.60), (0.70, 0.10, 1.20), MAT["door"])
for sx, tag in ((-1, "L"), (1, "R")):
    box(f"DoorPanel{tag}", (sx * 0.16, DOOR_Y - 0.085, 0.62), (0.24, 0.03, 0.94), MAT["trim"])
box("DoorFrameL", (-0.45, DOOR_Y - 0.005, 0.60), (0.12, 0.17, 1.32), MAT["trim"])
box("DoorFrameR", (0.45, DOOR_Y - 0.005, 0.60), (0.12, 0.17, 1.32), MAT["trim"])
box("DoorFrameT", (0, DOOR_Y - 0.012, 1.31), (1.02, 0.15, 0.14), MAT["trim"])
box("DoorStep", (0, DOOR_Y - 0.20, 0.06), (1.10, 0.42, 0.12), MAT["wall_dark"])
blob("DoorKnob", (0.30, DOOR_Y - 0.09, 0.62), (0.08, 0.08, 0.08), MAT["brick_top"], subdiv=1)


# ── windows ─────────────────────────────────────────────────────────────────

def window(name, u, v, normal, span=0.70, height=0.70, zc=1.18):
    """Hollow frame, cross muntin and a proud sill. normal: front|back|left|right."""
    t, depth, out = 0.10, 0.10, 0.05
    axial = normal in ("front", "back")
    nsign = -1 if normal in ("front", "left") else 1
    inner = span - t * 2
    inner_h = height - t * 2

    def put(suffix, du, dz, su, sz, mat, dd=depth, extra=0.0):
        off = nsign * (out + extra)
        if axial:
            pos = (u + du, v + off, zc + dz)
            size = (su, dd, sz)
        else:
            pos = (u + off, v + du, zc + dz)
            size = (dd, su, sz)
        box(name + suffix, pos, size, mat)

    if axial:
        box(name + "Glass", (u, v + nsign * 0.012, zc), (inner, 0.06, inner_h), MAT["glass"])
    else:
        box(name + "Glass", (u + nsign * 0.012, v, zc), (0.06, inner, inner_h), MAT["glass"])
    put("Bot", 0, -height / 2 + t / 2, span, t, MAT["trim"])
    put("Top", 0, height / 2 - t / 2, span, t, MAT["trim"])
    put("SideL", -span / 2 + t / 2, 0, t, inner_h, MAT["trim"])
    put("SideR", span / 2 - t / 2, 0, t, inner_h, MAT["trim"])
    put("BarH", 0, 0, inner, 0.05, MAT["trim"], dd=0.05, extra=0.03)
    put("BarV", 0, 0, 0.05, inner_h, MAT["trim"], dd=0.05, extra=0.03)
    put("Sill", 0, -height / 2 - 0.05, span + 0.18, 0.09, MAT["trim"], dd=0.22, extra=0.06)


window("WinFrontL", -1.30, -half_d, "front")
window("WinFrontR", 1.30, -half_d, "front")
window("WinBackL", -1.15, half_d, "back")
window("WinBackR", 1.15, half_d, "back")
window("WinLeft", -half_w, 0.15, "left", span=0.64, height=0.64)
window("WinRight", half_w, 0.15, "right", span=0.64, height=0.64)

# ── fence with a gate gap in front of the path ──────────────────────────────

FENCE_Y = -2.75
for side, sx in (("L", -1), ("R", 1)):
    x0 = sx * 0.95
    x1 = sx * 3.05
    cx = (x0 + x1) / 2
    span = abs(x1 - x0)
    for rz, tag in ((0.22, "Lo"), (0.44, "Hi")):
        box(f"Rail{side}{tag}", (cx, FENCE_Y + 0.05, rz), (span, 0.06, 0.07), MAT["wood"])
    posts = 5
    for i in range(posts):
        px = x0 + (x1 - x0) * i / (posts - 1)
        box(f"Post{side}{i}", (px, FENCE_Y, 0.34), (0.13, 0.13, 0.74), MAT["wood"])
    pickets = 9
    for i in range(pickets):
        px = x0 + (x1 - x0) * i / (pickets - 1)
        box(f"Picket{side}{i}", (px, FENCE_Y - 0.06, 0.30), (0.085, 0.05, 0.62), MAT["wood"])

# ── bushes & tree ───────────────────────────────────────────────────────────

for name, x, y, mat, s in (
    ("BushFL", -1.75, -1.55, "leaf", 0.42),
    ("BushFR", 1.80, -1.60, "leaf_dark", 0.38),
    ("BushBL", -1.85, 1.70, "leaf_dark", 0.40),
    ("BushBR", 1.85, 1.65, "leaf", 0.44),
):
    blob(name, (x, y, s * 0.42), (s * 2, s * 2, s * 1.6), MAT[mat], subdiv=1)
    blob(name + "Top", (x + 0.09, y - 0.07, s * 1.15),
         (s * 1.25, s * 1.25, s * 1.05), MAT[mat], subdiv=1)

TREEX, TREEY = -3.45, 1.85
cyl("TreeTrunk", (TREEX, TREEY, 0.62), (0.26, 0.26, 1.30), MAT["wood"], verts=8)
for i, (dz, s) in enumerate(((1.50, 1.55), (2.12, 1.18), (2.60, 0.80))):
    cone(f"TreeCanopy{i}", (TREEX, TREEY, dz),
         (s, s, 0.95), MAT["leaf" if i % 2 == 0 else "leaf_dark"], verts=9)

# ── lighting & world ────────────────────────────────────────────────────────

world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
if bg is None:
    bg = world.node_tree.nodes.new("ShaderNodeBackground")
    out = next((n for n in world.node_tree.nodes if n.type == "OUTPUT_WORLD"), None)
    if out is None:
        out = world.node_tree.nodes.new("ShaderNodeOutputWorld")
    world.node_tree.links.new(bg.outputs[0], out.inputs[0])
bg.inputs["Color"].default_value = (0.64, 0.76, 0.94, 1.0)
bg.inputs["Strength"].default_value = 1.1

bpy.ops.object.light_add(type="SUN", location=(5, -6, 9))
sun = bpy.context.object
sun.data.energy = 2.9
sun.data.angle = math.radians(5)
sun.rotation_euler = (math.radians(54), 0, math.radians(-34))

bpy.ops.object.light_add(type="AREA", location=(-5, 3, 6))
fill = bpy.context.object
fill.data.energy = 700
fill.data.size = 6
fill.rotation_euler = (math.radians(-40), 0, math.radians(40))

# ── camera & render settings ────────────────────────────────────────────────

scene.render.engine = "CYCLES"
scene.cycles.samples = 16 if args.quick else 48
scene.cycles.use_denoising = True
scene.cycles.device = "CPU"
scene.render.resolution_x = 560 if args.quick else 900
scene.render.resolution_y = 560 if args.quick else 900
scene.render.image_settings.file_format = "PNG"
scene.view_settings.view_transform = "Standard"
scene.view_settings.look = "None"
scene.view_settings.exposure = -0.15
scene.render.film_transparent = False

bpy.ops.object.camera_add()
cam = bpy.context.object
cam.name = "Camera"
cam.data.lens = 55
scene.camera = cam

TARGET = mathutils.Vector((0, 0, 1.60))
VIEWS = {
    "front":         (0.0, -11.5, 4.0),
    "side":          (11.5, 0.0, 4.0),
    "three-quarter": (7.8, -7.8, 5.4),
    "back":          (0.0, 11.5, 4.0),
}

for view, loc in VIEWS.items():
    cam.location = mathutils.Vector(loc)
    cam.rotation_euler = (TARGET - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = os.path.join(OUT, f"{view}.png")
    bpy.ops.render.render(write_still=True)
    print(f"[render] {view}.png")

# ── save sources & export ───────────────────────────────────────────────────

blend_path = os.path.join(OUT, "farmhouse.blend")
bpy.ops.wm.save_as_mainfile(filepath=blend_path)
print(f"[saved] {blend_path}")

glb_path = os.path.join(OUT, "model.glb")
bpy.ops.export_scene.gltf(
    filepath=glb_path,
    export_format="GLB",
    export_apply=True,
    export_materials="EXPORT",
    export_cameras=False,
    export_lights=False,
    export_yup=True,
)
print(f"[exported] {glb_path}")
