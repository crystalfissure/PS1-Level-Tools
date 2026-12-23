# SPDX-License-Identifier: GPL-3.0-or-later
"""Build Plan, Rooms & Walls layout (2.3).

The 2.2 layout (Terrace Bands) nests one region per height, so an area gets a ledge for every
height between it and the floor. This layout paints the plan into a label map instead and hands
it to partition.py, which gives every drop ONE coursed wall. The building blocks:

* Areas sit at their own height. Two areas that touch share one wall.
* The space between areas is FILL: rock (a carved mountain, the default), open floor, or a drop.
  Rock is the mid layer - unreachable mass with peaks that blocks sightlines between areas.
* Each area has an ENCLOSURE for its near surroundings:
    Court      a built wall ring, open only where the route comes in
    Valley     rock faces on both sides (mountain walls you walk beside)
    Cliffside  rock on one side of the route, a drop on the other
    Open       the ground drops away all round (a breather, a vista)
* Each area can be a ROOM: a Hall (court walls plus a roof, doorways where the route enters) or a
  Cave (inside the rock, with a vaulted ceiling and the rock closed over it).
* Joins are connector pieces: stairs cut into the one wall, a sloped ramp, a side walk along a
  cliff (rock inside, drop outside), an arch gate, a bridge over a chasm, or a level tunnel
  through the rock.
* Areas can bring dressing from the existing kits: houses, a hut, towers, a pagoda, statues on
  pedestals, a fountain, a pillar.
"""
import json
import math
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import contract
from . import ground as G
from . import partition as PT
from .package import core


def P():
    return sys.modules[__package__ + ".planner"]


ENCLOSURES = [
    ('AUTO', "Auto", "Built areas get a Court, natural ones a Valley"),
    ('COURT', "Court", "A built wall ring round the area, open only where the route comes in"),
    ('VALLEY', "Valley", "Rock faces on both sides: mountain walls you walk beside"),
    ('CLIFF_L', "Cliffside (rock left)", "Rock on the left of the route, a drop on the right"),
    ('CLIFF_R', "Cliffside (rock right)", "Rock on the right of the route, a drop on the left"),
    ('MIXED', "Rocks & Drops", "Round the edge, stretches of rock alternate with drops (with parapets, if on): "
                               "Colossus's plateau edges"),
    ('OPEN', "Open", "The ground drops away all round: a breather or a vista. Use sparingly"),
]
ROOMS = [
    ('NONE', "Outdoors", "Open to the sky"),
    ('HALL', "Hall", "Court walls with a roof over them; doorways where the route enters"),
    ('CAVE', "Cave", "A chamber inside the rock: vaulted ceiling, rock closed over the top. Joins into it "
                     "at the same height become tunnels"),
]
DRESSING = [
    ('NONE', "None", ""),
    ('HOUSES', "Two Houses", "A pair of small square houses either side of the route (Sunny Villa house kit)"),
    ('HUT', "Hut", "A round hut to one side (Terrace Village / Peace Keepers hut kit)"),
    ('TOWERS', "Two Towers", "Town Square towers either side of the route"),
    ('PAGODA', "Pagoda", "A two-tier square tower in the middle"),
    ('STATUES', "Two Statues", "Stepped-cap pedestals either side of the route"),
    ('FOUNTAIN', "Fountain", "A fountain in the middle"),
    ('PILLAR', "Pillar + Ledges", "A tall flat-topped pillar with ledges climbing round it"),
    ('POSTS', "Two Posts", "Artisans courtyard posts either side of the route (Shoulder Tower setpiece)"),
    ('STONES', "Stone Cluster", "A group of hex stone pillars to one side (Stone Cluster setpiece)"),
    ('GLIDE', "Glide Ledge", "A wide platform with two towers to one side (Platform setpiece)"),
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _tangent_at(line, c):
    if line is None or len(line) < 2:
        return np.array([1.0, 0.0])
    d = np.hypot(line[:, 0] - c[0], line[:, 1] - c[1])
    k = int(np.argmin(d))
    a, b = line[max(k - 2, 0)], line[min(k + 2, len(line) - 1)]
    v = b - a
    n = np.hypot(*v)
    return v / n if n > 1e-9 else np.array([1.0, 0.0])


def _nearest_on_path(Pts, path):
    """For points (N,2): distance to the polyline, and the signed side (+1 left of travel)."""
    # x and y in arrays of their own, as planner._seg_dist: the same distances, twice as fast. The square root
    # stays before argmin: two squared distances can round to one distance, and the first must still win
    Pts, path = np.asarray(Pts), np.asarray(path)
    if not (Pts.ndim == path.ndim == 2 and Pts.shape[1] == path.shape[1] == 2
            and Pts.dtype == path.dtype == np.float64):
        return _nearest_on_path_nd(Pts, path)
    A, B = path[:-1], path[1:]
    best = np.full(len(Pts), np.inf)
    side = np.zeros(len(Pts))
    px, py = Pts[:, 0:1], Pts[:, 1:2]
    rows = np.arange(len(Pts))
    for s in range(0, len(A), 32):
        ax, ay = A[s:s + 32, 0], A[s:s + 32, 1]
        abx, aby = B[s:s + 32, 0] - ax, B[s:s + 32, 1] - ay
        L2 = np.maximum(abx ** 2 + aby ** 2, 1e-18)
        tt = np.clip(((px - ax) * abx + (py - ay) * aby) / L2, 0, 1)
        ex = px - (ax + abx * tt)
        ey = py - (ay + aby * tt)
        d = np.sqrt(ex ** 2 + ey ** 2)
        k = d.argmin(1)
        dk = d[rows, k]
        cr = abx[k] * (Pts[:, 1] - ay[k]) - aby[k] * (Pts[:, 0] - ax[k])
        better = dk < best
        best = np.where(better, dk, best)
        side = np.where(better, np.sign(cr), side)
    return best, side


def _nearest_on_path_nd(Pts, path):
    """_nearest_on_path for points of any (matching) size, a whole (N, 32, size) block at a time."""
    A, B = path[:-1], path[1:]
    best = np.full(len(Pts), np.inf)
    side = np.zeros(len(Pts))
    for s in range(0, len(A), 32):
        a = A[s:s + 32][None]
        b = B[s:s + 32][None]
        ab = b - a
        L2 = np.maximum((ab ** 2).sum(-1), 1e-18)
        tt = np.clip(((Pts[:, None, :] - a) * ab).sum(-1) / L2, 0, 1)
        proj = a + ab * tt[..., None]
        d = np.sqrt(((Pts[:, None, :] - proj) ** 2).sum(-1))
        k = d.argmin(1)
        dk = d[np.arange(len(Pts)), k]
        cr = (ab[0, k, 0] * (Pts[:, 1] - a[0, k, 1]) - ab[0, k, 1] * (Pts[:, 0] - a[0, k, 0]))
        better = dk < best
        best = np.where(better, dk, best)
        side = np.where(better, np.sign(cr), side)
    return best, side


class _Upsampler:
    """Points of a grid `factor` times coarser than the label grid, and bilinear interpolation back."""

    def __init__(self, lo, cell, nx, ny, factor):
        self.nx, self.ny, self.f = nx, ny, factor
        self.ncx = nx // factor + 2
        self.ncy = ny // factor + 2
        cc = cell * factor
        self.xc = lo[0] + (np.arange(self.ncx) + 0.5) * cc
        self.yc = lo[1] + (np.arange(self.ncy) + 0.5) * cc
        GX, GY = np.meshgrid(self.xc, self.yc)
        self.coarse = np.stack([GX.ravel(), GY.ravel()], 1)
        xf = lo[0] + (np.arange(nx) + 0.5) * cell
        yf = lo[1] + (np.arange(ny) + 0.5) * cell
        fx = np.clip((xf - self.xc[0]) / cc, 0, self.ncx - 1.000001)
        fy = np.clip((yf - self.yc[0]) / cc, 0, self.ncy - 1.000001)
        self.j0 = np.floor(fx).astype(int)
        self.i0 = np.floor(fy).astype(int)
        self.u = fx - self.j0
        self.v = fy - self.i0

    def __call__(self, vals):
        V = np.asarray(vals, float).reshape(self.ncy, self.ncx)
        a = V[self.i0][:, self.j0]
        b = V[self.i0][:, self.j0 + 1]
        c = V[self.i0 + 1][:, self.j0]
        d = V[self.i0 + 1][:, self.j0 + 1]
        u = self.u[None, :]
        v = self.v[:, None]
        return (a * (1 - u) * (1 - v) + b * u * (1 - v) + c * (1 - u) * v + d * u * v).ravel()


def _grid_loop(mask, lo, cell, tile, sharp):
    """Outer outline of a boolean mask (ny, nx) as a smooth loop."""
    F = np.where(mask, -1.0, 1.0)
    Fp = np.pad(F, 1, constant_values=1.0)
    loops = P().marching_squares(Fp, lo[0] - cell * 0.5, lo[1] - cell * 0.5, cell)
    if not loops:
        return None
    lp = max(loops, key=P().loop_area)
    lp = P().dp_simplify(lp, (0.3 if sharp else 0.2) * tile)
    if not sharp:
        lp = P().resample_loop(lp, 1.2 * tile)
    return G.make_ccw([(float(x), float(y)) for x, y in lp])


def _offset_ok(ring, base):
    return (len(ring) >= 3 and G.signed_area(ring) > 0 and not G.self_crosses(ring)
            and not G._passes_far_side(base, ring))


def _slab_mesh(outline, z_bottom, rise, tile, spacing, hip=True, name="Roof"):
    """A roof: underside (faces down) at z_bottom, a fascia band, then a hip that insets and rises
    until it can't, capped with a quad grid. Returns (verts, faces, roles, light)."""
    acc = G.MeshAcc(tile)
    faces_roles = []
    outline = G.make_ccw(G.resample_closed(outline, 1.5 * tile))

    def add(ids, role):
        before = len(acc.faces)
        acc.face(ids, role)
        if len(acc.faces) > before:
            faces_roles.append(role)
    pts, fcs, nfix = G.fill_domain(outline, [], spacing)
    for f in fcs:                                                       # underside, reversed
        add([acc.v(pts[i][0], pts[i][1], z_bottom, 0.55) for i in reversed(f)], 'rock')
    z = z_bottom + 0.5 * tile
    for i in range(len(outline)):                                       # fascia
        j = (i + 1) % len(outline)
        a, b = outline[i], outline[j]
        add([acc.v(a[0], a[1], z_bottom, 0.7), acc.v(b[0], b[1], z_bottom, 0.7),
             acc.v(b[0], b[1], z, 0.9), acc.v(a[0], a[1], z, 0.9)], 'exterior')
    ring = outline
    if hip:
        step_in, step_up = 1.0 * tile, rise / 3.0
        for k in range(8):
            nxt = G.offset_loop(ring, step_in)
            if not _offset_ok(nxt, ring) or abs(G.signed_area(nxt)) < 4.0 * tile * tile:
                break
            z2 = z + step_up
            for i in range(len(ring)):
                j = (i + 1) % len(ring)
                add([acc.v(ring[i][0], ring[i][1], z, 1.0), acc.v(ring[j][0], ring[j][1], z, 1.0),
                     acc.v(nxt[j][0], nxt[j][1], z2, 1.05), acc.v(nxt[i][0], nxt[i][1], z2, 1.05)], 'exterior')
            ring, z = nxt, z2
    pts, fcs, nfix = G.fill_domain(ring, [], spacing)
    for f in fcs:
        add([acc.v(pts[i][0], pts[i][1], z, 1.1) for i in f], 'exterior')
    used = sorted(set(i for f in acc.faces for i in f))
    remap = {o: n for n, o in enumerate(used)}
    return ([acc.verts[i] for i in used], [tuple(remap[i] for i in f) for f in acc.faces], faces_roles,
            [acc.light[i] for i in used])


def _lid_vault(outer, holes, z_floor, room_h, z_lid_fn, open_fn, tile, spacing):
    """Cave room: a vault over the floor (faces down, domed), a lid at the rock top (faces up, its edge on
    the rock's rim), and a brow from the vault edge up to the lid wherever the room opens onto something
    other than rock (a passage mouth), so you can't see between vault and lid."""
    acc = G.MeshAcc(tile)
    roles = []

    def add(ids, role):
        before = len(acc.faces)
        acc.face(ids, role)
        if len(acc.faces) > before:
            roles.append(role)
    outer = G.make_ccw(list(outer))
    pts, fcs, nfix = G.fill_domain(outer, [G.make_ccw(list(h)) for h in holes], spacing)
    B = np.asarray(outer + [p for h in holes for p in h], float)
    zv = z_floor + room_h
    zs, zl = [], []
    for k, p in enumerate(pts):
        lid = z_lid_fn(p)
        zl.append(lid)
        if k < nfix:
            zs.append(zv)
            continue
        d = float(np.min(np.hypot(B[:, 0] - p[0], B[:, 1] - p[1])))
        f = min(1.0, d / (4.0 * tile))
        zs.append(zv + min(1.5 * tile, max(0.0, lid - zv - 0.5 * tile)) * (1 - (1 - f) ** 2))
    for f in fcs:
        add([acc.v(pts[i][0], pts[i][1], zs[i], 0.45) for i in reversed(f)], 'rock')
        add([acc.v(pts[i][0], pts[i][1], zl[i], 1.0) for i in f], 'exterior')
    for L in [outer] + [list(h) for h in holes]:
        n = len(L)
        for i in range(n):
            a, b = L[i], L[(i + 1) % n]
            if not open_fn(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), (b[0] - a[0], b[1] - a[1])):
                continue
            za, zb = z_lid_fn(a), z_lid_fn(b)
            add([acc.v(a[0], a[1], zv, 0.5), acc.v(b[0], b[1], zv, 0.5), acc.v(b[0], b[1], zb, 0.8),
                 acc.v(a[0], a[1], za, 0.8)], 'rock')
    used = sorted(set(i for f in acc.faces for i in f))
    remap = {o: n for n, o in enumerate(used)}
    return ([acc.verts[i] for i in used], [tuple(remap[i] for i in f) for f in acc.faces], roles,
            [acc.light[i] for i in used])


def _mesh_object(context, name, verts, faces, roles, light, tint=(0.92, 0.9, 0.86)):
    api = core()
    me = api._mesh_from([Vector(v) for v in verts], faces, name, roles)
    ob = bpy.data.objects.new(name, me)
    api._link(context, ob)
    api._finish_generated(context, ob, [(tint[0] * l, tint[1] * l, tint[2] * l) for l in light])
    return ob


# ---------------------------------------------------------------------------
# Dressing (existing kits)
# ---------------------------------------------------------------------------

def _place(context, fn, at, z, ang):
    context.scene.cursor.location = (at[0], at[1], z)
    fn()
    ob = context.active_object
    M = ob.matrix_world.copy()
    ob.matrix_world = Matrix.Translation(M.translation) @ Matrix.Rotation(ang, 4, 'Z') @ M.to_3x3().to_4x4()
    _snap(context, ob)
    return ob


def _snap(context, ob):
    """Turning a piece moves its vertices off the lattice; put them back."""
    api = core()
    if ob.type == 'MESH' and not any(m.show_viewport for m in ob.modifiers) and context.scene.ps1_settings.snap:
        context.view_layer.update()
        api.snap_mesh_to_lattice(ob.data, ob.matrix_world, api.quantum(context))


def dress(context, a, tangent, t, sd_fn):
    """Kit pieces for area a. Slots sit either side of the route through the area, pulled in until
    they are well inside it. Returns the new objects."""
    kind = a['props']
    if kind == 'NONE':
        return []
    c = np.asarray(a['c'], float)
    perp = np.array([-tangent[1], tangent[0]])
    r = math.sqrt(max(a['area'], 1.0) / math.pi) * t
    z = a['h'] * t
    ang = math.atan2(tangent[1], tangent[0])

    taken = []

    def slot(off, clear):
        """Best spot on this side of the route: well inside the area, off the route, apart from the others."""
        side = 1.0 if off >= 0 else -1.0
        best = None
        for rf in (0.6, 0.5, 0.4, 0.3, 0.2):
            for da in (0.0, 0.35, -0.35, 0.7, -0.7):
                d = perp * side * math.cos(da) + tangent * math.sin(da)
                p = c + d * r * rf
                if sd_fn(p) >= -clear * t:
                    continue
                if any(np.hypot(*(p - q)) < 2.2 * clear * t for q in taken):
                    continue
                best = p
                break
            if best is not None:
                break
        if best is None:
            best = c
        taken.append(best)
        return best
    made = []
    if kind in ('HOUSES', 'TOWERS', 'STATUES', 'POSTS'):
        clear = {'HOUSES': 2.6, 'TOWERS': 2.6, 'STATUES': 2.4, 'POSTS': 1.8}[kind]
        for s in (-1, 1):
            p = slot(s * 0.55 * r, clear)
            if kind == 'HOUSES':
                made.append(_place(context, lambda: bpy.ops.ps1.tower_add(preset='SUNNY_HOUSE'), p, z, ang))
            elif kind == 'TOWERS':
                made.append(_place(context, lambda: bpy.ops.ps1.tower_add(preset='TOWN_SQUARE'), p, z, ang))
            elif kind == 'POSTS':
                made.append(_place(context, lambda: bpy.ops.ps1.shoulder_tower_add(preset='ARTISANS_POST'), p, z, ang))
            else:
                made.append(_place(context, lambda: bpy.ops.ps1.pedestal_add(), p, z, ang))
    elif kind == 'STONES':
        made.append(_place(context, lambda: bpy.ops.ps1.stone_cluster_add(), slot(0.5 * r, 2.4), z, ang))
    elif kind == 'GLIDE':
        ledge = _place(context, lambda: bpy.ops.ps1.platform_add(preset='GLIDE_LEDGE'), slot(0.5 * r, 3.0), z, ang)
        made += [ledge, *ledge.children]        # its towers are live pieces of their own, riding on it
    elif kind == 'HUT':
        made.append(_place(context, lambda: bpy.ops.ps1.tower_add(preset='HUT'), slot(0.5 * r, 2.4), z, ang))
    elif kind == 'PAGODA':
        lower = _place(context, lambda: bpy.ops.ps1.tower_add(preset='SUNNY_BELL'), c, z, ang)
        made.append(lower)
    elif kind == 'FOUNTAIN':
        made.append(_place(context, lambda: bpy.ops.ps1.fountain_add(), c, z, ang))
    elif kind == 'PILLAR':
        p = slot(0.35 * r, 2.2)

        def pillar():
            bpy.ops.ps1.tower_add(preset='CUSTOM', sides=8, radius=1.1, courses=5, course=1.0, band=0.5,
                                  roof='FLAT')
        made.append(_place(context, pillar, p, z, ang))
    return made


# ---------------------------------------------------------------------------
# Layout preview
# ---------------------------------------------------------------------------

PREVIEW = "PS1 Layout Preview"


def preview_object(scene):
    """This scene's layout preview plane (each scene has its own)."""
    return next((o for o in scene.objects if o.get('ps1_layout_preview')), None)


def _preview_name(scene, ob):
    """The name of this scene's preview image and material. A Full Copy scene's preview plane kept the name it
    was copied with, so repainting that image (and its material) repainted the first scene's preview too: a name
    another scene's preview uses is not this one's."""
    def taken(name):
        return any(o is not ob and o.get('ps1_layout_preview') and o.get('ps1_preview_image', PREVIEW) == name
                   for other in bpy.data.scenes if other != scene for o in other.objects)
    if ob is not None:
        name = ob.get('ps1_preview_image', PREVIEW)
    else:
        name = PREVIEW if not bpy.data.images.get(PREVIEW) else f"{PREVIEW} ({scene.name})"
    if taken(name):
        name, n = f"{PREVIEW} ({scene.name})", 1
        while taken(name):
            n += 1
            name = f"{PREVIEW} ({scene.name} {n})"
    return name


def hide_preview(context):
    pv = preview_object(context.scene)
    if pv is not None and pv.name in context.view_layer.objects:
        pv.hide_set(True)


def _class_colour(c, A):
    own = c.owner or ()
    if own and own[0] == 'area':
        return tuple(A[own[1]]['ob'].ps1_area.colour)[:3]
    nm = c.name.lower()
    if 'parapet' in nm or 'posts' in nm or 'walls' in nm:
        return (0.55, 0.32, 0.26)
    if c.kind == 'VOID':
        return (0.06, 0.06, 0.08) if c.drop > 0 or (own and own[0] != 'edge') else (0.0, 0.0, 0.0)
    if c.kind == 'WATER':
        return (0.25, 0.45, 0.78)
    if c.kind == 'RAMP':
        return (0.96, 0.6, 0.22)
    if c.kind == 'ROCK':
        k = sum(map(ord, c.name)) % 5
        return (0.42 + 0.04 * k, 0.42 + 0.04 * k, 0.44 + 0.04 * k)
    if own and own[0] == 'pass':
        return (0.86, 0.8, 0.62)
    return (0.33, 0.42, 0.3)


def _preview(op, context, lab, classes, A, stairs, lo, cell, z):
    ny, nx = lab.shape
    pal = np.array([_class_colour(c, A) for c in classes], dtype=np.float32)
    img = pal[lab]
    edge = np.zeros(lab.shape, dtype=bool)
    edge[:, 1:] |= lab[:, 1:] != lab[:, :-1]
    edge[1:, :] |= lab[1:, :] != lab[:-1, :]
    img[edge] *= 0.45
    for _nm, pos, _pc, _hk in stairs:
        i, j = int((pos[1] - lo[1]) / cell), int((pos[0] - lo[0]) / cell)
        r = max(1, int(1.2 * core().tile_size(context) / cell))
        img[max(0, i - r):i + r + 1, max(0, j - r):j + r + 1] = 1.0
    rgba = np.concatenate([img, np.ones((ny, nx, 1), np.float32)], 2)
    ob = preview_object(context.scene)
    im_name = _preview_name(context.scene, ob)
    im = bpy.data.images.get(im_name)
    if im is not None and tuple(im.size) != (nx, ny):
        bpy.data.images.remove(im)
        im = None
    if im is None:
        im = bpy.data.images.new(im_name, nx, ny, alpha=False)
    im.pixels.foreach_set(rgba.ravel())
    im.update()
    im.pack()
    x0, y0, x1, y1 = lo[0], lo[1], lo[0] + nx * cell, lo[1] + ny * cell
    me = bpy.data.meshes.new(PREVIEW)
    me.from_pydata([(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)], [], [(0, 1, 2, 3)])
    uv = me.uv_layers.new(name="UVMap")
    for lp, co in zip(me.loops, [(0, 0), (1, 0), (1, 1), (0, 1)]):
        uv.data[lp.index].uv = co
    mat = bpy.data.materials.get(im_name) or bpy.data.materials.new(im_name)
    contract.enable_nodes(mat)
    nt = mat.node_tree
    tex = next((n for n in nt.nodes if n.type == 'TEX_IMAGE'), None)
    if tex is None:
        tex = nt.nodes.new('ShaderNodeTexImage')
        bsdf = next((n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        if bsdf is not None:
            nt.links.new(tex.outputs['Color'], bsdf.inputs['Base Color'])
    tex.image = im
    tex.interpolation = 'Closest'
    nt.nodes.active = tex
    me.materials.append(mat)
    if ob is None:
        ob = bpy.data.objects.new(PREVIEW, me)
        P().plan_collection(context).objects.link(ob)
    else:
        old = ob.data
        ob.data = me
        if old.users == 0:
            bpy.data.meshes.remove(old)
    ob.hide_render = True
    ob.hide_select = True
    ob['ps1_layout_preview'] = True
    ob['ps1_preview_image'] = im.name
    if ob.name in context.view_layer.objects:
        ob.hide_set(False)
    op.report({'INFO'}, "Layout preview: areas in their colours, orange ramps, white stairs, grey rock, dark "
                        "drops, dark lines where walls stand. Solid view: Shading > Texture to see it")
    return {'FINISHED'}


# ---------------------------------------------------------------------------
# The build
# ---------------------------------------------------------------------------

def build(op, context):
    api = core()
    pl = P()
    api._to_object_mode(context)
    t = api.tile_size(context)
    ps = context.scene.ps1_plan
    spacing, course, step, rise = pl.GAMES[ps.game]
    wall_course = max(course, ps.wall_panel)
    route = pl.find_route(context)
    areas = pl.plan_areas(context)
    if len(areas) < 1:
        op.report({'ERROR'}, "No plan areas. Start Level Plan (or Add Area) first")
        return {'CANCELLED'}
    line = pl._route_polyline(route) if route is not None else None

    # --- areas
    A = []
    for ob in areas:
        loops = pl._curve_world_loops(ob)
        closed = [L for L in loops if L[2]]
        if not closed:
            op.report({'WARNING'}, f"'{ob.name}' isn't closed - skipped (Alt+C closes it)")
            continue
        xy, zs, _ = max(closed, key=lambda L: pl.loop_area(L[0]))
        h = sum(zs) / len(zs) / t
        h = round(h / step) * step if step > 0 else h
        s = ob.ps1_area
        enc = s.enclosure
        if enc == 'AUTO':
            enc = 'COURT' if s.style == 'BUILT' else 'VALLEY'
        if s.room == 'HALL':
            enc = 'COURT'
        elif s.room == 'CAVE':
            enc = 'VALLEY'
        A.append(dict(ob=ob, loop=xy, h=h, c=np.asarray(xy).mean(0), area=pl.loop_area(xy) / (t * t),
                      style=s.style, join=s.join, kind=s.kind, colour=tuple(s.colour), enclosure=enc,
                      room=s.room, room_h=s.room_height, props=s.dressing))
    if not A:
        return {'CANCELLED'}
    if line is None or len(line) < 2:
        A.sort(key=lambda a: (a['c'][0], a['c'][1]))
        line = np.asarray([a['c'] for a in A], float) if len(A) > 1 else None
    else:
        for a in A:
            a['s'] = pl._param_on(line, a['c'])
        A.sort(key=lambda a: a['s'])
    n = len(A)
    for a in A:
        a['tan'] = _tangent_at(line, a['c'])
    L0 = min(a['h'] for a in A)
    zmax = max(a['h'] for a in A)

    # --- joins
    J = []
    for i in range(n - 1):
        a, b = A[i], A[i + 1]
        kind = b['join']
        requested_kind = kind
        reasons = []
        if line is not None:
            path = pl._sub_line(line, pl._param_on(line, a['c']), pl._param_on(line, b['c']), 0.25 * t)
        else:
            path = np.stack([a['c'], b['c']])
        ina = G.points_in_poly(path, a['loop'])
        inb = G.points_in_poly(path, b['loop'])
        seg = np.linalg.norm(np.diff(path, axis=0), axis=1)
        gap_len = float(seg[(~ina[1:] & ~inb[1:])].sum()) / t
        target = 0.5 * (a['area'] + b['area']) / ps.gate_ratio
        w = min(max(target / max(gap_len, 1.0), ps.min_passage), ps.max_passage)
        same = abs(a['h'] - b['h']) < 1e-6
        into_cave = (a['room'] == 'CAVE' or b['room'] == 'CAVE')
        if into_cave and same and kind not in ('BRIDGE',):
            kind = 'TUNNEL'
            if requested_kind != 'TUNNEL':
                reasons.append('A level connection into a cave is built as a tunnel.')
        if kind == 'TUNNEL' and not same:
            op.report({'WARNING'}, f"{a['ob'].name} -> {b['ob'].name}: tunnels are level, and these areas differ "
                                   f"by {abs(a['h'] - b['h']):g} tiles; used stairs instead")
            kind = 'AUTO'
            reasons.append('The areas have different heights. Level tunnels need matching floor heights.')
        if kind == 'ARCH':
            w = max(w, 7.5)
        if kind == 'LEDGE':
            w = ps.ledge_width
        if kind == 'TUNNEL':
            w = ps.tunnel_width
        J.append(dict(i=i, kind=kind, requested_kind=requested_kind, reasons=reasons,
                      path=path, gap=path[~ina & ~inb], gap_len=gap_len, w=w,
                      lo=min(a['h'], b['h']), hi=max(a['h'], b['h'])))

    # --- the label map
    allpts = np.concatenate([np.asarray(a['loop']) for a in A] + [j['path'] for j in J])
    outer_margin = (ps.fill_margin + ps.surround_width + 2.0) * t
    lo = allpts.min(0) - outer_margin
    hi = allpts.max(0) + outer_margin
    cell = ps.resolution * t
    nx = int((hi[0] - lo[0]) / cell) + 1
    ny = int((hi[1] - lo[1]) / cell) + 1
    if nx * ny > 900_000:
        cell = math.sqrt((hi[0] - lo[0]) * (hi[1] - lo[1]) / 800_000)
        nx = int((hi[0] - lo[0]) / cell) + 1
        ny = int((hi[1] - lo[1]) / cell) + 1
        op.report({'WARNING'}, f"Big plan: tracing at {cell / t:.2f} tiles")
    xs = lo[0] + (np.arange(nx) + 0.5) * cell
    ys = lo[1] + (np.arange(ny) + 0.5) * cell
    GX, GY = np.meshgrid(xs, ys)
    Pt = np.stack([GX.ravel(), GY.ravel()], 1)
    N = len(Pt)

    classes = []

    def add_class(**kw):
        classes.append(PT.HClass(**kw))
        return len(classes) - 1
    rock_z = (zmax + ps.rock_above) * t
    c_outer = add_class(name="Edge", kind='VOID', drop=0.0, owner=('edge',))
    if ps.surround == 'CLIFF':
        c_sur = add_class(name="Floor below", kind='FLAT', z=(L0 - ps.drop) * t, owner=('surround',), light=0.95,
                          coarse=2.0)
    elif ps.surround == 'WATER':
        c_sur = add_class(name="Water", kind='WATER', z=(L0 - 1.0) * t, depth=1.0 * t, role='floor',
                          owner=('surround',), coarse=2.0)
    elif ps.surround == 'FIELD':
        c_sur = add_class(name="Field", kind='FLAT', z=(L0 - 0.5) * t, owner=('surround',), coarse=2.0)
    else:
        c_sur = add_class(name="Drop", kind='VOID', drop=ps.drop * t, owner=('surround',))
    c_rock = add_class(name="Rock", kind='ROCK', z=rock_z, peaks=ps.peaks * t, role='exterior', strata=0.18 * t,
                       rim_var=ps.rim_variation * t, rim_scale=7.0 * t, owner=('rock',), light=1.05, coarse=2.0)
    if ps.fill in ('ROCK', 'PEAKS'):
        c_fill = c_rock
    elif ps.fill == 'FLOOR':
        c_fill = add_class(name="Floor", kind='FLAT', z=(L0 - 0.5) * t, owner=('surround',))
    else:
        c_fill = c_sur

    # distance fields on a grid twice as coarse, then interpolated (distances are smooth)
    up = _Upsampler(lo, cell, nx, ny, 2)
    sd = np.full((n, N), np.inf)
    for k, a in enumerate(A):
        d = pl.sd_polygon(up.coarse, a['loop'])
        if a['style'] == 'NATURAL' and ps.wobble > 0:
            d = d + pl.smooth_noise(up.coarse, 3.0 * t, ps.seed * 31 + k) * ps.wobble * t
        sd[k] = up(d)
    near_k = sd.argmin(0)
    # where areas overlap, the smaller one wins: an area drawn inside another is a feature of it
    # (a temple top on a plateau, a sunken rink in a yard)
    inside_m = sd < 0
    if n > 1 and (inside_m.sum(0) > 1).any():
        size = np.asarray([a['area'] for a in A])[:, None]
        pick = np.where(inside_m, size, np.inf).argmin(0)
        multi = inside_m.sum(0) > 1
        near_k = np.where(multi, pick, near_k)
    near_d = sd[near_k, np.arange(N)]
    pdist = []
    for j in J:
        dj, side = _nearest_on_path(up.coarse, j['path'])
        pdist.append((up(dj), np.sign(up(side))))
    # the rock's rim follows the areas round it: a few tiles above whichever areas are near
    wsum = np.zeros(N)
    hsum = np.zeros(N)
    for k, a in enumerate(A):
        w = 1.0 / np.maximum(np.maximum(sd[k], 0.0) + 2.0 * t, 1e-6) ** 3
        wsum += w
        hsum += w * a['h'] * t
    rim = hsum / wsum + ps.rock_above * t
    for k, a in enumerate(A):
        if a['room'] == 'CAVE':
            # the rock over a cave must clear its vault
            need = (a['h'] + a['room_h'] + 2.5) * t
            close = sd[k] <= (ps.near + 4.0) * t
            rim[close] = np.maximum(rim[close], need)
    rim = rim.reshape(ny, nx)

    def rim_z(p, rim=rim):
        fx = (p[0] - lo[0]) / cell - 0.5
        fy = (p[1] - lo[1]) / cell - 0.5
        j0 = int(min(max(math.floor(fx), 0), nx - 2))
        i0 = int(min(max(math.floor(fy), 0), ny - 2))
        u = min(max(fx - j0, 0.0), 1.0)
        v = min(max(fy - i0, 0.0), 1.0)
        return float(rim[i0, j0] * (1 - u) * (1 - v) + rim[i0, j0 + 1] * u * (1 - v) +
                     rim[i0 + 1, j0] * (1 - u) * v + rim[i0 + 1, j0 + 1] * u * v)
    classes[c_rock].zfn = rim_z
    level_d = near_d.copy()
    for (dj, side), j in zip(pdist, J):
        level_d = np.minimum(level_d, dj - j['w'] * t / 2)

    n_base = len(classes)
    notes = set()

    def drop_cls():
        return {i for i, c in enumerate(classes) if c.kind == 'VOID' or
                (i == c_sur and ps.surround in ('CLIFF', 'NONE'))}

    def paint(force_ramp):
        del classes[n_base:]
        lab = np.full(N, c_outer, dtype=np.int32)
        # the fill takes everything inside the level's hull, plus a margin round it
        from . import kits
        hull = kits._hull([tuple(p) for p in allpts.tolist()])
        in_hull = G.points_in_poly(Pt, hull) if len(hull) >= 3 and ps.fill != 'PEAKS' else np.zeros(N, dtype=bool)
        hull_d = np.where(in_hull, np.minimum(level_d, 0.0), level_d)
        lab[hull_d <= (ps.fill_margin + ps.surround_width) * t] = c_sur
        lab[hull_d <= ps.fill_margin * t] = c_fill

        # enclosures
        ramparts = {}
        for k, a in enumerate(A):
            mine = (near_k == k) & (near_d > 0) & (near_d <= ps.near * t)
            enc = a['enclosure']
            if enc == 'COURT':
                wall = mine & (near_d <= ps.wall_thickness * t)
                rc = add_class(name=f"{a['ob'].name} walls", kind='FLAT', z=(a['h'] + ps.wall_height) * t,
                               role='paving', surface=(a['room'] != 'HALL'), owner=('wall', k), light=1.0)
                ramparts[k] = rc
                lab[wall] = rc
            elif enc == 'VALLEY':
                lab[mine] = c_rock
            elif enc in ('CLIFF_L', 'CLIFF_R', 'OPEN', 'MIXED'):
                if enc == 'OPEN':
                    lab[mine] = c_sur
                elif enc == 'MIXED':
                    ang = np.arctan2(Pt[:, 1] - a['c'][1], Pt[:, 0] - a['c'][0])
                    ph = np.random.default_rng((ps.seed * 17 + k) & 0xFFFFFFFF).uniform(0, math.tau, 3)
                    v = np.sin(2 * ang + ph[0]) + 0.6 * np.sin(3 * ang + ph[1]) + 0.4 * np.sin(5 * ang + ph[2])
                    rocky = v > -0.2
                    lab[mine & rocky] = c_rock
                    lab[mine & ~rocky] = c_sur
                else:
                    tan = a['tan']
                    cr = tan[0] * (Pt[:, 1] - a['c'][1]) - tan[1] * (Pt[:, 0] - a['c'][0])
                    left = cr > 0
                    rock_side = left if enc == 'CLIFF_L' else ~left
                    lab[mine & rock_side] = c_rock
                    lab[mine & ~rock_side] = c_sur

        # passages
        centroid = np.mean([a['c'] for a in A], axis=0)
        stairs, tunnels = [], []
        pass_cls = {}
        any_pass = np.zeros(N, dtype=bool)
        for j, (dj, side) in zip(J, pdist):
            if j['kind'] != 'TUNNEL':
                any_pass |= dj <= j['w'] * t / 2
        for jn, (j, (dj, side)) in enumerate(zip(J, pdist)):
            a, b = A[j['i']], A[j['i'] + 1]
            inside = dj <= j['w'] * t / 2
            name = f"{a['ob'].name} > {b['ob'].name}"
            if j['kind'] == 'TUNNEL':
                band = (dj <= (j['w'] / 2 + 2.0) * t) & (near_d > 0)
                tz = a['h'] * t
                # the rock over a tunnel must clear it: raise the rim along the tunnel, keep one rock class
                top = tz + (ps.tunnel_height + 2.0) * t
                rim_flat = rim.ravel()
                wide = dj <= (j['w'] / 2 + 5.0) * t
                rim_flat[wide] = np.maximum(rim_flat[wide], top)
                lab[band] = c_rock
                tunnels.append(PT.TunnelReq(name, j['path'], None, None, tz, j['w'] * t, ps.tunnel_height * t,
                                            across=3))
                tunnels[-1]._areas = (j['i'], j['i'] + 1)
                continue
            if j['gap_len'] < 0.75 and j['kind'] in ('AUTO', 'THROAT', 'RAMP', 'LEDGE', 'ARCH'):
                # the two areas touch: no passage - stairs cut straight into their shared wall. The last
                # build's panel says so: it named the join asked for (a Ramp, a Side Walk, an Arch Gate with no arch)
                j['touching'] = True
                asked = {'RAMP': 'ramp', 'LEDGE': 'side walk', 'ARCH': 'arch gate'}.get(j['kind'])
                reason = ('The two areas touch, so there is no passage between them: '
                          + ('stairs are cut straight into their shared wall' if j['hi'] > j['lo'] + 1e-9 else
                             'at the same height, they open straight into each other')
                          + (f', and no {asked} is built.' if asked else '.'))
                if reason not in j['reasons']:
                    j['reasons'].append(reason)
                if j['kind'] == 'ARCH':
                    notes.add(('WARNING', f"{name}: the two areas touch, so there is no passage for the arch gate; "
                                          "move them apart for one"))
                if j['hi'] > j['lo'] + 1e-9:
                    hi_k = j['i'] if a['h'] > b['h'] else j['i'] + 1
                    lo_k = j['i'] + 1 if hi_k == j['i'] else j['i']
                    walk = j['path'] if hi_k == j['i'] + 1 else j['path'][::-1]
                    inhi = G.points_in_poly(walk, A[hi_k]['loop'])
                    kk = int(np.argmax(inhi)) if inhi.any() else len(walk) - 1
                    stairs.append((name, tuple(walk[kk]), ('area', lo_k), hi_k))
                continue
            if j['kind'] == 'BRIDGE':
                pc = add_class(name=name + " chasm", kind='VOID', drop=ps.drop * t, owner=('pass', jn))
                lab[inside] = pc
                pass_cls[jn] = pc
                continue
            ramp = j['kind'] == 'RAMP' or (j['kind'] == 'LEDGE' and j['hi'] > j['lo'])
            if not ramp and j['kind'] in ('AUTO', 'THROAT', 'ARCH') and j['hi'] > j['lo'] + 1e-9:
                flight = math.ceil((j['hi'] - j['lo']) / rise - 1e-6) * 0.875
                if jn in force_ramp:
                    ramp = True
                    reason = 'The stairs could not fit the wall opening, so this connection uses a ramp.'
                    if reason not in j['reasons']:
                        j['reasons'].append(reason)
                elif j['gap_len'] < flight + 1.0:
                    ramp = True
                    reason = 'The passage is too short for the stair flight, so this connection uses a ramp.'
                    if reason not in j['reasons']:
                        j['reasons'].append(reason)
                    notes.add(('INFO', f"{name}: a {flight:.1f}-tile flight doesn't fit the {j['gap_len']:.1f}-tile "
                                       "passage, so it's a ramp"))
            j['is_ramp'] = ramp
            if ramp:
                path = j['path']
                s_all = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(path, axis=0).T))])
                ina = G.points_in_poly(path, a['loop'])
                inb = G.points_in_poly(path, b['loop'])
                s0 = s_all[np.nonzero(ina)[0].max()] if ina.any() else 0.0
                s1 = s_all[np.nonzero(inb)[0].min()] if inb.any() else s_all[-1]
                pc = add_class(name=name, kind='RAMP', role='paving' if j['kind'] == 'RAMP' else 'grass',
                               ramp=(path, float(s0), float(s1), a['h'] * t, b['h'] * t), owner=('pass', jn))
                run = max(s1 - s0, 1e-6) / t
                slope = math.degrees(math.atan2(j['hi'] - j['lo'], run))
                if slope > 40:
                    notes.add(('WARNING', f"{name}: the slope is {slope:.0f} degrees (Spyro's walkable banks are "
                                           "27-43). Move the areas apart or use stairs"))
            else:
                pc = add_class(name=name, kind='FLAT', z=j['lo'] * t, role='paving' if a['style'] == 'BUILT' or
                               b['style'] == 'BUILT' else 'grass', owner=('pass', jn))
            pass_cls[jn] = pc
            if j['kind'] == 'LEDGE':
                # a side walk: rock on the inside, the drop on the outside (away from the level's middle)
                mid = j['path'][len(j['path']) // 2]
                tanm = j['path'][min(len(j['path']) - 1, len(j['path']) // 2 + 2)] - j['path'][max(0, len(j['path']) // 2 - 2)]
                cr_c = tanm[0] * (centroid[1] - mid[1]) - tanm[1] * (centroid[0] - mid[0])
                inner = side == np.sign(cr_c) if cr_c != 0 else side > 0
                band = (dj > j['w'] * t / 2) & (dj <= (j['w'] / 2 + 3.0) * t)
                outer_band = (dj > j['w'] * t / 2) & (dj <= (j['w'] / 2 + ps.near) * t)
                lab[outer_band & ~inner & (near_d > 0) & ~any_pass] = c_sur
                lab[band & inner & (near_d > 0) & ~any_pass] = c_rock
            lab[inside & (near_d > 0)] = pc
            if not ramp and j['hi'] > j['lo'] + 1e-9:
                hi_k = j['i'] if a['h'] > b['h'] else j['i'] + 1
                walk = j['path'] if hi_k == j['i'] + 1 else j['path'][::-1]
                inhi = G.points_in_poly(walk, A[hi_k]['loop'])
                kk = int(np.argmax(inhi)) if inhi.any() else len(walk) - 1
                stairs.append((name, tuple(walk[kk]), pc, hi_k))

        # areas last: they win
        inside_any = near_d < 0
        area_cls = []
        for k, a in enumerate(A):
            ac = add_class(name=a['ob'].name, kind='FLAT', z=a['h'] * t,
                           role='paving' if a['style'] == 'BUILT' else 'grass', owner=('area', k),
                           light=1.1 if a['room'] == 'NONE' else 0.8)
            area_cls.append(ac)
        lab[inside_any] = np.asarray(area_cls, dtype=np.int32)[near_k[inside_any]]
        lab = lab.reshape(ny, nx)
        if ps.parapets:
            _parapets(lab, A, set(pass_cls.values()), area_cls, drop_cls(), classes, add_class, lo, cell, t, ps,
                      nx, ny)
        if ps.fill == 'PEAKS':
            _split_peaks(lab, classes, add_class, c_rock, rim_z, lo, cell, t, ps, nx, ny)
        # the outer ring of the map is always the edge
        lab[0, :] = lab[-1, :] = lab[:, 0] = lab[:, -1] = c_outer

        for tn in tunnels:
            ka, kb = tn._areas
            tn.a, tn.b = area_cls[ka], area_cls[kb]

        stair_reqs = [PT.StairReq(nm, pos, area_cls[pc[1]] if isinstance(pc, tuple) else pc, area_cls[hk],
                                  2.75 * t, rise * t, 0.875 * t, 3)
                      for nm, pos, pc, hk in stairs]
        return lab, stairs, tunnels, pass_cls, ramparts, area_cls, stair_reqs

    lab, stairs, tunnels, pass_cls, ramparts, area_cls, stair_reqs = paint(set())
    if getattr(op, 'preview', False):
        return _preview(op, context, lab, classes, A, stairs, lo, cell, (zmax + ps.rock_above + ps.peaks + 2.0) * t)
    hide_preview(context)

    # --- build collection; earlier builds hidden, never deleted
    build_no = 1 + max([int(c.get('ps1_plan_build', 0)) for c in pl.scene_builds(context)] + [0])
    coll = bpy.data.collections.new(f"PS1 Plan Build {build_no}")
    coll['ps1_plan_build'] = build_no
    coll['ps1_plan_layout'] = 'ROOMS'
    context.scene.collection.children.link(coll)
    for c in pl.scene_builds(context):
        if c.get('ps1_plan_build') and c is not coll:
            lc = pl._layer_coll(context.view_layer.layer_collection, c)
            if lc is not None:
                lc.hide_viewport = True
            c.hide_render = True

    made = []
    # dressing first: it is seated (cut) into the ground
    cutters = []
    cur0 = context.scene.cursor.location.copy()
    for k, a in enumerate(A):
        def sd_fn(p, k=k):
            return float(pl.sd_polygon(np.asarray([p], float), A[k]['loop'])[0])
        for o in dress(context, a, a['tan'], t, sd_fn):
            made.append(o)
            from . import ground_ops
            loops, base = ground_ops.cutter_loops(context, o, t)
            if loops:
                cutters.append(PT.Cutter(o.name, loops, base))
    arches = []
    for jn, j in enumerate(J):
        if j['kind'] == 'ARCH':
            arch = _arch(op, context, j, lab, lo, cell, pass_cls.get(jn), t)
            if arch is not None:
                arches.append(arch)
                from . import ground_ops
                loops, base = ground_ops.cutter_loops(context, arch, t)
                if loops:
                    cutters.append(PT.Cutter(arch.name, loops, base))
    context.scene.cursor.location = cur0

    try:
        res = PT.build(lab, lo[0], lo[1], cell, classes, spacing * t, t, wall_course * t, stairs=stair_reqs,
                       tunnels=tunnels, cutters=cutters, seed=ps.seed)
    except G.GroundError as exc:
        op.report({'ERROR'}, str(exc))
        return {'CANCELLED'}
    # stairs that couldn't be cut (the flight runs into a wall or past the passage's side): first try a
    # narrower flight (2 tiles instead of 2.75), then make those passages ramps and build again
    def stair_failures(res):
        out = set()
        for jn, j in enumerate(J):
            a, b = A[j['i']], A[j['i'] + 1]
            nm = f"{a['ob'].name} > {b['ob'].name}"
            if any(w.startswith(f"Stairs '{nm}'") for w in res.warnings):
                out.add(jn)
        return out
    failed = stair_failures(res)
    names = set()
    if failed:
        names = {f"{A[J[jn]['i']]['ob'].name} > {A[J[jn]['i'] + 1]['ob'].name}" for jn in failed}
        for r in stair_reqs:
            if r.name in names:
                r.width = 2.0 * t
        try:
            res2 = PT.build(lab, lo[0], lo[1], cell, classes, spacing * t, t, wall_course * t,
                            stairs=stair_reqs, tunnels=tunnels, cutters=cutters, seed=ps.seed)
        except G.GroundError:
            res2 = None
        if res2 is not None:
            still = stair_failures(res2)
            for jn in failed - still:
                reason = 'The stair flight was narrowed to 2 tiles to fit the passage.'
                if reason not in J[jn]['reasons']:
                    J[jn]['reasons'].append(reason)
                notes.add(('INFO', f"{A[J[jn]['i']]['ob'].name} > {A[J[jn]['i'] + 1]['ob'].name}: the stairs were "
                                   "narrowed to 2 tiles to fit the passage"))
            res, failed = res2, still
    if failed:
        lab, stairs, tunnels, pass_cls, ramparts, area_cls, stair_reqs = paint(failed)
        for r in stair_reqs:            # flights that fitted once narrowed stay narrow
            if r.name in names:
                r.width = 2.0 * t
        try:
            res = PT.build(lab, lo[0], lo[1], cell, classes, spacing * t, t, wall_course * t, stairs=stair_reqs,
                           tunnels=tunnels, cutters=cutters, seed=ps.seed)
        except G.GroundError as exc:
            op.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        for jn in failed:
            a, b = A[J[jn]['i']], A[J[jn]['i'] + 1]
            if J[jn].get('is_ramp'):
                op.report({'INFO'}, f"{a['ob'].name} > {b['ob'].name}: the stairs didn't fit the passage, so it's a ramp")
            else:
                reason = 'The stair opening could not be built. Move the areas apart or choose a different join.'
                J[jn]['reasons'].append(reason)
                op.report({'WARNING'}, f"{a['ob'].name} > {b['ob'].name}: {reason}")
    for lvl, msg in sorted(notes):
        op.report({lvl}, msg)
    for w in res.warnings[:12]:
        op.report({'WARNING'}, w)

    from . import ground_ops
    maker = ground_ops.PS1_OT_build_ground._make_object

    class _Shade:
        shade = True
    # vertices a hair apart: one vertex, no sliver; kept under half the trace grid
    near = min(getattr(ps, 'merge_close', 0.0), 0.5 * cell / t)
    if near > 0:
        PT.merge_close(res, near * t)
    if context.scene.ps1_settings.snap:
        ground_ops.drop_collapsing_faces(res, api.quantum(context), t)
    ground = maker(_Shade(), context, "Ground", res.verts, res.faces, res.light, res.roles, res.bands, res.uvs)
    contract.stamp(context, ground, op, [x['ob'] for x in A] + ([route] if route is not None else []),
                   roles=list(res.roles), previous=None)
    ground['ps1_plan_layout'] = 'ROOMS'
    # Capture the inputs actually used, before the live guides/settings can change.
    # This is an audit record; it does not replace the editable guide workflow.
    settings = {}
    for prop in ps.bl_rna.properties:
        if prop.identifier != 'rna_type':
            value = getattr(ps, prop.identifier)
            settings[prop.identifier] = list(value) if getattr(prop, 'is_array', False) else value
    snapshot = {
        'schema': 'ps1-plan-build/1.0',
        'addon_version': '.'.join(map(str, api.VERSION)),
        'blender_version': bpy.app.version_string,
        'origin': 'authored_generation',
        'tile_scene_units': t, 'raw_per_unit': api.raw_scale(context), 'axes': 'Z_UP',
        'settings': settings,
        'profile_spacing_course_step_rise_tiles': [spacing, course, step, rise],
        'resolved_spacing_course_step_rise_tiles': [spacing, wall_course, step, rise],
        'route_xy_scene_units': line.tolist() if line is not None else [],
        'areas': [{
            'source_name': a['ob'].name, 'loop_xy_scene_units': [list(p) for p in a['loop']],
            'height_tiles': a['h'], 'kind': a['kind'], 'style': a['style'],
            'colour': list(a['colour']), 'requested_join': a['join'],
            'enclosure': a['enclosure'], 'room': a['room'],
            'room_height_tiles': a['room_h'], 'dressing': a['props'],
        } for a in A],
        'joins': [{
            'from': A[j['i']]['ob'].name, 'to': A[j['i'] + 1]['ob'].name,
            'requested_kind': j['requested_kind'],
            'reasons': list(j['reasons']),
            # two areas that touch: stairs into their shared wall, or nothing at all (an opening)
            'resolved_kind': (('STAIRS' if j['hi'] > j['lo'] + 1e-9 else 'OPEN') if j.get('touching') else
                              'RAMP' if j.get('is_ramp') and j['kind'] in ('AUTO', 'THROAT', 'ARCH') else j['kind']),
            'surface': 'RAMP' if j.get('is_ramp') else ('STAIRS' if j['hi'] > j['lo'] and (
                j['kind'] in ('AUTO', 'THROAT', 'ARCH') or j.get('touching')) and k not in failed else 'LEVEL'),
            'sloped_surface': j.get('is_ramp', False),
            'stairs_fell_back_to_ramp': bool(j.get('is_ramp') and j['kind'] in ('AUTO', 'THROAT', 'ARCH')),
            'width_tiles': j['w'], 'path_xy_scene_units': j['path'].tolist(),
        } for k, j in enumerate(J)],
        'partition_warnings': list(res.warnings),
        'limits': ['Audit snapshot, not a standalone replay format',
                   'Controller traversal and collision clearance are untested'],
    }
    ground['ps1_plan_snapshot'] = json.dumps(snapshot, sort_keys=True, separators=(',', ':'))
    coll['ps1_plan_snapshot'] = ground['ps1_plan_snapshot']
    made.append(ground)
    if res.water_faces:
        water = maker(_Shade(), context, "Ground_Water", res.water_verts, res.water_faces,
                      [1.0] * len(res.water_verts), ['water'] * len(res.water_faces))
        contract.set_roles(context, water, ['water'] * len(water.data.polygons))
        contract.link_water(ground, water)
        made.append(water)

    # --- rooms: hall roofs and cave vaults
    comps_by_cls = {}
    for cp in res.comps:
        comps_by_cls.setdefault(cp['cls'], []).append(cp)
    for k, a in enumerate(A):
        if a['room'] == 'HALL':
            mask = ((lab == area_cls[k]) | (lab == ramparts.get(k, -99)))
            # doorways: passage cells inside the wall ring are roofed too
            sdk = sd[k].reshape(ny, nx)
            ring = sdk <= (ps.wall_thickness + 0.05) * t
            for pc in pass_cls.values():
                mask |= (lab == pc) & ring
            mask &= sdk <= (ps.wall_thickness + 0.3) * t
            outline = _grid_loop(mask, lo, cell, t, a['style'] == 'BUILT')
            if outline is None:
                continue
            outline = G.offset_loop(outline, -0.3 * t)                  # an eave overhang
            v, f, r, l = _slab_mesh(outline, (a['h'] + ps.wall_height) * t, 1.5 * t, t, spacing * t * 1.5)
            made.append(_mesh_object(context, f"{a['ob'].name}_Roof", v, f, r, l, (0.86, 0.62, 0.5)))
        elif a['room'] == 'CAVE':
            for cp in comps_by_cls.get(area_cls[k], []):
                if not cp['outers']:
                    continue
                outer = max(cp['outers'], key=G.signed_area)
                rock_ids = {i for i, c in enumerate(classes) if c.kind == 'ROCK'}

                def open_fn(mid, d, lab=lab):
                    L = math.hypot(*d) or 1.0
                    q = (mid[0] + d[1] / L * 0.75 * t, mid[1] - d[0] / L * 0.75 * t)   # just outside (CCW loop)
                    jx = int((q[0] - lo[0]) / cell)
                    iy = int((q[1] - lo[1]) / cell)
                    if not (0 <= iy < ny and 0 <= jx < nx):
                        return False
                    return int(lab[iy, jx]) not in rock_ids and int(lab[iy, jx]) != area_cls[k]

                def lid_fn(p, lab=lab):
                    jx = min(max(int((p[0] - lo[0]) / cell), 0), nx - 1)
                    iy = min(max(int((p[1] - lo[1]) / cell), 0), ny - 1)
                    c = classes[int(lab[iy, jx])]
                    return PT._class_z(c if c.kind == 'ROCK' else classes[c_rock], p)
                v, f, r, l = _lid_vault(outer, cp['holes'], a['h'] * t, a['room_h'] * t, lid_fn, open_fn, t,
                                        spacing * t * 1.5)
                made.append(_mesh_object(context, f"{a['ob'].name}_Vault", v, f, r, l, (0.8, 0.78, 0.86)))

    # --- bridges (live curves) and arches
    for j in J:
        if j['kind'] == 'BRIDGE':
            o = op._link_across(context, j, A[j['i']], A[j['i'] + 1], t)
            if o is not None:
                made.append(o)
    made += arches

    for o in made:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        coll.objects.link(o)

    if ps.backdrop:
        api._activate(context, ground)
        try:
            from .planner import BACKDROP_SPACING
            r = bpy.ops.ps1.mountains_around(style='BACKDROP', margin=ps.backdrop_margin, height=ps.backdrop_height,
                                             point_spacing=BACKDROP_SPACING)
            bd = context.active_object
            if 'FINISHED' in r and bd is not ground:
                for c in list(bd.users_collection):
                    c.objects.unlink(bd)
                coll.objects.link(bd)
        except RuntimeError as exc:
            op.report({'WARNING'}, "Backdrop: " + str(exc).replace("Error: ", ""))
    api._activate(context, ground)
    info = (f"Rooms & Walls: {n} areas, {res.stats['stairs']} stair flight(s), {res.stats['tunnels']} tunnel(s), "
            f"{len(res.comps)} faces traced; ground {len(ground.data.polygons)} faces")
    coll['ps1_plan_summary'] = info
    op.report({'INFO'}, info)
    return {'FINISHED'}


def _arch(op, context, j, lab, lo, cell, pc, t):
    """Seat the doorway arch on the passage where its whole footprint is passage."""
    if pc is None:
        return None
    ny, nx = lab.shape
    ring = [(3.8 * t * math.cos(a), 3.8 * t * math.sin(a)) for a in [math.tau * k / 16 for k in range(16)]]
    path = j['path']

    def cls_at(p):
        jx = int((p[0] - lo[0]) / cell)
        iy = int((p[1] - lo[1]) / cell)
        if 0 <= iy < ny and 0 <= jx < nx:
            return lab[iy, jx]
        return -1
    ok = [k for k, p in enumerate(path) if cls_at(p) == pc and
          all(cls_at((p[0] + dx, p[1] + dy)) != -1 for dx, dy in ring)]
    if not ok:
        op.report({'WARNING'}, "Arch join: no flat stretch of passage for the arch")
        return None
    # the middle of the longest run of passage
    k = ok[len(ok) // 2]
    p = path[k]
    d = path[min(k + 1, len(path) - 1)] - path[max(k - 1, 0)]
    ang = math.atan2(d[1], d[0]) - math.pi / 2
    context.scene.cursor.location = (p[0], p[1], j['lo'] * t)
    bpy.ops.ps1.arch_arcade_add(preset='DOORWAY')     # a live Arch Arcade gate (Terrace Village)
    arch = context.active_object
    M = arch.matrix_world.copy()
    arch.matrix_world = Matrix.Translation(M.translation) @ Matrix.Rotation(ang, 4, 'Z') @ M.to_3x3().to_4x4()
    arch.ps1_seat_base = True
    return arch



def _dilate(mask, r):
    out = mask.copy()
    for _ in range(r):
        m = out.copy()
        m[1:, :] |= out[:-1, :]
        m[:-1, :] |= out[1:, :]
        m[:, 1:] |= out[:, :-1]
        m[:, :-1] |= out[:, 1:]
        out = m
    return out


def _poisson(cands, spacing, rng, limit=400):
    """Pick points from cands (N, 2) at least `spacing` apart, in a random order."""
    order = rng.permutation(len(cands))
    picked = []
    for i in order:
        p = cands[i]
        if all((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 >= spacing * spacing for q in picked):
            picked.append(p)
            if len(picked) >= limit:
                break
    return picked


def _parapets(lab, A, pass_ids, area_cls, drops, classes, add_class, lo, cell, t, ps, nx, ny):
    """Low walls round the edges of areas where the ground drops away, with posts along them, and a gap
    wherever the route comes in or goes out (Colossus has these everywhere)."""
    drop = np.isin(lab, list(drops))
    r = max(1, int(round(ps.parapet_thickness * t / cell)))
    near_drop = _dilate(drop, r)
    xs = lo[0] + (np.arange(nx) + 0.5) * cell
    ys = lo[1] + (np.arange(ny) + 0.5) * cell
    GX, GY = np.meshgrid(xs, ys)
    # a gap wherever a passage (or a bridge's chasm) meets the area
    gap = _dilate(np.isin(lab, list(pass_ids)), r + int(round(1.0 * t / cell)))
    rng = np.random.default_rng((ps.seed + 7) & 0xFFFFFFFF)
    for k, a in enumerate(A):
        if a['room'] != 'NONE':
            continue
        ring = (lab == area_cls[k]) & near_drop & ~gap
        if ring.sum() < 8:
            continue
        pc = add_class(name=f"{a['ob'].name} parapet", kind='FLAT', z=(a['h'] + ps.parapet_height) * t,
                       role='paving', owner=('wall', k), light=1.0)
        lab[ring] = pc
        if ps.post_spacing > 0:
            I, Jx = np.nonzero(ring)
            cands = np.stack([xs[Jx], ys[I]], 1)
            posts = _poisson(cands, ps.post_spacing * t, rng)
            if posts:
                po = add_class(name=f"{a['ob'].name} posts", kind='FLAT',
                               z=(a['h'] + ps.parapet_height + 0.75) * t, role='paving', owner=('wall', k),
                               light=1.05)
                for q in posts:
                    blob = ((GX - q[0]) ** 2 + (GY - q[1]) ** 2 <= (0.6 * t) ** 2) & \
                        ((lab == pc) | (lab == area_cls[k]) & _dilate(ring, 2))
                    lab[blob] = po


def _split_peaks(lab, classes, add_class, c_rock, rim_z, lo, cell, t, ps, nx, ny):
    """Break the rock into separate lathed lumps: each gets its own rim (a little higher or lower than its
    neighbours) and a cone up to its own peak - Colossus's snow-capped rocks."""
    rock = lab == c_rock
    if not rock.any():
        return
    I, Jx = np.nonzero(rock)
    xs = lo[0] + (Jx + 0.5) * cell
    ys = lo[1] + (I + 0.5) * cell
    cands = np.stack([xs, ys], 1)
    rng = np.random.default_rng((ps.seed + 11) & 0xFFFFFFFF)
    # peaks sit away from the rock's edge where they can
    centres = _poisson(cands[rng.permutation(len(cands))[:20000]], ps.peak_spacing * t, rng)
    if not centres:
        return
    C = np.asarray(centres)
    best = np.full(len(cands), np.inf)
    own = np.zeros(len(cands), dtype=int)
    for i, c in enumerate(C):
        d = (cands[:, 0] - c[0]) ** 2 + (cands[:, 1] - c[1]) ** 2
        better = d < best
        best[better] = d[better]
        own[better] = i
    base = classes[c_rock]
    ids = []
    for i, c in enumerate(C):
        off = float(rng.uniform(-0.5, 1.5)) * t
        h = ps.peaks * float(rng.uniform(0.6, 1.3)) * t
        # the peak sits at the middle of its cell, not on the sample point
        mine = own == i
        cx, cy = cands[mine, 0].mean(), cands[mine, 1].mean()
        ids.append(add_class(name=f"Peak {i + 1}", kind='ROCK', z=base.z, role=base.role, wall_role=base.wall_role,
                             strata=base.strata, rim_var=0.0, owner=base.owner, light=base.light, coarse=1.5,
                             zfn=(lambda p, off=off: rim_z(p) + off), apex=(float(cx), float(cy)), apex_h=h))
    lab[I, Jx] = np.asarray(ids, dtype=np.int32)[own]
