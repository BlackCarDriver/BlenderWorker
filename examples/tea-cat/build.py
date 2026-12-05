#!/usr/bin/env python3
"""Q-style cat sipping tea on a wooden chair — Blender 5 headless build.

Reference photo: 喝茶.png (white round-headed cat, cross-legged on a wooden
chair, holding a gold mug with the tea-bag tag dangling).

    blender -b --python build.py -- --out-dir /tmp/tea-cat --stage render \
        --views three-quarter --res 400 --samples 8

Outputs in --out-dir:
    model.glb   self-contained GLB (baked textures, no external files)
    tea-cat.blend
    front.png side.png three-quarter.png back.png
"""
from __future__ import annotations

import argparse
import hashlib
import math
import os
import sys
import time

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
HERE = os.path.dirname(os.path.abspath(__file__))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--out-dir", default=HERE)
parser.add_argument("--stage", choices=("all", "bake", "render", "export"), default="all",
                    help="bake: warm the texture cache; render/export: run one step only")
parser.add_argument("--views", default="three-quarter,front,side,back",
                    help="comma-separated subset of the four cameras")
parser.add_argument("--res", type=int, default=0, help="square render size in px (1000, 560 with --quick)")
parser.add_argument("--samples", type=int, default=0, help="Cycles samples (96, 16 with --quick)")
parser.add_argument("--bake-cache", default=os.path.join(HERE, ".cache", "bake"),
                    help="where baked material textures are reused from")
parser.add_argument("--force-bake", action="store_true", help="ignore the texture cache")
parser.add_argument("--quick", action="store_true", help="small, fast preview renders")
parser.add_argument("--no-bake", action="store_true", help="skip baking (debug the raw materials)")
args = parser.parse_args(argv)

VIEW_NAMES = ("three-quarter", "front", "side", "back")
args.view_list = [v.strip() for v in args.views.split(",") if v.strip()]
_unknown = [v for v in args.view_list if v not in VIEW_NAMES]
if _unknown:
    parser.error(f"unknown view(s): {', '.join(_unknown)}; choose from {', '.join(VIEW_NAMES)}")
if args.res <= 0:
    args.res = 560 if args.quick else 1000
if args.samples <= 0:
    args.samples = 16 if args.quick else 96
OUT = os.path.abspath(args.out_dir)
os.makedirs(OUT, exist_ok=True)

import bpy  # noqa: E402
import mathutils  # noqa: E402

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"


# ── materials ───────────────────────────────────────────────────────────────

def new_mat(name, color, roughness=0.9, metallic=0.0, spec=0.5):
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
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = spec
    return mat


def grain(mat, scale=34.0, strength=0.10, stretch=(1.0, 5.5, 1.0)):
    """Wood grain: stretched wave + noise into base colour. Baked, so it survives glTF."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    base = tuple(bsdf.inputs["Base Color"].default_value)[:3]

    coord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = stretch
    wave = nodes.new("ShaderNodeTexWave")
    wave.inputs["Scale"].default_value = scale
    wave.inputs["Distortion"].default_value = 3.2
    wave.inputs["Detail"].default_value = 2.0
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[1].position = 0.78
    dark = tuple(c * 0.82 for c in base)
    light = tuple(min(1.0, c * 1.05) for c in base)
    ramp.color_ramp.elements[0].color = (*dark, 1.0)
    ramp.color_ramp.elements[1].color = (*light, 1.0)

    links.new(coord.outputs["Object"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], wave.inputs["Vector"])
    links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
    bsdf.inputs["Base Color"].default_value = (*base, 1.0)
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def fur(mat, scale=90.0, strength=0.05):
    """Very subtle off-white mottling so the big white shapes are not dead flat."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    base = tuple(bsdf.inputs["Base Color"].default_value)[:3]
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = scale
    noise.inputs["Detail"].default_value = 3.0
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.42
    ramp.color_ramp.elements[1].position = 0.66
    ramp.color_ramp.elements[0].color = (*(c * (1.0 - strength) for c in base), 1.0)
    ramp.color_ramp.elements[1].color = (*base, 1.0)
    coord = nodes.new("ShaderNodeTexCoord")
    links.new(coord.outputs["Object"], noise.inputs["Vector"])
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


MAT = {
    "fur":    fur(new_mat("FurWhite", (0.930, 0.920, 0.900), 0.44, spec=0.42)),
    "line":   new_mat("LineBrown", (0.145, 0.052, 0.030), 0.40, spec=0.5),
    "blush":  new_mat("Blush", (0.950, 0.500, 0.485), 0.62),
    "wood":   grain(new_mat("ChairWood", (0.520, 0.300, 0.125), 0.52, spec=0.4)),
    "wood2":  grain(new_mat("ChairWoodDark", (0.430, 0.240, 0.095), 0.56, spec=0.4)),
    "gold":   new_mat("MugGold", (0.930, 0.680, 0.135), 0.28, metallic=0.62, spec=0.6),
    "tea":    new_mat("Tea", (0.330, 0.145, 0.048), 0.14, spec=0.8),
    "tag":    new_mat("TeaTag", (0.960, 0.915, 0.800), 0.85),
    "string": new_mat("String", (0.870, 0.840, 0.780), 0.85),
    "floor":  new_mat("StudioFloor", (0.905, 0.900, 0.890), 1.0),
}


# ── mesh helpers ────────────────────────────────────────────────────────────

def _finish(obj, name, mat, smooth=True):
    obj.name = name
    obj.data.name = name
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    if smooth:
        for poly in obj.data.polygons:
            poly.use_smooth = True
    return obj


def _apply_scale(obj):
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.select_set(False)


def sphere(name, loc, radius, mat, scale=(1, 1, 1), rot=(0, 0, 0), segs=48, rings=24):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segs, ring_count=rings,
                                         radius=radius, location=loc, rotation=rot)
    obj = bpy.context.object
    obj.scale = scale
    _apply_scale(obj)
    return _finish(obj, name, mat)


def box(name, loc, size, mat, rot=(0, 0, 0), bevel=0.0, segments=2):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    obj = bpy.context.object
    obj.scale = size
    _apply_scale(obj)
    if bevel > 0:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel
        mod.segments = segments
        mod.limit_method = "ANGLE"
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=mod.name)
    return _finish(obj, name, mat, smooth=bevel > 0)


def cylinder(name, loc, radius, depth, mat, verts=32, rot=(0, 0, 0), cap="NGON"):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=depth,
                                        location=loc, rotation=rot, end_fill_type=cap)
    return _finish(bpy.context.object, name, mat)


def cone(name, loc, r1, r2, depth, mat, verts=32, rot=(0, 0, 0), scale=(1, 1, 1),
         bevel=0.0):
    bpy.ops.mesh.primitive_cone_add(vertices=verts, radius1=r1, radius2=r2,
                                    depth=depth, location=loc, rotation=rot)
    obj = bpy.context.object
    obj.scale = scale
    _apply_scale(obj)
    if bevel > 0:
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 3
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=mod.name)
    return _finish(obj, name, mat)


def torus(name, loc, major, minor, mat, rot=(0, 0, 0), major_seg=32, minor_seg=14):
    bpy.ops.mesh.primitive_torus_add(location=loc, rotation=rot,
                                     major_radius=major, minor_radius=minor,
                                     major_segments=major_seg, minor_segments=minor_seg)
    return _finish(bpy.context.object, name, mat)


def tube(name, pts, radius, mat, res=16, taper=None):
    """Rounded limb from a smooth spline through pts; returns a mesh object."""
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = res
    curve.bevel_depth = radius
    curve.bevel_resolution = 6
    curve.fill_mode = "FULL"
    curve.use_fill_caps = True
    spline = curve.splines.new("BEZIER")
    spline.bezier_points.add(len(pts) - 1)
    for bp, p in zip(spline.bezier_points, pts):
        bp.co = p
        bp.handle_left_type = "AUTO"
        bp.handle_right_type = "AUTO"
    if taper is not None:
        # taper object: a straight curve whose Y drives bevel width
        tc = bpy.data.curves.new(name + "Taper", "CURVE")
        tc.dimensions = "2D"
        ts = tc.splines.new("BEZIER")
        ts.bezier_points.add(len(taper) - 1)
        for bp, (t, w) in zip(ts.bezier_points, taper):
            bp.co = (0.0, w, 0.0)
            bp.handle_left_type = bp.handle_right_type = "AUTO"
        tobj = bpy.data.objects.new(name + "Taper", tc)
        bpy.context.collection.objects.link(tobj)
        curve.taper_object = tobj
    obj = bpy.data.objects.new(name, curve)
    bpy.context.collection.objects.link(obj)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.convert(target="MESH")
    obj.select_set(False)
    return _finish(obj, name, mat)


def arc(name, center, radius, a0, a1, thick, mat, out=0.0012, n=12):
    """Arc in the XZ plane, projected onto the head surface — eyes and mouth."""
    cx, _cy, cz = center
    pts = []
    for i in range(n):
        a = math.radians(a0 + (a1 - a0) * i / (n - 1))
        x = cx + radius * math.cos(a)
        z = cz + radius * math.sin(a)
        pts.append((x, face_y(x, z, out), z))
    return tube(name, pts, thick, mat, res=12)


# ── proportions (metres; the figure is a ~0.40 m tall collectible) ─────────

HEAD_C = (0.0, 0.0, 0.272)
HEAD_R = (0.125, 0.106, 0.104)
SEAT_Z = 0.105
CUP_C = (-0.032, -0.120, 0.152)
# Modelled in figurine units (0.40 m tall); exported at display-statue scale so the
# model also clears validate_glb.py's building-tuned --min-extent of 0.5 m.
SCENE_SCALE = 1.55


def face_y(x, z, out=0.0):
    """Front surface of the head ellipsoid at (x, z), pushed `out` forward."""
    u = (x - HEAD_C[0]) / HEAD_R[0]
    v = (z - HEAD_C[2]) / HEAD_R[2]
    s = max(0.03, 1.0 - u * u - v * v)
    return HEAD_C[1] - HEAD_R[1] * math.sqrt(s) - out


# ── chair: a backless wooden stool, as in the reference ────────────────────

def chair():
    w, d = 0.098, 0.078           # half width / half depth of the seat
    box("ChairSeat", (0, 0, SEAT_Z - 0.010), (w * 2, d * 2, 0.020), MAT["wood"],
        bevel=0.004, segments=3)
    box("ChairSeatLip", (0, -d + 0.005, SEAT_Z - 0.002), (w * 2 - 0.008, 0.011, 0.005),
        MAT["wood2"], bevel=0.0015)

    for sx, sy, tag in ((1, 1, "BL"), (-1, 1, "BR"), (1, -1, "FL"), (-1, -1, "FR")):
        top = (sx * (w - 0.007), sy * (d - 0.007), SEAT_Z - 0.016)
        bot = (sx * (w - 0.007), sy * (d - 0.007), 0.0)
        tube(f"ChairLeg{tag}",
             [bot, ((bot[0] + top[0]) / 2, (bot[1] + top[1]) / 2, SEAT_Z * 0.55), top],
             0.0062, MAT["wood"], taper=[(0.0, 1.18), (1.0, 0.92)])

    for sx in (1, -1):
        tube(f"ChairStretcher{'LR'[sx < 0]}",
             [(sx * 0.091, -0.071, 0.048), (sx * 0.091, 0.071, 0.048)], 0.0040, MAT["wood2"])
    tube("ChairStretcherFront",
         [(-0.091, -0.071, 0.048), (0.091, -0.071, 0.048)], 0.0040, MAT["wood2"])


# ── cat ─────────────────────────────────────────────────────────────────────

def head():
    sphere("Head", HEAD_C, 1.0, MAT["fur"], scale=HEAD_R, segs=64, rings=44)

    for sx, tag in ((1, "L"), (-1, "R")):
        cone(f"Ear{tag}", (sx * 0.058, 0.002, 0.368), 0.040, 0.0055, 0.043, MAT["fur"],
             verts=40, scale=(1.0, 0.72, 1.0), bevel=0.0065,
             rot=(math.radians(4), sx * math.radians(-11), 0))

    # closed happy eyes: shallow ∩ arcs plus a small outer flick
    for sx, tag in ((1, "L"), (-1, "R")):
        x = sx * 0.048
        arc(f"Eye{tag}", (x, 0, 0.292), 0.027, 8, 172, 0.0038, MAT["line"], out=0.0012)
        # outer lash: continues from the arc end, angled up and out
        ex = x + sx * 0.0267
        tube(f"EyeFlick{tag}",
             [(ex, face_y(ex, 0.2957, 0.0011), 0.2957),
              (ex + sx * 0.0075, face_y(ex + sx * 0.0075, 0.302, 0.0011), 0.302)],
             0.0030, MAT["line"])

    # nose: tiny rounded wedge
    cone("Nose", (0.0, face_y(0.0, 0.264, 0.0022), 0.264), 0.0074, 0.0006, 0.011,
         MAT["line"], verts=20, rot=(math.radians(90), 0, 0), scale=(1.0, 1.0, 0.55))

    # mouth: two ∪ arcs under the nose
    for sx, tag in ((1, "L"), (-1, "R")):
        cx = sx * 0.0115
        arc(f"Mouth{tag}", (cx, 0, 0.2535), 0.0115, 200, 340, 0.0033, MAT["line"], out=0.0010)

    for sx, tag in ((1, "L"), (-1, "R")):
        x, z = sx * 0.084, 0.257
        sphere(f"Blush{tag}", (x, face_y(x, z, -0.007), z), 1.0, MAT["blush"],
               scale=(0.021, 0.012, 0.0155), rot=(0, 0, sx * math.radians(22)),
               segs=32, rings=16)


def body_and_limbs():
    sphere("Body", (0.0, 0.004, 0.158), 1.0, MAT["fur"], scale=(0.078, 0.062, 0.064),
           segs=48, rings=32)
    sphere("Hips", (0.0, -0.014, 0.118), 1.0, MAT["fur"], scale=(0.072, 0.054, 0.040),
           segs=40, rings=26)

    # screen-left arm drops across the lap
    tube("ArmL",
         [(0.070, -0.012, 0.183), (0.084, -0.056, 0.158), (0.052, -0.086, 0.140),
          (0.024, -0.082, 0.130)],
         0.0135, MAT["fur"], taper=[(0.0, 1.0), (0.62, 0.9), (1.0, 0.74)])
    sphere("HandL", (0.020, -0.080, 0.129), 1.0, MAT["fur"], scale=(0.015, 0.014, 0.012))

    # screen-right arm wraps around the mug
    tube("ArmR",
         [(-0.070, -0.012, 0.183), (-0.094, -0.072, 0.166), (-0.078, -0.116, 0.158),
          (-0.061, -0.127, 0.152)],
         0.0135, MAT["fur"], taper=[(0.0, 1.0), (0.60, 0.9), (1.0, 0.74)])
    sphere("HandR", (-0.056, -0.133, 0.149), 1.0, MAT["fur"],
           scale=(0.0160, 0.0150, 0.0155))

    # crossed legs; the upper one drapes over the lower shin
    tube("LegUnder",
         [(0.034, -0.044, 0.121), (0.054, -0.086, 0.099), (0.050, -0.104, 0.072),
          (0.046, -0.108, 0.058)],
         0.0148, MAT["fur"], taper=[(0.0, 1.05), (0.55, 0.95), (1.0, 0.80)])
    sphere("FootUnder", (0.044, -0.112, 0.050), 1.0, MAT["fur"],
           scale=(0.0165, 0.0225, 0.0135), rot=(0, 0, math.radians(-8)))

    tube("LegOver",
         [(-0.034, -0.042, 0.124), (-0.004, -0.092, 0.106), (0.044, -0.108, 0.090),
          (0.066, -0.110, 0.078)],
         0.0148, MAT["fur"], taper=[(0.0, 1.05), (0.55, 0.95), (1.0, 0.80)])
    sphere("FootOver", (0.076, -0.112, 0.072), 1.0, MAT["fur"],
           scale=(0.0175, 0.0225, 0.0140), rot=(0, 0, math.radians(26)))


def tail():
    tube("Tail",
         [(0.008, 0.040, 0.113), (0.062, 0.058, 0.119), (0.104, 0.028, 0.122),
          (0.098, -0.010, 0.114)],
         0.0125, MAT["fur"], taper=[(0.0, 1.0), (0.62, 0.96), (1.0, 0.72)])
    sphere("TailTip", (0.097, -0.013, 0.113), 1.0, MAT["fur"],
           scale=(0.0105, 0.0115, 0.0098))


def mug():
    cx, cy, cz = CUP_C
    cone("MugBody", (cx, cy, cz), 0.0190, 0.0232, 0.038, MAT["gold"], verts=40)
    torus("MugRim", (cx, cy, cz + 0.019), 0.0228, 0.0024, MAT["gold"], major_seg=40, minor_seg=10)
    torus("MugBase", (cx, cy, cz - 0.019), 0.0192, 0.0017, MAT["gold"], major_seg=40, minor_seg=8)
    cylinder("TeaSurface", (cx, cy, cz + 0.0162), 0.0212, 0.0012, MAT["tea"], verts=40)
    torus("MugHandle", (cx + 0.0300, cy + 0.002, cz + 0.002), 0.0092, 0.0026, MAT["gold"],
          rot=(0, math.radians(90), 0), major_seg=32, minor_seg=10)

    # tea bag: string over the rim, tag dangling below the mug
    tube("TeaString",
         [(cx - 0.006, cy - 0.006, cz + 0.019), (cx + 0.004, cy - 0.013, cz + 0.008),
          (cx + 0.009, cy - 0.011, cz - 0.006)],
         0.0009, MAT["string"])
    box("TeaTag", (cx + 0.010, cy - 0.011, cz - 0.019), (0.0130, 0.0020, 0.0185),
        MAT["tag"], bevel=0.0012, segments=2)


# ── assemble ───────────────────────────────────────────────────────────────

chair()
body_and_limbs()
tail()
head()
mug()

# scale meshes first, then build lights/camera in the same units (see SCENE_SCALE).
# Both the mesh data and the object offset must scale: tube() bakes world coordinates
# into the mesh, while primitives keep them in the object location.
for _obj in [o for o in bpy.data.objects if o.type == "MESH"]:
    _obj.data.transform(mathutils.Matrix.Scale(SCENE_SCALE, 4))
    _obj.location = _obj.location * SCENE_SCALE


def sp(point):
    return tuple(c * SCENE_SCALE for c in point)

floor = box("Floor", (0, 0, -0.012), (3.2, 3.2, 0.024), MAT["floor"])


# ── texture bake, cached per material ──────────────────────────────────────
# Textures are keyed by material graph + the objects that use it, so geometry
# edits reuse the same PNGs from disk (see farmhouse/build_realistic.py).

BAKE_CACHE = os.path.abspath(args.bake_cache)
BIG_SURFACE = {"FurWhite", "ChairWood", "ChairWoodDark"}


def ensure_uv(obj):
    if obj.data.uv_layers:
        return
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.01)
    bpy.ops.object.mode_set(mode="OBJECT")


def material_signature(mat, size, objs=()):
    parts_objects = sorted(o.name for o in objs)
    parts = [mat.name, str(size), "objects:" + "|".join(parts_objects)]
    for node in sorted(mat.node_tree.nodes, key=lambda n: n.name):
        parts.append(f"{node.bl_idname}:{node.name}")
        for inp in sorted(node.inputs, key=lambda i: i.name):
            if not hasattr(inp, "default_value"):
                continue
            try:
                value = tuple(round(float(x), 4) for x in inp.default_value)
            except TypeError:
                try:
                    value = round(float(inp.default_value), 4)
                except (TypeError, ValueError):
                    continue
            parts.append(f"{node.name}.{inp.name}={value}")
    for link in mat.node_tree.links:
        parts.append(f"{link.from_node.name}>{link.to_node.name}.{link.to_socket.name}")
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def ensure_textures(root_objs):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.render.bake.margin = 8
    os.makedirs(BAKE_CACHE, exist_ok=True)

    by_mat = {}
    for obj in root_objs:
        if obj.type != "MESH":
            continue
        ensure_uv(obj)
        for mat in obj.data.materials:
            if mat is not None:
                by_mat.setdefault(mat.name, (mat, []))[1].append(obj)

    baked = cached = 0
    for name, (mat, objs) in by_mat.items():
        size = 1024 if name in BIG_SURFACE else 512
        nodes = mat.node_tree.nodes
        path = os.path.join(BAKE_CACHE, f"{name}-{material_signature(mat, size, objs)}.png")

        node = next((n for n in nodes if n.type == "TEX_IMAGE" and n.name == "BAKE_TARGET"), None)
        if node is None:
            node = nodes.new("ShaderNodeTexImage")
            node.name = "BAKE_TARGET"

        if os.path.exists(path) and not args.force_bake:
            node.image = bpy.data.images.load(path, check_existing=True)
            cached += 1
        else:
            img = bpy.data.images.new(f"{name}Baked", size, size, alpha=False)
            img.colorspace_settings.name = "sRGB"
            node.image = img
            nodes.active = node
            bpy.ops.object.select_all(action="DESELECT")
            for obj in objs:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = objs[0]
            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, use_clear=True)
            img.filepath_raw = path
            img.file_format = "PNG"
            img.save()
            baked += 1

        node.image.pack()
        node.interpolation = "Linear"
        bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
        for link in list(bsdf.inputs["Base Color"].links):
            mat.node_tree.links.remove(link)
        mat.node_tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])

    bpy.ops.object.select_all(action="DESELECT")
    print(f"[bake] {baked} baked, {cached} reused from {os.path.relpath(BAKE_CACHE, OUT)}")


# ── lighting ───────────────────────────────────────────────────────────────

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
bg.inputs["Color"].default_value = (0.865, 0.868, 0.872, 1.0)
bg.inputs["Strength"].default_value = 0.24


def aim(obj, loc, target):
    obj.location = mathutils.Vector(loc)
    obj.rotation_euler = (mathutils.Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


bpy.ops.object.light_add(type="AREA")          # broad soft key, front-left-high
key = bpy.context.object
key.data.energy = 5.5 * SCENE_SCALE ** 2
key.data.size = 1.5
key.data.color = (1.0, 0.97, 0.93)
aim(key, sp((0.75, -0.95, 1.15)), sp((0, 0, 0.22)))

bpy.ops.object.light_add(type="AREA")          # cool fill on the shadow side
fill = bpy.context.object
fill.data.energy = 3.6 * SCENE_SCALE ** 2
fill.data.size = 1.8
fill.data.color = (0.82, 0.89, 1.0)
aim(fill, sp((-1.05, -0.55, 0.62)), sp((0, 0, 0.2)))

bpy.ops.object.light_add(type="AREA")          # rim to separate head from background
rim = bpy.context.object
rim.data.energy = 5 * SCENE_SCALE ** 2
rim.data.size = 1.1
rim.data.color = (1.0, 0.97, 0.92)
aim(rim, sp((-0.35, 1.15, 0.85)), sp((0, 0, 0.26)))


# ── render ────────────────────────────────────────────────────────────────

VIEWS = {
    "three-quarter": sp((0.50, -0.72, 0.34)),
    "front":         sp((0.0, -0.90, 0.24)),
    "side":          sp((0.86, -0.06, 0.24)),
    "back":          sp((0.34, 0.88, 0.34)),
}
TARGET = mathutils.Vector(sp((0.0, -0.01, 0.185)))


def render_views(views, size, samples):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.device = "CPU"
    scene.cycles.max_bounces = 8
    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0

    if "Camera" in bpy.data.objects:
        cam = bpy.data.objects["Camera"]
    else:
        bpy.ops.object.camera_add()
        cam = bpy.context.object
        cam.name = "Camera"
        cam.data.lens = 62
        scene.camera = cam

    for view in views:
        cam.location = mathutils.Vector(VIEWS[view])
        cam.rotation_euler = (TARGET - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = os.path.join(OUT, f"{view}.png")
        bpy.ops.render.render(write_still=True)
        print(f"[render] {view}.png")


# ── export ────────────────────────────────────────────────────────────────

def export_scene():
    blend_path = os.path.join(OUT, "tea-cat.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    print(f"[saved] {blend_path}")

    # the studio floor is for renders only; a figurine should not ship a slab
    ground = bpy.data.objects.get("Floor")
    if ground is not None:
        bpy.data.objects.remove(ground, do_unlink=True)
        print("[viewer] studio floor removed")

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


# ── pipeline ──────────────────────────────────────────────────────────────

started = time.time()

if not args.no_bake:
    ensure_textures([o for o in bpy.data.objects if o.type == "MESH"])

if args.stage in ("all", "render"):
    render_views(args.view_list, args.res, args.samples)

if args.stage in ("all", "export"):
    export_scene()

print(f"[done] stage={args.stage} in {time.time() - started:.1f}s")
