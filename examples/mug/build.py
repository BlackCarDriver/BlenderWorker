#!/usr/bin/env python3
"""Celadon mug — Blender 5 headless build.

    blender -b --python build.py -- --out-dir /tmp/mug --stage render \
        --views three-quarter --res 400 --samples 8

The body is a lathe: one revolution of a profile that runs up the outside, over
the rim and back down the inside, so the mug is a single closed shell with real
wall thickness (no booleans, no interior seam). The handle is a swept curve
sunk into the wall at both ends.

Outputs in --out-dir:
    model.glb   self-contained GLB (baked textures, real-world 0.10 m mug)
    mug.blend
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
parser.add_argument("--bake-cache", default=os.path.join(HERE, ".cache", "bake"))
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

def new_mat(name, color, roughness=0.5, metallic=0.0, spec=0.5, coat=0.0):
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
    if coat > 0:
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = coat
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.06
    return mat


def mottle(mat, scale=28.0, amount=0.10, detail=6.0):
    """Glaze is never one flat colour: a slow noise in the base colour, baked in
    so the GLB carries it too."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    base = tuple(bsdf.inputs["Base Color"].default_value)[:3]
    coord = nodes.new("ShaderNodeTexCoord")
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = scale
    noise.inputs["Detail"].default_value = detail
    noise.inputs["Roughness"].default_value = 0.55
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.34
    ramp.color_ramp.elements[1].position = 0.68
    ramp.color_ramp.elements[0].color = (*(c * (1.0 - amount) for c in base), 1.0)
    ramp.color_ramp.elements[1].color = (*(min(1.0, c * (1.0 + amount)) for c in base), 1.0)
    links.new(coord.outputs["Object"], noise.inputs["Vector"])
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


GLAZE = mottle(new_mat("GlazeCeladon", (0.145, 0.365, 0.330), 0.16, spec=0.85, coat=0.6))
INSIDE = mottle(new_mat("GlazeWhite", (0.880, 0.868, 0.845), 0.22, spec=0.75, coat=0.5),
                scale=40.0, amount=0.03)
CLAY = mottle(new_mat("ClayFoot", (0.640, 0.570, 0.485), 0.86), scale=90.0, amount=0.06)
FLOOR = new_mat("StudioFloor", (0.900, 0.897, 0.890), 1.0)

MATS = [GLAZE, INSIDE, CLAY]        # indices used by the profile below
M_GLAZE, M_INSIDE, M_CLAY = 0, 1, 2


# ── geometry helpers ───────────────────────────────────────────────────────

def lathe(name, profile, segments, mat):
    """Revolve a (radius, height) profile around Z into a single-material object.

    Each band of the mug is its own object on purpose: Blender bakes one image
    per material and only finds the active image node of the material being
    baked, so an object carrying several materials ends up with black patches.
    Radius 0 turns a ring into a pole so the shell stays closed.
    """
    verts, rings = [], []
    for radius, height in profile:
        if radius < 1e-6:
            index = len(verts)
            verts.append((0.0, 0.0, height))
            rings.append([index] * segments)
        else:
            ring = []
            for step in range(segments):
                angle = 2.0 * math.pi * step / segments
                ring.append(len(verts))
                verts.append((radius * math.cos(angle), radius * math.sin(angle), height))
            rings.append(ring)

    faces = []
    for k in range(len(profile) - 1):
        lower, upper = rings[k], rings[k + 1]
        for step in range(segments):
            nxt = (step + 1) % segments
            quad = [lower[step], lower[nxt], upper[nxt], upper[step]]
            unique = []
            for v in quad:
                if v not in unique:
                    unique.append(v)
            if len(unique) >= 3:
                faces.append(unique)

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    for poly in mesh.polygons:
        poly.use_smooth = True

    # Cylindrical UVs: a body of revolution unwraps into one continuous strip, so
    # the bake fills the whole image. smart_project would cut it into thin islands
    # whose black gaps show up as vertical bands once the texture is sampled.
    uv = mesh.uv_layers.new(name="UVMap")
    top = max(z for _r, z in profile) or 1.0
    bottom = min(z for _r, z in profile)
    span = max(top - bottom, 1e-6)
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            angle = (math.atan2(co.y, co.x) % (2.0 * math.pi)) / (2.0 * math.pi)
            uv.data[li].uv = (angle, (co.z - bottom) / span)
        # faces straddling the 0/1 seam would smear across the whole strip
        us = [uv.data[li].uv.x for li in poly.loop_indices]
        if max(us) - min(us) > 0.5:
            for li in poly.loop_indices:
                if uv.data[li].uv.x < 0.5:
                    uv.data[li].uv.x += 1.0

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    # A rim is a hard edge: pure smooth shading across the bevel and the top
    # face makes the lip look scalloped. Smooth by angle keeps the body round
    # and the rim crisp.
    bpy.ops.object.shade_auto_smooth(angle=math.radians(38))
    obj.select_set(False)
    return obj


def lathe_bands(name, profile, segments, mats):
    """Split the profile into runs of one material and revolve each run."""
    runs, first = [], 0
    for k in range(1, len(profile)):
        if profile[k][2] != profile[first][2]:
            runs.append((first, k))
            first = k
    runs.append((first, len(profile) - 1))
    names = {M_GLAZE: "Glaze", M_INSIDE: "Inside", M_CLAY: "Foot"}
    objects = []
    for index, (a, b) in enumerate(runs):
        band = [(r, z) for r, z, _mat in profile[a:b + 1]]
        objects.append(lathe(f"{name}{names[profile[a][2]]}{index}", band, segments,
                             mats[profile[a][2]]))
    return objects


def tube(name, pts, radius, mat, res=16, taper=None):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = res
    curve.bevel_depth = radius
    curve.bevel_resolution = 6
    curve.fill_mode = "FULL"
    curve.use_fill_caps = True
    spline = curve.splines.new("BEZIER")
    spline.bezier_points.add(len(pts) - 1)
    for point, co in zip(spline.bezier_points, pts):
        point.co = co
        point.handle_left_type = "AUTO"
        point.handle_right_type = "AUTO"
    if taper is not None:
        tc = bpy.data.curves.new(name + "Taper", "CURVE")
        tc.dimensions = "2D"
        ts = tc.splines.new("BEZIER")
        ts.bezier_points.add(len(taper) - 1)
        for point, (t, width) in zip(ts.bezier_points, taper):
            point.co = (0.0, width, 0.0)
            point.handle_left_type = point.handle_right_type = "AUTO"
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
    obj.name = name
    obj.data.name = name
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


# ── the mug ────────────────────────────────────────────────────────────────
# One profile: underside → foot ring → outer wall → rim → inner wall → inner
# floor. Heights are metres, so the whole mug is 98 mm tall, 86 mm across.

PROFILE = [
    (0.0000, 0.0042, M_CLAY),    # recessed underside
    (0.0255, 0.0042, M_CLAY),
    (0.0315, 0.0052, M_CLAY),
    (0.0358, 0.0000, M_CLAY),    # foot ring — the only contact with the table
    (0.0376, 0.0052, M_CLAY),
    (0.0384, 0.0068, M_GLAZE),   # glaze starts just above the foot ring
    (0.0394, 0.0300, M_GLAZE),
    (0.0409, 0.0600, M_GLAZE),
    (0.0421, 0.0880, M_GLAZE),
    (0.0429, 0.0950, M_GLAZE),
    (0.0432, 0.0974, M_GLAZE),   # outer rim
    (0.0419, 0.0986, M_INSIDE),  # rim top
    (0.0399, 0.0978, M_INSIDE),
    (0.0395, 0.0940, M_INSIDE),  # inner wall, 3.4 mm below the outer skin
    (0.0379, 0.0620, M_INSIDE),
    (0.0361, 0.0300, M_INSIDE),
    (0.0348, 0.0150, M_INSIDE),
    (0.0295, 0.0102, M_INSIDE),  # inner floor fillet
    (0.0000, 0.0098, M_INSIDE),
]

mug_body = lathe_bands("MugBody", PROFILE, 96, MATS)

# handle: D-shaped sweep, both ends buried in the wall
tube("MugHandle",
     [(0.0390, 0.0, 0.0760), (0.0600, 0.0, 0.0748), (0.0718, 0.0, 0.0605),
      (0.0724, 0.0, 0.0400), (0.0605, 0.0, 0.0258), (0.0390, 0.0, 0.0242)],
     0.0054, GLAZE, res=18,
     taper=[(0.0, 1.10), (0.16, 1.0), (0.84, 1.0), (1.0, 1.10)])

floor = bpy.data.meshes.new("Floor")
floor.from_pydata([(-1.2, -1.2, 0.0), (1.2, -1.2, 0.0), (1.2, 1.2, 0.0), (-1.2, 1.2, 0.0)],
                  [], [(0, 1, 2, 3)])
floor_obj = bpy.data.objects.new("Floor", floor)
bpy.context.collection.objects.link(floor_obj)
floor_obj.data.materials.append(FLOOR)


# ── texture bake, cached per material ──────────────────────────────────────
# Same contract as farmhouse/build_realistic.py: the cache key is the material
# graph plus the objects that use it, so geometry edits reuse the PNGs.

BAKE_CACHE = os.path.abspath(args.bake_cache)
BIG_SURFACE = {"GlazeCeladon", "GlazeWhite"}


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


def uv_signature(obj):
    """Hash of the object's unwrap.

    The bake is rasterised through these UV islands, so a geometry edit that
    re-runs smart_project invalidates the texture even though the material graph
    and the object names are unchanged — without this the new islands can land in
    the black gaps of the old bake and the surface renders pitch black.
    """
    layer = obj.data.uv_layers.active
    if layer is None:
        return "no-uv"
    digest = hashlib.sha1(obj.name.encode())
    for loop in obj.data.loops:
        uv = layer.data[loop.index].uv
        digest.update(f"{uv.x:.4f},{uv.y:.4f};".encode())
    return digest.hexdigest()[:16]


def material_signature(mat, size, objs=()):
    parts = [mat.name, str(size), "objects:" + "|".join(sorted(o.name for o in objs)),
             "uv:" + "|".join(f"{o.name}={uv_signature(o)}" for o in sorted(objs, key=lambda o: o.name))]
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
            # Write through a temporary path: Blender caches image buffers by
            # filepath, and a bake leaves a linear buffer behind under `path`,
            # so re-loading `path` would hand back that buffer and render one
            # gamma step too dark. A path that was never loaded has no cache.
            tmp = path + ".baketmp.png"
            img.filepath_raw = tmp
            img.file_format = "PNG"
            img.save()
            os.replace(tmp, path)
            node.image = bpy.data.images.load(path, check_existing=False)
            bpy.data.images.remove(img)
            baked += 1

        node.image.pack()
        node.interpolation = "Linear"
        bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
        for link in list(bsdf.inputs["Base Color"].links):
            mat.node_tree.links.remove(link)
        mat.node_tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])

    bpy.ops.object.select_all(action="DESELECT")
    # A bake can leave Cycles' shader cache pointing at the pre-bake image, which
    # renders a freshly baked material one gamma step darker than the same PNG
    # loaded from the cache. Tag every touched material so the next render
    # recompiles against the image node that is now wired up.
    for name, (mat, _objs) in by_mat.items():
        mat.node_tree.update_tag()
        mat.update_tag()
    bpy.context.view_layer.update()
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
bg.inputs["Color"].default_value = (0.86, 0.87, 0.88, 1.0)
bg.inputs["Strength"].default_value = 0.30


def aim(obj, loc, target):
    obj.location = mathutils.Vector(loc)
    obj.rotation_euler = (mathutils.Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


bpy.ops.object.light_add(type="AREA")          # big soft key, front-left-high
key = bpy.context.object
key.data.energy = 1.5
key.data.size = 0.45
key.data.color = (1.0, 0.97, 0.93)
aim(key, (0.30, -0.36, 0.52), (0, 0, 0.055))

bpy.ops.object.light_add(type="AREA")          # cool fill from the right
fill = bpy.context.object
fill.data.energy = 0.45
fill.data.size = 0.55
fill.data.color = (0.82, 0.89, 1.0)
aim(fill, (-0.42, -0.20, 0.22), (0, 0, 0.05))

bpy.ops.object.light_add(type="AREA")          # straight down: without it the cup is a black well
top = bpy.context.object
top.data.energy = 0.65
top.data.size = 0.18
top.data.color = (1.0, 0.99, 0.97)
top.location = (0.01, -0.02, 0.30)
top.rotation_euler = (0, 0, 0)

bpy.ops.object.light_add(type="AREA")          # rim to lift the handle edge
rim = bpy.context.object
rim.data.energy = 0.75
rim.data.size = 0.30
rim.data.color = (1.0, 0.98, 0.94)
aim(rim, (-0.12, 0.42, 0.34), (0, 0, 0.06))


# ── render ────────────────────────────────────────────────────────────────

VIEWS = {
    "three-quarter": (0.225, -0.290, 0.245),
    "front":         (0.0, -0.425, 0.135),
    "side":          (0.425, 0.0, 0.135),
    "back":          (0.17, 0.355, 0.26),
}
TARGET = mathutils.Vector((0.004, 0.0, 0.052))


def render_views(views, size, samples):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.device = "CPU"
    scene.cycles.max_bounces = 10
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
        cam.data.lens = 78
        scene.camera = cam

    for view in views:
        cam.location = mathutils.Vector(VIEWS[view])
        cam.rotation_euler = (TARGET - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = os.path.join(OUT, f"{view}.png")
        bpy.ops.render.render(write_still=True)
        print(f"[render] {view}.png")


# ── export ────────────────────────────────────────────────────────────────

def export_scene():
    blend_path = os.path.join(OUT, "mug.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    print(f"[saved] {blend_path}")

    # the studio floor is for renders only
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
