# SPDX-License-Identifier: GPL-3.0-or-later
"""Curves first: draw a curve, keep it as the one thing you edit.

* Caves - Make from Curve > Cave, and the Curve Tools cave box, start a Live Cave (live_cave.py) on the curve. The
  older cave curves (a preview tube and a spine bake) are retired; old files keep their curves and previews.
* Tidy Curve - clean a freehand (Curve Draw) stroke into a tile-spaced Bezier.
* Make from Curve - one menu that turns a curve into a cave, path, ledge, river, wall, garden wall,
  bridge, stairs, stepping stones, mountain, backdrop, or a Build Ground region. (Its Palisade, a swept ridge
  profile, is retired: use Live Fence's Stakes or Battlement's Palisade style. A palisade curve in an older
  file is a PS1 Path with a Custom Profile, so it keeps working.) Picking a
  different kind later converts it: earlier results are hidden (kept), never deleted.
"""
import hashlib
import json
import math

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty
from mathutils import Vector

from . import contract
from .live_curves_core import (
    _resample_polyline, _drop_spikes,
    garden_profile, effective_scale_warning, DEFAULT_SPACING,
)
from .package import core


# Every live generator a guide curve can carry, by its node-group marker. Make from Curve takes all of them off before
# putting the new one on (or a Battlement, Fence or Revolve Profile guide made into a Path keeps its old generator under the new one),
# and Pause / Convert Live Curve to Mesh act on all of them. A new live curve kind adds its marker here.
# 'ps1_cave_preview' is the retired curve Cave's preview: an older file's cave curve made into something else loses it.
LIVE_MARKERS = ('ps1_cave_preview', 'ps1_version', 'ps1_spline_shape', 'ps1_live_bridge', 'ps1_live_architecture',
                'prototype_live_stepped_walk', 'ps1_live_stairs', 'ps1_live_revolve', 'ps1_live_battlement', 'ps1_live_fence',
                'ps1_live_cave', 'ps1_live_tunnel', 'ps1_live_drop_cave', 'ps1_live_room', 'ps1_section_loft')
def new_bezier_curve(name, splines_tiles, t, radius_scale=1.0):
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    cu.twist_mode = 'Z_UP'
    cu.resolution_u = 12
    for pts in splines_tiles:
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(len(pts) - 1)
        for bp, p in zip(sp.bezier_points, pts):
            bp.co = (p[0] * t, p[1] * t, p[2] * t)
            bp.radius = (p[3] if len(p) > 3 else 1.0) * radius_scale
            bp.handle_left_type = bp.handle_right_type = 'AUTO'
    return cu


def _edit_curve_roundtrip(context, ob, fn):
    """Run fn(ob) on the curve's data in Object Mode, then return to the mode we were in."""
    was_edit = ob.mode == 'EDIT'
    if was_edit:
        bpy.ops.object.mode_set(mode='OBJECT')
    try:
        return fn(ob)
    finally:
        if was_edit:
            bpy.ops.object.mode_set(mode='EDIT')


def _selected_points(ob):
    out = []
    for si, sp in enumerate(ob.data.splines):
        if sp.type == 'BEZIER':
            for pi, bp in enumerate(sp.bezier_points):
                if bp.select_control_point:
                    out.append((si, pi, bp))
        else:
            for pi, p in enumerate(sp.points):
                if p.select:
                    out.append((si, pi, p))
    return out


# ---------------------------------------------------------------------------
# Tidy Curve
# ---------------------------------------------------------------------------


class PS1_OT_tidy_curve(bpy.types.Operator):
    """Clean a freehand curve (Curve Draw or a messy edit): even points about a tile apart, heights
snapped to the Level Step, spikes removed. The original is kept as a hidden copy"""
    bl_idname = "ps1.tidy_curve"
    bl_label = "Tidy Curve"
    bl_options = {'REGISTER', 'UNDO'}

    spacing: FloatProperty(name="Point Spacing (tiles)", default=2.0, min=0.25, max=50.0,
                           description="Distance between the new control points. 1.5-3 keeps Spyro's broad turns")
    heights: EnumProperty(name="Heights", items=[
        ('AUTO', "Auto", "Closed curves (regions) go flat at their average height; open curves snap to the step"),
        ('SNAP', "Snap to Step", "Snap every point's height to the Level Step"),
        ('FLAT', "Flat", "Every point at the average height"),
        ('KEEP', "Keep", "Leave heights as drawn"),
    ], default='AUTO')
    step: FloatProperty(name="Level Step (tiles)", default=0.5, min=0.0, max=8.0,
                        description='Heights are rounded to steps this high. 0: not rounded')
    max_turn: FloatProperty(name="Max Turn", subtype='ANGLE', default=math.radians(115), min=math.radians(20),
                            max=math.radians(179), description="Points that turn sharper than this are removed (spikes)")
    corners: EnumProperty(name="Handles", items=[
        ('AUTO', "Smooth", "Auto handles: broad smooth turns"),
        ('VECTOR', "Sharp", "Vector handles: straight edges and crisp corners (built areas)"),
    ], default='AUTO')
    keep_original: BoolProperty(name="Keep Original (hidden)", default=True, description="Keep the curve you started from, hidden, so you can go back to it")

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        if ob is None or ob.type != 'CURVE':
            cls.poll_message_set('Select a curve to tidy (a path, cave or region curve)')
            return False
        return True

    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        t = api.tile_size(context)
        ob = context.active_object
        splines = api.sample_curve_splines(ob, resolution=12)
        if not splines:
            self.report({'ERROR'}, "The curve has no spline with two or more points, so there is nothing to tidy. "
                                   "Draw or extrude (E) more points first")
            return {'CANCELLED'}
        old = ob.data
        new = old.copy()
        new.splines.clear()
        new.dimensions = '3D'
        warn = []
        step = self.step * t
        # spaced and levelled in the world, where the tiles and the Level Step are: in the curve's own space an
        # origin off the step left every height off it, and a scaled curve's points came out a scale times too far apart
        M = ob.matrix_world
        to_local = M.inverted_safe()
        # A live cave's or tunnel's closed splines are its openings, vertex for vertex: they are kept as they are and
        # only the guide (and its branches) is tidied
        live_cave = ob.get('ps1_live_asset') in ('live_cave', 'live_tunnel')
        for pts, rad, cyc in splines:
            if live_cave and cyc:
                continue
            P, R = _resample_polyline([M @ p for p in pts], rad, self.spacing * t, cyc)
            if len(P) < 2:
                continue
            P, R = _drop_spikes(P, R, cyc, self.max_turn)
            mode = self.heights
            if mode == 'AUTO':
                mode = 'FLAT' if cyc else 'SNAP'
            if mode == 'FLAT':
                z = sum(p.z for p in P) / len(P)
                z = round(z / step) * step if step > 0 else z
                for p in P:
                    p.z = z
            elif mode == 'SNAP' and step > 0:
                for p in P:
                    p.z = round(p.z / step) * step
            if cyc:
                from . import ground as G
                if G.self_crosses([(p.x, p.y) for p in P]):
                    warn.append("a closed spline crosses itself - pull the crossing points apart")
            sp = new.splines.new('BEZIER')
            sp.bezier_points.add(len(P) - 1)
            for bp, p, r in zip(sp.bezier_points, P, R):
                bp.co = to_local @ p
                bp.radius = r
                bp.handle_left_type = bp.handle_right_type = self.corners
            sp.use_cyclic_u = cyc
        if not len(new.splines):
            bpy.data.curves.remove(new)
            self.report({'ERROR'}, f"Nothing left after tidying: the curve is shorter than one Point Spacing "
                                   f"({self.spacing:g} tiles). Lower Point Spacing in the Adjust Last Operation panel")
            return {'CANCELLED'}
        if live_cave:
            # a live cave's widths live in the guide points' tilt: carry them over from the nearest original point
            src = [(Vector(p.co[:3]), p.tilt) for sp_ in old.splines if not sp_.use_cyclic_u
                   for p in (sp_.bezier_points if sp_.type == 'BEZIER' else sp_.points)]
            for sp_ in new.splines:
                for bp in sp_.bezier_points:
                    bp.tilt = min(src, key=lambda x: (x[0] - bp.co).length)[1] if src else 0.0
            for sp_ in old.splines:                   # the openings, unchanged
                if not sp_.use_cyclic_u:
                    continue
                pts = sp_.bezier_points if sp_.type == 'BEZIER' else sp_.points
                mouth = new.splines.new('POLY')
                mouth.points.add(len(pts) - 1)
                for p_new, p_old in zip(mouth.points, pts):
                    co = p_old.co
                    p_new.co = (co[0], co[1], co[2], 1.0)
                mouth.use_cyclic_u = True
        before = sum(len(s.bezier_points) if s.type == 'BEZIER' else len(s.points) for s in old.splines)
        after = sum(len(s.bezier_points) for s in new.splines)
        if self.keep_original:
            keep = ob.copy()
            keep.data = old
            keep.name = ob.name + "_untidied"
            keep.modifiers.clear()
            for c in ob.users_collection:
                c.objects.link(keep)
            keep.hide_set(True)
            keep.hide_render = True
            keep['ps1_untidied_of'] = ob.name
        ob.data = new
        if not self.keep_original and old.users == 0:
            bpy.data.curves.remove(old)
        for w in warn:
            self.report({'WARNING'}, w)
        self.report({'INFO'}, f"Tidied: {before} points -> {after}"
                              + (" (original kept hidden)" if self.keep_original else ""))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Make from Curve (and Convert to)
# ---------------------------------------------------------------------------

CURVE_KINDS = [
    # (id, label, icon, group, description)
    ('CAVE', "Cave", 'MOD_SKIN', 'LIVE', "A Live Cave along the curve, its entrance at the first point"),
    ('PATH', "Path", 'CURVE_PATH', 'LIVE', "A flat walkway (PS1 Path)"),
    ('LEDGE', "Ledge", 'MOD_SOLIDIFY', 'LIVE', "A raised walkway with coursed walls down both sides"),
    ('RIVER', "River Channel", 'MOD_OCEAN', 'LIVE', "A trough with a water surface running down it"),
    ('WALL', "Wall", 'MOD_BUILD', 'LIVE', "A boundary or retaining wall with a flat cap"),
    ('BRIDGE', "Bridge", 'MOD_ARRAY', 'LIVE', "A deck with kerbs and a solid underside"),
    ('CLIFF', "Cliff", 'RNDCURVE', 'LIVE', "A live cliff, ledge and back slope; Alt+S sets height"),
    ('MOUNTAIN', "Mountain Face", 'RNDCURVE', 'LIVE', "A live one-sided mountain: a ridge with a broad back slope and optional peaks; Alt+S sets height"),
    ('RIDGE', "Mountain Ridge", 'RNDCURVE', 'LIVE', "The curve is the crest: slopes down both sides to the ground, peaks along it, the ends running down (Walkable; Ridge Look: Backdrop)"),
    ('BACKDROP', "Backdrop Hills", 'WORLD', 'LIVE', "Low, broad, varied hills with a long back slope, like the ring the Planner puts round a level (a Mountain guide with this look)"),
    ('GARDEN', "Garden Wall", 'MOD_BEVEL', 'LIVE', "A chamfered hedge or garden border, like Artisans' faceted profile"),
    ('TRACK', "Banked Track", 'FORCE_VORTEX', 'LIVE', "A raised run with low rims that leans into its bends, the outside "
                                                     "edge raised, like a racetrack (Bank Into Bends)"),
    ('STAIRS', "Stairs", 'SORT_ASC', 'LIVE', "A short flight of real treads, risers and cheek walls along the curve, as the original levels build them (rise 0.375 tiles)"),
    ('STEPPED_WALK', "Stepped Walk", 'MOD_ARRAY', 'LIVE', "Broad flat landings between chunky rises along the curve, with optional parapets"),
    ('STONES', "Stepping Stones", 'MESH_CYLINDER', 'LIVE', "Live stones along an editable curve"),
    ('LAND', "Ground Region", 'MESH_PLANE', 'GROUND', "A Build Ground land region (closes the curve)"),
    ('WATER', "Water Region", 'MOD_FLUIDSIM', 'GROUND', "A Build Ground water basin (closes the curve)"),
]
PATH_KINDS = ('PATH', 'LEDGE', 'RIVER', 'GARDEN', 'TRACK')       # the kinds made with the PS1 Path group
_KIND_ITEMS = [(k, lab, desc, icon, i) for i, (k, lab, icon, grp, desc) in enumerate(CURVE_KINDS)]
KIND_LABEL = {k: lab for k, lab, icon, grp, desc in CURVE_KINDS}
# Live pieces started from edges carry a kind of their own (no Make from Curve entry).
KIND_LABEL.update({'FENCE': 'Fence', 'CLIFF_WALK': 'Cliff Walk', 'ARCADE': 'Arch Arcade', 'LIVE_BRIDGE': 'Live Bridge',
                   'LIVE_CAVE': 'Live Cave', 'LIVE_TUNNEL': 'Live Tunnel'})

PROFILE_COLLECTION = "PS1 Profiles"


def _profile_object(context, key, pts_tiles, closed, t):
    """Share identical generated profiles, never replace data used by another path."""
    signature = json.dumps([float(t), bool(closed), [[float(x), float(z)] for x, z in pts_tiles]],
                           separators=(',', ':'), allow_nan=False)
    digest = hashlib.sha256(signature.encode('utf-8')).hexdigest()[:16]
    name = f"PS1 Profile {key[:28]} {digest}"
    ob = bpy.data.objects.get(name)
    if ob is not None and ob.type == 'MESH' and ob.get('ps1_profile_signature') == signature:
        return ob
    me = bpy.data.meshes.new(name)
    verts = [(x * t, 0.0, z * t) for x, z in pts_tiles]
    n = len(verts)
    edges = [(i, i + 1) for i in range(n - 1)] + ([(n - 1, 0)] if closed else [])
    me.from_pydata(verts, edges, [])
    # Blender suffixes a collision; even an unrelated object with this name stays untouched.
    ob = bpy.data.objects.new(name, me)
    coll = bpy.data.collections.get(PROFILE_COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(PROFILE_COLLECTION)
        context.scene.collection.children.link(coll)
    coll.objects.link(ob)
    coll.hide_render = True
    ob['ps1_profile_tile'] = t
    ob['ps1_profile_signature'] = signature
    ob.hide_render = True
    ob.hide_viewport = True
    return ob


def _outputs_of(curve):
    uid = curve.get('ps1_uid')
    out = []
    for o in bpy.data.objects:
        if o is curve:
            continue
        uids = json.loads(o.get('ps1_source_uids', '[]')) if o.get('ps1_source_uids') else []
        if (uid and uid in uids) or o.get('ps1_source') == curve.name or o.get('ps1_cave_source') == curve.name \
                or o.get('ps1_companion_of') == curve.name:
            out.append(o)
    return out


def curve_from_active(context, write=True):
    """The curve a Make/Convert acts on: the active curve, or the source curve of the active output. write=False
    for polls (contract._resolve)."""
    ob = context.active_object
    if ob is None:
        return None
    if ob.type == 'CURVE':
        return ob
    try:
        sources = contract.recorded_sources(ob, write)
    except (ValueError, TypeError, KeyError):
        sources = []        # unreadable source data (Start Here says so); the panels must still draw
    for s in sources:
        if s.type == 'CURVE':
            return s
    name = ob.get('ps1_source', '') or ob.get('ps1_companion_of', '')
    src = bpy.data.objects.get(name) if isinstance(name, str) else None
    return src if src is not None and src.type == 'CURVE' else None


def attach_live_group(context, curve, group, modifier_name, asset_id, kind=None, tile=None, values=None):
    """Put a script-built live group on a guide curve: a new modifier with the scene's Tile Size, neutral Tint and
    material (the Atlas Material, else the greybox preview) and `values` (input name -> value) on top. With `kind`
    the curve's previous live kind is cleared first (clear_curve_kind) and the curve marked with it. A failure before
    anything else changed removes the modifier and raises: the curve keeps whatever it was. Returns the modifier;
    the caller adds its own marks, then calls finish_live_curve."""
    api = core()
    t = tile or api.tile_size(context)
    st = context.scene.ps1_settings
    neutral = 0.5 if st.encoding == 'PS1' else 1.0
    settings = {'Tile Size': t, 'Tint': (neutral, neutral, neutral, 1.0),
                'Material': st.atlas_material or api.ensure_preview_material('Tint', st.encoding)}
    settings.update(values or {})
    mod = curve.modifiers.new(modifier_name, 'NODES')
    try:
        mod.node_group = group
        from . import ps1_modifier_ui
        ps1_modifier_ui(mod)
        for name, value in settings.items():
            api.gn_set(mod, api._iface_identifier(group, name), value)
    except Exception:
        curve.modifiers.remove(mod)
        raise
    if kind is not None:
        clear_curve_kind(context, curve, keep_modifiers=(mod,))
    curve['ps1_live_asset'] = asset_id
    if kind is not None:
        curve['ps1_curve_kind'] = kind
    curve['ps1_piece_tile'] = t
    return mod


def finish_live_curve(context, curve, mod):
    """The end of attach_live_group: the modifier shows in Edit Mode, the curve is shown, active and re-evaluated."""
    api = core()
    mod.show_in_editmode = True
    contract.reveal([curve])
    api._activate(context, curve)
    curve.data.update_tag()
    curve.update_tag(refresh={'DATA'})
    return mod


def _is_generator(m):
    """A live generator: a node modifier whose group carries one of LIVE_MARKERS."""
    return m.type == 'NODES' and m.node_group is not None and any(m.node_group.get(key) is not None
                                                                   for key in LIVE_MARKERS)


def generator_slot(curve, keep=()):
    """Where the curve's live generator stands in its modifier stack (the first one's place, `keep` left out), or 0
    when it has none: the place a new generator takes (place_generators)."""
    mods = [m for m in curve.modifiers if m not in keep]
    return next((i for i, m in enumerate(mods) if _is_generator(m)), 0)


def place_generators(curve, mods, slot):
    """Move the generators `mods`, in order, to `slot` of the curve's modifier stack; the user's own modifiers
    keep their order. Blender adds a modifier at the bottom: below a modifier of the user's (a Weld, an Array) a new
    generator no longer got the curve, and the piece showed nothing."""
    for i, m in enumerate(mods):
        at, to = curve.modifiers.find(m.name), min(slot + i, len(curve.modifiers) - 1)
        if 0 <= at != to:
            curve.modifiers.move(at, to)


def clear_curve_kind(context, curve, keep_outputs=(), keep_modifiers=()):
    """Undo what an earlier Make from Curve did - non-destructively: live modifiers come off the
    curve, and results built from it are hidden (kept). The generators in `keep_modifiers` (just added) take the place
    of the first one taken off, or the top of the stack."""
    slot = generator_slot(curve, keep_modifiers)
    for m in list(curve.modifiers):
        if m in keep_modifiers:continue
        if _is_generator(m):
            curve.modifiers.remove(m)
    place_generators(curve, keep_modifiers, slot)
    curve.ps1_spline_shape.enabled = False
    curve.ps1_live_bridge.enabled = False
    if 'ps1_live_asset' in curve:del curve['ps1_live_asset']
    hidden = 0
    for o in _outputs_of(curve):
        if o in keep_outputs:
            continue
        if o.get('ps1_companion_of') == curve.name:
            # unparented where it stands, with a curve of its own: a river's water dropped to the world origin,
            # and, hidden, still shared the guide's curve, which Apply Scale refuses to change
            world = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = world
            if o.data is not None and o.data == curve.data:
                o.data = o.data.copy()
            contract.retire(o)
            o['ps1_companion_of'] = ""
            o['ps1_retired_companion_of'] = curve.name
        else:
            contract.retire(o)
        hidden += 1
    return hidden


class PS1_OT_curve_make(bpy.types.Operator):
    """Turn the active curve into something. Run it again with another kind to convert: the earlier
result is hidden, not deleted"""
    bl_idname = "ps1.curve_make"
    bl_label = "Make from Curve"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name="Make", items=_KIND_ITEMS, default='PATH')
    width: FloatProperty(name="Width (tiles)", default=0.0, min=0.0, max=200.0,
                         description="0 = the kind's usual width (path 2, ledge 2, river 4, wall 1, bridge 3, garden wall 1.5, "
                                     "track 4)")
    height: FloatProperty(name="Height (tiles)", default=0.0, min=0.0, max=200.0,
                          description="0 = the kind's usual height (ledge 1, river bank 1, track 1, wall 3, cliff 6, mountain 6, "
                                      "backdrop hills 5)")

    @classmethod
    def poll(cls, context):
        if curve_from_active(context, write=False) is None:
            cls.poll_message_set('Select a curve, or a piece made from one (Shift+A > Curve adds a new curve)')
            return False
        return True

    def execute(self, context):
        from . import identity
        api = core()
        cu = curve_from_active(context)
        if cu is None:
            self.report({'ERROR'}, "Select a curve, or a piece made from one (Shift+A > Curve adds a new curve)")
            return {'CANCELLED'}
        if cu.library is not None or cu.data.library is not None or cu.override_library is not None:
            self.report({'WARNING'}, 'This curve is linked from another file; make it local (Object > Relations > Make Local) '
                                    'before converting it')
            return {'CANCELLED'}
        if self.kind in {'STAIRS','STEPPED_WALK','STONES'}:
            from .authoring import apply_native_curve
            try:apply_native_curve(context,cu,self.kind,self.width)
            except (ValueError,RuntimeError,OSError) as exc:
                self.report({'WARNING'},str(exc));return {'CANCELLED'}
            if self.kind=='STAIRS':
                from . import live_stairs
                mod=next((m for m in cu.modifiers if m.type=='NODES'),None)
                count=int(api.gn_get(mod,api._iface_identifier(mod.node_group,'Step Count'),5)) if mod else 5
                note=live_stairs.guide_turn_note(cu,count)
                if note:self.report({'WARNING'},note)
            return {'FINISHED'}
        if self.kind == 'CAVE':
            # the cave's refusals before anything changes: asked by the cave itself, they came after the curve's
            # generator was off and its results hidden, and a cancelled operator pushes no undo step to undo that
            from .live_cave import along_curve_problem
            problem = along_curve_problem(cu)
            if problem:
                self.report({'WARNING'}, problem)
                return {'CANCELLED'}
        identity.fix_copies()
        api._to_object_mode(context)
        t = api.tile_size(context)
        contract.reveal([cu])
        api._activate(context, cu)
        before = cu.get('ps1_curve_kind', '')
        slot = generator_slot(cu)                # the new generator goes where the old one stood
        hidden = clear_curve_kind(context, cu)
        W = self.width
        H = self.height
        k = self.kind
        res = {'FINISHED'}
        if k in {'WALL','CLIFF','MOUNTAIN','BACKDROP','RIDGE'}:
            from . import spline_shapes
            spline_shapes.enable(context,cu,'MOUNTAIN' if k=='BACKDROP' else k,W,H,look='BACKDROP' if k=='BACKDROP' else '')
            shape=cu.ps1_spline_shape
            if k=='RIDGE' and shape.end_taper<spline_shapes.LOOKS[shape.ridge_look]['end_taper']-1e-6:
                # on a short curve the look's End Taper met in the middle and the ridge lay on the floor
                self.report({'INFO'},f'{cu.name}: a short curve for a mountain ridge, so its ends come down over '
                            f'{shape.end_taper:.3g} tiles (End Taper) and the crest reaches its Height')
            if k=='RIDGE':
                # a curve that turns tightly holds a ridge down for five slope reaches either side of the
                # turn (the saddle that keeps its slopes walkable): say so, and which control lifts it
                share=spline_shapes.crest_share(context,cu)
                if share is not None and share<.6:
                    self.report({'WARNING'},f'{cu.name}: this curve turns too tightly for a ridge this wide, so its '
                                f'crest dips to {share*100:.0f}% of its Height. Lower Dip in Tight Bends to keep the '
                                'crest up (the inside slope steepens), or lower Slope Reach, or round the corner')
            bpy.ops.object.mode_set(mode='EDIT')
        elif k == 'CAVE':
            # a Live Cave along the curve (the older cave curves are retired); its entrance stands on the first point
            sizes = {'width': W} if W else {}
            if H:
                sizes['height'] = H
            if context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            res = bpy.ops.ps1.live_cave_add('EXEC_DEFAULT', use_curve=True, **sizes)
        elif k=='BRIDGE':
            from . import live_bridge
            live_bridge.enable(context,cu)
            if W:cu.ps1_live_bridge.width=W
        elif k in PATH_KINDS:
            prof = {'PATH': 'Flat', 'LEDGE': 'Ledge', 'RIVER': 'Trough', 'TRACK': 'Track'}.get(k, 'Custom')
            dw = {'PATH': 2.0, 'LEDGE': 2.0, 'RIVER': 4.0, 'GARDEN': 1.5, 'TRACK': 4.0}[k]
            dh = {'PATH': 1.0, 'LEDGE': 1.0, 'RIVER': 1.0, 'GARDEN': 1.5, 'TRACK': 1.0}[k]
            W = W or dw
            H = H or dh
            mod = api.add_path_modifier(cu, t, prof, W, 0)
            api.set_path_input(mod, "Height", H * t)
            if k == 'GARDEN':
                pob = _profile_object(context, f"{k.title()} {W:g}x{H:g}", garden_profile(W, H), False, t)
                api.set_path_input(mod, "Custom Profile", pob)
            if k == 'RIVER':
                self._river_water(context, cu, W, H, t)
            if k == 'TRACK':
                api.set_path_input(mod, "Bank Into Bends", True)      # (path group 12) leaning into its bends
            cu.update_tag()
        elif k in ('LAND', 'WATER'):
            for sp in cu.data.splines:
                sp.use_cyclic_u = True
            cu.ps1_region.kind = k
            if k == 'WATER':
                cu.ps1_region.edge = 'BANK'
            zs = [p.co.z for sp in cu.data.splines for p in (sp.bezier_points if sp.type == 'BEZIER' else sp.points)]
            if zs and max(zs) - min(zs) > 0.25 * t:
                self.report({'WARNING'}, "The curve isn't flat; Build Ground uses its average height. "
                                         "Tidy Curve (Heights: Flat) levels it")
        if 'FINISHED' not in res:
            return {'CANCELLED'}
        place_generators(cu, _live_modifiers(cu), slot)
        cu['ps1_curve_kind'] = k
        note = f"{cu.name}: {KIND_LABEL[k]}"
        if before and before != k:
            note += f" (was {KIND_LABEL.get(before, before)}; {hidden} earlier result(s) hidden, not deleted)"
        wide = ''
        if k in PATH_KINDS:
            from .path_group import path_overlap_note
            wide = path_overlap_note(cu)              # a path too wide for its curve says so, and where
            if not wide:
                # Width estimates cannot see every folded row. Check the
                # generated surface once at creation, never on panel redraw.
                from . import edit_common, mesh_workshop
                faults = mesh_workshop.piece_faults(context, cu)
                if faults:
                    wide = (f'The generated path has {edit_common.fault_words(faults)}. '
                            'Ease the bend or narrow the path, then use Check Before Baking')
        self.report({'WARNING'} if wide else {'INFO'}, note + (f"; {wide}" if wide else ''))
        return {'FINISHED'}

    def _river_water(self, context, cu, W, H, t):
        api = core()
        bank = min(H, 0.4 * W)
        level = 0.45 * H
        water_w = max(0.5, W - 2 * bank + 2 * bank * (level / max(H, 1e-6)))
        wob = bpy.data.objects.new(cu.name + "_water", cu.data)
        for c in cu.users_collection:
            c.objects.link(wob)
        wob.parent = cu
        wob.matrix_parent_inverse.identity()
        wob.location = (0.0, 0.0, level * t)
        wob['ps1_companion_of'] = cu.name
        wob['ps1_river_water'] = True
        contract.click_through(wob, True)
        mod = api.add_path_modifier(wob, t, 'Flat', water_w, max(1, round(water_w)))
        api.set_path_input(mod, "Height", 0.0)
        # its own material (the scene's atlas or the greybox, as add_path_modifier gives every path) and the water
        # role, so on the atlas it shows the water tile; the river beside it shares the curve but not the material
        api.set_path_roles(mod, 'water', 'water')



# The guides Add Path starts with, in tiles: along, across, up. Points four or more tiles apart, so a 4-tile river or
# track takes each bend without folding over itself.
PATH_ROUTES = {
    'BEND': [(0, 0, 0), (6, 0, 0), (11, 3, 0), (14, 8, 0)],
    'STRAIGHT': [(0, 0, 0), (6, 0, 0), (12, 0, 0)],
    'S_BEND': [(0, 0, 0), (6, 2, 0), (12, 6, 0), (18, 8, 0)],
    'CLIMB': [(0, 0, 0), (6, 0, 1), (12, 2, 2), (18, 6, 3)],
}


class PS1_OT_path_add(bpy.types.Operator):
    """Add a live path, raised ledge, river or banked track at the 3D cursor, with a guide curve to shape. Tab edits
the guide: G moves a point, E extends the route and Alt+S widens it there"""
    bl_idname = 'ps1.path_add'
    bl_label = 'Add Path'
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name='Type', default='PATH', description='What runs along the guide',
                       items=[(k, lab, desc, icon, i) for i, (k, lab, icon, grp, desc) in enumerate(
                           row for row in CURVE_KINDS if row[0] in ('PATH', 'LEDGE', 'RIVER', 'TRACK'))])
    route: EnumProperty(name='Route', default='BEND', description='The guide it starts with', items=[
        ('BEND', 'Bend', 'Runs ahead, then turns to one side'),
        ('STRAIGHT', 'Straight', 'A direct route'),
        ('S_BEND', 'S-Bend', 'Shifts to one side and straightens again'),
        ('CLIMB', 'Climb', 'Bends gently and rises 3 tiles')])
    width: FloatProperty(name='Width (tiles)', default=0.0, min=0.0, max=200.0,
                         description='0 = the usual width: path and ledge 2, river and track 4')
    height: FloatProperty(name='Height (tiles)', default=0.0, min=0.0, max=200.0,
                          description='0 = the usual height, 1. A flat path has no height of its own')
    size: FloatProperty(name='Route Scale', default=1.0, min=0.5, max=10.0,
                        description='Scale the route: longer, wider bends at the same path width')

    def execute(self, context):
        from .live_cave import _cursor_heading
        api = core()
        api._to_object_mode(context)
        cursor = context.scene.cursor
        turn = _cursor_heading(cursor)
        points = [tuple(turn @ (Vector((across, along, up)) * self.size)) for along, across, up in PATH_ROUTES[self.route]]
        name = next(row[1] for row in CURVE_KINDS if row[0] == self.kind)
        guide = bpy.data.objects.new(name, new_bezier_curve(name, [points], api.tile_size(context)))
        api._link(context, guide)
        guide.location = cursor.location
        for ob in context.selected_objects:
            ob.select_set(False)
        guide.select_set(True)
        context.view_layer.objects.active = guide
        context.view_layer.update()
        if 'FINISHED' not in bpy.ops.ps1.curve_make('EXEC_DEFAULT', kind=self.kind, width=self.width, height=self.height):
            bpy.data.objects.remove(guide)
            return {'CANCELLED'}
        self.report({'INFO'}, f'{guide.name}: Tab edits its guide. G moves a point, E extends it, Alt+S widens it there')
        return {'FINISHED'}


class PS1_MT_make_from_curve(bpy.types.Menu):
    bl_idname = "PS1_MT_make_from_curve"
    bl_label = "Make from Curve"

    def draw(self, context):
        lay = self.layout
        cu = curve_from_active(context, write=False)
        cur = cu.get('ps1_curve_kind', '') if cu else ''
        heads = {'LIVE': "Live (edit the curve, the shape follows)", 'BAKED': "Built once (Rebuild after edits)",
                 'GROUND': "Build Ground regions"}
        last = None
        for k, lab, icon, grp, desc in CURVE_KINDS:
            if grp != last:
                if last is not None:
                    lay.separator()
                lay.label(text=heads[grp])
                last = grp
            txt = lab + ("  (current)" if k == cur else "")
            lay.operator("ps1.curve_make", text=txt, icon=icon).kind = k


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------

def _live_modifiers(ob):
    return [m for m in ob.modifiers if _is_generator(m)]


# Enable Curve Generator's menu, named as Make from Curve names them. 'STEPS' is the Stairs id it has always had,
# kept (with each item's number) so a script or a saved setting that names it still works.
_GENERATOR_ITEMS = [('STEPS' if k == 'STAIRS' else k, lab, desc, icon, i)
                    for i, k in enumerate(('PATH', 'LEDGE', 'CAVE', 'WALL', 'STAIRS', 'STONES'))
                    for kk, lab, icon, grp, desc in CURVE_KINDS if kk == k]


class PS1_OT_toggle_live_curve(bpy.types.Operator):
    """Enable a chosen live profile on the selected curve, or pause the preview and keep the curve points"""
    bl_idname = 'ps1.toggle_live_curve'
    bl_label = 'Toggle Live Curve Generator'
    bl_options = {'REGISTER', 'UNDO'}
    enable: BoolProperty(name='Enable Live Curve', default=True,
                         description='Show the chosen live surface. Turn this off to hide its viewport and render preview')
    curve_type: EnumProperty(name='Curve Profile', items=_GENERATOR_ITEMS, default='PATH',
                             description='Live shape to use. Changing the profile can replace the current generator')
    spacing: FloatProperty(name='Segment Spacing', default=DEFAULT_SPACING, min=0.128, max=1000000,
                           options={'SKIP_SAVE'},
                           description='Length of each segment along the curve, in Blender units. A piece turned '
                                       'back on keeps its own spacing until this is changed; a new one starts at one '
                                       'tile. A Live Cave sets its own Ring Spacing')

    @classmethod
    def poll(cls, context):
        ob = context.object
        if ob is None or ob.type != 'CURVE':
            cls.poll_message_set('Select a curve to give it a live shape')
            return False
        if ob.library is not None:
            cls.poll_message_set('This curve is linked from another file; make it local (Object > Relations > Make Local) first')
            return False
        return True

    def execute(self, context):
        ob = context.object
        kind = 'STAIRS' if self.curve_type == 'STEPS' else self.curve_type
        if not self.enable:
            if ob.ps1_spline_shape.enabled:
                ob.ps1_spline_shape.preview = False
            for mod in _live_modifiers(ob):
                mod.show_viewport = mod.show_render = False
            ob['ps1_live_curve_enabled'] = False
            return {'FINISHED'}
        if ob.get('ps1_curve_kind') == kind and _live_modifiers(ob):
            for mod in _live_modifiers(ob):
                mod.show_viewport = mod.show_render = True
        else:
            result = bpy.ops.ps1.curve_make(kind=kind)
            if result != {'FINISHED'}:
                return result
        # Segment Spacing is written only when it was given (in Adjust Last Operation, or by a script), so a piece
        # turned back on keeps the spacing it had; otherwise it takes the piece's own, which Adjust Last Operation
        # then shows.
        given = self.properties.is_property_set('spacing')
        if kind == 'CAVE':
            pass                                  # a Live Cave sets its own Ring Spacing (Start Here, Detail)
        elif kind in {'WALL', 'CLIFF', 'MOUNTAIN', 'BACKDROP', 'RIDGE'}:
            shape = ob.ps1_spline_shape
            shape.preview = True
            if given:
                shape.segment_length = self.spacing / max(shape.tile, 1e-9)
            else:
                self.spacing = shape.segment_length * shape.tile
        else:
            api = core()
            path = api.get_path_modifier(ob)
            ident = api._iface_identifier(path.node_group, 'Segment Length') if path is not None else None
            if ident is not None and given:
                api.set_path_input(path, 'Segment Length', self.spacing)
                ob.update_tag()
            elif ident is not None:
                self.spacing = api.gn_get(path, ident)
        ob['ps1_live_curve_enabled'] = True
        ob['ps1_live_curve_type'] = self.curve_type
        warning = effective_scale_warning(tuple(ob.matrix_world.to_scale()))
        if warning:
            self.report({'WARNING'}, warning)
        return {'FINISHED'}


class PS1_OT_rebuild_live_curves(bpy.types.Operator):
    """Re-evaluate enabled curve generators in this view layer after a guide change.
Use the piece's Repair command when its generator is missing"""
    bl_idname = 'ps1.rebuild_live_curves'
    bl_label = 'Rebuild Live Curves'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        count = 0
        for ob in context.view_layer.objects:
            if ob.type == 'CURVE' and ob.get('ps1_curve_kind') and ob.get('ps1_live_curve_enabled', True):
                ob.update_tag()
                count += 1
        context.view_layer.update()
        self.report({'INFO'}, f'Refreshed {count} curve generator(s)' if count else 'No live curves in this scene to rebuild')
        return {'FINISHED'}


class PS1_PT_curves_first(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_main"
    bl_label = "Curve Tools: Paths & Caves"
    bl_order = 2
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        lay = self.layout
        ob = context.active_object
        lay.label(text="Draw a curve, then make a piece", icon='INFO')
        row = lay.row(align=True)
        row.scale_y = 1.3
        cu = curve_from_active(context, write=False)
        if cu is not None:
            warning = effective_scale_warning(tuple(cu.matrix_world.to_scale()))
            if warning:
                box = lay.box()
                box.alert = True
                box.label(text='Object or parent scale changes tile sizes', icon='ERROR')
                box.label(text='Apply Scale, or check the parent transform')
            row = lay.row(align=True)
            row.enabled = ob is cu
            row.operator_menu_enum('ps1.toggle_live_curve', 'curve_type', text='Enable Curve Generator')
            row.operator('ps1.rebuild_live_curves', text='Refresh', icon='FILE_REFRESH')
            row = lay.row(align=True)
            row.enabled = ob is cu and bool(_live_modifiers(cu))
            op = row.operator('ps1.bake_mesh', text='Bake Editable Mesh', icon='MESH_DATA')
            op.snap = False             # a live curve's mesh is already on its own tile grid
        made = cu is not None and bool(cu.get('ps1_curve_kind'))
        row.menu("PS1_MT_make_from_curve", icon='CURVE_DATA', text="Convert to..." if made else "Make from Curve")
        if cu is not None and cu.get('ps1_curve_kind'):
            lay.label(text=f"{cu.name} is a {KIND_LABEL.get(cu['ps1_curve_kind'], '?')}", icon='CHECKMARK')
        lay.operator("ps1.tidy_curve", icon='SMOOTHCURVE')

        box = lay.box()
        box.label(text="Caves (live; no opening needed)", icon='NODETREE')
        row = box.row(align=True)
        row.operator_menu_enum("ps1.live_cave_add", "shape", text="Live Cave", icon='ADD')
        along = row.operator("ps1.live_cave_add", text="Along Curve", icon='CURVE_PATH')
        along.use_curve = True
        box.operator_menu_enum('ps1.simple_cave_add', 'path', text='Simple Cave', icon='CURVE_BEZCURVE')
        row = box.row(align=True)
        row.operator('ps1.castle_corridor_add', text='Castle Corridor', icon='CURVE_PATH')
        corridor_curve = row.operator('ps1.castle_corridor_add', text='Along Curve', icon='CURVE_BEZCURVE')
        corridor_curve.use_curve = True
        box.operator("ps1.live_tunnel_between_floors", icon='CURVE_BEZCURVE')
        box.label(text="Edit Mode: Live Cave from Opening")


classes_base = [PS1_OT_tidy_curve, PS1_OT_curve_make, PS1_OT_path_add, PS1_MT_make_from_curve,
                PS1_OT_toggle_live_curve, PS1_OT_rebuild_live_curves,
                PS1_PT_curves_first]
_registered = []


def register():
    _registered.clear()
    for c in classes_base:
        bpy.utils.register_class(c)
        _registered.append(c)


def unregister():
    for c in reversed(_registered):
        bpy.utils.unregister_class(c)
    _registered.clear()
