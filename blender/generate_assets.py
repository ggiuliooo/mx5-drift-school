#!/usr/bin/env python3
"""
Blender 4.0.2 Procedural Asset & PBR Pipeline — MX-5 NB Drift School
====================================================================
Genera modelli 3D scolpiti (veicoli + props) con smussi (bevel),
UV puliti e materiali Principled BSDF PBR (albedo, roughness, metallic,
normal map, clearcoat ed emissive HDR per selective bloom), esportando
in formato .glb ottimizzato con texture JPEG compresse.

Convenzione assi:
  - In Blender: fronte veicolo = -Y, retro = +Y, alto = +Z, suolo = Z=0.
  - Con export_yup=True in glTF: Three.js riceve fronte = +Z, alto = +Y, suolo = Y=0.

Uso:
  blender --background --python blender/generate_assets.py
"""

import os
import math
import random
from array import array
import bpy
import bmesh
from mathutils import Vector, Matrix, Euler

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
OUT_DIR = os.path.join(ROOT_DIR, "assets", "models")
os.makedirs(OUT_DIR, exist_ok=True)


# =====================================================================
#  1. UTILITY SCENA, TEXTURE PBR PROCEDURALI (PURE PYTHON) & MATERIALI
# =====================================================================

def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def create_image_from_flat(name, w, h, flat_rgba, is_srgb=True):
    """Crea un bpy.data.images packed da array('f') / lista flat RGBA in [0, 1]."""
    img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    img.colorspace_settings.name = 'sRGB' if is_srgb else 'Non-Color'
    img.pixels.foreach_set(flat_rgba)
    img.pack()
    return img


def height_to_normal_flat(height, sz, strength=2.2):
    """Converte heightmap 2D tileable (lista flat lunghezza sz*sz) in normal map OpenGL RGBA."""
    out = array('f', [0.0]) * (sz * sz * 4)
    mask = sz - 1
    for y in range(sz):
        ym = ((y - 1) & mask) * sz
        yp = ((y + 1) & mask) * sz
        y0 = y * sz
        for x in range(sz):
            dx = height[y0 + ((x + 1) & mask)] - height[y0 + ((x - 1) & mask)]
            dy = height[yp + x] - height[ym + x]
            nx = -dx * strength
            ny = -dy * strength
            inv = 1.0 / math.sqrt(nx * nx + ny * ny + 1.0)
            idx = (y0 + x) * 4
            out[idx]     = nx * inv * 0.5 + 0.5
            out[idx + 1] = ny * inv * 0.5 + 0.5
            out[idx + 2] = inv * 0.5 + 0.5
            out[idx + 3] = 1.0
    return out


def gray_to_rgba_flat(vals):
    n = len(vals)
    out = array('f', [1.0]) * (n * 4)
    for i, v in enumerate(vals):
        c = 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)
        j = i * 4
        out[j] = c
        out[j + 1] = c
        out[j + 2] = c
        out[j + 3] = 1.0
    return out


def tileable_noise(sz, freq, seed):
    rng = random.Random(seed)
    grid = [rng.random() for _ in range(freq * freq)]
    out = [0.0] * (sz * sz)
    inv_sz = freq / float(sz)
    for y in range(sz):
        fy = y * inv_sz
        y0 = int(fy) % freq
        y1 = (y0 + 1) % freq
        ty = fy - int(fy)
        sy = ty * ty * (3.0 - 2.0 * ty)
        row0 = y0 * freq
        row1 = y1 * freq
        out_row = y * sz
        for x in range(sz):
            fx = x * inv_sz
            x0 = int(fx) % freq
            x1 = (x0 + 1) % freq
            tx = fx - int(fx)
            sx = tx * tx * (3.0 - 2.0 * tx)
            top = grid[row0 + x0] * (1.0 - sx) + grid[row0 + x1] * sx
            bot = grid[row1 + x0] * (1.0 - sx) + grid[row1 + x1] * sx
            out[out_row + x] = top * (1.0 - sy) + bot * sy
    return out


def tileable_fbm(sz, seed, octaves=4, base_freq=4):
    acc = [0.0] * (sz * sz)
    amp = 0.5
    tot = 0.0
    freq = base_freq
    for i in range(octaves):
        layer = tileable_noise(sz, min(sz, freq), seed + i * 997)
        for k in range(sz * sz):
            acc[k] += layer[k] * amp
        tot += amp
        amp *= 0.5
        freq *= 2
    inv = 1.0 / max(tot, 1e-6)
    return [v * inv for v in acc]


def build_pbr_textures():
    """Genera texture PBR compatte (128x128 tileable) per vernice, carbonio, gomma, cemento e tessuto."""
    tex = {}
    sz = 128
    n = sz * sz

    # 1. Car paint micro-flake + orange peel normal & micro-roughness
    rng = random.Random(101)
    peel = tileable_fbm(sz, 11, octaves=3, base_freq=8)
    h_paint = [0.0] * n
    r_paint = [0.0] * n
    for i in range(n):
        fl = rng.gauss(0.0, 0.11)
        h_paint[i] = peel[i] * 0.65 + fl * 0.35
        r_paint[i] = max(0.10, min(0.32, 0.16 + peel[i] * 0.06 + abs(fl) * 0.08))
    tex['paint_normal'] = create_image_from_flat("PaintNormal", sz, sz, height_to_normal_flat(h_paint, sz, 0.85), is_srgb=False)
    tex['paint_rough'] = create_image_from_flat("PaintRough", sz, sz, gray_to_rgba_flat(r_paint), is_srgb=False)

    # 2. Carbon fiber 2x2 twill weave (albedo, normal, roughness)
    h_carb = [0.0] * n
    r_carb = [0.0] * n
    rgba_ca = array('f', [1.0]) * (n * 4)
    cell = 4
    for y in range(sz):
        v = (y // cell) % 4
        fv = (y % cell) / float(cell)
        sin_fv = math.sin(fv * math.pi)
        row = y * sz
        for x in range(sz):
            u = (x // cell) % 4
            fu = (x % cell) / float(cell)
            warp = 1.0 if ((u + v) % 4) < 2 else 0.0
            strand = sin_fv if warp > 0.5 else math.sin(fu * math.pi)
            hv = warp * 0.45 + strand * 0.55
            idx = row + x
            h_carb[idx] = hv
            r_carb[idx] = max(0.18, min(0.48, 0.38 - strand * 0.12))
            cv = 0.055 + hv * 0.065
            j = idx * 4
            rgba_ca[j]     = cv * 0.96
            rgba_ca[j + 1] = cv * 0.98
            rgba_ca[j + 2] = cv * 1.04
            rgba_ca[j + 3] = 1.0
    tex['carbon_normal'] = create_image_from_flat("CarbonNormal", sz, sz, height_to_normal_flat(h_carb, sz, 2.4), is_srgb=False)
    tex['carbon_albedo'] = create_image_from_flat("CarbonAlbedo", sz, sz, rgba_ca, is_srgb=True)
    tex['carbon_rough'] = create_image_from_flat("CarbonRough", sz, sz, gray_to_rgba_flat(r_carb), is_srgb=False)

    # 3. Tire rubber tread & sidewall grain
    fb_t = tileable_fbm(sz, 33, octaves=4, base_freq=8)
    h_tire = [0.0] * n
    r_tire = [0.0] * n
    for y in range(sz):
        row = y * sz
        for x in range(sz):
            idx = row + x
            g_u = 0.45 if (x % 16) < 3 else 0.0
            g_d = 0.30 if ((x + y * 2) % 12) < 2 else 0.0
            hv = max(0.0, min(1.0, fb_t[idx] * 0.45 + 0.55 - max(g_u, g_d)))
            h_tire[idx] = hv
            r_tire[idx] = max(0.68, min(0.96, 0.76 + (1.0 - hv) * 0.18))
    tex['tire_normal'] = create_image_from_flat("TireNormal", sz, sz, height_to_normal_flat(h_tire, sz, 2.6), is_srgb=False)
    tex['tire_rough'] = create_image_from_flat("TireRough", sz, sz, gray_to_rgba_flat(r_tire), is_srgb=False)

    # 4. Cast concrete (neutral bright base so InstancedMesh color tints red/white cleanly)
    n1 = tileable_fbm(sz, 77, octaves=4, base_freq=6)
    streak = tileable_noise(sz, 8, 88)
    h_conc = [0.0] * n
    r_conc = [0.0] * n
    rgba_conc = array('f', [1.0]) * (n * 4)
    for i in range(n):
        pore = 0.35 if rng.random() < 0.025 else 0.0
        hv = max(0.0, min(1.0, n1[i] * 0.78 - pore + streak[i] * 0.15))
        h_conc[i] = hv
        r_conc[i] = max(0.70, min(0.98, 0.78 + (1.0 - hv) * 0.20))
        al = max(0.42, min(0.94, 0.76 + (hv - 0.5) * 0.24 - pore * 0.28))
        j = i * 4
        rgba_conc[j]     = al
        rgba_conc[j + 1] = al * 0.995
        rgba_conc[j + 2] = al * 0.985
        rgba_conc[j + 3] = 1.0
    tex['conc_normal'] = create_image_from_flat("ConcNormal", sz, sz, height_to_normal_flat(h_conc, sz, 3.0), is_srgb=False)
    tex['conc_albedo'] = create_image_from_flat("ConcAlbedo", sz, sz, rgba_conc, is_srgb=True)
    tex['conc_rough'] = create_image_from_flat("ConcRough", sz, sz, gray_to_rgba_flat(r_conc), is_srgb=False)

    # 5. Canvas / soft-top & paddock fabric weave
    fb_f = tileable_fbm(sz, 55, octaves=3, base_freq=6)
    h_fab = [0.0] * n
    for y in range(sz):
        sy = math.sin(y * math.pi * 0.5)
        row = y * sz
        for x in range(sz):
            idx = row + x
            weave = 0.5 + 0.25 * math.sin(x * math.pi * 0.5) + 0.25 * sy
            h_fab[idx] = weave * 0.55 + fb_f[idx] * 0.45
    tex['fabric_normal'] = create_image_from_flat("FabricNormal", sz, sz, height_to_normal_flat(h_fab, sz, 1.8), is_srgb=False)

    return tex


def make_pbr_mat(name, base_color=(0.8, 0.8, 0.8, 1.0), metallic=0.0, roughness=0.5,
                 coat=0.0, coat_rough=0.08, emission=None, emission_strength=0.0,
                 alpha=1.0, albedo_img=None, rough_img=None, normal_img=None,
                 normal_strength=1.0, uv_scale=1.0):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (500, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    bsdf.inputs["Base Color"].default_value = base_color
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat
        bsdf.inputs["Coat Roughness"].default_value = coat_rough
    if emission is not None and emission_strength > 0.0:
        bsdf.inputs["Emission Color"].default_value = (*emission[:3], 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    if alpha < 0.999:
        bsdf.inputs["Alpha"].default_value = alpha
        mat.blend_method = 'BLEND'

    tex_coord = None
    mapping = None
    if albedo_img or rough_img or normal_img:
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-650, 0)
        mapping = nt.nodes.new("ShaderNodeMapping")
        mapping.location = (-460, 0)
        mapping.inputs["Scale"].default_value = (uv_scale, uv_scale, uv_scale)
        nt.links.new(tex_coord.outputs["UV"], mapping.inputs["Vector"])

    if albedo_img is not None:
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = albedo_img
        tn.location = (-220, 220)
        nt.links.new(mapping.outputs["Vector"], tn.inputs["Vector"])
        if base_color != (1.0, 1.0, 1.0, 1.0):
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type = 'RGBA'
            mix.blend_type = 'MULTIPLY'
            mix.inputs["Factor"].default_value = 1.0
            mix.inputs["B"].default_value = base_color
            mix.location = (-10, 220)
            nt.links.new(tn.outputs["Color"], mix.inputs["A"])
            nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
        else:
            nt.links.new(tn.outputs["Color"], bsdf.inputs["Base Color"])

    if rough_img is not None:
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = rough_img
        tn.location = (-220, -20)
        nt.links.new(mapping.outputs["Vector"], tn.inputs["Vector"])
        nt.links.new(tn.outputs["Color"], bsdf.inputs["Roughness"])

    if normal_img is not None:
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = normal_img
        tn.location = (-220, -260)
        nt.links.new(mapping.outputs["Vector"], tn.inputs["Vector"])
        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nmap.location = (0, -260)
        nmap.inputs["Strength"].default_value = normal_strength
        nt.links.new(tn.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    return mat


# =====================================================================
#  2. HELPER GEOMETRICI (LOFT SCOLPITO, BOX UV, SMUSSATURA, RUOTE)
# =====================================================================

def auto_box_uv(bm, scale=0.65):
    """Genera coordinate UV cubiche pulite e senza stretching su ogni faccia."""
    uv_layer = bm.loops.layers.uv.verify()
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for loop in f.loops:
            co = loop.vert.co
            if az >= ax and az >= ay:
                u, v = co.x * scale, co.y * scale
            elif ax >= ay:
                u, v = co.y * scale, co.z * scale
            else:
                u, v = co.x * scale, co.z * scale
            loop[uv_layer].uv = (u, v)


def finalize_mesh_obj(name, bm, mat, smooth=True, subsurf_levels=0, bevel_width=0.0,
                      bevel_segments=2, uv_scale=0.65, location=(0, 0, 0), parent=None):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    auto_box_uv(bm, scale=uv_scale)
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()

    if smooth:
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    if mat is not None:
        obj.data.materials.append(mat)
    if parent is not None:
        obj.parent = parent

    if bevel_width > 0.0:
        mod = obj.modifiers.new("Bevel", 'BEVEL')
        mod.width = bevel_width
        mod.segments = bevel_segments
        mod.limit_method = 'ANGLE'
        mod.angle_limit = math.radians(32.0)
        mod.use_clamp_overlap = True

    if subsurf_levels > 0:
        mod = obj.modifiers.new("Subsurf", 'SUBSURF')
        mod.levels = subsurf_levels
        mod.render_levels = subsurf_levels

    # Auto-smooth / weighted normals per riflessi automobilistici puliti
    if smooth:
        mesh.use_auto_smooth = True
        mesh.auto_smooth_angle = math.radians(48.0)

    return obj


def build_lofted_hull(name, stations, mat, subsurf_levels=1, uv_scale=0.55, parent=None):
    """
    Costruisce una scocca 3D organica da una lista di sezioni trasversali lungo Y.
    Ogni stazione è (y_pos, [(x0, z0), (x1, z1), ...]) sul lato destro/sinistro (x >= 0)
    dal centro-fondo (x=0, z_bot) al centro-tetto/cofano (x=0, z_top).
    Viene specchiata automaticamente su entrambi i lati formando un solido chiuso e continuo.
    """
    bm = bmesh.new()
    rings = []
    for y_pos, half_pts in stations:
        # Costruisce l'anello completo: centro-basso -> lato +X -> centro-alto -> lato -X
        ring_coords = []
        for x, z in half_pts:
            ring_coords.append((x, y_pos, z))
        # Specchia i punti interni (escludendo primo e ultimo che hanno x == 0)
        for x, z in reversed(half_pts[1:-1]):
            ring_coords.append((-x, y_pos, z))
        verts = [bm.verts.new(c) for c in ring_coords]
        rings.append(verts)

    n_ring = len(rings[0])
    for i in range(len(rings) - 1):
        r0 = rings[i]
        r1 = rings[i + 1]
        for j in range(n_ring):
            jn = (j + 1) % n_ring
            try:
                bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
            except ValueError:
                pass

    # Chiudi muso (primo anello) e coda (ultimo anello) con fan verso il centroide
    for idx, flip in [(0, True), (-1, False)]:
        ring = rings[idx]
        center = sum((v.co for v in ring), Vector((0, 0, 0))) / len(ring)
        cv = bm.verts.new(center)
        for j in range(n_ring):
            jn = (j + 1) % n_ring
            tri = (cv, ring[jn], ring[j]) if flip else (cv, ring[j], ring[jn])
            try:
                bm.faces.new(tri)
            except ValueError:
                pass

    return finalize_mesh_obj(name, bm, mat, smooth=True, subsurf_levels=subsurf_levels,
                             uv_scale=uv_scale, parent=parent)


def make_beveled_box(name, size, center, mat, bevel=0.015, rot=(0, 0, 0), uv_scale=1.0, parent=None):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    sx, sy, sz = size
    for v in bm.verts:
        v.co.x *= sx
        v.co.y *= sy
        v.co.z *= sz
    if rot != (0, 0, 0):
        m = Euler(rot, 'XYZ').to_matrix().to_4x4()
        bmesh.ops.transform(bm, matrix=m, verts=bm.verts)
    bmesh.ops.translate(bm, vec=Vector(center), verts=bm.verts)
    return finalize_mesh_obj(name, bm, mat, smooth=True, bevel_width=bevel, bevel_segments=2,
                             uv_scale=uv_scale, parent=parent)


def make_cylinder_part(name, r1, r2, depth, segs, center, mat, rot=(0, 0, 0), bevel=0.0, parent=None):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs,
                          radius1=r1, radius2=r2, depth=depth)
    if rot != (0, 0, 0):
        m = Euler(rot, 'XYZ').to_matrix().to_4x4()
        bmesh.ops.transform(bm, matrix=m, verts=bm.verts)
    bmesh.ops.translate(bm, vec=Vector(center), verts=bm.verts)
    return finalize_mesh_obj(name, bm, mat, smooth=True, bevel_width=bevel, bevel_segments=2, parent=parent)


def build_detailed_wheel(name, radius, width, is_left, n_spokes,
                         tire_mat, rim_mat, rotor_mat, caliper_mat,
                         location, parent=None, cap_mat=None):
    """
    Costruisce una ruota completa orientata lungo l'asse X (per Three.js rotation.x = spin):
    - Pneumatico a spalla curva con battistrada UV
    - Cerchio concavo multi-razza + coppetta centrale
    - Disco freno ventilato
    - Oggetto separato Caliper_* non rotante (pinza freno Brembo)
    """
    side = 1.0 if is_left else -1.0  # faccia esterna della ruota verso +X se sx, -X se dx

    # 1. Pneumatico (profilo rivolto attorno ad asse X)
    bm_t = bmesh.new()
    r_in = radius * 0.65
    r_mid = radius * 0.94
    r_out = radius
    hw = width * 0.5
    # Sezione trasversale (x_axial, r_radial) del copertone
    profile = [
        (-hw * 0.84, r_in),
        (-hw * 1.00, r_in + (r_out - r_in) * 0.35),
        (-hw * 0.98, r_mid),
        (-hw * 0.84, r_out),
        (0.0,        r_out * 1.008),
        ( hw * 0.84, r_out),
        ( hw * 0.98, r_mid),
        ( hw * 1.00, r_in + (r_out - r_in) * 0.35),
        ( hw * 0.84, r_in),
    ]
    segs = 24
    rings = []
    for s in range(segs):
        ang = (s / segs) * math.tau
        ca, sa = math.cos(ang), math.sin(ang)
        ring = [bm_t.verts.new((px, ca * pr, sa * pr)) for (px, pr) in profile]
        rings.append(ring)
    np_p = len(profile)
    for s in range(segs):
        r0 = rings[s]
        r1 = rings[(s + 1) % segs]
        for j in range(np_p):
            jn = (j + 1) % np_p
            bm_t.faces.new((r0[j], r0[jn], r1[jn], r1[j]))

    # 2. Canale cerchio + razze scolpite + mozzo (mesh unica multi-materiale per zero extra draw call)
    bmesh.ops.recalc_face_normals(bm_t, faces=bm_t.faces)
    auto_box_uv(bm_t, scale=1.8)
    for f in bm_t.faces:
        f.material_index = 0  # tire

    bm_r = bmesh.new()
    # Barrel del cerchio
    rim_prof = [
        (-hw * 0.82, r_in * 1.01),
        ( hw * 0.82, r_in * 1.01),
        ( hw * 0.82, r_in * 0.92),
        (-hw * 0.82, r_in * 0.92),
    ]
    rrings = []
    for s in range(segs):
        ang = (s / segs) * math.tau
        ca, sa = math.cos(ang), math.sin(ang)
        rrings.append([bm_r.verts.new((px, ca * pr, sa * pr)) for (px, pr) in rim_prof])
    for s in range(segs):
        r0 = rrings[s]
        r1 = rrings[(s + 1) % segs]
        for j in range(4):
            jn = (j + 1) % 4
            bm_r.faces.new((r0[j], r0[jn], r1[jn], r1[j]))

    # Mozzo centrale concavo con coprimozzo personalizzato (es. logo BMW / Ferrari / Center-Lock)
    hub_mat = Matrix.Translation((side * hw * 0.56, 0, 0)) @ Matrix.Rotation(math.pi * 0.5, 4, 'Y')
    bmesh.ops.create_cone(bm_r, cap_ends=True, cap_tris=False, segments=14,
                          radius1=r_in * 0.30, radius2=r_in * 0.24, depth=hw * 0.35, matrix=hub_mat)

    # Razze a Y / mesh CSL / 5 razze con concavità verso l'interno
    spoke_len = r_in * 0.87
    spoke_w = 0.017 if n_spokes >= 12 else (0.022 if n_spokes >= 8 else 0.036)
    spoke_t = 0.022
    for k in range(n_spokes):
        ang = (k / n_spokes) * math.tau
        if n_spokes >= 10:
            # Coppie a Y (10 razze supercar o 12 razze mesh BMW M3 CSL)
            pair_off = (0.052 if n_spokes >= 12 else 0.068) * (1.0 if (k % 2 == 0) else -1.0)
            ang_out = ang + pair_off
        else:
            ang_out = ang
        cy = math.cos(ang_out) * (spoke_len * 0.54)
        cz = math.sin(ang_out) * (spoke_len * 0.54)
        sm = (Matrix.Translation((side * hw * 0.68, cy, cz))
              @ Matrix.Rotation(ang_out, 4, 'X')
              @ Matrix.Rotation(side * -0.14, 4, 'Z')
              @ Matrix.Diagonal((spoke_t, spoke_len * 0.87, spoke_w, 1.0)))
        bmesh.ops.create_cube(bm_r, size=1.0, matrix=sm)

    bmesh.ops.recalc_face_normals(bm_r, faces=bm_r.faces)
    auto_box_uv(bm_r, scale=2.2)
    for f in bm_r.faces:
        f.material_index = 1  # rim

    # 3. Disco freno forato
    bm_d = bmesh.new()
    disc_m = Matrix.Translation((side * hw * 0.22, 0, 0)) @ Matrix.Rotation(math.pi * 0.5, 4, 'Y')
    bmesh.ops.create_cone(bm_d, cap_ends=True, cap_tris=False, segments=20,
                          radius1=r_in * 0.84, radius2=r_in * 0.84, depth=0.028, matrix=disc_m)
    bmesh.ops.recalc_face_normals(bm_d, faces=bm_d.faces)
    auto_box_uv(bm_d, scale=3.0)
    for f in bm_d.faces:
        f.material_index = 2  # rotor

    # 3b. Coprimozzo centrale (opzionale: es. roundel BMW, scudetto giallo Ferrari, dado center-lock)
    bm_cap = None
    if cap_mat is not None:
        bm_cap = bmesh.new()
        cap_m = Matrix.Translation((side * hw * 0.76, 0, 0)) @ Matrix.Rotation(math.pi * 0.5, 4, 'Y')
        bmesh.ops.create_cone(bm_cap, cap_ends=True, cap_tris=False, segments=12,
                              radius1=r_in * 0.16, radius2=r_in * 0.14, depth=0.024, matrix=cap_m)
        bmesh.ops.recalc_face_normals(bm_cap, faces=bm_cap.faces)
        auto_box_uv(bm_cap, scale=4.0)
        for f in bm_cap.faces:
            f.material_index = 3

    # Unisce gomma + cerchio + disco (+ coprimozzo) in una singola mesh multi-materiale per la ruota
    mesh = bpy.data.meshes.new(name + "_Mesh")
    me_t = bpy.data.meshes.new("_tmp_t"); bm_t.to_mesh(me_t); bm_t.free()
    me_r = bpy.data.meshes.new("_tmp_r"); bm_r.to_mesh(me_r); bm_r.free()
    me_d = bpy.data.meshes.new("_tmp_d"); bm_d.to_mesh(me_d); bm_d.free()
    bm_all = bmesh.new()
    bm_all.from_mesh(me_t)
    bm_all.from_mesh(me_r)
    bm_all.from_mesh(me_d)
    bpy.data.meshes.remove(me_t)
    bpy.data.meshes.remove(me_r)
    bpy.data.meshes.remove(me_d)
    if bm_cap is not None:
        me_c = bpy.data.meshes.new("_tmp_c"); bm_cap.to_mesh(me_c); bm_cap.free()
        bm_all.from_mesh(me_c)
        bpy.data.meshes.remove(me_c)

    bm_all.to_mesh(mesh)
    bm_all.free()
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.use_auto_smooth = True
    mesh.auto_smooth_angle = math.radians(45.0)
    mesh.materials.append(tire_mat)
    mesh.materials.append(rim_mat)
    mesh.materials.append(rotor_mat)
    if cap_mat is not None:
        mesh.materials.append(cap_mat)
    mesh.update()

    w_obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(w_obj)
    w_obj.location = location
    if parent is not None:
        w_obj.parent = parent

    # 4. Pinza freno Brembo/OEM statica (non ruota con la gomma)
    cal_name = name.replace("Wheel_", "Caliper_")
    bm_c = bmesh.new()
    bmesh.ops.create_cube(bm_c, size=1.0)
    for v in bm_c.verts:
        v.co.x = v.co.x * 0.062 + side * hw * 0.25
        v.co.y = v.co.y * 0.088 + r_in * 0.54
        v.co.z = v.co.z * 0.145 + r_in * 0.22
    cal_obj = finalize_mesh_obj(cal_name, bm_c, caliper_mat, smooth=True,
                                bevel_width=0.012, bevel_segments=2,
                                location=location, parent=parent)
    return w_obj, cal_obj


def add_shared_exterior_details(prefix, body_grp, dark_mat, seat_y, seat_z, wiper_y, wiper_z,
                                handle_mat=None, handle_pos=None):
    """Dettagli uniformi per tutte e 6 le auto: poggiatesta interni, tergicristallo e maniglie a filo."""
    for sx in (-1.0, 1.0):
        # Poggiatesta sedili sportivi visibili in trasparenza attraverso il vetro fumé
        make_beveled_box(f"{prefix}_Headrest_{'L' if sx > 0 else 'R'}", (0.20, 0.12, 0.22),
                         (sx * 0.30, seat_y, seat_z), dark_mat, bevel=0.035, rot=(-0.18, 0, 0), parent=body_grp)
    # Doppio tergicristallo adagiato alla base del parabrezza
    make_beveled_box(f"{prefix}_WiperBase", (0.94, 0.035, 0.024), (0.0, wiper_y, wiper_z),
                     dark_mat, bevel=0.005, rot=(0.15, 0, 0), parent=body_grp)
    if handle_mat is not None and handle_pos is not None:
        hx, hy, hz = handle_pos
        for sx in (-1.0, 1.0):
            make_beveled_box(f"{prefix}_DoorHandle_{'L' if sx > 0 else 'R'}", (0.032, 0.16, 0.032),
                             (sx * hx, hy, hz), handle_mat, bevel=0.008, parent=body_grp)


def export_glb(filepath):
    """Esporta la scena corrente in .glb ottimizzato con texture JPEG compresse."""
    bpy.ops.export_scene.gltf(
        filepath=filepath,
        export_format='GLB',
        export_yup=True,
        export_apply=True,
        export_texcoords=True,
        export_normals=True,
        export_materials='EXPORT',
        export_image_format='JPEG',
        export_jpeg_quality=82,
        export_draco_mesh_compression_enable=False,
    )
    # Calcola statistiche triangoli + dimensione file
    tris = 0
    deps = bpy.context.evaluated_depsgraph_get()
    for obj in bpy.data.objects:
        if obj.type == 'MESH':
            ev = obj.evaluated_get(deps)
            me = ev.to_mesh()
            me.calc_loop_triangles()
            tris += len(me.loop_triangles)
            ev.to_mesh_clear()
    kb = os.path.getsize(filepath) / 1024.0
    print(f"  [OK] {os.path.basename(filepath):24s} -> {tris:5d} tris | {kb:6.1f} KB")
    return tris, kb


# =====================================================================
#  3. VEICOLO 1: FERRARI SF90 STRADALE (Rosso Corsa + Aero Carbonio)
# =====================================================================

def generate_ferrari_sf90():
    clear_scene()
    tex = build_pbr_textures()

    paint_mat = make_pbr_mat("FerrariPaint", base_color=(0.76, 0.035, 0.04, 1.0),
                             metallic=0.38, roughness=0.20, coat=1.0, coat_rough=0.05,
                             rough_img=tex['paint_rough'], normal_img=tex['paint_normal'],
                             normal_strength=0.18, uv_scale=4.0)
    carbon_mat = make_pbr_mat("FerrariCarbon", base_color=(1.0, 1.0, 1.0, 1.0),
                              metallic=0.22, roughness=0.36, coat=0.55, coat_rough=0.14,
                              albedo_img=tex['carbon_albedo'], rough_img=tex['carbon_rough'],
                              normal_img=tex['carbon_normal'], normal_strength=0.65, uv_scale=10.0)
    glass_mat = make_pbr_mat("FerrariGlass", base_color=(0.04, 0.06, 0.09, 1.0),
                             metallic=0.12, roughness=0.06, coat=1.0, coat_rough=0.03, alpha=0.84)
    dark_mat = make_pbr_mat("FerrariInterior", base_color=(0.04, 0.042, 0.048, 1.0),
                            metallic=0.05, roughness=0.82)
    chrome_mat = make_pbr_mat("FerrariExhaust", base_color=(0.78, 0.80, 0.84, 1.0),
                              metallic=0.95, roughness=0.18)
    head_mat = make_pbr_mat("FerrariHeadLED", base_color=(1.0, 0.98, 0.92, 1.0),
                            roughness=0.12, emission=(1.0, 0.96, 0.86), emission_strength=2.6)
    tail_mat = make_pbr_mat("FerrariTailLED", base_color=(0.95, 0.05, 0.05, 1.0),
                            roughness=0.15, emission=(1.0, 0.06, 0.04), emission_strength=2.8)
    shield_mat = make_pbr_mat("FerrariShield", base_color=(0.95, 0.78, 0.05, 1.0),
                              metallic=0.25, roughness=0.25, coat=0.8)
    tire_mat = make_pbr_mat("TireRubber", base_color=(0.045, 0.048, 0.052, 1.0),
                            roughness=0.86, rough_img=tex['tire_rough'],
                            normal_img=tex['tire_normal'], normal_strength=0.8, uv_scale=3.0)
    rim_mat = make_pbr_mat("FerrariRim", base_color=(0.14, 0.15, 0.18, 1.0),
                           metallic=0.88, roughness=0.24, coat=0.4)
    rotor_mat = make_pbr_mat("BrakeRotor", base_color=(0.48, 0.50, 0.54, 1.0),
                             metallic=0.85, roughness=0.36)
    caliper_mat = make_pbr_mat("BremboYellow", base_color=(0.95, 0.72, 0.04, 1.0),
                               metallic=0.25, roughness=0.28, coat=0.7)

    body_grp = bpy.data.objects.new("CarBody", None)
    bpy.context.collection.objects.link(body_grp)

    # Scocca SF90 scolpita (fronte a -Y = -2.28, retro a +Y = +2.22, 13 stazioni longitudinali)
    stations = [
        (-2.26, [(0.0, 0.18), (0.58, 0.19), (0.76, 0.27), (0.72, 0.37), (0.44, 0.42), (0.0, 0.43)]),
        (-2.06, [(0.0, 0.17), (0.74, 0.19), (0.91, 0.34), (0.88, 0.50), (0.56, 0.54), (0.0, 0.50)]),
        (-1.68, [(0.0, 0.17), (0.82, 0.20), (0.98, 0.42), (0.95, 0.65), (0.64, 0.64), (0.0, 0.58)]),
        (-1.28, [(0.0, 0.18), (0.82, 0.22), (0.99, 0.48), (0.96, 0.74), (0.68, 0.71), (0.0, 0.65)]),
        (-0.82, [(0.0, 0.18), (0.84, 0.22), (0.96, 0.44), (0.94, 0.72), (0.68, 0.74), (0.0, 0.71)]),
        (-0.32, [(0.0, 0.18), (0.84, 0.22), (0.93, 0.44), (0.91, 0.72), (0.66, 0.75), (0.0, 0.73)]),
        ( 0.24, [(0.0, 0.18), (0.85, 0.22), (0.95, 0.46), (0.93, 0.76), (0.68, 0.79), (0.0, 0.76)]),
        ( 0.76, [(0.0, 0.19), (0.86, 0.23), (0.99, 0.50), (0.97, 0.84), (0.72, 0.85), (0.0, 0.80)]),
        ( 1.26, [(0.0, 0.20), (0.86, 0.25), (1.00, 0.52), (0.98, 0.86), (0.74, 0.87), (0.0, 0.82)]),
        ( 1.74, [(0.0, 0.22), (0.82, 0.28), (0.96, 0.52), (0.94, 0.84), (0.70, 0.84), (0.0, 0.80)]),
        ( 2.10, [(0.0, 0.25), (0.76, 0.30), (0.90, 0.52), (0.88, 0.78), (0.64, 0.79), (0.0, 0.77)]),
        ( 2.22, [(0.0, 0.30), (0.68, 0.34), (0.82, 0.52), (0.80, 0.73), (0.56, 0.74), (0.0, 0.73)]),
    ]
    build_lofted_hull("SF90_Hull", stations, paint_mat, subsurf_levels=1, uv_scale=0.6, parent=body_grp)

    # Abitacolo / visiera nera scolpita (windshield + tetto + montanti flying buttress)
    canopy_stations = [
        (-0.88, [(0.0, 0.68), (0.56, 0.70), (0.54, 0.73), (0.0, 0.74)]),
        (-0.42, [(0.0, 0.71), (0.64, 0.74), (0.56, 0.96), (0.0, 1.00)]),
        ( 0.08, [(0.0, 0.73), (0.63, 0.76), (0.52, 1.13), (0.0, 1.17)]),
        ( 0.58, [(0.0, 0.75), (0.58, 0.78), (0.48, 1.12), (0.0, 1.16)]),
        ( 1.06, [(0.0, 0.77), (0.52, 0.80), (0.42, 0.98), (0.0, 0.96)]),
        ( 1.54, [(0.0, 0.78), (0.42, 0.80), (0.34, 0.85), (0.0, 0.83)]),
    ]
    build_lofted_hull("SF90_CanopyGlass", canopy_stations, glass_mat, subsurf_levels=1, uv_scale=0.8, parent=body_grp)

    # Tetto superiore bicolore nero/carbonio Assetto Fiorano scolpito flush sul padiglione (senza compenetrazioni)
    sf_roof_stations = [
        (-0.18, [(0.0, 1.05), (0.50, 1.03), (0.48, 1.080), (0.0, 1.110)]),
        ( 0.14, [(0.0, 1.11), (0.50, 1.09), (0.47, 1.158), (0.0, 1.190)]),
        ( 0.56, [(0.0, 1.10), (0.47, 1.08), (0.44, 1.146), (0.0, 1.176)]),
        ( 0.86, [(0.0, 1.03), (0.42, 1.01), (0.40, 1.055), (0.0, 1.072)]),
    ]
    build_lofted_hull("SF90_RoofPanel", sf_roof_stations, carbon_mat, subsurf_levels=1, uv_scale=1.0, parent=body_grp)
    # Scudetto Ferrari anteriore sul muso + dettagli cabina/tergicristalli
    make_beveled_box("SF90_NoseBadge", (0.075, 0.095, 0.016), (0.0, -2.06, 0.515), shield_mat, bevel=0.005, rot=(-0.22, 0, 0), parent=body_grp)
    add_shared_exterior_details("SF90", body_grp, dark_mat, seat_y=0.38, seat_z=0.92, wiper_y=-0.84, wiper_z=0.745,
                                handle_mat=dark_mat, handle_pos=(0.91, 0.14, 0.68))

    # Splitter anteriore, fondo piatto e minigonne in fibra di carbonio
    make_beveled_box("SF90_FrontSplitter", (1.88, 0.44, 0.055), (0.0, -2.14, 0.165), carbon_mat, bevel=0.015, parent=body_grp)
    make_beveled_box("SF90_Underbody", (1.66, 3.85, 0.06), (0.0, -0.02, 0.16), dark_mat, bevel=0.01, parent=body_grp)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"SF90_Skirt_{'L' if sx > 0 else 'R'}", (0.12, 2.26, 0.075), (sx * 0.92, -0.02, 0.19), carbon_mat, bevel=0.018, parent=body_grp)
        # Presa d'aria laterale scolpita dietro la portiera
        make_beveled_box(f"SF90_SideIntake_{'L' if sx > 0 else 'R'}", (0.10, 0.56, 0.24), (sx * 0.94, 0.66, 0.64), carbon_mat, bevel=0.02, rot=(0.18, 0, sx * -0.10), parent=body_grp)
        # Specchietto aerodinamico su stelo in carbonio
        make_beveled_box(f"SF90_MirStalk_{'L' if sx > 0 else 'R'}", (0.045, 0.07, 0.14), (sx * 0.88, -0.44, 0.76), carbon_mat, bevel=0.008, rot=(0, sx * 0.22, 0), parent=body_grp)
        make_beveled_box(f"SF90_MirCap_{'L' if sx > 0 else 'R'}", (0.20, 0.12, 0.075), (sx * 0.97, -0.43, 0.83), paint_mat, bevel=0.022, parent=body_grp)
        # Scudetto Ferrari giallo sui parafanghi anteriori
        make_beveled_box(f"SF90_Shield_{'L' if sx > 0 else 'R'}", (0.015, 0.10, 0.13), (sx * 0.965, -0.78, 0.58), shield_mat, bevel=0.004, parent=body_grp)
        # Fari LED anteriori a C (sottili + emissive HDR)
        make_beveled_box(f"SF90_HeadHousing_{'L' if sx > 0 else 'R'}", (0.44, 0.22, 0.07), (sx * 0.58, -2.02, 0.49), dark_mat, bevel=0.012, rot=(0.24, 0, sx * 0.22), parent=body_grp)
        make_beveled_box(f"SF90_HeadLED_{'L' if sx > 0 else 'R'}", (0.40, 0.08, 0.036), (sx * 0.59, -2.09, 0.50), head_mat, bevel=0.008, rot=(0.20, 0, sx * 0.22), parent=body_grp)

    # Griglia anteriore bassa
    make_beveled_box("SF90_FrontGrille", (1.42, 0.14, 0.17), (0.0, -2.18, 0.27), dark_mat, bevel=0.015, parent=body_grp)

    # Fascia posteriore nera + 4 fanali quad-LED SF90 (HDR emissivi)
    make_beveled_box("SF90_RearFascia", (1.68, 0.12, 0.20), (0.0, 2.19, 0.62), dark_mat, bevel=0.018, parent=body_grp)
    for idx, sx in enumerate((-0.66, -0.42, 0.42, 0.66)):
        make_beveled_box(f"SF90_TailLED_{idx}", (0.18, 0.055, 0.085), (sx, 2.235, 0.62), tail_mat, bevel=0.012, parent=body_grp)

    # Spoiler posteriore attivo + estrattore carbonio a 7 pinne + scarichi centrali alti
    make_beveled_box("SF90_RearLip", (1.68, 0.20, 0.048), (0.0, 2.14, 0.78), carbon_mat, bevel=0.014, rot=(0.14, 0, 0), parent=body_grp)
    make_beveled_box("SF90_DiffuserBase", (1.62, 0.30, 0.22), (0.0, 2.12, 0.28), carbon_mat, bevel=0.015, parent=body_grp)
    for k in range(-3, 4):
        make_beveled_box(f"SF90_DiffFin_{k+3}", (0.024, 0.30, 0.21), (k * 0.22, 2.14, 0.26), carbon_mat, bevel=0.006, parent=body_grp)
    for idx, sx in enumerate((-0.20, 0.20)):
        make_cylinder_part(f"SF90_Exhaust_{idx}", 0.052, 0.052, 0.18, 16, (sx, 2.20, 0.50), chrome_mat, rot=(math.pi * 0.5, 0, 0), parent=body_grp)

    # Cofano motore posteriore con lamelle scure
    for k in range(4):
        make_beveled_box(f"SF90_EngineLouver_{k}", (0.72 - k * 0.05, 0.09, 0.025), (0.0, 1.05 + k * 0.18, 0.88 - k * 0.025), dark_mat, bevel=0.006, rot=(-0.12, 0, 0), parent=body_grp)

    # 4 Ruote indipendenti con coprimozzo giallo Ferrari
    wheel_specs = [
        ("Wheel_FR", (-0.90, -1.28, 0.32), 0.32, 0.25, False),
        ("Wheel_FL", ( 0.90, -1.28, 0.32), 0.32, 0.25, True),
        ("Wheel_RR", (-0.92,  1.26, 0.33), 0.33, 0.28, False),
        ("Wheel_RL", ( 0.92,  1.26, 0.33), 0.33, 0.28, True),
    ]
    for wname, pos, rad, wid, is_l in wheel_specs:
        build_detailed_wheel(wname, rad, wid, is_l, 10, tire_mat, rim_mat, rotor_mat, caliper_mat, pos, cap_mat=shield_mat)

    return export_glb(os.path.join(OUT_DIR, "ferrari_sf90.glb"))


# =====================================================================
#  4. VEICOLO 2: PORSCHE 911 GT3 RS (992 — Grigio Ghiaccio + Cerchi Rossi)
# =====================================================================

def generate_porsche_gt3rs():
    clear_scene()
    tex = build_pbr_textures()

    paint_mat = make_pbr_mat("PorschePaint", base_color=(0.76, 0.80, 0.84, 1.0),
                             metallic=0.42, roughness=0.20, coat=1.0, coat_rough=0.05,
                             rough_img=tex['paint_rough'], normal_img=tex['paint_normal'],
                             normal_strength=0.16, uv_scale=4.0)
    carbon_mat = make_pbr_mat("PorscheCarbon", base_color=(1.0, 1.0, 1.0, 1.0),
                              metallic=0.20, roughness=0.38, coat=0.50, coat_rough=0.15,
                              albedo_img=tex['carbon_albedo'], rough_img=tex['carbon_rough'],
                              normal_img=tex['carbon_normal'], normal_strength=0.65, uv_scale=10.0)
    glass_mat = make_pbr_mat("PorscheGlass", base_color=(0.04, 0.06, 0.09, 1.0),
                             metallic=0.12, roughness=0.06, coat=1.0, coat_rough=0.03, alpha=0.84)
    dark_mat = make_pbr_mat("PorscheTrim", base_color=(0.05, 0.052, 0.058, 1.0),
                            metallic=0.05, roughness=0.80)
    red_accent = make_pbr_mat("PorscheRedStripe", base_color=(0.78, 0.06, 0.08, 1.0),
                              metallic=0.25, roughness=0.28, coat=0.8)
    crest_mat = make_pbr_mat("PorscheCrest", base_color=(0.86, 0.64, 0.12, 1.0),
                             metallic=0.65, roughness=0.24, coat=0.8)
    chrome_mat = make_pbr_mat("PorscheExhaust", base_color=(0.76, 0.78, 0.82, 1.0),
                              metallic=0.95, roughness=0.20)
    head_mat = make_pbr_mat("PorscheHeadLED", base_color=(0.96, 0.98, 1.0, 1.0),
                            roughness=0.10, emission=(0.95, 0.98, 1.0), emission_strength=2.6)
    tail_mat = make_pbr_mat("PorscheTailBar", base_color=(0.98, 0.05, 0.05, 1.0),
                            roughness=0.12, emission=(1.0, 0.06, 0.05), emission_strength=2.9)
    tire_mat = make_pbr_mat("TireRubber", base_color=(0.045, 0.048, 0.052, 1.0),
                            roughness=0.86, rough_img=tex['tire_rough'],
                            normal_img=tex['tire_normal'], normal_strength=0.8, uv_scale=3.0)
    rim_mat = make_pbr_mat("PorscheRedRim", base_color=(0.74, 0.06, 0.09, 1.0),
                           metallic=0.72, roughness=0.22, coat=0.75)
    rotor_mat = make_pbr_mat("BrakeRotor", base_color=(0.48, 0.50, 0.54, 1.0),
                             metallic=0.85, roughness=0.36)
    caliper_mat = make_pbr_mat("PCCBYellow", base_color=(0.96, 0.74, 0.04, 1.0),
                               metallic=0.25, roughness=0.26, coat=0.7)

    body_grp = bpy.data.objects.new("CarBody", None)
    bpy.context.collection.objects.link(body_grp)

    # Scocca 992 GT3 RS scolpita con parafanghi anteriori rialzati e fianchi posteriori larghi
    stations = [
        (-2.22, [(0.0, 0.19), (0.60, 0.20), (0.78, 0.30), (0.75, 0.44), (0.48, 0.48), (0.0, 0.47)]),
        (-1.98, [(0.0, 0.18), (0.74, 0.20), (0.91, 0.38), (0.89, 0.60), (0.62, 0.63), (0.0, 0.54)]),
        (-1.58, [(0.0, 0.18), (0.82, 0.21), (0.97, 0.46), (0.95, 0.72), (0.70, 0.72), (0.0, 0.62)]),
        (-1.18, [(0.0, 0.18), (0.83, 0.22), (0.98, 0.50), (0.95, 0.76), (0.70, 0.75), (0.0, 0.69)]),
        (-0.70, [(0.0, 0.18), (0.82, 0.22), (0.92, 0.48), (0.90, 0.76), (0.68, 0.78), (0.0, 0.76)]),
        (-0.14, [(0.0, 0.18), (0.83, 0.22), (0.91, 0.48), (0.89, 0.77), (0.68, 0.79), (0.0, 0.78)]),
        ( 0.46, [(0.0, 0.19), (0.85, 0.23), (0.96, 0.52), (0.94, 0.82), (0.72, 0.84), (0.0, 0.82)]),
        ( 1.04, [(0.0, 0.20), (0.88, 0.24), (1.01, 0.54), (0.99, 0.87), (0.75, 0.87), (0.0, 0.84)]),
        ( 1.56, [(0.0, 0.22), (0.86, 0.26), (0.98, 0.54), (0.95, 0.84), (0.72, 0.84), (0.0, 0.81)]),
        ( 1.98, [(0.0, 0.25), (0.78, 0.30), (0.91, 0.52), (0.89, 0.78), (0.64, 0.79), (0.0, 0.76)]),
        ( 2.18, [(0.0, 0.30), (0.68, 0.34), (0.82, 0.50), (0.79, 0.71), (0.56, 0.73), (0.0, 0.71)]),
    ]
    build_lofted_hull("GT3RS_Hull", stations, paint_mat, subsurf_levels=1, uv_scale=0.6, parent=body_grp)

    # Tipica silhouette curva 911 (greenhouse fastback continua fino al cofano motore)
    cabin_stations = [
        (-0.84, [(0.0, 0.72), (0.60, 0.74), (0.56, 0.78), (0.0, 0.79)]),
        (-0.36, [(0.0, 0.75), (0.66, 0.78), (0.57, 1.05), (0.0, 1.11)]),
        ( 0.14, [(0.0, 0.77), (0.65, 0.80), (0.54, 1.21), (0.0, 1.26)]),
        ( 0.68, [(0.0, 0.80), (0.62, 0.82), (0.50, 1.17), (0.0, 1.22)]),
        ( 1.24, [(0.0, 0.82), (0.58, 0.84), (0.46, 1.02), (0.0, 1.04)]),
        ( 1.80, [(0.0, 0.80), (0.48, 0.81), (0.40, 0.86), (0.0, 0.85)]),
    ]
    build_lofted_hull("GT3RS_Greenhouse", cabin_stations, glass_mat, subsurf_levels=1, uv_scale=0.8, parent=body_grp)

    # Tetto in carbonio scolpito flush sulla curva 911 (zero compenetrazioni!)
    gt_roof_stations = [
        (-0.18, [(0.0, 1.14), (0.52, 1.12), (0.49, 1.170), (0.0, 1.212)]),
        ( 0.18, [(0.0, 1.20), (0.52, 1.18), (0.49, 1.242), (0.0, 1.284)]),
        ( 0.64, [(0.0, 1.17), (0.48, 1.15), (0.45, 1.212), (0.0, 1.250)]),
        ( 0.96, [(0.0, 1.09), (0.44, 1.07), (0.42, 1.120), (0.0, 1.145)]),
    ]
    build_lofted_hull("GT3RS_CarbonRoof", gt_roof_stations, carbon_mat, subsurf_levels=1, uv_scale=1.0, parent=body_grp)
    make_beveled_box("GT3RS_NoseCrest", (0.075, 0.095, 0.015), (0.0, -2.02, 0.545), crest_mat, bevel=0.004, rot=(-0.22, 0, 0), parent=body_grp)
    add_shared_exterior_details("GT3RS", body_grp, dark_mat, seat_y=0.38, seat_z=0.98, wiper_y=-0.80, wiper_z=0.79,
                                handle_mat=paint_mat, handle_pos=(0.90, 0.24, 0.72))

    # Splitter anteriore prominente, prese NACA/estrazione cofano, fondo piatto
    make_beveled_box("GT3RS_FrontSplitter", (1.88, 0.42, 0.055), (0.0, -2.10, 0.17), carbon_mat, bevel=0.015, parent=body_grp)
    make_beveled_box("GT3RS_Underbody", (1.66, 3.80, 0.06), (0.0, -0.02, 0.165), dark_mat, bevel=0.01, parent=body_grp)
    make_beveled_box("GT3RS_FrontGrille", (1.46, 0.14, 0.19), (0.0, -2.14, 0.28), dark_mat, bevel=0.015, parent=body_grp)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"GT3RS_HoodVent_{'L' if sx > 0 else 'R'}", (0.34, 0.48, 0.03), (sx * 0.26, -1.42, 0.65), carbon_mat, bevel=0.008, rot=(-0.18, 0, 0), parent=body_grp)
        make_beveled_box(f"GT3RS_FenderLouvre_{'L' if sx > 0 else 'R'}", (0.20, 0.32, 0.025), (sx * 0.78, -1.24, 0.755), carbon_mat, bevel=0.006, parent=body_grp)
        make_beveled_box(f"GT3RS_Skirt_{'L' if sx > 0 else 'R'}", (0.11, 2.22, 0.075), (sx * 0.91, -0.02, 0.19), carbon_mat, bevel=0.016, parent=body_grp)
        make_beveled_box(f"GT3RS_RedStripe_{'L' if sx > 0 else 'R'}", (0.018, 1.65, 0.09), (sx * 0.915, 0.02, 0.34), red_accent, bevel=0.004, parent=body_grp)
        make_beveled_box(f"GT3RS_MirStalk_{'L' if sx > 0 else 'R'}", (0.045, 0.07, 0.12), (sx * 0.86, -0.44, 0.80), carbon_mat, bevel=0.008, parent=body_grp)
        make_beveled_box(f"GT3RS_MirCap_{'L' if sx > 0 else 'R'}", (0.19, 0.12, 0.08), (sx * 0.95, -0.43, 0.86), paint_mat, bevel=0.025, parent=body_grp)
        make_cylinder_part(f"GT3RS_Headlamp_{'L' if sx > 0 else 'R'}", 0.145, 0.125, 0.14, 18,
                           (sx * 0.66, -1.94, 0.56), head_mat, rot=(math.radians(52), 0, sx * 0.16), parent=body_grp)

    # Barra LED posteriore continua tipica 992 (HDR emissiva per selective bloom!)
    make_beveled_box("GT3RS_RearBlackBand", (1.66, 0.10, 0.11), (0.0, 2.15, 0.65), dark_mat, bevel=0.015, parent=body_grp)
    make_beveled_box("GT3RS_TailLightBar", (1.58, 0.045, 0.048), (0.0, 2.195, 0.65), tail_mat, bevel=0.010, parent=body_grp)

    # Estrattore posteriore + doppio scarico centrale GT3
    make_beveled_box("GT3RS_Diffuser", (1.58, 0.28, 0.22), (0.0, 2.08, 0.27), carbon_mat, bevel=0.015, parent=body_grp)
    for k in (-2, -1, 1, 2):
        make_beveled_box(f"GT3RS_DiffFin_{k+2}", (0.024, 0.28, 0.20), (k * 0.26, 2.10, 0.25), carbon_mat, bevel=0.005, parent=body_grp)
    for idx, sx in enumerate((-0.11, 0.11)):
        make_cylinder_part(f"GT3RS_Exhaust_{idx}", 0.048, 0.048, 0.18, 16, (sx, 2.16, 0.28), chrome_mat, rot=(math.pi * 0.5, 0, 0), parent=body_grp)

    # Grande alettone posteriore Swan-Neck DRS tipico 992 GT3 RS
    make_beveled_box("GT3RS_WingMain", (1.92, 0.44, 0.055), (0.0, 1.92, 1.36), carbon_mat, bevel=0.016, rot=(-0.10, 0, 0), parent=body_grp)
    make_beveled_box("GT3RS_WingUpper", (1.88, 0.18, 0.032), (0.0, 2.05, 1.43), carbon_mat, bevel=0.010, rot=(-0.22, 0, 0), parent=body_grp)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"GT3RS_Endplate_{'L' if sx > 0 else 'R'}", (0.032, 0.58, 0.34), (sx * 0.96, 1.94, 1.33), carbon_mat, bevel=0.008, parent=body_grp)
        make_beveled_box(f"GT3RS_PylonLow_{'L' if sx > 0 else 'R'}", (0.042, 0.14, 0.62), (sx * 0.44, 1.78, 1.08), carbon_mat, bevel=0.010, rot=(-0.16, 0, 0), parent=body_grp)
        make_beveled_box(f"GT3RS_PylonTop_{'L' if sx > 0 else 'R'}", (0.044, 0.24, 0.07), (sx * 0.44, 1.88, 1.40), carbon_mat, bevel=0.010, parent=body_grp)

    # 4 Ruote indipendenti (cerchi rossi center-lock nero + pinze PCCB gialle)
    wheel_specs = [
        ("Wheel_FR", (-0.89, -1.26, 0.32), 0.32, 0.25, False),
        ("Wheel_FL", ( 0.89, -1.26, 0.32), 0.32, 0.25, True),
        ("Wheel_RR", (-0.91,  1.24, 0.33), 0.33, 0.28, False),
        ("Wheel_RL", ( 0.91,  1.24, 0.33), 0.33, 0.28, True),
    ]
    for wname, pos, rad, wid, is_l in wheel_specs:
        build_detailed_wheel(wname, rad, wid, is_l, 10, tire_mat, rim_mat, rotor_mat, caliper_mat, pos, cap_mat=dark_mat)

    return export_glb(os.path.join(OUT_DIR, "porsche_gt3rs.glb"))


# =====================================================================
#  5. VEICOLO 3: MAZDA MX-5 NB (Blu Petrolio + Capote Tela + Cerchi 5 Razze)
# =====================================================================

def generate_mx5_nb():
    clear_scene()
    tex = build_pbr_textures()

    paint_mat = make_pbr_mat("MX5Paint", base_color=(0.015, 0.22, 0.38, 1.0),
                             metallic=0.40, roughness=0.22, coat=1.0, coat_rough=0.06,
                             rough_img=tex['paint_rough'], normal_img=tex['paint_normal'],
                             normal_strength=0.18, uv_scale=4.0)
    softtop_mat = make_pbr_mat("MX5SoftTop", base_color=(0.055, 0.058, 0.064, 1.0),
                               metallic=0.0, roughness=0.88,
                               normal_img=tex['fabric_normal'], normal_strength=0.65, uv_scale=14.0)
    glass_mat = make_pbr_mat("MX5Glass", base_color=(0.06, 0.10, 0.14, 1.0),
                             metallic=0.10, roughness=0.06, coat=1.0, coat_rough=0.03, alpha=0.80)
    dark_mat = make_pbr_mat("MX5Trim", base_color=(0.045, 0.048, 0.052, 1.0),
                            metallic=0.05, roughness=0.82)
    chrome_mat = make_pbr_mat("MX5Chrome", base_color=(0.82, 0.84, 0.88, 1.0),
                              metallic=0.96, roughness=0.14)
    head_mat = make_pbr_mat("MX5HeadAmber", base_color=(1.0, 0.94, 0.72, 1.0),
                            roughness=0.12, emission=(1.0, 0.88, 0.56), emission_strength=2.2)
    tail_mat = make_pbr_mat("MX5TailRed", base_color=(0.90, 0.06, 0.06, 1.0),
                            roughness=0.14, emission=(1.0, 0.08, 0.05), emission_strength=2.4)
    tire_mat = make_pbr_mat("TireRubber", base_color=(0.048, 0.050, 0.055, 1.0),
                            roughness=0.86, rough_img=tex['tire_rough'],
                            normal_img=tex['tire_normal'], normal_strength=0.8, uv_scale=3.0)
    rim_mat = make_pbr_mat("MX5SilverRim", base_color=(0.76, 0.79, 0.82, 1.0),
                           metallic=0.88, roughness=0.22, coat=0.5)
    rotor_mat = make_pbr_mat("BrakeRotor", base_color=(0.48, 0.50, 0.54, 1.0),
                             metallic=0.85, roughness=0.36)
    caliper_mat = make_pbr_mat("MX5Caliper", base_color=(0.82, 0.62, 0.08, 1.0),
                               metallic=0.35, roughness=0.32)

    body_grp = bpy.data.objects.new("CarBody", None)
    bpy.context.collection.objects.link(body_grp)

    # Scocca sinuosa "coke-bottle" MX-5 NB (lunghezza 3.94m, larghezza 1.68m)
    stations = [
        (-1.96, [(0.0, 0.21), (0.50, 0.22), (0.68, 0.34), (0.64, 0.48), (0.40, 0.52), (0.0, 0.52)]),
        (-1.72, [(0.0, 0.20), (0.66, 0.22), (0.81, 0.40), (0.79, 0.60), (0.56, 0.63), (0.0, 0.60)]),
        (-1.26, [(0.0, 0.20), (0.72, 0.23), (0.84, 0.46), (0.82, 0.70), (0.62, 0.71), (0.0, 0.68)]),
        (-0.78, [(0.0, 0.20), (0.72, 0.23), (0.82, 0.48), (0.80, 0.74), (0.62, 0.75), (0.0, 0.73)]),
        (-0.24, [(0.0, 0.20), (0.72, 0.23), (0.80, 0.48), (0.78, 0.74), (0.62, 0.76), (0.0, 0.74)]),
        ( 0.36, [(0.0, 0.20), (0.73, 0.23), (0.82, 0.50), (0.80, 0.76), (0.64, 0.77), (0.0, 0.75)]),
        ( 0.92, [(0.0, 0.21), (0.74, 0.24), (0.85, 0.52), (0.83, 0.78), (0.64, 0.79), (0.0, 0.76)]),
        ( 1.44, [(0.0, 0.22), (0.71, 0.26), (0.82, 0.50), (0.79, 0.75), (0.60, 0.76), (0.0, 0.74)]),
        ( 1.80, [(0.0, 0.24), (0.62, 0.29), (0.74, 0.48), (0.71, 0.69), (0.52, 0.71), (0.0, 0.70)]),
        ( 1.94, [(0.0, 0.27), (0.50, 0.32), (0.64, 0.46), (0.60, 0.62), (0.42, 0.65), (0.0, 0.64)]),
    ]
    build_lofted_hull("MX5_Hull", stations, paint_mat, subsurf_levels=1, uv_scale=0.65, parent=body_grp)

    # Capote in tela nera scolpita (roadster NB)
    top_stations = [
        (-0.34, [(0.0, 0.76), (0.58, 0.78), (0.54, 1.08), (0.0, 1.13)]),
        ( 0.14, [(0.0, 0.76), (0.60, 0.78), (0.54, 1.13), (0.0, 1.18)]),
        ( 0.62, [(0.0, 0.76), (0.58, 0.78), (0.50, 1.07), (0.0, 1.11)]),
        ( 1.02, [(0.0, 0.76), (0.54, 0.78), (0.46, 0.85), (0.0, 0.84)]),
    ]
    build_lofted_hull("MX5_SoftTop", top_stations, softtop_mat, subsurf_levels=1, uv_scale=1.2, parent=body_grp)

    # Parabrezza inclinato NB + lunotto posteriore + logo Mazda + maniglie e tergicristalli
    make_beveled_box("MX5_Windshield", (1.16, 0.045, 0.46), (0.0, -0.44, 0.93), glass_mat, bevel=0.014, rot=(-0.62, 0, 0), parent=body_grp)
    make_beveled_box("MX5_WindshieldFrameTop", (1.18, 0.055, 0.04), (0.0, -0.31, 1.115), dark_mat, bevel=0.010, parent=body_grp)
    make_beveled_box("MX5_RearGlass", (0.68, 0.035, 0.22), (0.0, 0.78, 0.92), glass_mat, bevel=0.008, rot=(0.62, 0, 0), parent=body_grp)
    make_beveled_box("MX5_FrontMouth", (0.98, 0.12, 0.18), (0.0, -1.91, 0.32), dark_mat, bevel=0.02, parent=body_grp)
    make_beveled_box("MX5_NoseBadge", (0.085, 0.065, 0.016), (0.0, -1.87, 0.545), chrome_mat, bevel=0.006, rot=(-0.25, 0, 0), parent=body_grp)
    make_beveled_box("MX5_Underbody", (1.42, 3.30, 0.06), (0.0, 0.0, 0.19), dark_mat, bevel=0.01, parent=body_grp)
    add_shared_exterior_details("MX5", body_grp, dark_mat, seat_y=0.32, seat_z=0.92, wiper_y=-0.62, wiper_z=0.755,
                                handle_mat=chrome_mat, handle_pos=(0.81, 0.24, 0.68))

    for sx in (-1.0, 1.0):
        make_beveled_box(f"MX5_Headlamp_{'L' if sx > 0 else 'R'}", (0.28, 0.14, 0.10), (sx * 0.54, -1.80, 0.56), head_mat, bevel=0.032, rot=(0.25, 0, sx * 0.20), parent=body_grp)
        make_beveled_box(f"MX5_Taillamp_{'L' if sx > 0 else 'R'}", (0.30, 0.08, 0.11), (sx * 0.52, 1.90, 0.60), tail_mat, bevel=0.028, parent=body_grp)
        make_beveled_box(f"MX5_Mirror_{'L' if sx > 0 else 'R'}", (0.16, 0.11, 0.085), (sx * 0.84, -0.44, 0.79), paint_mat, bevel=0.028, parent=body_grp)

    # Terminale di scarico cromato singolo a destra
    make_cylinder_part("MX5_Exhaust", 0.042, 0.042, 0.18, 16, (-0.42, 1.91, 0.26), chrome_mat, rot=(math.pi * 0.5, 0, 0), parent=body_grp)

    # 4 Ruote indipendenti 5 razze OEM con coprimozzo cromato
    wheel_specs = [
        ("Wheel_FR", (-0.78, -1.14, 0.30), 0.30, 0.21, False),
        ("Wheel_FL", ( 0.78, -1.14, 0.30), 0.30, 0.21, True),
        ("Wheel_RR", (-0.78,  1.14, 0.30), 0.30, 0.21, False),
        ("Wheel_RL", ( 0.78,  1.14, 0.30), 0.30, 0.21, True),
    ]
    for wname, pos, rad, wid, is_l in wheel_specs:
        build_detailed_wheel(wname, rad, wid, is_l, 5, tire_mat, rim_mat, rotor_mat, caliper_mat, pos, cap_mat=chrome_mat)

    return export_glb(os.path.join(OUT_DIR, "mx5_nb_ext.glb"))


# =====================================================================
#  6. PROP 1: BARRIERA NEW JERSEY IN CEMENTO ARMATO SMUSSATO
# =====================================================================

def generate_jersey_barrier():
    clear_scene()
    tex = build_pbr_textures()

    conc_mat = make_pbr_mat("JerseyConcrete", base_color=(1.0, 1.0, 1.0, 1.0),
                            metallic=0.0, roughness=0.88,
                            albedo_img=tex['conc_albedo'], rough_img=tex['conc_rough'],
                            normal_img=tex['conc_normal'], normal_strength=0.95, uv_scale=0.8)

    # Profilo New Jersey lungo X (lunghezza 2.94m, spessore 0.72m lungo Y, altezza 0.92m lungo Z)
    # Con 4 stazioni lungo X per smussare le estremità e aggiungere incavi di sollevamento alla base
    bm = bmesh.new()
    prof_yz = [
        (-0.36, 0.00), (-0.34, 0.18), (-0.18, 0.42), (-0.14, 0.92),
        ( 0.14, 0.92), ( 0.18, 0.42), ( 0.34, 0.18), ( 0.36, 0.00),
    ]
    xs = [-1.47, -1.42, -0.70, 0.70, 1.42, 1.47]
    rings = []
    for xi, xv in enumerate(xs):
        shrink = 0.92 if xi in (0, len(xs) - 1) else 1.0
        ring = []
        for py, pz in prof_yz:
            y_val = py * shrink
            z_val = pz * (0.97 if (xi in (0, len(xs) - 1) and pz > 0.5) else 1.0)
            ring.append(bm.verts.new((xv, y_val, z_val)))
        rings.append(ring)

    np_p = len(prof_yz)
    for i in range(len(rings) - 1):
        r0, r1 = rings[i], rings[i + 1]
        for j in range(np_p):
            jn = (j + 1) % np_p
            bm.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
    bm.faces.new(list(reversed(rings[0])))
    bm.faces.new(rings[-1])

    # Aggiunge piccola modanatura superiore / sede catarifrangente integrata nella stessa mesh
    # (così resta 100% compatibile con InstancedMesh a singolo draw call!)
    finalize_mesh_obj("JerseyBarrier", bm, conc_mat, smooth=True,
                      bevel_width=0.018, bevel_segments=2, uv_scale=0.75)

    return export_glb(os.path.join(OUT_DIR, "jersey_barrier.glb"))


# =====================================================================
#  7. PROP 2: CONO STRADALE PBR SMUSSATO A DOPPIA FASCIA RIFRANGENTE
# =====================================================================

def generate_traffic_cone():
    clear_scene()
    tex = build_pbr_textures()

    orange_mat = make_pbr_mat("ConeOrange", base_color=(0.98, 0.24, 0.02, 1.0),
                              metallic=0.0, roughness=0.38, coat=0.35, coat_rough=0.22)
    reflect_mat = make_pbr_mat("ConeReflective", base_color=(0.96, 0.97, 0.99, 1.0),
                               metallic=0.15, roughness=0.22, coat=0.7, coat_rough=0.10,
                               emission=(0.92, 0.95, 1.0), emission_strength=0.28)
    rubber_mat = make_pbr_mat("ConeRubberBase", base_color=(0.055, 0.058, 0.062, 1.0),
                              metallic=0.0, roughness=0.88,
                              normal_img=tex['tire_normal'], normal_strength=0.5, uv_scale=4.0)

    root = bpy.data.objects.new("TrafficCone", None)
    bpy.context.collection.objects.link(root)

    # Base pesante in gomma ottagonale smussata con piedini angolari
    make_beveled_box("Cone_Base", (0.37, 0.37, 0.042), (0.0, 0.0, 0.021), rubber_mat, bevel=0.014, parent=root)
    make_cylinder_part("Cone_CollarBase", 0.168, 0.158, 0.036, 20, (0.0, 0.0, 0.054), orange_mat, bevel=0.006, parent=root)

    # Corpo principale conico con bordo superiore smussato
    make_cylinder_part("Cone_Body", 0.152, 0.034, 0.49, 20, (0.0, 0.0, 0.30), orange_mat, bevel=0.006, parent=root)

    # Doppia fascia rifrangente alta visibilità
    make_cylinder_part("Cone_BandLow", 0.108, 0.090, 0.075, 20, (0.0, 0.0, 0.27), reflect_mat, parent=root)
    make_cylinder_part("Cone_BandHigh", 0.074, 0.058, 0.068, 20, (0.0, 0.0, 0.40), reflect_mat, parent=root)

    return export_glb(os.path.join(OUT_DIR, "traffic_cone.glb"))


# =====================================================================
#  8. PROP 3: GAZEBO PADDOCK TRACK-DAY (Traliccio Alluminio + Telo)
# =====================================================================

def generate_paddock_gazebo():
    clear_scene()
    tex = build_pbr_textures()

    alu_mat = make_pbr_mat("GazeboAluminum", base_color=(0.76, 0.79, 0.83, 1.0),
                           metallic=0.88, roughness=0.28)
    steel_mat = make_pbr_mat("GazeboBallast", base_color=(0.12, 0.13, 0.15, 1.0),
                             metallic=0.45, roughness=0.65)
    canopy_mat = make_pbr_mat("GazeboCanopy", base_color=(0.035, 0.28, 0.46, 1.0),
                              metallic=0.0, roughness=0.72,
                              normal_img=tex['fabric_normal'], normal_strength=0.55, uv_scale=8.0)
    trim_mat = make_pbr_mat("GazeboValanceWhite", base_color=(0.92, 0.94, 0.96, 1.0),
                            metallic=0.0, roughness=0.62,
                            normal_img=tex['fabric_normal'], normal_strength=0.4, uv_scale=8.0)

    root = bpy.data.objects.new("PaddockGazebo", None)
    bpy.context.collection.objects.link(root)

    hx, hy, h_eave, h_peak = 4.5, 3.0, 3.05, 4.42

    # 4 Montanti in alluminio + zavorre pesanti a terra + saette angolari
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            tag = f"{'L' if sx > 0 else 'R'}_{'F' if sy < 0 else 'B'}"
            make_beveled_box(f"Gazebo_Weight_{tag}", (0.38, 0.38, 0.14), (sx * hx, sy * hy, 0.07), steel_mat, bevel=0.015, parent=root)
            make_cylinder_part(f"Gazebo_Leg_{tag}", 0.052, 0.048, h_eave, 12, (sx * hx, sy * hy, h_eave * 0.5), alu_mat, parent=root)
            # Controventi diagonali
            make_beveled_box(f"Gazebo_BraceX_{tag}", (0.68, 0.032, 0.032), (sx * (hx - 0.26), sy * hy, h_eave - 0.32), alu_mat, bevel=0.005, rot=(0, sx * 0.72, 0), parent=root)
            make_beveled_box(f"Gazebo_BraceY_{tag}", (0.032, 0.68, 0.032), (sx * hx, sy * (hy - 0.26), h_eave - 0.32), alu_mat, bevel=0.005, rot=(sy * -0.72, 0, 0), parent=root)

    # Travi perimetrali del telaio
    for sy in (-1.0, 1.0):
        make_beveled_box(f"Gazebo_BeamX_{'F' if sy < 0 else 'B'}", (hx * 2.0, 0.06, 0.09), (0.0, sy * hy, h_eave - 0.04), alu_mat, bevel=0.008, parent=root)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"Gazebo_BeamY_{'L' if sx > 0 else 'R'}", (0.06, hy * 2.0, 0.09), (sx * hx, 0.0, h_eave - 0.04), alu_mat, bevel=0.008, parent=root)

    # Telo tetto tensionato piramidale con lieve catenaria (curvatura naturale del tessuto)
    bm_roof = bmesh.new()
    rings = []
    steps = 5
    for i in range(steps):
        t = i / (steps - 1)
        scale = 1.0 - t * 0.96
        # Catenaria realistica (leggera concavità lungo la falda)
        z = h_eave + (h_peak - h_eave) * (t ** 1.18)
        rx = (hx + 0.14) * scale
        ry = (hy + 0.14) * scale
        pts = [
            (-rx, -ry, z), (0.0, -ry, z - 0.04 * (1 - t)), (rx, -ry, z),
            ( rx, 0.0, z - 0.03 * (1 - t)), (rx, ry, z),
            (0.0,  ry, z - 0.04 * (1 - t)), (-rx, ry, z), (-rx, 0.0, z - 0.03 * (1 - t)),
        ]
        rings.append([bm_roof.verts.new(p) for p in pts])
    n_p = len(rings[0])
    for i in range(steps - 1):
        r0, r1 = rings[i], rings[i + 1]
        for j in range(n_p):
            jn = (j + 1) % n_p
            bm_roof.faces.new((r0[j], r0[jn], r1[jn], r1[j]))
    bm_roof.faces.new(rings[-1])
    # Solidifica leggermente il telo (doppia faccia visibile anche da sotto)
    bmesh.ops.solidify(bm_roof, geom=bm_roof.faces[:] + bm_roof.edges[:] + bm_roof.verts[:], thickness=0.025)
    finalize_mesh_obj("Gazebo_CanopyRoof", bm_roof, canopy_mat, smooth=True, uv_scale=0.5, parent=root)

    # Mantovana perimetrale bicolore (fascia bianca motorsport sotto la gronda)
    for sy in (-1.0, 1.0):
        make_beveled_box(f"Gazebo_ValanceX_{'F' if sy < 0 else 'B'}", (hx * 2.0 + 0.24, 0.035, 0.34), (0.0, sy * (hy + 0.11), h_eave - 0.16), trim_mat, bevel=0.008, parent=root)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"Gazebo_ValanceY_{'L' if sx > 0 else 'R'}", (0.035, hy * 2.0 + 0.24, 0.34), (sx * (hx + 0.11), 0.0, h_eave - 0.16), trim_mat, bevel=0.008, parent=root)

    return export_glb(os.path.join(OUT_DIR, "paddock_gazebo.glb"))


# =====================================================================
#  9. VEICOLO 4: MCLAREN 765LT (Papaya Spark Arancio Vivo + Aero Carbonio + Pinze Rosse)
#     Fedele alle foto di riferimento images-1.jpg .. images-4.jpg
# =====================================================================

def generate_mclaren_765lt():
    clear_scene()
    tex = build_pbr_textures()

    # Papaya Spark / McLaren Orange saturo e profondo (tarato per ACES Filmic -> arancione fuoco, non pastello!)
    paint_mat = make_pbr_mat("McLarenPaint", base_color=(0.96, 0.16, 0.008, 1.0),
                             metallic=0.36, roughness=0.18, coat=1.0, coat_rough=0.04,
                             rough_img=tex['paint_rough'], normal_img=tex['paint_normal'],
                             normal_strength=0.16, uv_scale=4.0)
    carbon_mat = make_pbr_mat("McLarenCarbon", base_color=(1.0, 1.0, 1.0, 1.0),
                              metallic=0.22, roughness=0.32, coat=0.65, coat_rough=0.12,
                              albedo_img=tex['carbon_albedo'], rough_img=tex['carbon_rough'],
                              normal_img=tex['carbon_normal'], normal_strength=0.65, uv_scale=10.0)
    glass_mat = make_pbr_mat("McLarenGlass", base_color=(0.03, 0.045, 0.068, 1.0),
                             metallic=0.14, roughness=0.045, coat=1.0, coat_rough=0.025, alpha=0.84)
    dark_mat = make_pbr_mat("McLarenMesh", base_color=(0.038, 0.040, 0.046, 1.0),
                            metallic=0.10, roughness=0.78)
    badge_mat = make_pbr_mat("McLarenBadge", base_color=(0.86, 0.88, 0.92, 1.0),
                             metallic=0.92, roughness=0.16)
    titanium_mat = make_pbr_mat("McLarenExhaust", base_color=(0.76, 0.72, 0.68, 1.0),
                                metallic=0.95, roughness=0.20)
    head_mat = make_pbr_mat("McLarenHeadLED", base_color=(1.0, 0.99, 0.98, 1.0),
                            roughness=0.08, emission=(1.0, 0.98, 0.96), emission_strength=3.0)
    tail_mat = make_pbr_mat("McLarenTailLED", base_color=(0.98, 0.06, 0.04, 1.0),
                            roughness=0.12, emission=(1.0, 0.08, 0.04), emission_strength=3.0)
    tire_mat = make_pbr_mat("TireRubber", base_color=(0.045, 0.048, 0.052, 1.0),
                            roughness=0.86, rough_img=tex['tire_rough'],
                            normal_img=tex['tire_normal'], normal_strength=0.8, uv_scale=3.0)
    rim_mat = make_pbr_mat("McLarenBlackRim", base_color=(0.06, 0.065, 0.075, 1.0),
                           metallic=0.86, roughness=0.20, coat=0.65)
    rotor_mat = make_pbr_mat("BrakeRotor", base_color=(0.52, 0.54, 0.58, 1.0),
                             metallic=0.85, roughness=0.34)
    # Pinze freno ROSSE come ben visibile in images-1.jpg, images-2.jpg e images-3.jpg
    caliper_mat = make_pbr_mat("McLarenRedCaliper", base_color=(0.88, 0.05, 0.03, 1.0),
                               metallic=0.25, roughness=0.24, coat=0.75)

    body_grp = bpy.data.objects.new("CarBody", None)
    bpy.context.collection.objects.link(body_grp)

    # Scocca 765LT scolpita: muso basso a punta, fiancate scavate aerodinamiche, coda Longtail
    stations = [
        (-2.32, [(0.0, 0.16), (0.56, 0.17), (0.76, 0.24), (0.72, 0.36), (0.44, 0.41), (0.0, 0.41)]),
        (-2.06, [(0.0, 0.16), (0.74, 0.18), (0.92, 0.33), (0.88, 0.51), (0.58, 0.54), (0.0, 0.49)]),
        (-1.62, [(0.0, 0.16), (0.82, 0.19), (0.98, 0.41), (0.95, 0.65), (0.66, 0.64), (0.0, 0.57)]),
        (-1.18, [(0.0, 0.17), (0.82, 0.20), (0.97, 0.45), (0.94, 0.71), (0.66, 0.69), (0.0, 0.64)]),
        (-0.62, [(0.0, 0.17), (0.82, 0.20), (0.89, 0.42), (0.87, 0.70), (0.65, 0.72), (0.0, 0.70)]),
        ( 0.02, [(0.0, 0.17), (0.83, 0.20), (0.91, 0.44), (0.89, 0.73), (0.66, 0.75), (0.0, 0.73)]),
        ( 0.68, [(0.0, 0.18), (0.86, 0.22), (0.99, 0.48), (0.97, 0.82), (0.72, 0.82), (0.0, 0.77)]),
        ( 1.28, [(0.0, 0.19), (0.87, 0.24), (1.01, 0.50), (0.98, 0.85), (0.74, 0.84), (0.0, 0.79)]),
        ( 1.84, [(0.0, 0.21), (0.82, 0.27), (0.95, 0.50), (0.93, 0.82), (0.70, 0.81), (0.0, 0.77)]),
        ( 2.24, [(0.0, 0.26), (0.72, 0.31), (0.86, 0.50), (0.84, 0.74), (0.60, 0.75), (0.0, 0.73)]),
    ]
    build_lofted_hull("Mc765_Hull", stations, paint_mat, subsurf_levels=1, uv_scale=0.6, parent=body_grp)

    # Abitacolo a goccia nero lucido (teardrop glass + tetto carbonio continuo, come in images-2.jpg & images-4.jpg)
    canopy_stations = [
        (-0.92, [(0.0, 0.65), (0.56, 0.67), (0.54, 0.70), (0.0, 0.71)]),
        (-0.42, [(0.0, 0.68), (0.64, 0.71), (0.56, 0.96), (0.0, 1.01)]),
        ( 0.12, [(0.0, 0.71), (0.62, 0.74), (0.50, 1.13), (0.0, 1.17)]),
        ( 0.66, [(0.0, 0.74), (0.56, 0.76), (0.44, 1.08), (0.0, 1.12)]),
        ( 1.24, [(0.0, 0.76), (0.46, 0.78), (0.36, 0.90), (0.0, 0.89)]),
        ( 1.72, [(0.0, 0.77), (0.36, 0.78), (0.28, 0.81), (0.0, 0.80)]),
    ]
    build_lofted_hull("Mc765_Canopy", canopy_stations, glass_mat, subsurf_levels=1, uv_scale=0.8, parent=body_grp)
    mc_roof_stations = [
        (-0.20, [(0.0, 1.03), (0.47, 1.01), (0.45, 1.055), (0.0, 1.082)]),
        ( 0.16, [(0.0, 1.08), (0.48, 1.06), (0.46, 1.128), (0.0, 1.158)]),
        ( 0.58, [(0.0, 1.05), (0.43, 1.03), (0.40, 1.095), (0.0, 1.125)]),
        ( 0.88, [(0.0, 0.97), (0.36, 0.96), (0.34, 0.995), (0.0, 1.015)]),
    ]
    build_lofted_hull("Mc765_CarbonRoof", mc_roof_stations, carbon_mat, subsurf_levels=1, uv_scale=1.0, parent=body_grp)
    add_shared_exterior_details("Mc765", body_grp, dark_mat, seat_y=0.34, seat_z=0.90, wiper_y=-0.88, wiper_z=0.715)

    # Splitter anteriore Longtail esteso + doppie lame aero diagonali inferiori + logo McLaren sul muso (images-4.jpg!)
    make_beveled_box("Mc765_FrontSplitter", (1.98, 0.54, 0.048), (0.0, -2.20, 0.148), carbon_mat, bevel=0.012, parent=body_grp)
    make_beveled_box("Mc765_FrontIntake", (1.56, 0.18, 0.18), (0.0, -2.22, 0.25), dark_mat, bevel=0.014, parent=body_grp)
    make_beveled_box("Mc765_NoseBadge", (0.12, 0.045, 0.014), (0.0, -2.06, 0.495), badge_mat, bevel=0.004, rot=(-0.22, 0, 0), parent=body_grp)
    make_beveled_box("Mc765_Underbody", (1.66, 3.92, 0.06), (0.0, -0.02, 0.155), dark_mat, bevel=0.01, parent=body_grp)

    for sx in (-1.0, 1.0):
        # Iconici "eye-socket" fari anteriori neri profondi con lama LED bianca orizzontale (images-3.jpg & images-4.jpg!)
        make_beveled_box(f"Mc765_EyeSocket_{'L' if sx > 0 else 'R'}", (0.44, 0.34, 0.16), (sx * 0.62, -1.96, 0.455), dark_mat, bevel=0.026, rot=(0.24, sx * -0.18, sx * 0.24), parent=body_grp)
        make_beveled_box(f"Mc765_HeadDRL_{'L' if sx > 0 else 'R'}", (0.40, 0.055, 0.028), (sx * 0.64, -2.09, 0.468), head_mat, bevel=0.007, rot=(0.18, sx * -0.12, sx * 0.24), parent=body_grp)
        # Due sfoghi diagonali neri incassati a filo sul cofano anteriore (images-4.jpg!)
        make_beveled_box(f"Mc765_HoodVent_{'L' if sx > 0 else 'R'}", (0.080, 0.36, 0.014), (sx * 0.46, -1.42, 0.602), carbon_mat, bevel=0.005, rot=(-0.20, sx * -0.10, sx * 0.36), parent=body_grp)
        # Lame diagonali carbonio nel paraurti anteriore che separano bocca centrale e canali laterali (images-4.jpg!)
        make_beveled_box(f"Mc765_BumperBlade_{'L' if sx > 0 else 'R'}", (0.34, 0.22, 0.045), (sx * 0.56, -2.23, 0.22), carbon_mat, bevel=0.010, rot=(0.08, sx * 0.42, sx * -0.25), parent=body_grp)
        # Endplate verticali carbonio sugli angoli dello splitter anteriore (images-3.jpg & images-4.jpg!)
        make_beveled_box(f"Mc765_SplitterEnd_{'L' if sx > 0 else 'R'}", (0.035, 0.36, 0.16), (sx * 0.98, -2.14, 0.215), carbon_mat, bevel=0.008, parent=body_grp)
        # Sfogo verticale dietro ruota anteriore + branchie carbonio a filo sopra il parafango anteriore (images-2.jpg!)
        make_beveled_box(f"Mc765_FrontArchVent_{'L' if sx > 0 else 'R'}", (0.045, 0.14, 0.30), (sx * 0.90, -0.92, 0.35), carbon_mat, bevel=0.008, rot=(0.24, 0, 0), parent=body_grp)
        make_beveled_box(f"Mc765_FrontFenderVent_{'L' if sx > 0 else 'R'}", (0.14, 0.26, 0.014), (sx * 0.78, -1.28, 0.664), carbon_mat, bevel=0.005, parent=body_grp)
        # Minigonna estesa carbonio con pinna anteriore triangolare (badge 765LT) e pinna posteriore (images-2.jpg!)
        make_beveled_box(f"Mc765_Skirt_{'L' if sx > 0 else 'R'}", (0.12, 2.34, 0.068), (sx * 0.92, -0.02, 0.175), carbon_mat, bevel=0.014, parent=body_grp)
        make_beveled_box(f"Mc765_SkirtFinFront_{'L' if sx > 0 else 'R'}", (0.045, 0.42, 0.18), (sx * 0.94, -0.74, 0.24), carbon_mat, bevel=0.008, parent=body_grp)
        make_beveled_box(f"Mc765_SkirtFinRear_{'L' if sx > 0 else 'R'}", (0.050, 0.48, 0.15), (sx * 0.94, 0.64, 0.23), carbon_mat, bevel=0.008, parent=body_grp)
        make_beveled_box(f"Mc765_RearFenderFin_{'L' if sx > 0 else 'R'}", (0.045, 0.34, 0.28), (sx * 0.94, 1.90, 0.40), carbon_mat, bevel=0.010, parent=body_grp)
        # Specchietto in carbonio su stelo aerodinamico arancione (images-2.jpg & images-4.jpg!)
        make_beveled_box(f"Mc765_MirStalk_{'L' if sx > 0 else 'R'}", (0.045, 0.14, 0.065), (sx * 0.86, -0.48, 0.76), paint_mat, bevel=0.008, rot=(0.28, 0, sx * -0.25), parent=body_grp)
        make_beveled_box(f"Mc765_MirCap_{'L' if sx > 0 else 'R'}", (0.20, 0.13, 0.078), (sx * 0.96, -0.52, 0.82), carbon_mat, bevel=0.024, parent=body_grp)
        # Fanali posteriori a lama LED sottile curva
        make_beveled_box(f"Mc765_TailLED_{'L' if sx > 0 else 'R'}", (0.50, 0.055, 0.036), (sx * 0.56, 2.24, 0.68), tail_mat, bevel=0.008, rot=(0, 0, sx * -0.10), parent=body_grp)

    # Griglia posteriore a nido d'ape + QUAD scarichi centrali alti in titanio
    make_beveled_box("Mc765_RearMesh", (1.64, 0.14, 0.28), (0.0, 2.18, 0.58), dark_mat, bevel=0.016, parent=body_grp)
    for idx, sx in enumerate((-0.27, -0.09, 0.09, 0.27)):
        make_cylinder_part(f"Mc765_QuadExhaust_{idx}", 0.046, 0.046, 0.20, 16, (sx, 2.22, 0.60), titanium_mat, rot=(math.pi * 0.5, 0, 0), parent=body_grp)

    # Alettone attivo Longtail arancione scolpito con estremità rialzate (come in images-1.jpg & images-2.jpg!)
    make_beveled_box("Mc765_ActiveWing", (1.64, 0.34, 0.048), (0.0, 2.08, 0.90), paint_mat, bevel=0.016, rot=(-0.12, 0, 0), parent=body_grp)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"Mc765_WingTip_{'L' if sx > 0 else 'R'}", (0.14, 0.32, 0.052), (sx * 0.84, 2.08, 0.92), paint_mat, bevel=0.014, rot=(-0.12, sx * -0.26, 0), parent=body_grp)
    for sx in (-0.42, 0.42):
        make_beveled_box(f"Mc765_WingStrut_{'L' if sx > 0 else 'R'}", (0.04, 0.14, 0.14), (sx, 2.04, 0.81), carbon_mat, bevel=0.006, parent=body_grp)
    make_beveled_box("Mc765_DiffuserBase", (1.66, 0.32, 0.22), (0.0, 2.14, 0.27), carbon_mat, bevel=0.015, parent=body_grp)
    for k in range(-2, 3):
        make_beveled_box(f"Mc765_DiffFin_{k+2}", (0.025, 0.32, 0.21), (k * 0.28, 2.16, 0.25), carbon_mat, bevel=0.006, parent=body_grp)

    # 4 Ruote indipendenti 10 razze forgiate nero lucido + pinze ROSSE
    wheel_specs = [
        ("Wheel_FR", (-0.90, -1.28, 0.32), 0.32, 0.25, False),
        ("Wheel_FL", ( 0.90, -1.28, 0.32), 0.32, 0.25, True),
        ("Wheel_RR", (-0.92,  1.26, 0.33), 0.33, 0.29, False),
        ("Wheel_RL", ( 0.92,  1.26, 0.33), 0.33, 0.29, True),
    ]
    for wname, pos, rad, wid, is_l in wheel_specs:
        build_detailed_wheel(wname, rad, wid, is_l, 10, tire_mat, rim_mat, rotor_mat, caliper_mat, pos, cap_mat=dark_mat)

    return export_glb(os.path.join(OUT_DIR, "mclaren_765lt.glb"))


# =====================================================================
# 10. VEICOLO 5: LAMBORGHINI AVENTADOR (Verde Mantis Brillante + Alettone Carbonio SV + Pinze Rosse)
#     Fedele alle foto di riferimento download.jpg, download-1.jpg, images.jpg
# =====================================================================

def generate_lambo_aventador():
    clear_scene()
    tex = build_pbr_textures()

    # Verde Mantis brillante metallizzato (come in download.jpg, download-1.jpg e images.jpg!)
    paint_mat = make_pbr_mat("LamboPaint", base_color=(0.22, 0.72, 0.04, 1.0),
                             metallic=0.38, roughness=0.18, coat=1.0, coat_rough=0.04,
                             rough_img=tex['paint_rough'], normal_img=tex['paint_normal'],
                             normal_strength=0.16, uv_scale=4.0)
    carbon_mat = make_pbr_mat("LamboCarbon", base_color=(1.0, 1.0, 1.0, 1.0),
                              metallic=0.22, roughness=0.32, coat=0.60, coat_rough=0.12,
                              albedo_img=tex['carbon_albedo'], rough_img=tex['carbon_rough'],
                              normal_img=tex['carbon_normal'], normal_strength=0.65, uv_scale=10.0)
    glass_mat = make_pbr_mat("LamboGlass", base_color=(0.032, 0.046, 0.070, 1.0),
                             metallic=0.14, roughness=0.045, coat=1.0, coat_rough=0.025, alpha=0.84)
    dark_mat = make_pbr_mat("LamboTrim", base_color=(0.036, 0.038, 0.042, 1.0),
                            metallic=0.08, roughness=0.80)
    gold_badge = make_pbr_mat("LamboBadge", base_color=(0.86, 0.68, 0.14, 1.0),
                              metallic=0.75, roughness=0.22, coat=0.8)
    chrome_mat = make_pbr_mat("LamboExhaust", base_color=(0.74, 0.76, 0.80, 1.0),
                              metallic=0.95, roughness=0.18)
    head_mat = make_pbr_mat("LamboHeadLED", base_color=(0.98, 1.0, 1.0, 1.0),
                            roughness=0.08, emission=(0.96, 0.99, 1.0), emission_strength=3.0)
    tail_mat = make_pbr_mat("LamboTailY", base_color=(0.98, 0.05, 0.04, 1.0),
                            roughness=0.12, emission=(1.0, 0.06, 0.04), emission_strength=3.0)
    tire_mat = make_pbr_mat("TireRubber", base_color=(0.045, 0.048, 0.052, 1.0),
                            roughness=0.86, rough_img=tex['tire_rough'],
                            normal_img=tex['tire_normal'], normal_strength=0.8, uv_scale=3.0)
    rim_mat = make_pbr_mat("LamboBlackRim", base_color=(0.06, 0.065, 0.075, 1.0),
                           metallic=0.86, roughness=0.19, coat=0.65)
    rotor_mat = make_pbr_mat("BrakeRotor", base_color=(0.52, 0.54, 0.58, 1.0),
                             metallic=0.85, roughness=0.34)
    # Pinze freno ROSSE come ben visibile in download.jpg e download-1.jpg!
    caliper_mat = make_pbr_mat("LamboRedCaliper", base_color=(0.86, 0.05, 0.04, 1.0),
                               metallic=0.28, roughness=0.24, coat=0.75)

    body_grp = bpy.data.objects.new("CarBody", None)
    bpy.context.collection.objects.link(body_grp)

    # Scocca a cuneo stealth affilato Aventador (larghissima 2.04m, bassissima 1.13m)
    stations = [
        (-2.36, [(0.0, 0.16), (0.62, 0.17), (0.82, 0.24), (0.78, 0.35), (0.48, 0.39), (0.0, 0.40)]),
        (-2.08, [(0.0, 0.16), (0.78, 0.18), (0.95, 0.32), (0.92, 0.48), (0.62, 0.52), (0.0, 0.49)]),
        (-1.62, [(0.0, 0.16), (0.86, 0.19), (1.01, 0.40), (0.98, 0.62), (0.68, 0.62), (0.0, 0.58)]),
        (-1.12, [(0.0, 0.17), (0.86, 0.20), (1.01, 0.45), (0.98, 0.68), (0.70, 0.69), (0.0, 0.66)]),
        (-0.52, [(0.0, 0.17), (0.88, 0.20), (0.98, 0.44), (0.95, 0.70), (0.70, 0.73), (0.0, 0.71)]),
        ( 0.14, [(0.0, 0.17), (0.89, 0.21), (1.00, 0.46), (0.98, 0.74), (0.72, 0.77), (0.0, 0.75)]),
        ( 0.80, [(0.0, 0.18), (0.91, 0.22), (1.03, 0.50), (1.00, 0.80), (0.75, 0.82), (0.0, 0.78)]),
        ( 1.40, [(0.0, 0.19), (0.91, 0.24), (1.03, 0.52), (1.00, 0.83), (0.75, 0.83), (0.0, 0.79)]),
        ( 1.96, [(0.0, 0.21), (0.86, 0.27), (0.98, 0.52), (0.96, 0.81), (0.72, 0.81), (0.0, 0.77)]),
        ( 2.28, [(0.0, 0.27), (0.78, 0.32), (0.92, 0.52), (0.90, 0.76), (0.66, 0.76), (0.0, 0.74)]),
    ]
    build_lofted_hull("Lambo_Hull", stations, paint_mat, subsurf_levels=1, uv_scale=0.6, parent=body_grp)

    # Cabina piatta e spigolosa con parabrezza ultra-inclinato + tetto Verde Mantis integrato
    canopy_stations = [
        (-1.02, [(0.0, 0.64), (0.60, 0.66), (0.58, 0.68), (0.0, 0.69)]),
        (-0.46, [(0.0, 0.69), (0.68, 0.72), (0.60, 0.96), (0.0, 0.99)]),
        ( 0.08, [(0.0, 0.72), (0.66, 0.75), (0.54, 1.11), (0.0, 1.14)]),
        ( 0.62, [(0.0, 0.75), (0.62, 0.78), (0.50, 1.09), (0.0, 1.12)]),
        ( 1.24, [(0.0, 0.77), (0.56, 0.79), (0.46, 0.94), (0.0, 0.92)]),
        ( 1.88, [(0.0, 0.76), (0.46, 0.77), (0.38, 0.82), (0.0, 0.81)]),
    ]
    build_lofted_hull("Lambo_Canopy", canopy_stations, glass_mat, subsurf_levels=1, uv_scale=0.8, parent=body_grp)
    lambo_roof_stations = [
        (-0.24, [(0.0, 1.03), (0.53, 1.01), (0.50, 1.058), (0.0, 1.090)]),
        ( 0.12, [(0.0, 1.09), (0.53, 1.07), (0.49, 1.132), (0.0, 1.164)]),
        ( 0.56, [(0.0, 1.07), (0.49, 1.05), (0.46, 1.116), (0.0, 1.148)]),
        ( 0.94, [(0.0, 1.00), (0.45, 0.98), (0.42, 1.028), (0.0, 1.050)]),
    ]
    build_lofted_hull("Lambo_Roof", lambo_roof_stations, paint_mat, subsurf_levels=1, uv_scale=0.7, parent=body_grp)
    for k in range(4):
        make_beveled_box(f"Lambo_V12Louver_{k}", (0.76 - k * 0.04, 0.10, 0.024), (0.0, 1.06 + k * 0.20, 0.90 - k * 0.030), dark_mat, bevel=0.006, rot=(-0.15, 0, 0), parent=body_grp)
    add_shared_exterior_details("Lambo", body_grp, dark_mat, seat_y=0.34, seat_z=0.90, wiper_y=-0.96, wiper_z=0.695)

    # Scudetto Toro Lamborghini sul muso + paraurti anteriore a doppie bocche trapezoidali + splitter carbonio (images.jpg!)
    make_beveled_box("Lambo_NoseBadgeBg", (0.082, 0.095, 0.014), (0.0, -2.14, 0.485), dark_mat, bevel=0.004, rot=(-0.22, 0, 0), parent=body_grp)
    make_beveled_box("Lambo_NoseBadge", (0.056, 0.068, 0.018), (0.0, -2.14, 0.487), gold_badge, bevel=0.003, rot=(-0.22, 0, 0), parent=body_grp)
    make_beveled_box("Lambo_FrontSplitter", (1.98, 0.48, 0.050), (0.0, -2.22, 0.150), carbon_mat, bevel=0.012, parent=body_grp)
    make_beveled_box("Lambo_FrontCenterMouth", (0.72, 0.18, 0.16), (0.0, -2.25, 0.24), dark_mat, bevel=0.012, parent=body_grp)
    make_beveled_box("Lambo_Underbody", (1.74, 3.98, 0.06), (0.0, -0.02, 0.155), dark_mat, bevel=0.01, parent=body_grp)

    for sx in (-1.0, 1.0):
        # Grandi bocche trapezoidali anteriori nere + lame verdi esterne (firma Aventador in images.jpg & download-1.jpg!)
        make_beveled_box(f"Lambo_FrontSideIntake_{'L' if sx > 0 else 'R'}", (0.58, 0.22, 0.20), (sx * 0.60, -2.20, 0.26), dark_mat, bevel=0.014, rot=(0.06, 0, sx * 0.22), parent=body_grp)
        make_beveled_box(f"Lambo_FrontJaw_{'L' if sx > 0 else 'R'}", (0.10, 0.34, 0.22), (sx * 0.88, -2.14, 0.26), paint_mat, bevel=0.014, rot=(0.12, sx * -0.18, sx * 0.28), parent=body_grp)
        # Fari triangolari affilati con firma luminosa a Y bianca (2 segmenti DRL, images.jpg!)
        make_beveled_box(f"Lambo_HeadHousing_{'L' if sx > 0 else 'R'}", (0.42, 0.30, 0.08), (sx * 0.62, -2.02, 0.46), dark_mat, bevel=0.012, rot=(0.24, 0, sx * 0.32), parent=body_grp)
        make_beveled_box(f"Lambo_HeadDRLMain_{'L' if sx > 0 else 'R'}", (0.36, 0.048, 0.028), (sx * 0.64, -2.12, 0.475), head_mat, bevel=0.006, rot=(0.20, 0, sx * 0.32), parent=body_grp)
        make_beveled_box(f"Lambo_HeadDRLBranch_{'L' if sx > 0 else 'R'}", (0.16, 0.040, 0.024), (sx * 0.72, -2.00, 0.505), head_mat, bevel=0.005, rot=(0.22, 0, sx * -0.35), parent=body_grp)
        # Grandi prese d'aria laterali trapezoidali incassate a filo dietro le portiere (come in tutte e 3 le foto!)
        make_beveled_box(f"Lambo_SideScoop_{'L' if sx > 0 else 'R'}", (0.065, 0.28, 0.36), (sx * 0.955, 0.66, 0.48), dark_mat, bevel=0.014, rot=(-0.44, 0, sx * -0.06), parent=body_grp)
        make_beveled_box(f"Lambo_SideScoopRim_{'L' if sx > 0 else 'R'}", (0.036, 0.31, 0.39), (sx * 0.942, 0.66, 0.48), carbon_mat, bevel=0.012, rot=(-0.44, 0, sx * -0.06), parent=body_grp)
        # Minigonne in fibra di carbonio estese
        make_beveled_box(f"Lambo_Skirt_{'L' if sx > 0 else 'R'}", (0.12, 2.34, 0.075), (sx * 0.96, -0.02, 0.180), carbon_mat, bevel=0.014, parent=body_grp)
        # Specchietto verde su stelo angolato davanti al finestrino (come in images.jpg!)
        make_beveled_box(f"Lambo_MirStalk_{'L' if sx > 0 else 'R'}", (0.045, 0.09, 0.12), (sx * 0.90, -0.46, 0.74), paint_mat, bevel=0.008, rot=(0.20, 0, sx * -0.15), parent=body_grp)
        make_beveled_box(f"Lambo_MirCap_{'L' if sx > 0 else 'R'}", (0.21, 0.12, 0.072), (sx * 0.99, -0.45, 0.80), paint_mat, bevel=0.016, parent=body_grp)
        # Fanali posteriori Lamborghini a Y rossi (HDR emissivi!)
        make_beveled_box(f"Lambo_TailBar_{'L' if sx > 0 else 'R'}", (0.48, 0.055, 0.075), (sx * 0.60, 2.29, 0.64), tail_mat, bevel=0.010, parent=body_grp)

    # Fascia posteriore nera + estrattore estremo + scarico centrale esagonale
    make_beveled_box("Lambo_RearFascia", (1.76, 0.12, 0.24), (0.0, 2.24, 0.62), dark_mat, bevel=0.014, parent=body_grp)
    make_beveled_box("Lambo_Diffuser", (1.74, 0.34, 0.24), (0.0, 2.18, 0.27), carbon_mat, bevel=0.014, parent=body_grp)
    for k in range(-3, 4):
        make_beveled_box(f"Lambo_DiffFin_{k+3}", (0.025, 0.34, 0.22), (k * 0.24, 2.20, 0.25), carbon_mat, bevel=0.005, parent=body_grp)
    make_beveled_box("Lambo_HexExhaust", (0.36, 0.16, 0.12), (0.0, 2.28, 0.38), chrome_mat, bevel=0.018, parent=body_grp)

    # Alettone posteriore SV/SVJ in CARBONIO NERO lucido con endplate scolpiti (come in download.jpg & download-1.jpg!)
    make_beveled_box("Lambo_RearWing", (1.84, 0.30, 0.044), (0.0, 2.08, 1.00), carbon_mat, bevel=0.012, rot=(-0.09, 0, 0), parent=body_grp)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"Lambo_WingEndplate_{'L' if sx > 0 else 'R'}", (0.032, 0.38, 0.16), (sx * 0.92, 2.10, 0.98), carbon_mat, bevel=0.008, parent=body_grp)
    for sx in (-0.48, 0.48):
        make_beveled_box(f"Lambo_WingPylon_{'L' if sx > 0 else 'R'}", (0.045, 0.16, 0.24), (sx, 2.04, 0.87), carbon_mat, bevel=0.006, rot=(-0.15, 0, 0), parent=body_grp)

    # 4 Ruote indipendenti 10 razze a Y nero lucido + coprimozzo oro Lamborghini + pinze ROSSE
    wheel_specs = [
        ("Wheel_FR", (-0.90, -1.30, 0.31), 0.31, 0.25, False),
        ("Wheel_FL", ( 0.90, -1.30, 0.31), 0.31, 0.25, True),
        ("Wheel_RR", (-0.94,  1.28, 0.32), 0.32, 0.30, False),
        ("Wheel_RL", ( 0.94,  1.28, 0.32), 0.32, 0.30, True),
    ]
    for wname, pos, rad, wid, is_l in wheel_specs:
        build_detailed_wheel(wname, rad, wid, is_l, 10, tire_mat, rim_mat, rotor_mat, caliper_mat, pos, cap_mat=gold_badge)

    return export_glb(os.path.join(OUT_DIR, "lambo_aventador.glb"))


# =====================================================================
# 11. VEICOLO 6: BMW M3 E46 (Phoenix Yellow Metallizzato + Cerchi CSL Argento + Doppio Rene + 4 Scarichi)
#     Fedele alle foto di riferimento images-5.jpg .. images-8.jpg
# =====================================================================

def generate_bmw_m3_e46():
    clear_scene()
    tex = build_pbr_textures()

    # Phoenix Yellow Metallic (giallo mostarda dorato metallizzato, tarato su images-5..8.jpg!)
    paint_mat = make_pbr_mat("BMWM3Paint", base_color=(0.76, 0.60, 0.045, 1.0),
                             metallic=0.50, roughness=0.19, coat=1.0, coat_rough=0.042,
                             rough_img=tex['paint_rough'], normal_img=tex['paint_normal'],
                             normal_strength=0.16, uv_scale=4.0)
    glass_mat = make_pbr_mat("BMWM3Glass", base_color=(0.038, 0.055, 0.080, 1.0),
                             metallic=0.12, roughness=0.045, coat=1.0, coat_rough=0.025, alpha=0.80)
    dark_mat = make_pbr_mat("BMWM3Trim", base_color=(0.038, 0.040, 0.045, 1.0),
                            metallic=0.08, roughness=0.78)
    chrome_mat = make_pbr_mat("BMWM3Chrome", base_color=(0.86, 0.88, 0.92, 1.0),
                              metallic=0.96, roughness=0.14)
    bmw_blue = make_pbr_mat("BMWM3Roundel", base_color=(0.06, 0.36, 0.82, 1.0),
                            metallic=0.35, roughness=0.22, coat=0.9)
    plate_mat = make_pbr_mat("BMWM3Plate", base_color=(0.92, 0.93, 0.95, 1.0),
                             metallic=0.05, roughness=0.45)
    head_mat = make_pbr_mat("BMWM3AngelEyes", base_color=(0.98, 0.99, 1.0, 1.0),
                            roughness=0.08, emission=(0.96, 0.98, 1.0), emission_strength=2.8)
    fog_mat = make_pbr_mat("BMWM3FogLight", base_color=(0.94, 0.96, 1.0, 1.0),
                           roughness=0.12, emission=(0.90, 0.93, 1.0), emission_strength=1.2)
    tail_mat = make_pbr_mat("BMWM3TailLED", base_color=(0.94, 0.06, 0.05, 1.0),
                            roughness=0.14, emission=(1.0, 0.08, 0.05), emission_strength=2.6)
    tire_mat = make_pbr_mat("TireRubber", base_color=(0.045, 0.048, 0.052, 1.0),
                            roughness=0.86, rough_img=tex['tire_rough'],
                            normal_img=tex['tire_normal'], normal_strength=0.8, uv_scale=3.0)
    # CERCHI ARGENTO CHIARO CSL 12 RAZZE MESH (come in TUTTE e 4 le foto images-5..8.jpg!)
    rim_mat = make_pbr_mat("BMWM3SilverCSLRim", base_color=(0.84, 0.86, 0.90, 1.0),
                           metallic=0.90, roughness=0.18, coat=0.65)
    rotor_mat = make_pbr_mat("BrakeRotor", base_color=(0.54, 0.56, 0.60, 1.0),
                             metallic=0.85, roughness=0.34)
    caliper_mat = make_pbr_mat("BMWM3SilverCaliper", base_color=(0.42, 0.44, 0.48, 1.0),
                               metallic=0.65, roughness=0.32, coat=0.4)

    body_grp = bpy.data.objects.new("CarBody", None)
    bpy.context.collection.objects.link(body_grp)

    # Scocca coupé 3 volumi fedele al profilo puro di images-8.jpg (cofano lungo, fiancate pulite in tinta, coda compatta)
    stations = [
        (-2.22, [(0.0, 0.20), (0.68, 0.21), (0.82, 0.34), (0.80, 0.58), (0.60, 0.64), (0.0, 0.65)]),
        (-1.98, [(0.0, 0.19), (0.78, 0.21), (0.89, 0.40), (0.87, 0.68), (0.68, 0.72), (0.0, 0.73)]),
        (-1.46, [(0.0, 0.19), (0.82, 0.21), (0.93, 0.46), (0.91, 0.76), (0.74, 0.79), (0.0, 0.81)]),
        (-0.96, [(0.0, 0.19), (0.81, 0.21), (0.91, 0.48), (0.89, 0.82), (0.74, 0.85), (0.0, 0.86)]),
        (-0.32, [(0.0, 0.19), (0.81, 0.21), (0.90, 0.48), (0.88, 0.84), (0.74, 0.86), (0.0, 0.86)]),
        ( 0.42, [(0.0, 0.19), (0.82, 0.21), (0.91, 0.49), (0.89, 0.86), (0.74, 0.88), (0.0, 0.87)]),
        ( 1.06, [(0.0, 0.20), (0.84, 0.22), (0.94, 0.51), (0.92, 0.88), (0.75, 0.89), (0.0, 0.88)]),
        ( 1.62, [(0.0, 0.21), (0.82, 0.24), (0.92, 0.52), (0.90, 0.87), (0.72, 0.89), (0.0, 0.88)]),
        ( 2.04, [(0.0, 0.23), (0.76, 0.26), (0.87, 0.50), (0.85, 0.84), (0.66, 0.86), (0.0, 0.85)]),
        ( 2.20, [(0.0, 0.25), (0.68, 0.28), (0.80, 0.48), (0.78, 0.78), (0.58, 0.82), (0.0, 0.81)]),
    ]
    build_lofted_hull("M3_Hull", stations, paint_mat, subsurf_levels=1, uv_scale=0.65, parent=body_grp)

    # Power Dome scolpito e sottile sul cofano anteriore + presa d'aria nera alla base del cofano (images-5.jpg & images-7.jpg!)
    dome_stations = [
        (-1.74, [(0.0, 0.74), (0.18, 0.74), (0.16, 0.755), (0.0, 0.76)]),
        (-1.42, [(0.0, 0.79), (0.26, 0.785), (0.22, 0.825), (0.0, 0.838)]),
        (-1.02, [(0.0, 0.82), (0.28, 0.815), (0.24, 0.855), (0.0, 0.868)]),
        (-0.80, [(0.0, 0.84), (0.24, 0.835), (0.20, 0.850), (0.0, 0.856)]),
    ]
    build_lofted_hull("M3_PowerDome", dome_stations, paint_mat, subsurf_levels=1, uv_scale=0.8, parent=body_grp)
    make_beveled_box("M3_HoodCowlVent", (0.50, 0.09, 0.018), (0.0, -0.94, 0.862), dark_mat, bevel=0.004, rot=(-0.05, 0, 0), parent=body_grp)

    # Abitacolo coupé 2 porte fedele a images-8.jpg: vetrature scure continue + arco tetto/padiglione in tinta (zero sporgenze!)
    cabin_stations = [
        (-0.84, [(0.0, 0.82), (0.68, 0.83), (0.65, 0.87), (0.0, 0.88)]),
        (-0.34, [(0.0, 0.84), (0.72, 0.86), (0.59, 1.25), (0.0, 1.30)]),
        ( 0.28, [(0.0, 0.86), (0.72, 0.88), (0.57, 1.31), (0.0, 1.35)]),
        ( 0.90, [(0.0, 0.87), (0.70, 0.89), (0.57, 1.26), (0.0, 1.30)]),
        ( 1.54, [(0.0, 0.87), (0.66, 0.88), (0.60, 0.92), (0.0, 0.92)]),
    ]
    build_lofted_hull("M3_Greenhouse", cabin_stations, glass_mat, subsurf_levels=1, uv_scale=0.8, parent=body_grp)

    # Guscio tetto coupé Phoenix Yellow continuo e aerodinamico + tetto apribile scuro incassato a filo (images-5.jpg!)
    roof_stations = [
        (-0.42, [(0.0, 1.21), (0.58, 1.19), (0.55, 1.255), (0.0, 1.298)]),
        ( 0.02, [(0.0, 1.26), (0.59, 1.24), (0.56, 1.315), (0.0, 1.358)]),
        ( 0.56, [(0.0, 1.26), (0.58, 1.24), (0.55, 1.312), (0.0, 1.354)]),
        ( 0.98, [(0.0, 1.21), (0.56, 1.19), (0.53, 1.252), (0.0, 1.292)]),
    ]
    build_lofted_hull("M3_RoofShell", roof_stations, paint_mat, subsurf_levels=1, uv_scale=0.7, parent=body_grp)
    make_beveled_box("M3_SunroofGlass", (0.68, 0.38, 0.008), (0.0, 0.16, 1.338), glass_mat, bevel=0.003, parent=body_grp)

    # Montante B nero sottile a filo del vetro (senza aste sporgenti sui montanti A/C — silhouette pulita come images-8.jpg!)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"M3_BPillar_{'L' if sx > 0 else 'R'}", (0.022, 0.055, 0.30), (sx * 0.605, 0.36, 1.06), dark_mat, bevel=0.005, rot=(0, sx * -0.24, 0), parent=body_grp)

    # Dettagli uniformi: poggiatesta, tergicristalli + maniglie portiere in tinta Phoenix Yellow (images-8.jpg!)
    add_shared_exterior_details("M3", body_grp, dark_mat, seat_y=0.38, seat_z=1.02, wiper_y=-0.82, wiper_z=0.87,
                                handle_mat=paint_mat, handle_pos=(0.905, 0.34, 0.78))

    # Calandra a DOPPIO RENE BMW (cornice cromata + listelli neri) + stemma BMW tondo blu/bianco sul cofano (images-7.jpg!)
    make_cylinder_part("M3_HoodBadgeRim", 0.044, 0.044, 0.012, 16, (0.0, -2.07, 0.708), chrome_mat, rot=(-0.18, 0, 0), parent=body_grp)
    make_cylinder_part("M3_HoodBadgeCore", 0.035, 0.035, 0.015, 16, (0.0, -2.07, 0.710), bmw_blue, rot=(-0.18, 0, 0), parent=body_grp)
    for sx in (-1.0, 1.0):
        make_beveled_box(f"M3_KidneyFrame_{'L' if sx > 0 else 'R'}", (0.31, 0.06, 0.16), (sx * 0.19, -2.205, 0.56), chrome_mat, bevel=0.012, parent=body_grp)
        make_beveled_box(f"M3_KidneyMesh_{'L' if sx > 0 else 'R'}", (0.26, 0.07, 0.12), (sx * 0.19, -2.212, 0.56), dark_mat, bevel=0.008, parent=body_grp)
        # Fari anteriori E46 con doppi proiettori / Angel Eyes LED + freccia trasparente esterna (images-7.jpg!)
        make_beveled_box(f"M3_HeadHousing_{'L' if sx > 0 else 'R'}", (0.40, 0.16, 0.13), (sx * 0.58, -2.12, 0.57), dark_mat, bevel=0.016, rot=(0, 0, sx * 0.10), parent=body_grp)
        make_cylinder_part(f"M3_AngelEyeOuter_{'L' if sx > 0 else 'R'}", 0.056, 0.056, 0.045, 14, (sx * 0.64, -2.18, 0.57), head_mat, rot=(math.pi * 0.5, 0, 0), parent=body_grp)
        make_cylinder_part(f"M3_AngelEyeInner_{'L' if sx > 0 else 'R'}", 0.052, 0.052, 0.045, 14, (sx * 0.49, -2.19, 0.57), head_mat, rot=(math.pi * 0.5, 0, 0), parent=body_grp)
        # Prese d'aria laterali paraurti M3 con FENDINEBBIA ROTONDI (chiari in images-5, 6, 7.jpg!)
        make_beveled_box(f"M3_BumperSideVent_{'L' if sx > 0 else 'R'}", (0.34, 0.10, 0.14), (sx * 0.56, -2.17, 0.30), dark_mat, bevel=0.012, parent=body_grp)
        make_cylinder_part(f"M3_FogLight_{'L' if sx > 0 else 'R'}", 0.048, 0.048, 0.04, 14, (sx * 0.63, -2.20, 0.30), fog_mat, rot=(math.pi * 0.5, 0, 0), parent=body_grp)
        # Branchia laterale M3 sul parafango anteriore (cornice cromata + feritoie nere, images-8.jpg!)
        make_beveled_box(f"M3_FenderGillFrame_{'L' if sx > 0 else 'R'}", (0.024, 0.24, 0.068), (sx * 0.905, -0.84, 0.69), chrome_mat, bevel=0.006, parent=body_grp)
        make_beveled_box(f"M3_FenderGillMesh_{'L' if sx > 0 else 'R'}", (0.028, 0.20, 0.044), (sx * 0.908, -0.84, 0.69), dark_mat, bevel=0.004, parent=body_grp)
        # Minigonna laterale in TINTA Phoenix Yellow perfettamente a filo del brancardo (images-8.jpg!)
        make_beveled_box(f"M3_SideSkirt_{'L' if sx > 0 else 'R'}", (0.06, 1.98, 0.08), (sx * 0.825, -0.02, 0.21), paint_mat, bevel=0.016, parent=body_grp)
        # Specchietti M3 ovali arrotondati in tinta carrozzeria (images-7.jpg & images-8.jpg!)
        make_beveled_box(f"M3_MirStalk_{'L' if sx > 0 else 'R'}", (0.05, 0.08, 0.07), (sx * 0.84, -0.44, 0.88), paint_mat, bevel=0.008, parent=body_grp)
        make_beveled_box(f"M3_MirCap_{'L' if sx > 0 else 'R'}", (0.18, 0.12, 0.092), (sx * 0.93, -0.43, 0.92), paint_mat, bevel=0.032, parent=body_grp)
        # Fanali posteriori L-shape BMW LED (bicolore rosso + freccia bianca superiore, images-8.jpg!)
        make_beveled_box(f"M3_TailLED_{'L' if sx > 0 else 'R'}", (0.44, 0.07, 0.11), (sx * 0.55, 2.20, 0.66), tail_mat, bevel=0.014, parent=body_grp)
        make_beveled_box(f"M3_TailClear_{'L' if sx > 0 else 'R'}", (0.42, 0.068, 0.036), (sx * 0.55, 2.202, 0.735), plate_mat, bevel=0.008, parent=body_grp)

    make_beveled_box("M3_BumperCenterVent", (0.68, 0.10, 0.16), (0.0, -2.19, 0.29), dark_mat, bevel=0.012, parent=body_grp)
    make_beveled_box("M3_FrontPlate", (0.44, 0.03, 0.10), (0.0, -2.22, 0.42), plate_mat, bevel=0.004, parent=body_grp)
    make_beveled_box("M3_Underbody", (1.60, 3.88, 0.06), (0.0, 0.0, 0.18), dark_mat, bevel=0.01, parent=body_grp)

    # Lip spoiler sottile in tinta Phoenix Yellow sul baule + stemma posteriore + estrattore M + 4 scarichi cromati (2+2!)
    make_beveled_box("M3_TrunkLip", (1.38, 0.075, 0.028), (0.0, 2.15, 0.855), paint_mat, bevel=0.008, parent=body_grp)
    make_cylinder_part("M3_RearBadge", 0.036, 0.036, 0.014, 14, (0.0, 2.21, 0.73), bmw_blue, rot=(math.pi * 0.5, 0, 0), parent=body_grp)
    make_beveled_box("M3_RearDiffuser", (1.48, 0.14, 0.15), (0.0, 2.18, 0.28), dark_mat, bevel=0.014, parent=body_grp)
    for idx, sx in enumerate((-0.44, -0.32, 0.32, 0.44)):
        make_cylinder_part(f"M3_QuadExhaust_{idx}", 0.038, 0.038, 0.18, 14, (sx, 2.22, 0.27), chrome_mat, rot=(math.pi * 0.5, 0, 0), parent=body_grp)

    # 4 Ruote indipendenti 12 RAZZE MESH ARGENTO CHIARO (CSL Style 163M) + coprimozzo blu BMW + pinze grigie OEM
    wheel_specs = [
        ("Wheel_FR", (-0.86, -1.34, 0.32), 0.32, 0.23, False),
        ("Wheel_FL", ( 0.86, -1.34, 0.32), 0.32, 0.23, True),
        ("Wheel_RR", (-0.88,  1.32, 0.32), 0.32, 0.26, False),
        ("Wheel_RL", ( 0.88,  1.32, 0.32), 0.32, 0.26, True),
    ]
    for wname, pos, rad, wid, is_l in wheel_specs:
        build_detailed_wheel(wname, rad, wid, is_l, 12, tire_mat, rim_mat, rotor_mat, caliper_mat, pos, cap_mat=bmw_blue)

    return export_glb(os.path.join(OUT_DIR, "bmw_m3_e46.glb"))


# =====================================================================
#  MAIN
# =====================================================================

def main():
    print("=" * 68)
    print("Blender 4.0.2 PBR Asset Pipeline ->", OUT_DIR)
    print("=" * 68)
    tot_tris = 0
    tot_kb = 0.0
    fns = (
        generate_ferrari_sf90,
        generate_porsche_gt3rs,
        generate_mx5_nb,
        generate_mclaren_765lt,
        generate_lambo_aventador,
        generate_bmw_m3_e46,
        generate_jersey_barrier,
        generate_traffic_cone,
        generate_paddock_gazebo,
    )
    for fn in fns:
        t, kb = fn()
        tot_tris += t
        tot_kb += kb
    print("-" * 68)
    print(f"TOTALE {len(fns)} asset .glb: {tot_tris} tris | {tot_kb:.1f} KB ({tot_kb/1024:.2f} MB)")
    print("=" * 68)


if __name__ == "__main__":
    main()
