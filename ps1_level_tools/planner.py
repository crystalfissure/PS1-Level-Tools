# SPDX-License-Identifier: GPL-3.0-or-later
"""Levels, not placements.

Route & Areas planner
---------------------
Draw ONE route through the level and place AREAS along it (Arrival, Connector, Plateau,
Breather, Challenge, Finale). Each area is a closed guide curve you can reshape; its height is
where it sits in Z; it carries a style (natural / built), a colour, and how it JOINS the area
before it (automatic stairs, a throat, an arch gate, a bridge or a tunnel).

Build Plan turns that into Build Ground inputs and (optionally) builds the ground:

* The areas and the passages between them become TERRACE BANDS: for every area height, one
  region that holds every area at least that high, plus the passages at that height, grown by a
  ring for each band below. So bands always nest (Build Ground never sees crossing curves), a
  high area rises out of rings of lower ground, and a passage runs at the lower of the two
  heights it joins.
* Passage width follows the corpus gate rule: the passage's walkable area is about 1/9 of the
  areas it joins (Spyro 1: median section/gate ratio 9.1, 28 of 30 levels between 5 and 12),
  clamped so stairs still fit.
* A stair marker goes wherever the route climbs from one band to the next.
* Arch joins get a doorway arch seated across the passage; bridge and tunnel joins leave a gap
  and lay a live bridge / cave curve across it.
* The level sits in a SURROUND: water with a shore, a cliff drop to a floor far below, or a
  field.
* Ground uses the shared Atlas Material when one is chosen. Its surface roles select
  starting atlas tiles; the guide colours remain useful in the layout preview.

Also here: Ledge Stack (overlapping ledges stepping up - Spyro separates surfaces vertically)
and the Backdrop Hills button (Mountains around Area with the Backdrop Hills look, 5 tiles out).
"""
import json
import math
import re

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, PointerProperty
from mathutils import Matrix, Vector

from . import contract
from . import ground as G
from . import rooms as _rooms
from .package import core


PLAN_COLLECTION = "PS1 Level Plan"
# The backdrop round a built level (Plan Build's Backdrop, the panel's Backdrop Hills button): Mountains around Area,
# Backdrop Hills, this far out and with guide points this far apart (what the retired Backdrop Ring used)
BACKDROP_MARGIN = 5.0
BACKDROP_SPACING = 4.0

AREA_KINDS = [
    ('ARRIVAL', "Arrival", "The establishing space: legible, fairly flat, one clear exit"),
    ('CONNECTOR', "Connector", "A short, narrow link - a passage, not a destination"),
    ('PLATEAU', "Plateau", "A dense, built-up space where the player spends time"),
    ('BREATHER', "Breather", "A big, low, open space between dense ones"),
    ('CHALLENGE', "Challenge", "The high point: ledges, platforms, the hardest traversal"),
    ('FINALE', "Finale", "The end: small, calmer, a reward"),
    ('CUSTOM', "Custom", "Anything else"),
]
KIND_DEFAULTS = {
    #            radius height style      shape                              colour
    'ARRIVAL': (7.0, 0.0, 'NATURAL', 'terrace_village_lobed_terrace', (0.46, 0.72, 0.36)),
    'CONNECTOR': (4.0, 0.0, 'NATURAL', 'oval', (0.90, 0.80, 0.30)),
    'PLATEAU': (7.0, 1.0, 'BUILT', 'town_square_octagon_court', (0.86, 0.62, 0.42)),
    'BREATHER': (8.5, 0.0, 'NATURAL', 'alpine_ridge_big_meadow', (0.40, 0.66, 0.60)),
    'CHALLENGE': (6.0, 2.0, 'NATURAL', 'glimmer_star_island', (0.58, 0.52, 0.80)),
    'FINALE': (5.0, 2.0, 'BUILT', 'dark_hollow_round_court', (0.84, 0.46, 0.50)),
    'CUSTOM': (5.0, 0.0, 'NATURAL', 'blob', (0.70, 0.70, 0.70)),
}
JOINS = [
    ('AUTO', "Auto", "Stairs where the heights differ, otherwise a plain passage"),
    ('THROAT', "Passage", "A narrowing passage (stairs are still added where heights differ)"),
    ('ARCH', "Arch Gate", "A passage with a doorway arch across it"),
    ('BRIDGE', "Bridge", "No ground between: a live bridge curve crosses the gap"),
    ('TUNNEL', "Tunnel", "No ground between: a live cave curve joins the two areas. Rooms & Walls: a level "
                         "tunnel through the rock (the two areas must be at the same height)"),
    ('RAMP', "Ramp", "Rooms & Walls: a sloped passage instead of stairs (keep it under about 40 degrees)"),
    ('LEDGE', "Side Walk", "Rooms & Walls: a narrow path along a cliff - rock on the inside, a drop on the "
                           "outside. Slopes if the heights differ"),
]
GAMES = {
    # spacing, wall course, level step, stair rise  (tiles; measured per game, never pooled)
    'S1': (1.0, 1.0, 0.5, 0.5),
    'S2': (0.9, 0.75, 0.25, 0.5),
    'S3': (0.86, 0.5, 0.25, 0.25),
}


def _area_colour_update(self, context):
    ob = self.id_data
    if isinstance(ob, bpy.types.Object):
        ob.color = (*self.colour, 1.0)


class PS1_AreaSettings(bpy.types.PropertyGroup):
    kind: EnumProperty(name="Kind", items=AREA_KINDS, default='CUSTOM')
    style: EnumProperty(name="Style", items=[
        ('NATURAL', "Natural", "Organic outline; Natural Wobble controls variation. Rooms & Walls keeps walls upright"),
        ('BUILT', "Built", "Crisp outline, upright walls")], default='NATURAL')
    join: EnumProperty(name="Joined By", items=JOINS, default='AUTO',
                       description="How this area connects to the area before it on the route")
    colour: FloatVectorProperty(name="Colour", subtype='COLOR', size=3, min=0, max=1, default=(0.7, 0.7, 0.7),
                                update=_area_colour_update)
    # Rooms & Walls layout (2.3)
    enclosure: EnumProperty(name="Enclosure", items=_rooms.ENCLOSURES, default='AUTO',
                            description="What surrounds the area (Rooms & Walls layout)")
    room: EnumProperty(name="Room", items=_rooms.ROOMS, default='NONE',
                       description="Roof the area over (Rooms & Walls layout)")
    room_height: FloatProperty(name="Ceiling (tiles)", default=4.0, min=2.0, max=30.0,
                               description="Cave rooms: how high the vault starts above the floor")
    dressing: EnumProperty(name="Dressing", items=_rooms.DRESSING, default='NONE',
                           description="Kit pieces placed in the area and seated into the ground (Rooms & Walls)")


class PS1_PlanSettings(bpy.types.PropertyGroup):
    layout: EnumProperty(name="Layout", items=[
        ('ROOMS', "Rooms & Walls", "Each area at its own height; every drop is one coursed wall. The space between "
                                   "areas is rock, floor or a drop; areas get enclosures, rooms and connector pieces"),
        ('BANDS', "Terrace Bands (2.2)", "The 2.2 layout: one nested region per height, so high areas stand on "
                                         "rings of lower ground")], default='ROOMS')
    fill: EnumProperty(name="Between Areas", items=[
        ('ROCK', "Rock", "A carved mountain: unreachable rock with peaks fills the space between areas and "
                         "blocks the sightlines between them"),
        ('PEAKS', "Peaks", "Separate rocks, each with a straight skirt and a cone up to its own peak - "
                           "Colossus's snow-capped rocks round an open plateau"),
        ('FLOOR', "Floor", "Open ground half a tile below the lowest area"),
        ('DROP', "Drop", "Nothing: areas and passages stand over the surround")], default='ROCK')
    rock_above: FloatProperty(name="Rock Above Areas (tiles)", default=2.0, min=0.5, max=50.0,
                              description="The rock's rim sits this far above the areas next to it (it follows their heights)")
    peaks: FloatProperty(name="Peaks (tiles)", default=3.0, min=0.0, max=50.0,
                         description="How far the rock rises inside its rim")
    rim_variation: FloatProperty(name="Rim Variation (tiles)", default=2.5, min=0.0, max=50.0,
                                 description="The rock's rim rises and falls by up to this much, so the cliff tops "
                                             "make a skyline instead of one level edge")
    fill_margin: FloatProperty(name="Rock Margin (tiles)", default=6.0, min=1.0, max=100.0,
                               description="How far the fill reaches past the outermost areas")
    surround_width: FloatProperty(name="Surround Width (tiles)", default=8.0, min=1.0, max=100.0)
    drop: FloatProperty(name="Drop (tiles)", default=4.0, min=0.5, max=100.0,
                        description="How deep the drops go: the Cliff Drop floor, chasm depth, and the Floating cliffs below the lowest area")
    near: FloatProperty(name="Enclosure Reach (tiles)", default=5.0, min=1.0, max=50.0,
                        description="How far round each area its enclosure (rock, drop) reaches")
    peak_spacing: FloatProperty(name="Peak Spacing (tiles)", default=7.0, min=2.0, max=50.0,
                                description="Peaks mode: roughly how far apart the separate rocks' peaks are")
    parapets: BoolProperty(name="Parapets", default=False,
                           description="A low wall with posts along area edges where the ground drops away (not "
                                       "where the route comes in). Colossus has these round every drop")
    parapet_height: FloatProperty(name="Parapet Height (tiles)", default=0.75, min=0.25, max=5.0)
    parapet_thickness: FloatProperty(name="Parapet Thickness (tiles)", default=0.75, min=0.25, max=3.0)
    post_spacing: FloatProperty(name="Post Spacing (tiles)", default=6.0, min=0.0, max=50.0,
                                description="Posts along the parapet this far apart (0 = no posts)")
    wall_panel: FloatProperty(name="Wall Panel Target (tiles)", default=2.0, min=0.0, max=20.0,
                              description="Approximate vertical panel spacing in Rooms & Walls. "
                                          "Panels may be taller locally to follow the shape. "
                                          "0, or a value below the game's wall course, uses that course. "
                                          "This is a simplification control, not a traversal limit")
    wall_height: FloatProperty(name="Court Wall Height (tiles)", default=2.0, min=0.5, max=20.0)
    wall_thickness: FloatProperty(name="Court Wall Thickness (tiles)", default=1.0, min=0.5, max=5.0)
    ledge_width: FloatProperty(name="Side Walk Width (tiles)", default=3.0, min=1.5, max=10.0)
    tunnel_width: FloatProperty(name="Tunnel Width (tiles)", default=3.0, min=2.0, max=10.0)
    tunnel_height: FloatProperty(name="Tunnel Height (tiles)", default=2.5, min=1.5, max=10.0)
    backdrop_height: FloatProperty(name="Backdrop Height (tiles)", default=5.0, min=0.5, max=200.0)
    backdrop_margin: FloatProperty(name="Backdrop Distance (tiles)", default=5.0, min=0.5, max=200.0)
    game: EnumProperty(name="Game Scale", items=[
        ('S1', "Spyro 1", "Spacing 1, wall course 1, level step 0.5, stair rise 0.5 (tiles)"),
        ('S2', "Spyro 2", "Spacing 0.9, course 0.75, step 0.25, rise 0.5 (measured on Glimmer)"),
        ('S3', "Spyro 3", "Spacing 0.86, course 0.5, step 0.25, rise 0.25 (measured on Sunny Villa)")],
        default='S1')
    surround: EnumProperty(name="Surround", items=[
        ('WATER', "Water", "The level is an island: a moat of water, then a shore"),
        ('CLIFF', "Cliff Drop", "The level ends in cliffs dropping to a floor 4 tiles down"),
        ('FIELD', "Field", "The level sits half a tile above a surrounding field"),
        ('FLOAT', "Floating", "Rooms & Walls: the level floats over nothing - its edges hang down as cliffs "
                              "Drop tiles deep, open underneath (Colossus). Terrace Bands treat it as None"),
        ('NONE', "None", "Just the bands (add your own base region)")], default='WATER')
    rings: EnumProperty(name="Height Changes", items=[
        ('CLIFFS', "Cliffs + Landings", "A raised area drops in a cliff; the route climbs it on stepped landings "
                                          "and stairs. Reads as separate places"),
        ('TERRACES', "Terraces", "A raised area is ringed by walkable terraces all the way round (Terrace Village's "
                                 "arrival court). Use sparingly: concentric rings everywhere read as a wedding cake")],
        default='CLIFFS')
    ring: FloatProperty(name="Terrace Ring (tiles)", default=1.5, min=0.5, max=20.0,
                        description="Width of the lower ground left around a higher area (at least a stair "
                                    "flight's length is always kept)")
    gate_ratio: FloatProperty(name="Area : Passage", default=9.1, min=2.0, max=40.0,
                              description="Area of the joined areas per unit of passage area. Spyro 1 median 9.1")
    min_passage: FloatProperty(name="Min Passage (tiles)", default=4.0, min=1.0, max=50.0,
                               description="Keep at least a stair flight (2.75) plus a tile of margin")
    max_passage: FloatProperty(name="Max Passage (tiles)", default=6.0, min=1.0, max=50.0)
    wobble: FloatProperty(name="Natural Wobble (tiles)", default=0.35, min=0.0, max=5.0,
                          description="Low-frequency push in and out of natural outlines")
    resolution: FloatProperty(name="Resolution (tiles)", default=0.25, min=0.05, max=2.0,
                              description="Grid used to trace the band outlines. Smaller = slower but finer")
    merge_close: FloatProperty(name="Merge Close (tiles)", default=0.11, min=0.0, max=0.25,
                               description="Vertices of the built ground closer than this become one, so a corner a "
                                           "hair from its neighbour leaves no sliver or short step. 0.11 tiles is "
                                           "0.23 m at the game's tile; held under half the Resolution; 0 keeps every "
                                           "vertex")
    build_ground: BoolProperty(name="Build Ground Now", default=True)
    colour_areas: BoolProperty(name="Colour Ground by Area", default=False, options={'HIDDEN'})
    backdrop: BoolProperty(name="Backdrop Hills", default=False,
                           description="Ring the level with low hills after building")
    seed: IntProperty(name="Seed", default=0)


# ---------------------------------------------------------------------------
# Geometry helpers (numpy)
# ---------------------------------------------------------------------------

def _seg_dist(P, A, B):
    """Distance from points P (N,2) to their nearest segment A->B (M,2) each: shape (N,).

    x and y in arrays of their own, not (N, 16, 2) arrays summed over their last axis, and one square root of
    the least squared distance (a square root is rounded correctly and never decreases, so it is the least of the
    square roots): the same distances, three times as fast (three quarters of a Build Plan of terrace bands)."""
    P, A, B = np.asarray(P), np.asarray(A), np.asarray(B)
    if not (P.ndim == A.ndim == B.ndim == 2 and P.shape[1] == A.shape[1] == B.shape[1] == 2
            and P.dtype == A.dtype == B.dtype == np.float64):
        return _seg_dist_nd(P, A, B)
    best = np.full(len(P), np.inf)
    px, py = P[:, 0:1], P[:, 1:2]
    for s in range(0, len(A), 16):
        ax, ay = A[s:s + 16, 0], A[s:s + 16, 1]
        abx, aby = B[s:s + 16, 0] - ax, B[s:s + 16, 1] - ay
        L2 = np.maximum(abx ** 2 + aby ** 2, 1e-18)
        tt = np.clip(((px - ax) * abx + (py - ay) * aby) / L2, 0.0, 1.0)
        ex = px - (ax + abx * tt)
        ey = py - (ay + aby * tt)
        np.minimum(best, (ex ** 2 + ey ** 2).min(1), out=best)
    return np.sqrt(best)


def _seg_dist_nd(P, A, B):
    """_seg_dist for points of any (matching) size, a whole (N, 16, size) block at a time."""
    out = np.full(len(P), np.inf)
    for s in range(0, len(A), 16):
        a = A[s:s + 16][None, :, :]
        b = B[s:s + 16][None, :, :]
        ab = b - a
        L2 = np.maximum((ab ** 2).sum(-1), 1e-18)
        tt = np.clip(((P[:, None, :] - a) * ab).sum(-1) / L2, 0.0, 1.0)
        d = np.sqrt(((P[:, None, :] - (a + ab * tt[..., None])) ** 2).sum(-1))
        out = np.minimum(out, d.min(1))
    return out


def sd_polygon(P, loop):
    L = np.asarray(loop, float)
    d = _seg_dist(P, L, np.roll(L, -1, axis=0))
    inside = G.points_in_poly(P, loop)
    return np.where(inside, -d, d)


def d_polyline(P, line):
    L = np.asarray(line, float)
    if len(L) < 2:
        return np.linalg.norm(P - L[0], axis=1)
    return _seg_dist(P, L[:-1], L[1:])


def smooth_noise(P, scale, seed):
    rng = np.random.default_rng((seed) & 0xFFFFFFFF)
    v = np.zeros(len(P))
    for k in range(4):
        ang = rng.uniform(0, math.tau)
        lam = scale * (0.6 + 0.8 * rng.random())
        d = np.array([math.cos(ang), math.sin(ang)])
        v += np.sin(P @ d / lam + rng.uniform(0, math.tau)) / (k + 1.5)
    return v / 1.4


def marching_squares(F, x0, y0, cell):
    """Closed iso-0 loops of F (ny, nx) - negative = inside. F must be padded with positive
    values around its border. Returns [ [(x, y), ...], ... ]."""
    ny, nx = F.shape

    def key_pt(k):
        kind, i, j = k
        if kind == 'h':      # between (i, j) and (i, j + 1)
            a, b = F[i, j], F[i, j + 1]
            f = a / (a - b) if a != b else 0.5
            return (x0 + (j + f) * cell, y0 + i * cell)
        a, b = F[i, j], F[i + 1, j]
        f = a / (a - b) if a != b else 0.5
        return (x0 + j * cell, y0 + (i + f) * cell)

    inside = F < 0
    nbr = {}

    def link(p, q):
        nbr.setdefault(p, []).append(q)
        nbr.setdefault(q, []).append(p)
    c = (inside[:-1, :-1].astype(np.int8) * 1 + inside[:-1, 1:].astype(np.int8) * 2
         + inside[1:, 1:].astype(np.int8) * 4 + inside[1:, :-1].astype(np.int8) * 8)
    I, J = np.nonzero((c > 0) & (c < 15))
    for i, j in zip(I.tolist(), J.tolist()):
        code = int(c[i, j])
        b = ('h', i, j)          # bottom edge (row i)
        r = ('v', i, j + 1)      # right edge
        tp = ('h', i + 1, j)     # top edge (row i + 1)
        lf = ('v', i, j)         # left edge
        if code in (1, 14):
            link(lf, b)
        elif code in (2, 13):
            link(b, r)
        elif code in (3, 12):
            link(lf, r)
        elif code in (4, 11):
            link(r, tp)
        elif code in (6, 9):
            link(b, tp)
        elif code in (7, 8):
            link(lf, tp)
        elif code in (5, 10):
            centre = (F[i, j] + F[i, j + 1] + F[i + 1, j] + F[i + 1, j + 1]) / 4.0
            if (centre < 0) == (code == 5):
                link(lf, tp)
                link(b, r)
            else:
                link(lf, b)
                link(r, tp)
    loops = []
    seen = set()
    for s in list(nbr):
        if s in seen:
            continue
        loop = [s]
        seen.add(s)
        prev, cur = None, s
        while True:
            nx_ = [q for q in nbr[cur] if q != prev and q not in seen]
            if not nx_:
                break
            prev, cur = cur, nx_[0]
            seen.add(cur)
            loop.append(cur)
        if len(loop) >= 4:
            loops.append([key_pt(k) for k in loop])
    return loops


def dp_simplify(pts, tol):
    """Douglas-Peucker for a closed loop."""
    P = np.asarray(pts, float)
    n = len(P)
    if n < 5:
        return [tuple(p) for p in P]
    i0 = 0
    i1 = int(np.argmax(np.linalg.norm(P - P[0], axis=1)))

    def rec(a, b, idx):
        if len(idx) <= 2:
            return [idx[0]]
        A, B = P[idx[0]], P[idx[-1]]
        ab = B - A
        L = np.linalg.norm(ab)
        mid = P[idx[1:-1]]
        if L < 1e-12:
            d = np.linalg.norm(mid - A, axis=1)
        else:
            d = np.abs(ab[0] * (mid[:, 1] - A[1]) - ab[1] * (mid[:, 0] - A[0])) / L
        k = int(np.argmax(d))
        if d[k] > tol:
            split = k + 1
            return rec(a, b, idx[:split + 1]) + rec(a, b, idx[split:])
        return [idx[0]]
    first = list(range(i0, i1 + 1))
    second = list(range(i1, n)) + [0]
    keep = rec(0, 0, first) + rec(0, 0, second)
    return [tuple(P[i]) for i in keep]


def resample_loop(pts, spacing):
    P = list(pts)
    out = G.resample_closed(P, spacing, min_points=6)
    return [(float(x), float(y)) for x, y in out]


def loop_area(loop):
    return abs(G.signed_area(loop))


# ---------------------------------------------------------------------------
# Scene objects: route, areas
# ---------------------------------------------------------------------------

def _local(data):
    """Whether this file may change `data` (not linked from another file, nor a library override)."""
    return data.library is None and getattr(data, 'override_library', None) is None


def plan_collection(context):
    # never a collection linked from another file: Start Level Plan and Add Area raised an error there, leaving
    # the curve they had made in no collection
    coll = next((c for c in scene_collections(context.scene) if (c.name == PLAN_COLLECTION or
                 c.get('ps1_plan_guides')) and _local(c)), None)
    if coll is None:
        coll = bpy.data.collections.new(PLAN_COLLECTION)
        context.scene.collection.children.link(coll)
    coll['ps1_plan_guides'] = True
    return coll


def scene_collections(scene):
    """Collections belonging to this scene, including nested collections, once each."""
    seen = set()

    def walk(collection):
        for child in collection.children:
            if child.as_pointer() not in seen:
                seen.add(child.as_pointer())
                yield child
                yield from walk(child)

    return list(walk(scene.collection))


def scene_builds(context):
    return sorted((c for c in scene_collections(context.scene) if c.get('ps1_plan_build')),
                  key=lambda c: int(c['ps1_plan_build']))


def find_route(context):
    act = context.active_object
    if act is not None and act.get('ps1_plan_route') and _local(act):
        return act
    cands = [o for o in context.scene.objects if o.get('ps1_plan_route') and _local(o)]
    return cands[0] if cands else None


def plan_areas(context):
    # this file's own areas: another file's plan, linked in, is not built into this one's
    return [o for o in context.scene.objects if o.get('ps1_plan_area') and o.type == 'CURVE' and _local(o)
            # Older files kept the copied flag. Revealing that comparison outline
            # must not turn it back into another area at Preview or Build time.
            and not re.search(r'_before_shape(?:\.\d{3})?$', o.name)]


def make_area(context, kind, centre, radius_tiles=None, height_tiles=None, shape=None, rotation=0.0, join='AUTO',
              name=None, style=None):
    from . import kits
    api = core()
    t = api.tile_size(context)
    r0, h0, st0, sh0, col0 = KIND_DEFAULTS[kind]
    r = (radius_tiles if radius_tiles is not None else r0) * t
    shape = shape or sh0
    loop = kits.footprint_loop(shape, r, rotation)
    sharp = (style or st0) == 'BUILT'
    cu = kits.closed_bezier("Area", loop, sharp)
    ob = bpy.data.objects.new(name or f"Area_{kind.title()}", cu)
    ob.location = (centre[0], centre[1], (height_tiles if height_tiles is not None else h0) * t)
    plan_collection(context).objects.link(ob)
    ob['ps1_plan_area'] = True
    ob['ps1_footprint_key'] = shape
    a = ob.ps1_area
    a.kind = kind
    a.style = style or st0
    a.join = join
    a.colour = col0
    ob.color = (*col0, 1.0)
    ob.show_in_front = True
    ob.show_name = True
    cu.bevel_depth = 0.0
    return ob


PLAN_TEMPLATES = {
    'TIERED': ['ARRIVAL', 'CONNECTOR', 'PLATEAU', 'BREATHER', 'CHALLENGE', 'FINALE'],
    'SHORT': ['ARRIVAL', 'PLATEAU', 'FINALE'],
    'LONG': ['ARRIVAL', 'CONNECTOR', 'PLATEAU', 'CONNECTOR', 'BREATHER', 'CHALLENGE', 'CONNECTOR', 'FINALE'],
}


class PS1_OT_plan_start(bpy.types.Operator):
    """Start a level plan at the 3D cursor: a route with areas along it (Arrival, Connector, Plateau,
Breather, Challenge, Finale). Move, reshape and raise the areas, bend the route, then Build Plan"""
    bl_idname = "ps1.plan_start"
    bl_label = "Start Level Plan"
    bl_options = {'REGISTER', 'UNDO'}

    template: EnumProperty(name="Template", items=[
        ('TIERED', "Six areas (corpus median)", "Arrival, Connector, Plateau, Breather, Challenge, Finale"),
        ('SHORT', "Three areas", "Arrival, Plateau, Finale"),
        ('LONG', "Eight areas", "A longer run with three connectors")], default='TIERED')
    gap: FloatProperty(name="Gap Between Areas (tiles)", default=3.0, min=0.5, max=50.0,
                       description='Space left between neighbouring areas along the route')
    bend: FloatProperty(name="Route Bend", subtype='ANGLE', default=math.radians(38), min=0.0,
                        max=math.radians(80), description="How much the route swings between areas")
    seed: IntProperty(name="Seed", default=1, description='Another arrangement of the areas')

    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        t = api.tile_size(context)
        rng = np.random.default_rng((self.seed) & 0xFFFFFFFF)
        kinds = PLAN_TEMPLATES[self.template]
        cur = Vector(context.scene.cursor.location)
        heading = 0.0
        pos = cur.to_2d()
        centres = []
        prev_r = None
        for i, k in enumerate(kinds):
            r = KIND_DEFAULTS[k][0]
            if prev_r is not None:
                heading += (self.bend if i % 2 else -self.bend) * (0.6 + 0.8 * rng.random())
                step = (prev_r + r) * 0.8 + self.gap
                pos = pos + Vector((math.cos(heading), math.sin(heading))) * step * t
            centres.append((pos.copy(), heading, k))
            prev_r = r
        made = []
        for i, (p, hd, k) in enumerate(centres):
            ob = make_area(context, k, p, rotation=hd, name=f"Area_{i + 1}_{k.title()}")
            made.append(ob)
        cu = bpy.data.curves.new("Plan_Route", 'CURVE')
        cu.dimensions = '3D'
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(len(centres) - 1)
        for bp, (p, hd, k), ob in zip(sp.bezier_points, centres, made):
            bp.co = (p.x - cur.x, p.y - cur.y, ob.location.z)
            bp.handle_left_type = bp.handle_right_type = 'AUTO'
        route = bpy.data.objects.new("Plan_Route", cu)
        route.location = (cur.x, cur.y, 0.0)
        plan_collection(context).objects.link(route)
        route['ps1_plan_route'] = True
        route.show_in_front = True
        api._activate(context, route)
        self.report({'INFO'}, f"Plan: {len(made)} areas along a route. Reshape / raise (move in Z) the areas, then "
                              "Build Plan")
        return {'FINISHED'}


class PS1_OT_plan_area_add(bpy.types.Operator):
    """Add an area to the plan at the 3D cursor. Build Plan puts it in route order automatically"""
    bl_idname = "ps1.plan_area_add"
    bl_label = "Add Area"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name="Kind", items=AREA_KINDS, default='PLATEAU')
    radius: FloatProperty(name="Radius (tiles)", default=0.0, min=0.0, max=200.0, description="0 = the kind's default")
    height: FloatProperty(name="Height (tiles)", default=0.0, min=-1000.0, max=1000.0,
                          description="The area's ground level, in tiles above the world's zero (move it in Z later "
                                      'to change it)')

    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        cur = context.scene.cursor.location
        ob = make_area(context, self.kind, (cur.x, cur.y), self.radius or None, self.height)
        api._activate(context, ob)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Build Plan
# ---------------------------------------------------------------------------

def _curve_world_loops(ob):
    api = core()
    out = []
    for pts, rad, cyc in api.sample_curve_splines(ob, resolution=8):
        W = [ob.matrix_world @ p for p in pts]
        out.append(([(w.x, w.y) for w in W], [w.z for w in W], cyc))
    return out


def _route_polyline(route):
    loops = _curve_world_loops(route)
    if not loops:
        return None
    xy, zs, cyc = max(loops, key=lambda L: len(L[0]))
    return np.asarray(xy, float)


def _param_on(line, p):
    """Arc length of the point on polyline `line` closest to p."""
    A, B = line[:-1], line[1:]
    ab = B - A
    L2 = np.maximum((ab ** 2).sum(1), 1e-18)
    tt = np.clip(((p - A) * ab).sum(1) / L2, 0, 1)
    proj = A + ab * tt[:, None]
    d = np.linalg.norm(proj - p, axis=1)
    k = int(np.argmin(d))
    seg = np.linalg.norm(ab, axis=1)
    return float(seg[:k].sum() + seg[k] * tt[k])


def _sub_line(line, s0, s1, step):
    seg = np.linalg.norm(np.diff(line, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    if s1 < s0:
        s0, s1 = s1, s0
        rev = True
    else:
        rev = False
    n = max(2, int(math.ceil((s1 - s0) / step)) + 1)
    ss = np.linspace(s0, s1, n)
    pts = np.stack([np.interp(ss, cum, line[:, 0]), np.interp(ss, cum, line[:, 1])], 1)
    return pts[::-1] if rev else pts


class _Term:
    def __init__(self, kind, height, owner, sd_fn, style='NATURAL'):
        self.kind, self.height, self.owner, self.sd, self.style = kind, height, owner, sd_fn, style


def _flight(rise_tiles, step_rise, tread=0.875):
    return math.ceil(rise_tiles / max(step_rise, 1e-6) - 1e-6) * tread


def _area_material(name, rgb, context):
    st = context.scene.ps1_settings
    m = bpy.data.materials.get(name)
    if m is None:
        m = bpy.data.materials.new(name)
    m.diffuse_color = (*rgb, 1.0)
    contract.enable_nodes(m)
    nt = m.node_tree
    if nt is not None:
        nt.nodes.clear()
        out = nt.nodes.new('ShaderNodeOutputMaterial')
        em = nt.nodes.new('ShaderNodeEmission')
        vc = nt.nodes.new('ShaderNodeVertexColor')
        vc.layer_name = st.colour_attr
        mul = nt.nodes.new('ShaderNodeVectorMath')
        mul.operation = 'MULTIPLY'
        mul.inputs[1].default_value = tuple(c * (2.0 if st.encoding == 'PS1' else 1.0) for c in rgb)
        nt.links.new(vc.outputs['Color'], mul.inputs[0])
        # blockout readability: walls darker than tops (preview only - swap in the atlas material later)
        geo = nt.nodes.new('ShaderNodeNewGeometry')
        sep = nt.nodes.new('ShaderNodeSeparateXYZ')
        nt.links.new(geo.outputs['Normal'], sep.inputs[0])
        rng = nt.nodes.new('ShaderNodeMapRange')
        rng.inputs['From Min'].default_value = 0.0
        rng.inputs['From Max'].default_value = 1.0
        rng.inputs['To Min'].default_value = 0.55
        rng.inputs['To Max'].default_value = 1.0
        nt.links.new(sep.outputs['Z'], rng.inputs['Value'])
        shade = nt.nodes.new('ShaderNodeVectorMath')
        shade.operation = 'SCALE'
        nt.links.new(mul.outputs['Vector'], shade.inputs[0])
        nt.links.new(rng.outputs['Result'], shade.inputs['Scale'])
        nt.links.new(shade.outputs['Vector'], em.inputs['Color'])
        nt.links.new(em.outputs['Emission'], out.inputs['Surface'])
    m['ps1_area_material'] = True
    return m


PLAN_RECIPES = {
    'COLOSSUS': ("Floating plateau (Colossus)",
                 "Separate peaks round an open plateau, parapets on the drops, floating over nothing, big wall panels",
                 dict(layout='ROOMS', game='S2', fill='PEAKS', rock_above=2.0, peaks=3.0, peak_spacing=7.0,
                      surround='FLOAT', drop=6.0, parapets=True, parapet_height=0.75, post_spacing=6.0,
                      wall_panel=2.4, backdrop=True, backdrop_height=11.0, backdrop_margin=6.0)),
    'CANYON': ("Canyon (walls of rock)",
               "Carved rock between the areas with a ragged skyline: you walk between mountain walls",
               dict(layout='ROOMS', fill='ROCK', rock_above=3.0, peaks=4.0, rim_variation=3.0, surround='CLIFF',
                    drop=4.0, parapets=False, wall_panel=2.0, backdrop=False)),
    'COURTYARDS': ("Courtyards on a lawn (Artisans)",
                   "Open floor between the areas, a water surround, small 1-tile wall panels",
                   dict(layout='ROOMS', game='S1', fill='FLOOR', surround='WATER', parapets=False, wall_panel=1.0,
                        backdrop=True, backdrop_height=5.0, backdrop_margin=5.0)),
    'ISLANDS': ("Islands in water",
                "Nothing between the areas: each stands in the water, joined by passages and bridges",
                dict(layout='ROOMS', fill='DROP', surround='WATER', drop=2.0, parapets=False, wall_panel=1.5,
                     backdrop=True, backdrop_height=5.0, backdrop_margin=5.0)),
    'GLIMMER': ("Rock with fine walls (Glimmer)",
                "Carved rock, a gentle skyline and about 1-tile wall panels, as measured on Glimmer and Idol Springs",
                dict(layout='ROOMS', game='S2', fill='ROCK', rock_above=2.0, peaks=2.0, rim_variation=1.5,
                     surround='CLIFF', parapets=False, wall_panel=1.0)),
}


class PS1_OT_plan_recipe(bpy.types.Operator):
    """Set the level-wide Build settings to a tested starting point. Your areas and their own settings
are not touched; change anything afterwards"""
    bl_idname = "ps1.plan_recipe"
    bl_label = "Plan Recipe"
    bl_options = {'REGISTER', 'UNDO'}

    recipe: EnumProperty(name="Recipe", items=[(k, v[0], v[1]) for k, v in PLAN_RECIPES.items()])

    def execute(self, context):
        ps = context.scene.ps1_plan
        label, _, values = PLAN_RECIPES[self.recipe]
        for k, v in values.items():
            setattr(ps, k, v)
        self.report({'INFO'}, f"{label}: set {len(values)} settings (areas unchanged). Preview, then Build")
        return {'FINISHED'}


class PS1_OT_plan_preview(bpy.types.Operator):
    """Rooms & Walls: paint the layout as a flat coloured map above the plan - areas in their colours,
passages, ramps (orange), stairs (white), rock (grey), drops (dark), with dark lines where walls will
stand. Takes a moment, builds nothing, so you can try settings quickly"""
    bl_idname = "ps1.plan_preview"
    bl_label = "Preview Layout"
    bl_options = {'REGISTER', 'UNDO'}
    preview = True

    @classmethod
    def poll(cls, context):
        if context.scene.ps1_plan.layout == 'ROOMS':
            return True
        cls.poll_message_set('Preview Layout works with the Rooms & Walls layout: set Layout to Rooms & Walls in the '
                             'Level Planner, or use Build Plan')
        return False

    def execute(self, context):
        return _rooms.build(self, context)


class PS1_OT_plan_build(bpy.types.Operator):
    """Turn the plan into terrace bands, passages, stairs, gates and a surround - then build the ground.
The previous build's pieces are hidden, never deleted"""
    bl_idname = "ps1.plan_build"
    bl_label = "Build Plan"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from . import identity
        identity.fix_copies()
        if context.scene.ps1_plan.layout == 'ROOMS':
            from .build_session import BuildSession
            with BuildSession(context) as session:
                result = _rooms.build(self, context)
                if 'FINISHED' in result:
                    session.commit()
                return result
        api = core()
        api._to_object_mode(context)
        _rooms.hide_preview(context)
        t = api.tile_size(context)
        ps = context.scene.ps1_plan
        spacing, course, step, rise = GAMES[ps.game]
        route = find_route(context)
        areas = plan_areas(context)
        if len(areas) < 1:
            self.report({'ERROR'}, "No plan areas. Start Level Plan (or Add Area) first")
            return {'CANCELLED'}
        line = _route_polyline(route) if route is not None else None
        # --- areas: outline, height, order
        A = []
        for ob in areas:
            loops = _curve_world_loops(ob)
            closed = [L for L in loops if L[2]]
            if not closed:
                self.report({'WARNING'}, f"'{ob.name}' isn't closed - skipped (Alt+C closes it)")
                continue
            xy, zs, _ = max(closed, key=lambda L: loop_area(L[0]))
            h = sum(zs) / len(zs) / t
            h = round(h / step) * step if step > 0 else h
            c = np.asarray(xy).mean(0)
            A.append(dict(ob=ob, loop=xy, h=h, c=c, area=loop_area(xy) / (t * t), style=ob.ps1_area.style,
                          join=ob.ps1_area.join, kind=ob.ps1_area.kind, colour=tuple(ob.ps1_area.colour)))
        if not A:
            self.report({'ERROR'}, "No closed plan areas: close an area's outline (Alt+C) and Build the plan again")
            return {'CANCELLED'}
        if line is None or len(line) < 2:
            # no route: order by distance along the main axis, and use centres as the route
            A.sort(key=lambda a: (a['c'][0], a['c'][1]))
            line = np.asarray([a['c'] for a in A], float) if len(A) > 1 else None
        else:
            for a in A:
                a['s'] = _param_on(line, a['c'])
            A.sort(key=lambda a: a['s'])
        n = len(A)
        rng = ps.seed
        # --- joins between consecutive areas
        J = []
        for i in range(n - 1):
            a, b = A[i], A[i + 1]
            kind = b['join']
            if kind in ('RAMP', 'LEDGE'):
                kind = 'AUTO'           # Rooms & Walls joins; the band layout uses stairs
            if line is not None:
                sa = _param_on(line, a['c'])
                sb = _param_on(line, b['c'])
                path = _sub_line(line, sa, sb, 0.25 * t)
            else:
                path = np.stack([a['c'], b['c']])
            ina = G.points_in_poly(path, a['loop'])
            inb = G.points_in_poly(path, b['loop'])
            gap_pts = path[~ina & ~inb]
            seg = np.linalg.norm(np.diff(path, axis=0), axis=1)
            gap_len = float(seg[(~ina[1:] & ~inb[1:])].sum()) / t
            target = 0.5 * (a['area'] + b['area']) / ps.gate_ratio
            w = min(max(target / max(gap_len, 1.0), ps.min_passage), ps.max_passage)
            if kind == 'ARCH':
                w = max(w, 7.5)       # the doorway arch is 6.5 tiles across its feet
            J.append(dict(i=i, kind=kind, path=path, gap=gap_pts, gap_len=gap_len, w=w,
                          lo=min(a['h'], b['h']), hi=max(a['h'], b['h'])))
        # --- levels and ring offsets
        levels = sorted(set([a['h'] for a in A] + [j['lo'] for j in J if j['kind'] not in ('BRIDGE', 'TUNNEL')]))
        ring_w = {}
        for k, l in enumerate(levels):
            if k == 0:
                continue
            if ps.rings == 'TERRACES':
                ring_w[l] = max(ps.ring, _flight(l - levels[k - 1], rise) + 0.75) * t
            else:
                ring_w[l] = 0.5 * t          # just enough for the bands to nest: a stepped cliff
        # landings: where the route climbs through intermediate bands, a strip at each band's height
        # long enough for the next flight up (cliff mode only - terraces already leave the room)
        landings = []
        if ps.rings == 'CLIFFS':
            for j in J:
                if j['kind'] in ('BRIDGE', 'TUNNEL') or j['hi'] - j['lo'] < 1e-6:
                    continue
                a, b = A[j['i']], A[j['i'] + 1]
                hi_area = b if b['h'] > a['h'] else a
                path = j['path'] if hi_area is b else j['path'][::-1]     # low -> high
                seg = np.linalg.norm(np.diff(path, axis=0), axis=1)
                cum = np.concatenate([[0.0], np.cumsum(seg)])
                inside = G.points_in_poly(path, hi_area['loop'])
                k_in = int(np.argmax(inside)) if inside.any() else len(path) - 1
                s_edge = cum[k_in]
                bands = [l for l in levels if j['lo'] < l < j['hi'] - 1e-9]
                above = [l for l in levels if l > j['lo'] + 1e-9 and l <= j['hi'] + 1e-9]
                s_hi = s_edge + 0.6 * t
                for l in reversed(bands):
                    nxt = min(x for x in above if x > l + 1e-9)
                    length = (_flight(nxt - l, rise) + 1.0) * t
                    s_lo = s_hi - 0.6 * t - length
                    if s_lo < 0:
                        self.report({'WARNING'}, f"Not much room to climb from {a['ob'].name} to {b['ob'].name}: "
                                                 "move them apart")
                        s_lo = 0.0
                    sub = path[(cum >= s_lo) & (cum <= s_hi)]
                    if len(sub) >= 2:
                        # wider than the passage, so an angled flight still lands on it
                        landings.append((l, sub, max(j['w'], 4.75) + 0.5))
                    s_hi = s_lo + 0.6 * t

        def offset(h_term, L):
            return sum(ring_w[l] for l in levels if L < l <= h_term + 1e-9)

        # --- grid
        allpts = np.concatenate([np.asarray(a['loop']) for a in A] + [j['path'] for j in J] if J else
                                [np.asarray(a['loop']) for a in A])
        grow = offset(max(levels), min(levels)) + 9.0 * t
        lo = allpts.min(0) - grow
        hi = allpts.max(0) + grow
        cell = ps.resolution * t
        nx = int((hi[0] - lo[0]) / cell) + 3
        ny = int((hi[1] - lo[1]) / cell) + 3
        if nx * ny > 2_500_000:
            cell = math.sqrt((hi[0] - lo[0]) * (hi[1] - lo[1]) / 2_000_000)
            nx = int((hi[0] - lo[0]) / cell) + 3
            ny = int((hi[1] - lo[1]) / cell) + 3
            self.report({'WARNING'}, f"Big plan: tracing at {cell / t:.2f} tiles")
        xs = lo[0] + np.arange(nx) * cell
        ys = lo[1] + np.arange(ny) * cell
        GX, GY = np.meshgrid(xs, ys)
        P = np.stack([GX.ravel(), GY.ravel()], 1)
        terms = []
        for k, a in enumerate(A):
            sd = sd_polygon(P, a['loop'])
            if a['style'] == 'NATURAL' and ps.wobble > 0:
                sd = sd + smooth_noise(P, 3.0 * t, rng * 31 + k) * ps.wobble * t
            terms.append(_Term('area', a['h'], k, sd, a['style']))
        for j in J:
            if j['kind'] in ('BRIDGE', 'TUNNEL'):
                continue
            sd = d_polyline(P, j['path']) - j['w'] * t / 2
            terms.append(_Term('pass', j['lo'], ('pass', j['i']), sd))
        for li, (l, sub, w) in enumerate(landings):
            terms.append(_Term('landing', l, ('landing', li), d_polyline(P, sub) - w * t / 2))

        def field(L):
            F = None
            for tm in terms:
                if tm.height + 1e-9 < L:
                    continue
                v = tm.sd - offset(tm.height, L)
                F = v if F is None else np.minimum(F, v)
            return F.reshape(ny, nx)

        def padded(F):
            Fp = F.copy()
            Fp[0, :] = Fp[-1, :] = Fp[:, 0] = Fp[:, -1] = np.abs(Fp).max() + 1.0
            return Fp

        # --- band outlines
        build_no = 1 + max([int(c['ps1_plan_build']) for c in scene_builds(context)] + [0])
        coll = bpy.data.collections.new(f"PS1 Plan Build {build_no}")
        coll['ps1_plan_build'] = build_no
        context.scene.collection.children.link(coll)
        for c in scene_builds(context):
            if c.get('ps1_plan_build') and c is not coll:
                # earlier builds: hidden in the viewport and in renders/exports, never deleted
                lc = _layer_coll(context.view_layer.layer_collection, c)
                if lc is not None:
                    lc.hide_viewport = True
                c.hide_render = True
        from . import kits
        regions, fields = [], {}
        for L in levels:
            fields[L] = field(L)

        def inside_band(p, L):
            ix = int(round((p[0] - lo[0]) / cell))
            iy = int(round((p[1] - lo[1]) / cell))
            if not (0 <= ix < nx and 0 <= iy < ny):
                return False
            return fields[L][iy, ix] <= 0
        # --- where the route climbs into each band: a stair spot, with a landing pad of lower ground
        #     around it big enough for the flight whichever way the wall faces
        stair_spots = []
        for j in J:
            if j['kind'] in ('BRIDGE', 'TUNNEL') or j['hi'] - j['lo'] < 1e-6:
                continue
            a, b = A[j['i']], A[j['i'] + 1]
            walk = j['path'] if a['h'] < b['h'] else j['path'][::-1]
            prev_l = j['lo']
            for L in [l for l in levels if j['lo'] < l <= j['hi'] + 1e-9]:
                k = next((m for m, p in enumerate(walk) if inside_band(p, L)), None)
                if k is None or k == 0:
                    self.report({'WARNING'}, f"No room for stairs up to {L:+g} between {a['ob'].name} and "
                                             f"{b['ob'].name}")
                    prev_l = L
                    continue
                d = walk[k] - walk[k - 1]
                d = d / max(np.linalg.norm(d), 1e-9)
                p = walk[k] - d * 0.45 * t
                stair_spots.append((p, L, prev_l, j))
                prev_l = L
        for si, (p, L, lower, j) in enumerate(stair_spots):
            reach = (_flight(L - lower, rise) + 1.6) * t
            terms.append(_Term('pad', lower, ('pad', si), np.linalg.norm(P - p, axis=1) - reach))
        if stair_spots:
            for L in levels:
                fields[L] = field(L)
        L0 = levels[0]
        Fmin = fields[L0]
        for L in levels:
            F = padded(fields[L])
            loops = marching_squares(F, lo[0], lo[1], cell)
            loops = [lp for lp in loops if loop_area(lp) > 3.0 * t * t]
            own = [a for a in A if abs(a['h'] - L) < 1e-6]
            built = own and all(a['style'] == 'BUILT' for a in own)
            for lp in loops:
                depth = sum(1 for q in loops if q is not lp and loop_area(q) > loop_area(lp)
                            and G.point_in_poly(lp[0], q))
                if ps.rings == 'CLIFFS':
                    # bands only 0.5 tile apart: straight segments that follow the trace closely, so
                    # curve handles can never bulge one band across the next
                    pts = dp_simplify(lp, 0.1 * t)
                    straight = True
                else:
                    simp = dp_simplify(lp, (0.3 if built else 0.2) * t)
                    pts = simp if built else resample_loop(simp, 1.5 * t)
                    straight = bool(built)
                if depth % 2 == 0:
                    lean = 0.0 if (built or (L == L0 and ps.surround == 'CLIFF')) else 8.0   # tall cliffs stand upright
                    ob = kits.add_region(context, f"Band_{L:+g}", pts, L, 'LAND', 'WALL', straight,
                                         location=(0, 0, 0), lean=lean)
                else:
                    # a pocket inside this band: the ground there is the highest band below that holds it
                    cx, cy = np.asarray(lp).mean(0)
                    ix = int(round((cx - lo[0]) / cell))
                    iy = int(round((cy - lo[1]) / cell))
                    below = [l for l in levels if l < L and 0 <= iy < ny and 0 <= ix < nx and fields[l][iy, ix] <= 0]
                    if below:
                        ob = kits.add_region(context, f"Pocket_{max(below):+g}", pts, max(below), 'LAND', 'WALL',
                                             straight, location=(0, 0, 0))
                    elif ps.surround == 'WATER':
                        ob = kits.add_region(context, "Lake", pts, L0 - 1.0, 'WATER', 'WALL', False,
                                             location=(0, 0, 0), depth=1.0)
                    else:
                        ob = kits.add_region(context, "Hollow", pts, L0 - (4.0 if ps.surround == 'CLIFF' else 0.5),
                                             'LAND', 'WALL', False, location=(0, 0, 0))
                regions.append(ob)
        # --- surround
        def surround_loop(dist_tiles):
            F = padded(Fmin - dist_tiles * t)
            loops = marching_squares(F, lo[0], lo[1], cell)
            if not loops:
                return None
            lp = max(loops, key=loop_area)
            return resample_loop(dp_simplify(lp, 0.3 * t), 2.0 * t)
        if ps.surround == 'WATER':
            water = surround_loop(3.5)
            shore = surround_loop(7.0)
            if water and shore:
                regions.append(kits.add_region(context, "Shore", shore, L0 - 0.5, 'LAND', 'WALL', False,
                                               location=(0, 0, 0)))
                regions.append(kits.add_region(context, "Moat", water, L0 - 1.0, 'WATER', 'WALL', False,
                                               location=(0, 0, 0), depth=1.0))
        elif ps.surround == 'CLIFF':
            base = surround_loop(5.0)
            if base:
                regions.append(kits.add_region(context, "Floor_Below", base, L0 - 4.0, 'LAND', 'WALL', False,
                                               location=(0, 0, 0)))
        elif ps.surround == 'FIELD':
            base = surround_loop(6.0)
            if base:
                regions.append(kits.add_region(context, "Field", base, L0 - 0.5, 'LAND', 'WALL', False,
                                               location=(0, 0, 0)))
        # --- stairs, arches, bridges, tunnels
        markers, seated, links = [], [], []
        for p, L, lower, j in stair_spots:
            context.scene.cursor.location = (p[0], p[1], 0.0)
            bpy.ops.ps1.stair_marker_add()
            m = context.active_object
            m.ps1_stair.width = min(2.75, max(1.0, j['w'] - 1.25))
            m.ps1_stair.max_rise = rise
            markers.append(m)
        for j in J:
            a, b = A[j['i']], A[j['i'] + 1]
            if j['kind'] in ('BRIDGE', 'TUNNEL'):
                links.append(self._link_across(context, j, a, b, t))
                continue
            if j['kind'] == 'ARCH':
                arch = self._arch(context, j, levels, inside_band, t)
                if arch is not None:
                    seated.append(arch)
        for o in regions + markers + seated + [x for x in links if x is not None]:
            for c in list(o.users_collection):
                c.objects.unlink(o)
            coll.objects.link(o)
        info = (f"{n} areas, {len(levels)} height band(s) {', '.join(f'{l:+g}' for l in levels)}, "
                f"{len(regions)} regions, {len(markers)} stair marker(s)")
        widths = [f"{j['w']:.1f}" for j in J if j['kind'] not in ('BRIDGE', 'TUNNEL')]
        if widths:
            info += ", passages " + ", ".join(widths) + " tiles wide"
        context.view_layer.update()        # new regions' matrices (their levels) must be current
        # --- sanity: nothing may cross
        crossing = self._crossings(regions)
        if crossing:
            print("PS1 plan: crossing", crossing)
            self.report({'WARNING'}, f"'{crossing[0]}' crosses '{crossing[1]}' - raise the Resolution, or move "
                                     "those areas apart")
        ground = None
        if ps.build_ground and not crossing and not regions:
            self.report({'WARNING'}, "No ground built: every area traced too small to make a region (under 3 square "
                                     "tiles). Make the areas larger")
        if ps.build_ground and not crossing and regions:
            for o in context.selected_objects:
                o.select_set(False)
            for o in regions + markers + seated:
                o.hide_set(False)
                o.select_set(True)
            context.view_layer.objects.active = regions[0]
            try:
                r = bpy.ops.ps1.build_ground(spacing=spacing, course=course, height_step=step, fill='RINGS')
            except RuntimeError as exc:
                print("PS1 plan: Build Ground stopped:", exc)
                self.report({'WARNING'}, "Build Ground stopped: " + str(exc).replace("Error: ", "").strip()
                            + ". The plan's regions are kept (selected) - adjust them and Build Ground by hand")
                r = {'CANCELLED'}
            if 'FINISHED' in r:
                ground = context.active_object
                for c in list(ground.users_collection):
                    c.objects.unlink(ground)
                coll.objects.link(ground)
                w = contract.water_of(ground)
                if w is not None:
                    for c in list(w.users_collection):
                        c.objects.unlink(w)
                    coll.objects.link(w)
                if ps.backdrop:
                    api._activate(context, ground)
                    bpy.ops.ps1.mountains_around(style='BACKDROP', margin=BACKDROP_MARGIN,
                                                 point_spacing=BACKDROP_SPACING)
                api._activate(context, ground)
                info += f"; ground {len(ground.data.polygons)} faces"
        coll['ps1_plan_summary'] = info
        self.report({'INFO'}, info)
        return {'FINISHED'}

    # ---------------------------------------------------------------------------------------------
    def _crossings(self, regions):
        from . import ground_ops
        loops = []
        for o in regions:
            for xy, z, spread in ground_ops.curve_loops_world(o):
                loops.append((o.name, xy))
        for i in range(len(loops)):
            for k in range(i + 1, len(loops)):
                if G.loops_cross(loops[i][1], loops[k][1]):
                    return (loops[i][0], loops[k][0])
        return None

    def _arch(self, context, j, levels, inside_band, t):
        gap = j['gap']
        if len(gap) < 2:
            self.report({'WARNING'}, "Arch join: the two areas touch, so there is no passage to put an arch on")
            return None
        higher = [l for l in levels if l > j['lo'] + 1e-9]
        # the doorway's feet sit up to ~3.6 tiles either side: the whole footprint must be clear of higher bands
        ring = [(3.8 * t * math.cos(a), 3.8 * t * math.sin(a)) for a in [math.tau * k / 16 for k in range(16)]]
        ok = [p for p in gap if not any(inside_band(p, l) or any(inside_band((p[0] + dx, p[1] + dy), l)
                                                                 for dx, dy in ring) for l in higher)]
        if not ok:
            self.report({'WARNING'}, "Arch join: the passage is all stairs; no flat spot for the arch")
            return None
        mid = gap[len(gap) // 2]
        p = min(ok, key=lambda q: np.linalg.norm(q - mid))
        k = int(np.argmin(np.linalg.norm(j['path'] - p, axis=1)))
        k2 = min(k + 1, len(j['path']) - 1)
        k1 = max(k - 1, 0)
        d = j['path'][k2] - j['path'][k1]
        ang = math.atan2(d[1], d[0]) - math.pi / 2
        context.scene.cursor.location = (p[0], p[1], j['lo'] * t)
        bpy.ops.ps1.arch_arcade_add(preset='DOORWAY')     # a live Arch Arcade gate (Terrace Village)
        arch = context.active_object
        M = arch.matrix_world.copy()
        arch.matrix_world = Matrix.Translation(M.translation) @ Matrix.Rotation(ang, 4, 'Z') @ M.to_3x3().to_4x4()
        arch.ps1_seat_base = True
        return arch

    def _link_across(self, context, j, a, b, t):
        from . import live_curves
        api = core()
        path = j['path']
        ina = G.points_in_poly(path, a['loop'])
        inb = G.points_in_poly(path, b['loop'])
        ia = int(np.nonzero(ina)[0].max()) if ina.any() else 0
        ib = int(np.nonzero(inb)[0].min()) if inb.any() else len(path) - 1
        ia = max(0, ia - 4)
        ib = min(len(path) - 1, ib + 4)
        seg = path[ia:ib + 1]
        if len(seg) < 2:
            return None
        m = max(2, min(6, len(seg) // 8 + 2))
        idx = np.linspace(0, len(seg) - 1, m).round().astype(int)
        za, zb = a['h'], b['h']
        pts = []
        for q, ix in enumerate(idx):
            f = q / (m - 1)
            z = za + (zb - za) * f
            if j['kind'] == 'TUNNEL':
                z += 0.7
            pts.append((seg[ix][0] / t, seg[ix][1] / t, z, 1.0))
        cu = live_curves.new_bezier_curve("Plan_" + j['kind'].title(), [pts], t)
        ob = bpy.data.objects.new("Plan_" + j['kind'].title(), cu)
        api._link(context, ob)
        api._activate(context, ob)
        bpy.ops.ps1.curve_make(kind='BRIDGE' if j['kind'] == 'BRIDGE' else 'CAVE')
        rise = abs(zb - za)
        run = max(j['gap_len'], 1e-6)
        if j['kind'] == 'BRIDGE' and rise / run > 0.6:
            self.report({'WARNING'}, f"The bridge climbs {rise:g} tiles over {run:.1f}: steep. Move the areas apart")
        return ob


def _layer_coll(lc, coll):
    if lc.collection is coll:
        return lc
    for ch in lc.children:
        r = _layer_coll(ch, coll)
        if r is not None:
            return r
    return None


# ---------------------------------------------------------------------------
# Ledge stack
# ---------------------------------------------------------------------------

class PS1_OT_ledge_stack(bpy.types.Operator):
    """Stack overlapping ledges stepping up and round (Spyro separates surfaces vertically: 98% of
walkable islands sit within a tile of another in plan). Starts at the 3D cursor, or on the active
plan area / region at its height"""
    bl_idname = "ps1.ledge_stack"
    bl_label = "Ledge Stack"
    bl_options = {'REGISTER', 'UNDO'}

    count: IntProperty(name="Ledges", default=5, min=1, max=64, description="How many ledges are stacked")
    rise: FloatProperty(name="Rise per Ledge (tiles)", default=0.5, min=0.0, max=20.0,
                        description="Vertical distance between successive ledge tops. The first top is this far above "
                                    "the start. A jump peaks 0.72 tile up (Spyro Reach), so Spyro climbs from ledge "
                                    "to ledge only with less than that")
    step: FloatProperty(name="Step Across (tiles)", default=2.2, min=0.0, max=50.0,
                        description="Horizontal move per ledge. Less than twice the size = ledges overlap")
    turn: FloatProperty(name="Turn per Ledge", subtype='ANGLE', default=math.radians(55), min=math.radians(-720), max=math.radians(720), description="How far each ledge turns from the one below it (degrees)")
    size: FloatProperty(name="Ledge Radius (tiles)", default=1.8, min=0.3, max=30.0,
                        description="Each ledge's radius, centre to edge, before Size Variation")
    size_variation: FloatProperty(name="Size Variation", default=0.25, min=0.0, max=0.9, description="How much each ledge's size varies at random: 0 keeps them all the same")
    thickness: FloatProperty(name="Thickness (tiles)", default=1.0, min=0.1, max=10.0,
                             description='How thick each ledge is')
    sides: IntProperty(name="Sides", default=8, min=3, max=24, description="Corners round each ledge's outline")
    top: EnumProperty(name="Top", items=[('grass', "Grass", ""), ('paving', "Paving", "")], default='grass',
                      description="The surface role of the ledges' tops")
    pillars: BoolProperty(name="Pillars to Ground", default=False,
                          description='A pillar under each ledge, down to the ground')
    seed: IntProperty(name="Seed", default=0, description='Another arrangement of the ledges')
    shade: BoolProperty(name="Tint Shading", default=True, options={'HIDDEN'})
    rebuild: contract.rebuild_prop()

    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        t = api.tile_size(context)
        prev = contract.previous_output(context, self)
        rng = np.random.default_rng((self.seed) & 0xFFFFFFFF)
        act = context.active_object
        start = Vector(context.scene.cursor.location)
        if act is not None and act.type == 'CURVE' and prev is None and any(sp.use_cyclic_u for sp in act.data.splines):
            loops = _curve_world_loops(act)
            xy, zs, _ = loops[0]
            c = np.asarray(xy).mean(0)
            start = Vector((c[0], c[1], sum(zs) / len(zs)))
        verts, faces, roles, light = [], [], [], []
        heading = rng.uniform(0, math.tau)
        pos = start.to_2d()
        base_z = start.z
        for k in range(self.count):
            if k:
                heading += self.turn * (0.8 + 0.4 * rng.random())
                pos = pos + Vector((math.cos(heading), math.sin(heading))) * self.step * t
            R = self.size * t * (1.0 + self.size_variation * (rng.random() * 2 - 1))
            ztop = base_z + (k + 1) * self.rise * t
            rot = rng.uniform(0, math.tau)
            loop = [(pos.x + R * (1 + 0.12 * math.sin(3 * a + k)) * math.cos(a + rot),
                     pos.y + R * (1 + 0.12 * math.sin(3 * a + k)) * math.sin(a + rot))
                    for a in [math.tau * i / self.sides for i in range(self.sides)]]
            pts, fcs, nfix = G.fill_domain(G.make_ccw(loop), [], 1.0 * t)
            b0 = len(verts)
            verts += [Vector((x, y, ztop)) for x, y in pts]
            light += [1.0] * len(pts)
            for f in fcs:
                faces.append(tuple(b0 + i for i in f))
                roles.append(self.top)
            ring_top = [b0 + i for i in range(nfix)]
            zb = ztop - self.thickness * t
            b1 = len(verts)
            verts += [Vector((x, y, zb)) for x, y in pts]
            light += [0.5] * len(pts)
            for f in fcs:
                faces.append(tuple(b1 + i for i in reversed(f)))
                roles.append('exterior')
            ring_bot = [b1 + i for i in range(nfix)]
            for i in range(nfix):
                j = (i + 1) % nfix
                faces.append((ring_top[j], ring_top[i], ring_bot[i], ring_bot[j]))
                roles.append('rock')
            for i in ring_top:
                light[i] = 1.0
            for i in ring_bot:
                light[i] = 0.62
            if self.pillars and zb - base_z > 0.25 * t:
                pr = 0.3 * R
                b2 = len(verts)
                for zz in (zb, base_z):
                    for i in range(8):
                        a = math.tau * i / 8
                        verts.append(Vector((pos.x + pr * math.cos(a), pos.y + pr * math.sin(a), zz)))
                        light.append(0.7 if zz == zb else 0.55)
                for i in range(8):
                    j = (i + 1) % 8
                    faces.append((b2 + i, b2 + j, b2 + 8 + j, b2 + 8 + i))
                    roles.append('rock')
        me = api._mesh_from([v - start for v in verts], faces, "LedgeStack", roles)
        ob = api._new_generated_object(context, None, "LedgeStack", me)
        ob.matrix_world = prev.matrix_world.copy() if prev is not None else Matrix.Translation(start)
        tint = (0.9, 0.9, 0.86)
        api._finish_generated(context, ob, [(tint[0] * l, tint[1] * l, tint[2] * l) for l in light]
                              if self.shade else None)
        contract.stamp(context, ob, self, [], roles=None, previous=prev)
        from .spyro_reach import jump_peak_tiles
        peak = jump_peak_tiles(tile_cm=api.game_tile_cm(context))
        if self.rise >= peak:
            self.report({'WARNING'}, f"{self.count} ledges up to {self.count * self.rise:g} tiles. Each rises "
                                     f"{self.rise:g} tile{'s' if self.rise > 1 else ''}, but a jump peaks {peak:.2f} tile up: Spyro cannot climb "
                                     "from one ledge to the next")
        else:
            self.report({'INFO'}, f"{self.count} ledges up to {self.count * self.rise:g} tiles, each a jump up "
                                  f"(a jump peaks {peak:.2f} tile up)")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------

class PS1_PT_planner(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_main"
    bl_label = "Level Planner (optional)"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 1

    def draw(self, context):
        lay = self.layout
        ps = context.scene.ps1_plan
        lay.label(text="Build areas along a route", icon='INFO')
        col = lay.column(align=True)
        col.operator_menu_enum("ps1.plan_start", "template", text="Start Level Plan", icon='OUTLINER_OB_CURVE')
        col.operator_menu_enum("ps1.plan_area_add", "kind", text="Add Area", icon='ADD')
        col.operator("ps1.plan_trace", icon='IMPORT')
        ob = context.active_object
        if ob is not None and ob.get('ps1_plan_area'):
            box = lay.box()
            a = ob.ps1_area
            t = core().tile_size(context)
            box.label(text="Selected area guide", icon='CURVE_DATA')
            box.label(text=f"Height: {ob.location.z / t:+.2f} tiles (G, Z to move)")
            box.prop(a, "kind")
            box.prop(a, "style", expand=True)
            box.prop(a, "join")
            if ps.layout == 'ROOMS':
                box.prop(a, "enclosure")
                box.prop(a, "room")
                if a.room == 'CAVE':
                    box.prop(a, "room_height")
                box.prop(a, "dressing")
            box.prop(a, "colour")
            box.operator("ps1.footprint_apply", text="Choose Area Shape", icon='MOD_SHRINKWRAP')
        box = lay.box()
        row = box.row(align=True)
        row.prop(ps, "game", text="")
        if ps.layout == 'ROOMS':
            row.operator_menu_enum("ps1.plan_recipe", "recipe", text="Recipe", icon='PRESET')
        box.prop(ps, "surround")
        if ps.layout == 'ROOMS':
            box.prop(ps, "fill", text="Between")
        box.prop(ps, "seed")
        col = box.column(align=True)
        if ps.layout == 'ROOMS':
            col.operator("ps1.plan_preview", text="Preview", icon='IMAGE_PLANE')
        row = col.row(align=True)
        row.scale_y = 1.4
        row.operator("ps1.plan_build", text="Build New Version", icon='CHECKMARK')
        box.label(text="Uses the area and route guides.", icon='INFO')
        box.label(text="Earlier builds and mesh edits are kept.")
        builds = scene_builds(context)
        if builds:
            box.label(text=f"Latest: build {builds[-1]['ps1_plan_build']}")


class _PlanDetails:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_planner"
    bl_options = {'DEFAULT_CLOSED'}


class PS1_PT_plan_construction(_PlanDetails, bpy.types.Panel):
    bl_label = "Shape & Construction"
    bl_order = 1

    def draw(self, context):
        lay, ps = self.layout, context.scene.ps1_plan
        lay.prop(ps, "layout")
        if ps.layout == 'ROOMS':
            if ps.fill in ('ROCK', 'PEAKS'):
                lay.prop(ps, "rock_above")
                lay.prop(ps, "peaks")
                lay.prop(ps, "peak_spacing" if ps.fill == 'PEAKS' else "rim_variation")
            lay.prop(ps, "fill_margin")
            lay.prop(ps, "drop")
            lay.prop(ps, "near")
            lay.prop(ps, "parapets")
            if ps.parapets:
                row = lay.row(align=True)
                row.prop(ps, "parapet_height", text="Height")
                row.prop(ps, "parapet_thickness", text="Thick")
                lay.prop(ps, "post_spacing")
            lay.prop(ps, "wall_panel")
            lay.prop(ps, "wall_height")
            lay.prop(ps, "wall_thickness")
        else:
            lay.prop(ps, "rings")
            if ps.rings == 'TERRACES':
                lay.prop(ps, "ring")
        lay.prop(ps, "wobble")
        lay.prop(ps, "resolution")
        lay.prop(ps, "merge_close")


class PS1_PT_plan_connections(_PlanDetails, bpy.types.Panel):
    bl_label = "Passage Sizes & Extra Pieces"
    bl_order = 2

    def draw(self, context):
        lay, ps = self.layout, context.scene.ps1_plan
        lay.prop(ps, "gate_ratio")
        lay.prop(ps, "min_passage")
        lay.prop(ps, "max_passage")
        if ps.layout == 'ROOMS':
            lay.prop(ps, "ledge_width")
            lay.prop(ps, "tunnel_width")
            lay.prop(ps, "tunnel_height")
        lay.separator()
        lay.operator("ps1.ledge_stack", icon='SORT_ASC')
        # Backdrop Ring retired: Mountains around Area with the Backdrop Hills look, 5 tiles out
        op = lay.operator("ps1.mountains_around", text="Backdrop Hills around Selection", icon='WORLD')
        op.style, op.margin, op.point_spacing = 'BACKDROP', BACKDROP_MARGIN, BACKDROP_SPACING


class PS1_PT_plan_output(_PlanDetails, bpy.types.Panel):
    bl_label = "Build Options & Backdrop"
    bl_order = 3

    def draw(self, context):
        lay, ps = self.layout, context.scene.ps1_plan
        lay.prop(ps, "build_ground")
        lay.prop(ps, "surround_width")
        lay.prop(ps, "backdrop")
        if ps.backdrop and ps.layout == 'ROOMS':
            lay.prop(ps, "backdrop_height")
            lay.prop(ps, "backdrop_margin")


def build_snapshot(context):
    """Inspect the selected build when possible, otherwise this scene's latest build."""
    ob = context.active_object
    raw = ob.get('ps1_plan_snapshot') if ob is not None else None
    label = ob.name if raw else None
    builds = scene_builds(context)
    if not raw and ob is not None:
        owner = next((c for c in reversed(builds) if ob.name in c.all_objects), None)
        if owner is not None:
            raw, label = owner.get('ps1_plan_snapshot'), owner.name
    if not raw and builds:
        raw, label = builds[-1].get('ps1_plan_snapshot'), builds[-1].name
    try:
        snapshot = json.loads(raw) if raw else {}
        return (snapshot if isinstance(snapshot, dict) else {}), label
    except (TypeError, ValueError):
        return {}, label


def join_feedback(snapshot):
    """Return requested / built / why without inventing a diagnosis for old saves."""
    areas = {a.get('source_name'): a for a in snapshot.get('areas', [])}
    result = []
    for join in snapshot.get('joins', []):
        requested = join.get('requested_kind', areas.get(join.get('to'), {}).get('requested_join', '?'))
        resolved = join.get('resolved_kind', '?')
        reasons = list(join.get('reasons', []))
        if not reasons and join.get('stairs_fell_back_to_ramp'):
            reasons = ["Stairs became a ramp. This older build did not record the cause."]
        elif not reasons and requested not in ('AUTO', resolved):
            reasons = ["This older build did not record why the connection changed."]
        surface = join.get('surface')
        if resolved in ('AUTO', 'THROAT') and surface:
            resolved = 'PASSAGE' if surface == 'LEVEL' else surface
        result.append(dict(source=join.get('from', '?'), target=join.get('to', '?'),
                           requested=requested, built=resolved, surface=surface, reasons=reasons))
    return result


def _wrapped_labels(layout, text, width=42, icon='NONE'):
    import textwrap
    for i, line in enumerate(textwrap.wrap(str(text), width=width) or ['']):
        layout.label(text=line, icon=icon if i == 0 else 'NONE')


class PS1_PT_plan_feedback(_PlanDetails, bpy.types.Panel):
    bl_label = "Last Build: Connections & Notes"
    bl_options = set()
    bl_order = 4

    @classmethod
    def poll(cls, context):
        return bool(scene_builds(context))

    def draw(self, context):
        lay = self.layout
        snapshot, name = build_snapshot(context)
        lay.label(text=name or "Latest build", icon='INFO')
        if not snapshot:
            lay.label(text="No detailed connection record in this build.")
            return
        labels = {k: label for k, label, _ in JOINS}
        labels.update(STAIRS="Stairs", PASSAGE="Passage", OPEN="Opening (the areas touch)")
        for item in join_feedback(snapshot):
            box = lay.box()
            _wrapped_labels(box, f"{item['source']} to {item['target']}")
            box.label(text="Requested: " + labels.get(item['requested'], item['requested']))
            box.label(text="Built: " + labels.get(item['built'], item['built']))
            if item['built'] == 'ARCH' and item['surface']:
                box.label(text="Surface: " + labels.get(item['surface'], item['surface'].title()))
            for reason in item['reasons']:
                _wrapped_labels(box, reason, icon='INFO')
        for warning in snapshot.get('partition_warnings', []):
            _wrapped_labels(lay, warning, icon='ERROR')
        lay.label(text="Stored result; rebuild after guide changes.", icon='INFO')


classes = (PS1_AreaSettings, PS1_PlanSettings, PS1_OT_plan_start, PS1_OT_plan_area_add, PS1_OT_plan_recipe,
           PS1_OT_plan_preview, PS1_OT_plan_build,
           PS1_OT_ledge_stack, PS1_PT_planner,
           PS1_PT_plan_construction, PS1_PT_plan_connections, PS1_PT_plan_output, PS1_PT_plan_feedback)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    from . import tracer
    tracer.register()
    bpy.types.Object.ps1_area = PointerProperty(type=PS1_AreaSettings)
    bpy.types.Scene.ps1_plan = PointerProperty(type=PS1_PlanSettings)


def unregister():
    from . import tracer
    tracer.unregister()
    del bpy.types.Scene.ps1_plan
    del bpy.types.Object.ps1_area
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
