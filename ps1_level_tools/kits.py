# SPDX-License-Identifier: GPL-3.0-or-later
"""Shapes you pick instead of draw.

* Footprint gallery - region outlines with thumbnails: basic shapes, plus terraces traced from
  real levels (Stone Hill, Town Square, Dark Hollow, Terrace Village, Tree Tops, Cliff Town,
  Dry Canyon, Alpine Ridge, Glimmer, Sunrise Spring, Sunny Villa). "Real size" uses the traced size.
* Tower builder - a Live Tower set up as a measured round or square tower: cone / dome / hip / flat roofs.
* Pedestal (stepped cap) - the Glimmer pedestal, a Live Revolve Profile. Fountain - a Sunny Villa-style basin, now a Live Revolve Profile
  set up as a fountain (see fountain_profile).
* Seat by Base - seated objects cut the ground by their base, not by their roof overhang.

Every face of a tower / pedestal gets a whole 0-1 tile UV the right way up (tile top at
the face top, fan triangles with the apex at the tile's top centre) and a 'ps1_part' face attribute
(foot, wall, window, door, band, eave, roof ...) so a tile tool such as Sprytile can select by part.
"""
import json
import math
import os

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty
from mathutils import Vector

from . import contract
from .package import core


FP_DIR = os.path.join(os.path.dirname(__file__), "footprints")
_FP = {}
_previews = None
_fp_enum_cache = []


def footprints():
    if not _FP:
        try:
            with open(os.path.join(FP_DIR, "footprints.json"), encoding="utf-8") as fh:
                _FP.update(json.load(fh))
        except (OSError, ValueError):
            pass
    return _FP


def _load_previews():
    global _previews
    if _previews is not None:
        return _previews
    try:
        import bpy.utils.previews as bpy_previews
        _previews = bpy_previews.new()
        for k in footprints():
            p = os.path.join(FP_DIR, k + ".png")
            if os.path.isfile(p):
                _previews.load(k, p, 'IMAGE')
    except Exception:  # no previews in background mode is fine
        _previews = None
    return _previews


def _fp_items(self, context):
    if _fp_enum_cache:
        return _fp_enum_cache
    pv = _load_previews()
    for i, (k, e) in enumerate(footprints().items()):
        icon = pv[k].icon_id if (pv is not None and k in pv) else 0
        desc = e.get("group", "")
        if e.get("level"):
            desc = f"Traced from {e['level']}: about {e.get('area', 0):.0f} square tiles, radius {e['radius']:.1f} tiles"
        elif e.get("area"):
            desc = f"{desc}: about {e['area']:.0f} square tiles, radius {e['radius']:.1f} tiles"
        _fp_enum_cache.append((k, e["label"], desc, icon, i))
    if not _fp_enum_cache:
        _fp_enum_cache.append(('blob', "Blob", "", 0, 0))
    return _fp_enum_cache


def footprint_loop(key, radius, rotation=0.0, mirror=False):
    """The footprint as (x, y) points (scene units) around the origin."""
    e = footprints().get(key)
    if e is None:
        e = {"points": [[math.cos(math.tau * i / 8), math.sin(math.tau * i / 8)] for i in range(8)]}
    c, s = math.cos(rotation), math.sin(rotation)
    out = []
    for x, y in e["points"]:
        if mirror:
            x = -x
        out.append(((x * c - y * s) * radius, (x * s + y * c) * radius))
    if mirror:
        out.reverse()
    return out


def default_radius(key):
    return footprints().get(key, {}).get("radius", 5.0)


def is_sharp(key):
    return bool(footprints().get(key, {}).get("sharp", False))


def closed_bezier(name, loop_xy, sharp):
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    add_closed_spline(cu, loop_xy, sharp)
    return cu


def add_closed_spline(cu, loop_xy, sharp):
    """A closed Bezier spline through the (x, y) loop at height 0, added to curve `cu`."""
    sp = cu.splines.new('BEZIER')
    sp.bezier_points.add(len(loop_xy) - 1)
    for bp, (x, y) in zip(sp.bezier_points, loop_xy):
        bp.co = (x, y, 0.0)
        bp.handle_left_type = bp.handle_right_type = 'VECTOR' if sharp else 'AUTO'
    sp.use_cyclic_u = True
    return sp


def copy_spline(cu, sp):
    """A copy of spline `sp` (its points, handles, radius and tilt, and its own settings) added to curve `cu`."""
    new = cu.splines.new(sp.type)
    if sp.type == 'BEZIER':
        new.bezier_points.add(len(sp.bezier_points) - 1)
        for a, b in zip(sp.bezier_points, new.bezier_points):
            b.handle_left_type, b.handle_right_type = a.handle_left_type, a.handle_right_type
            b.co, b.handle_left, b.handle_right = a.co, a.handle_left, a.handle_right
            b.radius, b.tilt, b.weight_softbody = a.radius, a.tilt, a.weight_softbody
            b.select_left_handle, b.select_control_point = a.select_left_handle, a.select_control_point
            b.select_right_handle, b.hide = a.select_right_handle, a.hide
    else:
        new.points.add(len(sp.points) - 1)
        for a, b in zip(sp.points, new.points):
            b.co, b.radius, b.tilt = a.co, a.radius, a.tilt
            b.weight_softbody, b.select, b.hide = a.weight_softbody, a.select, a.hide
    for attr in ('use_cyclic_u', 'resolution_u', 'use_smooth', 'material_index', 'order_u', 'use_endpoint_u',
                 'use_bezier_u', 'tilt_interpolation', 'radius_interpolation', 'hide'):
        setattr(new, attr, getattr(sp, attr))
    return new


def add_region(context, name, loop_xy, level_tiles, kind='LAND', edge='WALL', sharp=False, location=None,
               lean=0.0, bank=None, depth=None):
    """A Build Ground region curve from an (x, y) loop around `location` (default: 3D cursor)."""
    api = core()
    t = api.tile_size(context)
    cu = closed_bezier(name, loop_xy, sharp)
    ob = bpy.data.objects.new(name, cu)
    loc = Vector(location) if location is not None else context.scene.cursor.location.copy()
    ob.location = loc + Vector((0.0, 0.0, level_tiles * t))
    api._link(context, ob)
    rs = ob.ps1_region
    rs.kind = kind
    rs.edge = 'BANK' if (kind == 'WATER' and edge == 'AUTO') else (edge if edge != 'AUTO' else 'WALL')
    rs.lean = lean
    if bank is not None:
        rs.bank = bank
    if depth is not None:
        rs.depth = depth
    ob.show_in_front = True
    return ob


# ---------------------------------------------------------------------------
# Part meshes: towers, pedestals, fountains
# ---------------------------------------------------------------------------

PART_ROLE = {'foot': 'rock', 'wall': 'rock', 'window': 'rock', 'door': 'rock', 'band': 'rock',
             'eave_under': 'rock', 'eave': 'exterior', 'roof': 'exterior', 'roof_tip': 'exterior',
             'roof_top': 'paving', 'top': 'paving', 'tier_riser': 'rock', 'tier_top': 'paving',
             'tier_top2': 'paving', 'centre': 'paving', 'rim': 'paving', 'inner': 'rock', 'water': 'water',
             'pillar': 'rock', 'bowl': 'paving', 'bowl_side': 'rock'}


def _face_uvs(f):
    """Whole-tile UVs, the right way up (walls: tile top at the face top; fans: apex at top centre)."""
    cs = [l.vert.co for l in f.loops]
    c = sum(cs, Vector()) / len(cs)
    n = f.normal
    wall = abs(n.z) < 0.97
    if wall:
        right = Vector((0, 0, 1)).cross(n)
        right = right.normalized() if right.length > 1e-9 else Vector((1, 0, 0))
        up = n.cross(right).normalized()
        key = [((p - c).dot(right), (p - c).dot(up)) for p in cs]
    else:
        key = [((p - c).x, (p - c).y) for p in cs]
    if len(cs) == 3:
        top = max(range(3), key=lambda i: key[i][1])
        rest = sorted((i for i in range(3) if i != top), key=lambda i: key[i][0])
        uv = [None] * 3
        uv[top], uv[rest[0]], uv[rest[1]] = (0.5, 1), (0, 0), (1, 0)
        return uv
    if len(cs) == 4:
        # The tile's corners go round in the face's own order from its lower left corner. Choosing the upper right one
        # by itself could pick a neighbour of the lower left (a leaning quad, half a hexagon) and cross the tile over.
        s = [k[0] + k[1] for k in key]
        first = s.index(min(s))
        turn = sum(key[i - 1][0] * key[i][1] - key[i][0] * key[i - 1][1] for i in range(4))
        round_ = [(0, 0), (1, 0), (1, 1), (0, 1)] if turn >= 0 else [(0, 0), (0, 1), (1, 1), (1, 0)]
        return [round_[(i - first) % 4] for i in range(4)]
    # n-gons: planar projection into the unit square
    xs = [k[0] for k in key]
    ys = [k[1] for k in key]
    w = max(max(xs) - min(xs), 1e-9)
    h = max(max(ys) - min(ys), 1e-9)
    return [((k[0] - min(xs)) / w, (k[1] - min(ys)) / h) for k in key]


def part_mesh(name, verts, faces, parts, *, preserve_winding=False):
    """Mesh with 'ps1_part' (int, index into the object's ps1_parts list) and whole-tile UVs."""
    names = []
    bm = bmesh.new()
    bvs = [bm.verts.new(v) for v in verts]
    pl = bm.faces.layers.int.new('ps1_part')
    made = []
    for f, p in zip(faces, parts):
        try:
            nf = bm.faces.new([bvs[i] for i in f])
        except ValueError:
            continue
        if p not in names:
            names.append(p)
        nf[pl] = names.index(p)
        made.append(nf)
    # A setting of 0 (a flat foot, zero tier rise, no skirt) or a tier that has shrunk to its
    # minimum makes two rings coincide: the band between them has no area. Collapse just those
    # zero-length edges and zero-area faces, so the rings above and below join up. Faces that
    # merely touch, and the open edges a piece is meant to have, are left alone.
    if bm.verts:
        span = max(max(v.co.length for v in bm.verts), 1.0)
        bmesh.ops.dissolve_degenerate(bm, dist=1e-6 * span, edges=bm.edges[:])
    if preserve_winding:
        # Walkable interiors deliberately face into the room, even with a roof.
        bm.normal_update()
    else:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    uvl = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for lp, uv in zip(f.loops, _face_uvs(f)):
            lp[uvl].uv = uv
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    vals = [0] * len(me.polygons)
    me.attributes['ps1_part'].data.foreach_get('value', vals)
    roles = [PART_ROLE.get(names[v], 'rock') for v in vals]
    return me, names, roles


class _Geo:
    def __init__(self):
        self.verts, self.faces, self.parts = [], [], []

    def ring(self, pts):
        base = len(self.verts)
        self.verts.extend(pts)
        return list(range(base, base + len(pts)))

    def band(self, lo, hi, part_of):
        n = len(lo)
        for i in range(n):
            j = (i + 1) % n
            self.faces.append((lo[i], lo[j], hi[j], hi[i]))
            self.parts.append(part_of(i))

    def fan(self, ring, centre_co, part):
        c = len(self.verts)
        self.verts.append(centre_co)
        n = len(ring)
        for i in range(n):
            self.faces.append((ring[i], ring[(i + 1) % n], c))
            self.parts.append(part)


# Add Tower's measured towers. Add Tower once built a fixed mesh from them (with faces tagged window,
# door and band for tile tools); it now makes a Live Tower set up the same way (live_props.tower_values).
TOWER_PRESETS = {
    'TOWN_SQUARE': dict(sides=10, radius=1.6, courses=4, course=1.0, band=0.75, roof='CONE', roof_height=3.0,
                        roof_bands=3, overhang=1.22, rotation=0.0),
    'HUT': dict(sides=10, radius=1.4, courses=2, course=1.0, band=0.5, roof='CONE', roof_height=2.2,
                roof_bands=2, overhang=1.3, rotation=0.0),
    'DARK_HOLLOW': dict(sides=10, radius=1.2, courses=3, course=1.0, band=0.75, roof='CONE', roof_height=4.0,
                        roof_bands=4, overhang=1.2, rotation=0.0),
    'GLIMMER_DOME': dict(sides=8, radius=1.5, courses=3, course=1.0, band=0.75, roof='DOME', roof_height=2.0,
                         roof_bands=3, overhang=1.1, rotation=0.0),
    'SUNNY_BELL': dict(sides=4, radius=2.0, courses=4, course=1.0, band=0.75, roof='CONE', roof_height=1.8,
                       roof_bands=2, overhang=1.25, rotation=45.0),
    'SUNNY_HOUSE': dict(sides=4, radius=1.6, courses=2, course=1.0, band=0.5, roof='CONE', roof_height=1.2,
                        roof_bands=2, overhang=1.25, rotation=45.0),
}


def _apply_tower_preset(self, context):
    p = TOWER_PRESETS.get(self.preset)
    if p:
        for k, v in p.items():
            setattr(self, k, v)


def _finish_part_object(context, op, ob, me, names, roles, prev, light, footprint_xy):
    api = core()
    ob['ps1_parts'] = json.dumps(names)
    if footprint_xy:
        ob['ps1_footprint'] = json.dumps([[round(x, 6), round(y, 6)] for x, y in footprint_xy])
    ob.ps1_seat_base = True
    tint = (0.92, 0.88, 0.82)
    api._finish_generated(context, ob, [(tint[0] * l, tint[1] * l, tint[2] * l) for l in light] if light else None)
    contract.stamp(context, ob, op, [], roles=roles, previous=prev)
    api._activate(context, ob)


def _height_light(me, lo=0.62, hi=1.0):
    zs = [v.co.z for v in me.vertices]
    z0, z1 = min(zs), max(zs)
    return [lo + (hi - lo) * (z - z0) / max(z1 - z0, 1e-9) for z in zs]


class PS1_OT_tower_add(bpy.types.Operator):
    """Add a live tower at the 3D cursor: a Live Tower set up from a measured Spyro tower (or the values below) - a
body in courses, an eave hanging a quarter tile below its top and a cone, dome or hip roof, or a flat top. Every
setting stays live on its Live Tower modifier"""
    bl_idname = "ps1.tower_add"
    bl_label = "Add Tower"
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name="Preset", items=[
        ('CUSTOM', "Custom", "Use the values below"),
        ('TOWN_SQUARE', "Town Square tower", "10 sides, 4 courses and a band, terracotta cone"),
        ('HUT', "Round hut", "Short 10-sided hut with a wide cone roof (Terrace Village / Peace Keepers)"),
        ('DARK_HOLLOW', "Dark Hollow spire", "Narrow, tall spire roof"),
        ('GLIMMER_DOME', "Glimmer dome", "8 sides with a faceted dome"),
        ('SUNNY_BELL', "Sunny Villa bell tower", "Square, three faces a side, hip roof"),
        ('SUNNY_HOUSE', "Sunny Villa house", "Small square house with a hip roof"),
    ], default='TOWN_SQUARE', update=_apply_tower_preset)
    sides: IntProperty(name="Sides", default=10, min=4, max=32, description="4 = square (with Rotation 45)")
    rotation: FloatProperty(name="Rotation (degrees)", default=0.0, min=-360.0, max=360.0,
                            description='Turn the tower about its upright axis, so a corner or a flat side faces +X '
                                        '(a square tower: 45)')
    radius: FloatProperty(name="Radius (tiles)", default=1.6, min=0.2, max=50.0, description="Centre to corner")
    courses: IntProperty(name="Courses", default=4, min=1, max=40,
                         description="Rows of wall up the tower: Courses times Course Height is the wall's height")
    course: FloatProperty(name="Course Height (tiles)", default=1.0, min=0.1, max=10.0,
                          description='Height of each row of wall')
    band: FloatProperty(name="Band Course (tiles)", default=0.75, min=0.0, max=10.0,
                        description="One more course under the eave (0 = none); the body's rows share its height")
    roof: EnumProperty(name="Roof", items=[('CONE', "Cone / Hip", "Straight-sided roof (a square tower gets a hip roof)"),
                                           ('DOME', "Dome", "Rounded faceted dome"),
                                           ('FLAT', "Flat", "Flat top (walk on it)")], default='CONE')
    roof_height: FloatProperty(name="Roof Height (tiles)", default=3.0, min=0.1, max=50.0,
                               description='How high the roof rises above its eave, to its top. Not used by a Flat '
                                           'roof')
    roof_bands: IntProperty(name="Roof Bands", default=3, min=1, max=15,
                            description='Rows of faces up the roof, from the eave to the tip')
    overhang: FloatProperty(name="Eave Overhang", default=1.22, min=1.0, max=3.0,
                            description="The roof's width at the eaves as a multiple of the tower's: 1 is flush with "
                                        'the wall')
    rebuild: contract.rebuild_prop()

    def execute(self, context):
        from . import live_props
        api = core()
        api._to_object_mode(context)
        if self.preset != 'CUSTOM':
            # apply the preset once, then show it as Custom so F9 edits stick
            for k, v in TOWER_PRESETS[self.preset].items():
                setattr(self, k, v)
            self.preset = 'CUSTOM'
        prev = contract.previous_output(context, self)      # a tower mesh from before: the live one takes its place
        values = live_props.tower_values(self.sides, self.radius, self.courses, self.course, self.band, self.roof,
                                         self.roof_height, self.roof_bands, self.overhang)
        ob = live_props.add_prop(context, 'live_tower', values, self.rotation,
                                 matrix=prev.matrix_world.copy() if prev is not None else None)
        ob.name = 'Tower'
        if prev is not None:
            contract.retire(prev)
            api._activate(context, ob)
        self.report({'INFO'}, f"{ob.name}: a Live Tower. Its settings are on its Live Tower modifier")
        return {'FINISHED'}


def pedestal_profile(sides=8, radius=2.1, foot=0.75, trim=0.75, tiers=2, tier_rise=0.1875, ring=0.38):
    """The Glimmer pedestal's profile in tiles, (radius, height) bottom to top: a foot course, a trim course, then
    shallow tiers stepping in to the centre (each tier's ring a fraction of the radius, never narrower than 6% of
    it), made safe to revolve (kitpieces.clean_profile)."""
    from . import kitpieces
    R = radius
    pts, z = [(R, 0.0)], 0.0
    for h in (foot, trim):
        if h > 0:
            z += h
            pts.append((R, z))
    r = R
    for _k in range(tiers):
        r_in = max(r - ring * R, 0.06 * R)
        pts.append((r_in, z))
        z += tier_rise
        pts.append((r_in, z))
        r = r_in
    return kitpieces.clean_profile(pts + [(0.0, z)], sides)


class PS1_OT_pedestal_add(bpy.types.Operator):
    """Add a live octagonal pedestal with a stepped cap (after the Glimmer pedestal) at the 3D cursor, a Live Revolve
Profile: a foot course, a trim course, then shallow tiers rising to the centre. Tab edits the profile; Sides, Rotation
and the roles are on the Revolve Profile modifier"""
    bl_idname = "ps1.pedestal_add"
    bl_label = "Add Pedestal"
    bl_options = {'REGISTER', 'UNDO'}

    sides: IntProperty(name="Sides", default=8, min=3, max=32,
                       description='Sides of the polygon; they stay editable on the Revolve Profile modifier')
    radius: FloatProperty(name="Radius (tiles)", default=2.1, min=0.2, max=50.0,
                          description='Radius of the foot and trim courses, centre to corner; the tiers step in from '
                                      'it')
    foot: FloatProperty(name="Foot Course (tiles)", default=0.75, min=0.0, max=10.0,
                        description='Height of the bottom course, below the trim')
    trim: FloatProperty(name="Trim Course (tiles)", default=0.75, min=0.0, max=10.0,
                        description="The top course: gold trim on Glimmer")
    tiers: IntProperty(name="Tiers", default=2, min=0, max=4, description="Raised rings on the cap")
    tier_rise: FloatProperty(name="Tier Rise (tiles)", default=0.1875, min=0.0, max=2.0,
                             description="Height of each tier; 3/16 of a tile matches the Glimmer pedestal")
    ring: FloatProperty(name="Ring Width", default=0.38, min=0.05, max=0.9,
                        description="Each tier's ring as a fraction of the radius")
    rotation: FloatProperty(name="Rotation (degrees)", default=22.5, min=-720.0, max=720.0,
                            description='Turn the polygon so a corner or a flat side faces +X')
    rebuild: contract.rebuild_prop()

    def execute(self, context):
        from . import kitpieces
        api = core()
        api._to_object_mode(context)
        prev = contract.previous_output(context, self)      # a pedestal mesh from before: the live one takes its place
        prof = pedestal_profile(self.sides, self.radius, self.foot, self.trim, self.tiers, self.tier_rise, self.ring)
        ob = kitpieces.live_shell(context, 'Pedestal', prof, self.sides, self.rotation, 'paving', 'rock',
                                  matrix=prev.matrix_world.copy() if prev is not None else None)
        ob['ps1_pedestal'] = True
        if prev is not None:
            contract.retire(prev)
            api._activate(context, ob)
        self.report({'INFO'}, f"{ob.name}: live pedestal, top at {prof[-1][1]:.3g} tiles. Tab edits its profile; "
                              "Sides, Rotation and roles are on its Revolve Profile modifier")
        return {'FINISHED'}


# Fountain: a Live Revolve Profile set up as a fountain. Add Fountain once built a fixed mesh; it was clean
# at its defaults but not everywhere (4 of 81 settings in a seeded sweep: a bowl wider than the basin passing through
# its rim, a pillar wider than the basin, T-junctions on a small basin), and nothing could be changed after. It is now
# the revolved shell (one profile curve, Tab edits it) with the basin's water at the foot of its inner wall (Pool Role)
# and the bowl's water in its middle (Centre Role). Fountains made before are plain meshes and stay as they are;
# Rebuild or Adjust Settings on one makes a live fountain in its place (the old mesh is hidden, not deleted).

def fountain_profile(radius, wall, rim, water_drop, pillar, pillar_radius, pillar_height, bowl):
    """The fountain's profile in tiles, (radius, height) bottom to top, and whether it ends in a bowl of water: the
    basin's outer wall, its rim, the inner wall down to the water, then the pillar and its bowl (or the water across
    the middle). The pillar stays inside the basin, the bowl wider than the pillar, and a bowl that is not above the
    rim inside the basin, so nothing passes through anything."""
    gap = 1.0 / 16.0                         # the narrowest ring step: well clear of Check Level Mesh's 0.02
    R = radius
    ri = min(max(R - rim, 0.1 * R, 2 * gap), R - gap)
    zt = wall
    zw = zt - max(water_drop, gap)
    prof = [(R, 0.0), (R, zt), (ri, zt), (ri, zw)]
    pr = min(pillar_radius, ri * 0.8, ri - gap)
    if not pillar or pr < gap:
        return prof + [(0.0, zw)], False
    top = zw + pillar_height
    prof += [(pr, zw), (pr, top)]
    br = max(bowl, pr * 1.25, pr + 2 * gap)
    if top < zt + 0.05:                      # level with the rim or below it: the bowl stays inside the basin
        br = min(br, ri - gap)
    if bowl <= 1e-6 or br < pr + 2 * gap:
        return prof + [(0.0, top)], False
    lip = 0.25
    return prof + [(br, top + lip), (min(br * 0.8, br - gap), top + lip), (0.0, top + 0.12)], True


class PS1_OT_fountain_add(bpy.types.Operator):
    """Add a fountain at the 3D cursor: a live revolved shell with an octagonal basin, a coping rim, water at the foot
of the inner wall and a centre pillar with a bowl. Tab edits its profile; Sides, Rotation and its roles are on the
Revolve Profile modifier"""
    bl_idname = "ps1.fountain_add"
    bl_label = "Add Fountain"
    bl_options = {'REGISTER', 'UNDO'}

    sides: IntProperty(name="Sides", default=8, min=3, max=32,
                       description='Sides of the basin, pillar and bowl; they stay editable on the Revolve Profile '
                                   'modifier')
    radius: FloatProperty(name="Radius (tiles)", default=1.8, min=0.3, max=50.0,
                          description="The basin's outer wall, centre to corner")
    wall: FloatProperty(name="Basin Wall (tiles)", default=0.5, min=0.05, max=10.0,
                        description="Height of the basin's outer wall")
    rim: FloatProperty(name="Rim Width (tiles)", default=0.35, min=0.05, max=5.0,
                       description='Width of the rim along the top of the basin wall')
    water_drop: FloatProperty(name="Water Below Rim (tiles)", default=0.25, min=0.0, max=5.0,
                              description="At least 1/16 tile (the Sunny Villa fountain's lip), so the water has an "
                                          "inner wall to stand at")
    pillar: BoolProperty(name="Centre Pillar", default=True,
                         description='A pillar in the middle of the basin, with a bowl on top')
    pillar_radius: FloatProperty(name="Pillar Radius (tiles)", default=0.3, min=0.05, max=10.0,
                                 description="The centre pillar's radius, held inside the basin: at most 0.8 of the "
                                             "inner wall's radius")
    pillar_height: FloatProperty(name="Pillar Height (tiles)", default=1.25, min=0.1, max=20.0,
                                 description='How far the pillar rises above the water in the basin; the bowl sits on '
                                             'top')
    bowl: FloatProperty(name="Bowl Radius (tiles)", default=0.7, min=0.0, max=10.0, description="0 = no bowl")
    rotation: FloatProperty(name="Rotation (degrees)", default=22.5, min=-720.0, max=720.0,
                            description='Turn the polygon so a corner or a flat side faces +X')
    rebuild: contract.rebuild_prop()

    def execute(self, context):
        from . import live_revolve
        api = core()
        api._to_object_mode(context)
        prev = contract.previous_output(context, self)      # a fountain mesh from before: the live one takes its place
        prof, bowl = fountain_profile(self.radius, self.wall, self.rim, self.water_drop, self.pillar,
                                      self.pillar_radius, self.pillar_height, self.bowl)
        water = contract.ROLES.index('water')
        values = {'Sides': self.sides, 'Rotation (degrees)': math.fmod(self.rotation, 360.0),
                  'Top Role': contract.ROLES.index('paving'), 'Side Role': contract.ROLES.index('rock'),
                  'Pool Role': water, 'Centre Role': water if bowl or not self.pillar else -1}
        ob = live_revolve.add_shell(context, 'Fountain', prof, values,
                                    matrix=prev.matrix_world.copy() if prev is not None else api._cursor_matrix(context))
        ob['ps1_fountain'] = True
        if prev is not None:
            contract.retire(prev)
            api._activate(context, ob)
        self.report({'INFO'}, f"{ob.name}: live fountain. Tab edits its profile; Sides, Rotation and roles are on its "
                              "Revolve Profile modifier")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Footprint gallery operators
# ---------------------------------------------------------------------------

_KIND = [('LAND', "Land", "Ground at this level (a terrace if higher than around it)"),
         ('WATER', "Water", "A water basin"), ('HOLE', "Hole", "An opening")]
_EDGE = [('WALL', "Wall", "Vertical coursed wall with a crisp top edge (Spyro's default ledge)"),
         ('CAPPED', "Capped Wall", "The same wall shape as Wall; the ring of ground faces along its top lip uses the "
                                   "Paving surface instead of Grass. Only the surface role changes, no geometry, "
                                   "so it shows only where Paving and Grass look different"),
         ('BANK', "Bank", "A slope of the given width, spreading from the outline toward the lower side")]
_CORNERS = [('DEFAULT', "Shape's Own", "Traced and angular shapes keep sharp corners; blobs stay smooth"),
            ('SMOOTH', "Smooth", "Auto handles"), ('SHARP', "Sharp", "Straight edges between points")]


class PS1_KitSettings(bpy.types.PropertyGroup):
    footprint: EnumProperty(name="Footprint", items=_fp_items)
    fp_radius: FloatProperty(name="Radius (tiles)", default=0.0, min=0.0, max=500.0,
                             description="0 = the shape's own size (traced shapes: their real size)")
    fp_kind: EnumProperty(name="Region", items=_KIND, default='LAND')
    fp_level: FloatProperty(name="Level (tiles)", default=0.0)
    fp_edge: EnumProperty(name="Edge", items=_EDGE, default='WALL')
    fp_corners: EnumProperty(name="Corners", items=_CORNERS, default='DEFAULT')
    fp_rotation: FloatProperty(name="Rotation", subtype='ANGLE', default=0.0)


class PS1_OT_footprint_add(bpy.types.Operator):
    """Add a region curve in the chosen footprint shape at the 3D cursor. Edit its points afterwards
like any region"""
    bl_idname = "ps1.footprint_add"
    bl_label = "Add Footprint"
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name="Shape", items=_fp_items)
    radius: FloatProperty(name="Radius (tiles)", default=0.0, min=0.0, max=500.0,
                          description="0 = the shape's own size")
    kind: EnumProperty(name="Region", items=_KIND, default='LAND')
    level: FloatProperty(name="Level (tiles)", default=0.0, min=-1000.0, max=1000.0,
                         description="The outline's height: the level its ground is built at")
    edge: EnumProperty(name="Edge", items=_EDGE, default='WALL')
    corners: EnumProperty(name="Corners", items=_CORNERS, default='DEFAULT')
    rotation: FloatProperty(name="Rotation", subtype='ANGLE', default=0.0, min=math.radians(-720), max=math.radians(720),
                            description='Turn the shape about its centre, anticlockwise seen from above')
    mirror: BoolProperty(name="Mirror", default=False, description='Mirror the shape left to right')

    def invoke(self, context, event):
        ks = context.scene.ps1_kit
        self.shape = ks.footprint
        self.radius, self.kind, self.level = ks.fp_radius, ks.fp_kind, ks.fp_level
        self.edge, self.corners, self.rotation = ks.fp_edge, ks.fp_corners, ks.fp_rotation
        return self.execute(context)

    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        t = api.tile_size(context)
        r = (self.radius or default_radius(self.shape)) * t
        loop = footprint_loop(self.shape, r, self.rotation, self.mirror)
        sharp = is_sharp(self.shape) if self.corners == 'DEFAULT' else self.corners == 'SHARP'
        label = footprints().get(self.shape, {}).get("label", self.shape)
        ob = add_region(context, label.split(":")[-1].strip().title().replace(" ", "_"), loop, self.level,
                        self.kind, self.edge, sharp)
        ob['ps1_footprint_key'] = self.shape
        api._activate(context, ob)
        self.report({'INFO'}, f"{label}: radius {r / t:.1f} tiles, {len(loop)} points")
        return {'FINISHED'}


class PS1_OT_footprint_apply(bpy.types.Operator):
    """Give the selected closed curves (regions or plan areas) the chosen footprint shape, keeping each
one's centre, size and settings. A hidden copy of each old outline is kept"""
    bl_idname = "ps1.footprint_apply"
    bl_label = "Apply Shape to Selected"
    bl_options = {'REGISTER', 'UNDO'}

    shape: EnumProperty(name="Shape", items=_fp_items)
    keep_size: BoolProperty(name="Keep Size", default=True,
                            description="Fit the shape to each curve's present size. Off: the shape's own size")
    corners: EnumProperty(name="Corners", items=_CORNERS, default='DEFAULT')
    rotation: FloatProperty(name="Rotation", subtype='ANGLE', default=0.0, min=math.radians(-720), max=math.radians(720),
                            description="Turn the new shape about each curve's centre, anticlockwise seen from above")

    def invoke(self, context, event):
        ks = context.scene.ps1_kit
        self.shape, self.corners, self.rotation = ks.footprint, ks.fp_corners, ks.fp_rotation
        return self.execute(context)

    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        t = api.tile_size(context)
        n = left = 0
        for ob in list(context.selected_objects):
            if ob.type != 'CURVE':
                continue
            # every closed spline is an outline of its own (Build Ground builds each one), so each is reshaped about
            # its own centre, at its own size and height: the first spline alone dropped the others, or was an open one
            outlines, others = [], []
            for sp in ob.data.splines:
                pts = [Vector(p.co[:3]) for p in (sp.bezier_points if sp.type == 'BEZIER' else sp.points)]
                if not sp.use_cyclic_u or len(pts) < 3:
                    others.append(sp)
                    continue
                c = sum(pts, Vector()) / len(pts)
                r_now = sum(math.hypot(p.x - c.x, p.y - c.y) for p in pts) / len(pts)
                # footprints are normalised to max radius 1; match the mean radius instead
                unit = footprint_loop(self.shape, 1.0)
                mean_unit = sum(math.hypot(x, y) for x, y in unit) / len(unit)
                r = (r_now / max(mean_unit, 1e-6)) if self.keep_size else default_radius(self.shape) * t
                outlines.append((c, footprint_loop(self.shape, r, self.rotation)))
            if not outlines:
                continue
            left += len(others)
            old_data = ob.data
            if context.scene.ps1_settings.keep_earlier_builds:
                keep = ob.copy()
                keep.data = ob.data
                if 'ps1_uid' in keep:
                    del keep['ps1_uid']
                keep.name = ob.name + "_before_shape"
                keep.modifiers.clear()
                # This is a hidden comparison outline, not another plan area.
                # Otherwise Preview and Build Plan include both shapes.
                if 'ps1_plan_area' in keep:
                    del keep['ps1_plan_area']
                for col in ob.users_collection:
                    col.objects.link(keep)
                keep.hide_set(True)
                keep.hide_render = True
            sharp = is_sharp(self.shape) if self.corners == 'DEFAULT' else self.corners == 'SHARP'
            # a copy keeps the curve's own settings; the reshaped outlines come first (the first spline is the one an
            # area is read from), then any open or short spline, kept as it was
            new = old_data.copy()
            new.splines.clear()
            new.dimensions = '3D'
            for c, loop in outlines:
                for p in add_closed_spline(new, [(x + c.x, y + c.y) for x, y in loop], sharp).bezier_points:
                    p.co.z = c.z
            for sp in others:
                copy_spline(new, sp)
            ob.data = new
            if old_data.users == 0 and not old_data.use_fake_user:
                bpy.data.curves.remove(old_data)
            ob['ps1_footprint_key'] = self.shape
            n += 1
        if not n:
            self.report({'WARNING'}, "None of the selected objects is a closed curve with three or more points. Select region "
                                     "or plan area curves (Alt+C closes an open curve)")
            return {'CANCELLED'}
        kept = context.scene.ps1_settings.keep_earlier_builds
        said = f"Reshaped {n} curve(s); " + ("old outlines kept hidden" if kept else "outlines replaced")
        if left:
            said += f"; kept {left} spline(s) that are open or have under three points as they were"
        self.report({'INFO'}, said)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Seat by base (used by Build Ground's cutter_loops)
# ---------------------------------------------------------------------------

def _hull(pts):
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def base_loops(ob, world_xyz, tile, faces=None):
    """Footprint loops from an object's BASE: its recorded footprint, or the convex hull of each
    cluster of vertices near its lowest point (so an arch's two feet stay two footprints). With `faces` (vertex index
    lists), a cluster is the base vertices joined by the faces' edges: each stone of a Stone Cluster, each foot of an
    arch, is its own footprint however close they stand."""
    M = ob.matrix_world
    fp = ob.get('ps1_footprint')
    if fp:
        try:
            loop = [(M @ Vector((x, y, 0.0))).to_2d() for x, y in json.loads(fp)]
            return [[(p.x, p.y) for p in loop]]
        except (ValueError, TypeError):
            pass
    if not world_xyz:
        return []
    zmin = min(p[2] for p in world_xyz)
    if faces:
        # joined by edges, not by distance: stones closer than 0.6 tile shared one hull (the floor between them
        # cut away), and a Row's stones a tile apart came out as no footprint at all, so the whole piece's outline cut
        # the ground
        base = {i for i, p in enumerate(world_xyz) if p[2] <= zmin + 0.15 * tile}
        links = {i: set() for i in base}
        for face in faces:
            for a, c in zip(face, list(face[1:]) + [face[0]]):
                if a in base and c in base and a != c:
                    links[a].add(c)
                    links[c].add(a)
        loops, seen = [], set()
        for start in base:
            if start in seen or not links[start]:
                continue
            group, todo = [], [start]
            seen.add(start)
            while todo:
                i = todo.pop()
                group.append((world_xyz[i][0], world_xyz[i][1]))
                for j in links[i]:
                    if j not in seen:
                        seen.add(j)
                        todo.append(j)
            h = _hull(group)
            if len(h) >= 3:
                loops.append(h)
        if loops:
            return loops
    near = [(p[0], p[1]) for p in world_xyz if p[2] <= zmin + 0.15 * tile]
    # cluster by distance
    rest = list(set(near))
    loops = []
    while rest:
        seed = rest.pop()
        cl = [seed]
        grow = True
        while grow:
            grow = False
            for q in list(rest):
                if any((q[0] - c[0]) ** 2 + (q[1] - c[1]) ** 2 <= (0.6 * tile) ** 2 for c in cl):
                    cl.append(q)
                    rest.remove(q)
                    grow = True
        h = _hull(cl)
        if len(h) >= 3:
            loops.append(h)
    return loops


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------

class PS1_PT_kits(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_main"
    bl_label = "Ground Outlines"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 3

    def draw(self, context):
        lay = self.layout
        ks = context.scene.ps1_kit
        lay.label(text="Footprints: terrain outlines", icon='CURVE_DATA')
        lay.label(text="Add an outline, then fill it with faces.")
        lay.template_icon_view(ks, "footprint", show_labels=True, scale=5.0, scale_popup=4.0)
        e = footprints().get(ks.footprint, {})
        if e.get("level"):
            lay.label(text=f"Traced: {e.get('area', 0):.0f} sq tiles, radius {e['radius']:.1f}", icon='IMPORT')
        col = lay.column(align=True)
        col.prop(ks, "fp_radius", text="Radius (0 = shape's own)")
        col.prop(ks, "fp_rotation")
        row = lay.row(align=True)
        row.prop(ks, "fp_kind", text="")
        row.prop(ks, "fp_edge", text="")
        lay.prop(ks, "fp_level")
        lay.prop(ks, "fp_corners")
        row = lay.row(align=True)
        row.scale_y = 1.2
        row.operator("ps1.footprint_add", icon='ADD')
        row.operator("ps1.footprint_apply", text="Apply Shape", icon='MOD_SHRINKWRAP')
        from .ground_ops import draw_build_ground
        draw_build_ground(lay, context, text="Fill Selected Footprint(s)")
        lay.label(text="Fill, then F9: spacing and triangles.")

        ob = context.active_object
        if ob is not None and ob.type == 'MESH':
            lay.prop(ob, "ps1_seat_base", text=f"Seat '{ob.name}' by its Base")


classes = (PS1_KitSettings, PS1_OT_tower_add, PS1_OT_pedestal_add, PS1_OT_fountain_add, PS1_OT_footprint_add,
           PS1_OT_footprint_apply, PS1_PT_kits)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.ps1_kit = PointerProperty(type=PS1_KitSettings)
    bpy.types.Object.ps1_seat_base = BoolProperty(
        name="Seat by Base", default=False,
        description="Build Ground cuts the ground under this object's base (its lowest vertices), not under its "
                    "whole outline - so a roof overhang or an arch's span doesn't cut a hole")


def unregister():
    global _previews
    del bpy.types.Object.ps1_seat_base
    del bpy.types.Scene.ps1_kit
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    if _previews is not None:
        try:
            import bpy.utils.previews as bpy_previews
            bpy_previews.remove(_previews)
        except Exception:
            pass
        _previews = None
    _fp_enum_cache.clear()
