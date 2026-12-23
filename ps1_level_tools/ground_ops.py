# SPDX-License-Identifier: GPL-3.0-or-later
"""Ground & Water: the Blender side (region settings, stair markers, Build Ground)."""
import json
import math

import bmesh
import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty
from mathutils import Vector

from . import contract
from . import ground as G
from .build_session import BuildSession
from .package import core


# ---------------------------------------------------------------------------
# Per-object settings
# ---------------------------------------------------------------------------

def _source_changed(self, context):
    """A region curve's or stair marker's settings changed: rebuild its Grounds if Rebuild While Editing is on (a
    property change is not a depsgraph update, so the handler would not see it)."""
    ob = getattr(self, 'id_data', None)
    scene = getattr(context, 'scene', None)
    if ob is None or scene is None or not getattr(getattr(scene, 'ps1_settings', None), 'ground_live', False):
        return
    note_changed(scene, {ob.name})


class PS1_RegionSettings(bpy.types.PropertyGroup):
    kind: EnumProperty(update=_source_changed, name="Region", items=[
        ('LAND', "Land", "Ground at this curve's height. Higher than the land around it = a terrace; "
                         "lower = a sunken area"),
        ('WATER', "Water", "A basin: water surface at this curve's height, bed below it by Depth"),
        ('HOLE', "Hole", "No ground inside: a pit or the edge of the level. Its wall drops by Depth and "
                         "the bottom stays open"),
    ], default='LAND')
    edge: EnumProperty(update=_source_changed, name="Edge", items=[
        ('WALL', "Wall", "Vertical coursed wall with a crisp top edge (Spyro's default ledge)"),
        ('CAPPED', "Capped Wall", "The same wall shape as Wall; the ring of ground faces along its top lip uses the "
                                  "Paving surface instead of Grass. Only the surface role changes, no geometry, "
                                  "so it shows only where Paving and Grass look different"),
        ('BANK', "Bank", "A slope of the given width, spreading from the curve toward the lower side"),
    ], default='WALL')
    bank: FloatProperty(update=_source_changed, name="Bank Width (tiles)", default=1.5, min=0.1, max=50.0,
                        description="How far the slope spreads. 1.5 tiles over a 1-tile rise is about 34 degrees; "
                                    "Spyro 1's walkable banks sit around 36")
    lean: FloatProperty(update=_source_changed, name="Lean (degrees)", default=0.0, min=0.0, max=45.0,
                        description="Tilt a Wall back from vertical; its foot spreads toward the lower side. "
                                    "Spyro 1 varies by level: built levels (Town Square, Haunted Towers) are about "
                                    "90% upright, natural ones (Peace Keepers, Wizard Peak) lean back about 7-12 "
                                    "degrees. Ignored on a wall with stairs")
    depth: FloatProperty(update=_source_changed, name="Depth (tiles)", default=1.0, min=0.0, max=100.0,
                         description="Water: bed depth below the surface. Hole: how far the wall drops")
    rings: IntProperty(update=_source_changed, name="Expand Rings", default=0, min=0, max=12,
                       description="Terrace rings grown from this curve, stepping evenly between its level and the "
                                   "ground round it (snapped to the Level Step). 0: none")
    ring_width: FloatProperty(update=_source_changed, name="Ring Width (tiles)", default=2.0, min=0.25, max=50.0,
                              description="How wide each ring is")
    ring_dir: EnumProperty(update=_source_changed, name="Rings", items=[
        ('OUT', "Outward", "Rings outside the curve: a raised curve becomes a stepped hill, a sunken one a funnel"),
        ('IN', "Inward", "Ledges inside the curve, and the curve's own area moves in: a pit or pond with ledges "
                         "down into it, or a stepped top on a raised curve"),
    ], default='OUT')
    ring_edge: EnumProperty(update=_source_changed, name="Ring Edge", items=[
        ('SAME', "Same as Curve", "The rings' edges are like this curve's edge"),
        ('WALL', "Wall", "Upright walls between the rings (Spyro terraces)"),
        ('BANK', "Bank", "Walkable slopes between the rings, Bank Width wide"),
    ], default='SAME')


class PS1_StairSettings(bpy.types.PropertyGroup):
    width: FloatProperty(update=_source_changed, name="Width (tiles)", default=2.75, min=0.25, max=50.0,
                         description="Terrace Village's arch stairs are 2.75 wide")
    max_rise: FloatProperty(update=_source_changed, name="Max Rise (tiles)", default=0.5, min=0.03, max=0.75,
                            description="Steps are added until each rise is at most this. Spyro 1 stair "
                                        "risers measure 0.5 tile, 90% under 0.7")
    tread: FloatProperty(update=_source_changed, name="Tread (tiles)", default=0.875, min=0.1, max=10.0,
                         description="Depth of each step. Spyro 1 stair flights measure about 0.85 tile "
                                     "(Terrace Village 0.87)")
    across: IntProperty(update=_source_changed, name="Faces Across", default=3, min=1, max=16)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def is_region_curve(ob):
    return (ob is not None and ob.type == 'CURVE' and any(sp.use_cyclic_u for sp in ob.data.splines)
            and not ob.get('ps1_plan_area') and not ob.get('ps1_plan_route'))


def is_marker(ob):
    return ob is not None and ob.type == 'EMPTY' and bool(ob.get('ps1_stair_marker'))


def live_guide(ob):
    """What a curve guides when it is not a region, else '': a live piece's guide (a Path, Wall, Bridge, cave...) or
    a Level Planner guide. Set Region leaves these alone: closing one turns a walkway or a wall into a loop."""
    if ob is None or ob.type != 'CURVE':
        return ''
    if ob.get('ps1_plan_area') or ob.get('ps1_plan_route'):
        return 'a Level Planner guide'
    kind = ob.get('ps1_curve_kind')
    if isinstance(kind, str) and kind:
        return f"a live {kind.replace('LIVE_', '').replace('_', ' ').title()} guide"
    from .live_bake_check import is_live_piece
    if ob.get('ps1_companion_of') or is_live_piece(ob):
        return "a live piece's guide"
    return ''


def curve_loops_world(ob):
    """[(points_xy, mean_z, z_spread)] for every closed spline, world space."""
    out = []
    for pts, rad, cyc in core().sample_curve_splines(ob, resolution=12):
        if not cyc:
            continue
        W = [ob.matrix_world @ p for p in pts]
        zs = [w.z for w in W]
        out.append(([(w.x, w.y) for w in W], sum(zs) / len(zs), max(zs) - min(zs)))
    return out


def last_level_step(context):
    """The Level Step Build Ground last ran with, so the panel's level readout matches it."""
    try:
        return context.window_manager.operator_properties_last("ps1.build_ground").height_step
    except (AttributeError, RuntimeError, KeyError):
        return 0.5


def snap_height(z, step):
    return round(z / step) * step if step > 0 else z


def level_label(context, ob, step_tiles):
    t = core().tile_size(context)
    loops = curve_loops_world(ob)
    if not loops:
        return "Open curve: Land, Water or Hole closes it"
    z = snap_height(loops[0][1], step_tiles * t)
    tilt = "  (tilted: uses the average)" if loops[0][2] > 0.25 * t else ""
    return f"Level {z / t:+.2f} tiles{tilt}"


def cutter_parts(context, ob, tile):
    """An object to seat: (its outline loops, its lowest z, each loop's own lowest z, why it has none: 'rides' (it
    stands on its parent, which is seated), 'upright' (its faces all stand upright, covering no ground) or 'empty' (no
    faces), '' when it has loops; or 'ring N' when its outline closes round N square tiles of ground, which the cut
    takes too)."""
    if ob.get('ps1_rides_parent'):
        return [], 0.0, [], 'rides'      # stands on its parent (a glide ledge's tower): the parent is seated
    dg = context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    try:
        me = ev.to_mesh()
    except RuntimeError:
        return [], 0.0, [], 'empty'
    if me is None or not len(me.polygons):
        ev.to_mesh_clear()
        return [], 0.0, [], 'empty'
    M = ob.matrix_world
    W = [M @ v.co for v in me.vertices]
    xy = [(w.x, w.y) for w in W]
    faces = [list(p.vertices) for p in me.polygons]
    base = min(w.z for w in W)
    ev.to_mesh_clear()
    loops = None
    if ob.get('ps1_footprint') or getattr(ob, 'ps1_seat_base', False):
        # Seat by Base: cut by the base (recorded footprint, or the hull of each cluster of lowest
        # vertices), so a roof overhang or an arch's span doesn't cut the ground away
        from . import kits
        loops = [G.make_ccw(L) for L in kits.base_loops(ob, [tuple(w) for w in W], tile, faces) or []] or None
    inside = []
    if loops is None:
        loops = G.footprint_loops(xy, faces, tile, enclosed=inside)
    if not loops:
        return [], base, [], 'upright'
    ring = sum(abs(G.signed_area(L)) for L in inside) / (tile * tile)
    return loops, base, _loop_bases(loops, W, tile), f'ring {ring:.0f}' if ring >= 1.0 else ''


def _loop_bases(loops, W, tile):
    """Each outline's own lowest point, the lowest of the object's points inside it or on it: an object standing on
    two levels (a step and its landing, a hut over a terrace) has each part's opening checked at its own height."""
    import numpy as np
    P = np.array([(w.x, w.y) for w in W], dtype=np.float64)
    Z = np.array([w.z for w in W], dtype=np.float64)
    out = []
    for L in loops:
        A = np.asarray(L, dtype=np.float64)[:, :2]
        on = G.points_in_poly(P, A)
        B = np.roll(A, -1, axis=0)
        D = B - A
        L2 = np.maximum((D * D).sum(axis=1), 1e-300)
        for s in range(0, len(P), 1024):                # and the points on its outline
            Q = P[s:s + 1024, None, :]
            t = np.clip(((Q - A) * D).sum(axis=2) / L2, 0.0, 1.0)
            gap = np.hypot(*(Q - (A + t[:, :, None] * D)).transpose(2, 0, 1)).min(axis=1)
            on[s:s + 1024] |= gap < 1e-4 * tile
        out.append(float(Z[on].min()) if on.any() else float(Z.min()))
    return out


def cutter_loops(context, ob, tile):
    """(outline loops, lowest z) of an object to seat: no loops for one standing on its parent, or with no faces, or
    none lying flat."""
    loops, base, _bases, _why = cutter_parts(context, ob, tile)
    return loops, base


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class PS1_OT_region_set(bpy.types.Operator):
    """Set what the selected closed curves are: Land, Water or Hole"""
    bl_idname = "ps1.region_set"
    bl_label = "Set Region"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name="Region", items=[('LAND', "Land", ""), ('WATER', "Water", ""), ('HOLE', "Hole", "")])

    @classmethod
    def poll(cls, context):
        if any(o.type == 'CURVE' for o in context.selected_objects):
            return True
        cls.poll_message_set('Select one or more curves to set as Land, Water or Hole')
        return False

    def execute(self, context):
        n = 0
        for o in context.selected_objects:
            if live_guide(o):
                self.report({'WARNING'}, f"'{o.name}' is {live_guide(o)}, not a region, so it was left as it is: add "
                                         "a separate closed curve (Land, Water or Hole above)")
                continue
            if o.type == 'CURVE':
                o.ps1_region.kind = self.kind
                if self.kind == 'WATER':
                    o.ps1_region.edge = 'BANK'
                    o.ps1_region.depth = max(o.ps1_region.depth, 0.5)
                elif self.kind == 'HOLE':
                    o.ps1_region.edge = 'WALL'
                    o.ps1_region.depth = 2.0 if o.ps1_region.depth <= 1.0 else o.ps1_region.depth
                if not any(sp.use_cyclic_u for sp in o.data.splines):
                    for sp in o.data.splines:
                        sp.use_cyclic_u = True
                n += 1
        if not n:
            return {'CANCELLED'}
        self.report({'INFO'}, f"{n} curve(s) set to {self.kind.title()}")
        return {'FINISHED'}


class PS1_OT_region_curve_add(bpy.types.Operator):
    """Add a closed region curve (a rounded blob, 3D cursor at its centre). Edit it in top view;
move it up or down to set its level"""
    bl_idname = "ps1.region_curve_add"
    bl_label = "Add Region Curve"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(name="Region", items=[('LAND', "Land", ""), ('WATER', "Water", ""), ('HOLE', "Hole", "")],
                       default='LAND',
                       description='What Build Ground makes of it: Land is ground at its level (a terrace if higher '
                                   'than around it), Water a basin, Hole an opening')
    radius: FloatProperty(name="Radius (tiles)", default=6.0, min=0.5, max=500.0,
                          description='How far the outline reaches from the 3D cursor (it wobbles a little in and '
                                      'out)')
    level: FloatProperty(name="Level (tiles)", default=0.0, min=-1000.0, max=1000.0,
                         description="Height relative to the 3D cursor. Land higher than its surroundings is a terrace")
    points: IntProperty(name="Points", default=8, min=3, max=64,
                        description='Control points round the outline: more give finer control when you edit it')

    def execute(self, context):
        core()._to_object_mode(context)
        t = core().tile_size(context)
        cu = bpy.data.curves.new("Region", 'CURVE')
        cu.dimensions = '3D'
        sp = cu.splines.new('BEZIER')
        sp.bezier_points.add(self.points - 1)
        R = self.radius * t
        for i, bp in enumerate(sp.bezier_points):
            a = math.tau * i / self.points
            wob = 1.0 + 0.12 * math.sin(3 * a + 0.7)
            bp.co = (R * wob * math.cos(a), R * wob * math.sin(a), 0.0)
            bp.handle_left_type = bp.handle_right_type = 'AUTO'
        sp.use_cyclic_u = True
        name = {'LAND': "Land", 'WATER': "Water", 'HOLE': "Hole"}[self.kind]
        ob = bpy.data.objects.new(name, cu)
        ob.location = context.scene.cursor.location + Vector((0, 0, self.level * t))
        core()._link(context, ob)
        ob.ps1_region.kind = self.kind
        if self.kind == 'WATER':
            ob.ps1_region.edge = 'BANK'
        elif self.kind == 'HOLE':
            ob.ps1_region.depth = 2.0
        ob.show_in_front = True
        core()._activate(context, ob)
        return {'FINISHED'}


class PS1_OT_stair_marker_add(bpy.types.Operator):
    """Add a stair marker at the 3D cursor. Put it near a terrace wall: Build Ground cuts a flight
into the nearest Wall or Capped Wall edge, between the two levels"""
    bl_idname = "ps1.stair_marker_add"
    bl_label = "Mark Terrain Stair Connection"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        core()._to_object_mode(context)
        t = core().tile_size(context)
        ob = bpy.data.objects.new("Stairs", None)
        ob.empty_display_type = 'CONE'
        ob.empty_display_size = 0.6 * t
        ob.location = context.scene.cursor.location
        ob['ps1_stair_marker'] = True
        ob.show_in_front = True
        core()._link(context, ob)
        core()._activate(context, ob)
        return {'FINISHED'}


def compute(context, s, curves, markers, cutters, report):
    """Regions, stair markers and cutters from the source objects, built with the settings in `s` (the Build Ground
    operator, or its recipe when the ground rebuilds while editing). Returns the BuildResult; raises GroundError."""
    api = core()
    t = api.tile_size(context)
    spacing = s.spacing * t
    regions = []
    for o in curves:
        loops = curve_loops_world(o)
        rs = o.ps1_region
        for k, (xy, z, spread) in enumerate(loops):
            loop = G.make_ccw(G.resample_closed(xy, spacing,
                                                corners=not G.offsets_foot(rs.edge, rs.bank * t, rs.lean)))
            name = o.name if len(loops) == 1 else f"{o.name}#{k + 1}"
            if spread > 0.25 * t:
                report({'WARNING'}, f"'{name}' isn't flat (its points differ by {spread / t:.2f} tiles). "
                                         "A region is level, so it uses the average height; use a Bank edge "
                                         "for a slope")
            regions.append(G.Region(name, loop, snap_height(z, s.height_step * t), rs.kind, rs.edge,
                                    rs.bank * t, rs.depth * t, lean=rs.lean, rings=rs.rings,
                                    ring_width=rs.ring_width * t, ring_dir=rs.ring_dir, ring_edge=rs.ring_edge))
    mks = [G.StairMarker(m.name, (m.matrix_world.translation.x, m.matrix_world.translation.y),
                         m.ps1_stair.width * t, m.ps1_stair.max_rise * t, m.ps1_stair.tread * t,
                         m.ps1_stair.across) for m in markers]
    cts = []
    for c in cutters:
        loops, base, bases, why = cutter_parts(context, c, t)
        if loops:
            cts.append(G.Cutter(c.name, loops, base, bases))
            if why.startswith('ring '):
                report({'WARNING'}, f"'{c.name}' closes round {why[5:]} square tiles of ground, and Build Ground "
                                    "cuts an object's whole outline, so the ground inside goes too. To keep it, "
                                    "split the ring into pieces that don't close (each is seated on its own)")
        elif why == 'rides':
            report({'INFO'}, f"'{c.name}' stands on '{c.parent.name if c.parent else 'its parent'}', not on the "
                             "ground, so it needs no opening of its own")
        elif why == 'upright':
            report({'INFO'}, f"'{c.name}' covers no ground (its faces all stand upright), so there is nothing to cut "
                             "for it; it stands on the ground as it is")
        else:
            report({'WARNING'}, f"'{c.name}' has no faces, so there is nothing to seat in the ground; skipped. "
                               "Deselect it, or give it faces")
    res = G.build(regions, mks, cts, spacing, t, s.course * t, rolling=s.rolling * t,
                  rolling_size=s.rolling_size * t, seed=s.seed, fill=s.fill,
                  level_step=s.height_step * t)

    quantum = api.quantum(context) if context.scene.ps1_settings.snap else 0.
    if s.fill == 'RINGS' or res.stats.get('ringed'):
        G.fit_bank_corners(res, t, quantum)
    if quantum:
        drop_collapsing_faces(res, quantum, t)
    return res


class PS1_OT_build_ground(bpy.types.Operator):
    """Build walkable ground from the selected closed curves (regions), stair markers and objects to
seat. Each curve's height sets its level; regions nest by containment. Makes a new Ground object
(and a separate Water object) and hides the curves and markers"""
    bl_idname = "ps1.build_ground"
    bl_label = "Build Ground"
    bl_options = {'REGISTER', 'UNDO'}

    spacing: FloatProperty(name="Spacing (tiles)", default=1.0, min=0.25, max=16.0,
                           description="Quad size. 1 tile = playable terrain; 2 tiles = Town Square floors")
    course: FloatProperty(name="Wall Course (tiles)", default=1.0, min=0.125, max=16.0,
                          description="Target row height on walls/banks between nested regions at different levels. "
                                      "Smaller = more rows. Does not raise a floor or add an outer skirt. A stair flight adds "
                                      "rows at its step heights only on the wall columns beside it")
    height_step: FloatProperty(name="Level Step (tiles)", default=0.5, min=0.0, max=8.0,
                               description="Curve heights snap to multiples of this (Spyro terraces use 0.5 tile). "
                                           "0 = use exact heights")
    rolling: FloatProperty(name="Rolling (tiles)", default=0.0, min=0.0, max=4.0,
                           description="Gentle rise and fall inside each area; edges, walls and stairs stay exact")
    rolling_size: FloatProperty(name="Rolling Size (tiles)", default=8.0, min=1.0, max=200.0,
        description="Scale of the bumps: larger = broader and gentler. At Spacing 1, try Size 4-8 first")
    seed: IntProperty(name="Seed", default=0, description='Another set of the bumps Rolling adds')
    shade: BoolProperty(name="Tint Shading", default=True, options={'HIDDEN'})
    show_topology: BoolProperty(name="Show Topology", default=True,
                                description="Show the new ground's edges in the viewport, so its rings and grid can "
                                            'be checked')
    triangulate: BoolProperty(name="Generate Triangle Faces", default=False,
        description="Split filled quads into triangles. Leave off for a quad-dominant editable surface")
    hide_sources: BoolProperty(name="Hide Curves & Markers", default=True,
                               description='Hide the outline curves and markers the ground was built from (they stay '
                                           'in the file, for building again)')
    fill: EnumProperty(name="Fill", items=[
        ('RINGS', "Rings", "A world grid in the middle of each area and a loop that follows every boundary"),
        ('LATTICE', "Lattice (Spyro 1)",
         "The world grid runs right up to every wall: grid points slide onto the curve and a cell the curve "
         "crosses corner to corner splits into two triangles, so open ground stays a clean grid. Banks, "
         "leaning walls and walls with stairs keep the ring fill"),
    ], default='RINGS', options={'SKIP_SAVE'})
    rebuild: contract.rebuild_prop()

    @classmethod
    def poll(cls, context):
        if (any(is_region_curve(o) for o in context.selected_objects)
                or contract.rebuild_poll(context, cls.bl_idname)):
            return True
        cls.poll_message_set('Select one or more closed region curves (Alt+C closes a curve), or a Ground to rebuild. '
                             'Level Planner areas are built with Build Plan')
        return False

    def draw(self, context):
        col = self.layout.column(align=True)
        col.prop(self, "fill")
        for p in ("spacing", "course", "height_step", "rolling", "rolling_size", "seed", "show_topology", "triangulate", "hide_sources"):
            col.prop(self, p)
        col.separator()
        col.label(text="Wall Course: rows on height transitions.", icon='INFO')
        col.label(text="A single floor has no wall or outer skirt.")

    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        sel = list(context.selected_objects)
        act = context.active_object
        own = contract.is_output_of(act, self)
        # the fill is the scene's, chosen beside the button that names it, unless the call gives one (F9, a
        # script, a rebuild from its recipe, which keeps the fill it was built with)
        if not self.properties.is_property_set('fill'):
            self.fill = context.scene.ps1_settings.ground_fill
        if self.rebuild or (own and not any(is_region_curve(o) for o in sel)):
            # Rebuild from Recipe, or only a Ground selected: rebuild it from what it recorded
            if not own:
                self.report({'ERROR'}, "Rebuild from Recipe needs a Ground made by Build Ground: select it, or select region "
                                       "curves to build a new one")
                return {'CANCELLED'}
            prev = act
            problem = contract.source_problem(context, prev)
            if problem:
                self.report({'ERROR'}, problem)
                return {'CANCELLED'}
            sources = contract.recorded_sources(prev)
        else:
            # a fresh build from the selection; a selected old Ground is replaced (hidden, kept)
            prev = act if own and act.select_get() else None
            sources = sel
        curves = [o for o in sources if is_region_curve(o)]
        markers = [o for o in sources if is_marker(o)]
        cutters = [o for o in sources if o not in curves and o not in markers
                   and o.type in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'} and not o.get('ps1_water_of')
                   and o.get('ps1_op') != 'ps1.build_ground'
                   # live curve things (paths, walls, bridges, caves) and plan guides lie ON the ground
                   and not (o.type == 'CURVE' and (o.get('ps1_curve_kind') or o.get('ps1_companion_of')))
                   and not o.get('ps1_plan_area') and not o.get('ps1_plan_route')]
        if not curves:
            self.report({'ERROR'}, "None of the selected curves is a closed region curve. Close one with Alt+C (Level "
                                   "Planner areas are built with Build Plan instead)")
            return {'CANCELLED'}
        earlier = []
        if not context.scene.ps1_settings.keep_earlier_builds:
            source_set = set(curves + markers + cutters)
            earlier = [o for o in context.scene.objects if o != prev and o.get('ps1_op') == contract.op_id(self)
                       and len(json.loads(o.get('ps1_sources', '[]'))) == len(source_set)
                       and set(contract.recorded_sources(o)) == source_set]
        try:
            res = compute(context, self, curves, markers, cutters, self.report)
        except G.GroundError as exc:
            if len(exc.problems) > 1:
                for n, problem in enumerate(exc.problems, 1):
                    self.report({'ERROR'}, f"Build Ground problem {n} of {len(exc.problems)}: {problem}")
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        with BuildSession(context) as session:
            ground = self._make_object(context, "Ground", res.verts, res.faces, res.light, res.roles,
                                       res.bands, res.uvs)
            G_ports = {k: v for k, v in res.ports.items()}
            contract.stamp(context, ground, self, curves + markers + cutters, roles=None, ports=G_ports,
                           previous=prev)
            remember_build(ground)
            water = None
            if res.water_faces:
                water = self._make_object(context, ground.name + "_Water", res.water_verts, res.water_faces,
                                          [1.0] * len(res.water_verts), ['water'] * len(res.water_faces))
                contract.set_roles(context, water, ['water'] * len(water.data.polygons))
                contract.link_water(ground, water)
            old_water = contract.water_of(prev)
            # in the old ground's collections: rebuilt from a plan build, it landed in the active collection,
            # where View Plan Version and the next Build Plan (which hide a build's collection whole) never hid it
            _take_place_of(context, ground, prev)
            _take_place_of(context, water, old_water or prev)
            if old_water is not None:
                contract.retire(old_water)
            if self.hide_sources:
                for o in curves + markers:
                    contract.retire(o)
            else:
                contract.reveal(curves + markers)
            api._activate(context, ground)
            session.commit()
        for old in earlier:
            companion = contract.water_of(old)
            contract.retire(old)
            if companion:
                contract.retire(companion)
            contract.finish_replacement(context, old, [companion] if companion else [])
        contract.finish_replacement(context, prev, [old_water] if old_water else [])
        api._activate(context, ground)
        for w in res.warnings:
            self.report({'WARNING'}, w)
        # the fill each area got (a Lattice build keeps rings on an area too small or too tight for the
        # lattice), for the panel to say; and what Check Level Mesh would find, said now rather than at export
        ground['ps1_ground_fill_areas'] = json.dumps({k: res.stats[k] for k in ('lattice', 'ringed') if k in res.stats})
        faults = ground_faults(context, ground)
        if faults:
            # the Rings fill is only worth suggesting on a Lattice build
            self.report({'WARNING'}, f"Check Level Mesh finds {faults} in the new Ground. Select it and run Check "
                                     "Level Mesh to see where. Check for outlines that nearly touch. Move them "
                                     "apart or narrow the bank. "
                                     + ("You can also try the Rings fill." if self.fill == 'LATTICE' else
                                        "Try Fit Ground Outlines for T-junctions at tight polygon corners."))
        q = sum(1 for f in ground.data.polygons if len(f.vertices) == 4)
        self.report({'INFO'}, f"Ground: {api._tri_count(ground.data)} tris, {100 * q // max(1, len(ground.data.polygons))}% quads, "
                              f"{res.stats.get('stairs', 0)} stair flight(s), {res.stats.get('seated', 0)} seated object(s)"
                              + (", water" if water else "")
                              + (f", lattice on {res.stats['lattice']} of "
                                 f"{res.stats['lattice'] + res.stats['ringed']} area(s)" if 'lattice' in res.stats else ""))
        return {'FINISHED'}

    def _make_object(self, context, name, verts, faces, light, roles, bands=None, uvs=None):
        api = core()
        st = context.scene.ps1_settings
        t = api.tile_size(context)
        bm = bmesh.new()
        bvs = [bm.verts.new(v) for v in verts]
        rl = bm.faces.layers.int.new('ps1_surface_role')
        bl = bm.faces.layers.int.new('ps1_band')
        uvl = bm.loops.layers.uv.new("UVMap")
        planar = []
        for k, (f, r) in enumerate(zip(faces, roles)):
            try:
                nf = bm.faces.new([bvs[i] for i in f])
            except ValueError:
                continue
            nf[rl] = contract.ROLES.index(r)
            nf[bl] = bands[k] if bands else 0
            given = uvs[k] if uvs else None
            if given:
                # keyed by vertex, so the UVs survive orient_up flipping the face
                by_vert = {bvs[i]: uv for i, uv in zip(f, given)}
                for lp in nf.loops:
                    lp[uvl].uv = by_vert[lp.vert]
            else:
                planar.append(nf)
        G.orient_up(bm)
        # everything else: one texture repeat per tile, top-down on flat faces, along the face on the rest
        for f in planar:
            n = f.normal
            for lp in f.loops:
                co = lp.vert.co
                if abs(n.z) > 0.7:
                    lp[uvl].uv = (co.x / t, co.y / t)
                else:
                    lp[uvl].uv = ((co.x * -n.y + co.y * n.x) / t, co.z / t)
        # The Level Planner (rooms.py) calls this with a small stand-in that has only `shade`:
        # those builds keep quads and the default edge display.
        if getattr(self, 'triangulate', False):
            bmesh.ops.triangulate(bm, faces=list(bm.faces))
        me = bpy.data.meshes.new(name)
        bm.to_mesh(me)
        bm.free()
        api._shade_flat(me)
        ob = bpy.data.objects.new(name, me)
        api._link(context, ob)
        if hasattr(self, 'show_topology'):
            ob.show_wire = self.show_topology
            ob.show_all_edges = self.show_topology
        if st.snap:
            api.snap_mesh_to_lattice(me, ob.matrix_world, api.quantum(context))
        api.write_vertex_colours(me, [(1.0, 1.0, 1.0)] * len(me.vertices),
                                 st.colour_attr, False, st.encoding)
        return ob


def _take_place_of(context, new, old):
    """Put `new` in the collections `old` is in (those of this scene that this file may change) instead of the one it
    was made in."""
    if new is None or old is None:
        return
    from .planner import scene_collections
    here = {c.as_pointer() for c in scene_collections(context.scene)} | {context.scene.collection.as_pointer()}
    homes = [c for c in old.users_collection if c.as_pointer() in here and c.library is None
             and getattr(c, 'override_library', None) is None]
    if not homes:
        return
    for c in homes:
        if c.objects.get(new.name) is None:
            c.objects.link(new)
    for c in list(new.users_collection):
        if c not in homes:
            c.objects.unlink(new)


def drop_collapsing_faces(res, quantum, tile, extra=('face_class',)):
    """Remove faces that lattice snapping would flatten to zero area, before the mesh is made.

    Snapping can pull three nearly-collinear boundary points onto one line (e.g. round a seated
    piece whose edge runs almost along an axis). The zero-area triangle has no visible surface.
    Per-face lists (faces, roles, bands, uvs and any in `extra`) stay aligned; vertices are kept,
    so port and vertex indices do not move. Returns the number of faces removed."""
    if quantum <= 0 or not res.faces:
        return 0
    import numpy as np
    V = np.asarray(res.verts, dtype=np.float64)
    S = np.round(V / quantum) * quantum
    limit = 1e-9 * tile * tile
    if S.ndim != 2 or S.shape[1] != 3:
        keep = [_face_kept(S, f, limit) for f in res.faces]
    else:
        # the faces of each corner count at once: the same cross products added in the same order as a face at
        # a time with np.cross (a quarter of a Build Ground's time); a face within a hair of the limit is decided a
        # face at a time, as np.linalg.norm may round its last place differently
        keep = np.empty(len(res.faces), dtype=bool)
        by_size = {}
        for k, f in enumerate(res.faces):
            by_size.setdefault(len(f), []).append(k)
        for size, rows in by_size.items():
            idx = np.asarray([res.faces[k] for k in rows], dtype=np.int64)
            n = np.zeros((len(rows), 3))
            for i in range(size):
                a, b = S[idx[:, i]], S[idx[:, (i + 1) % size]]
                c = np.empty_like(n)
                c[:, 0] = a[:, 1] * b[:, 2] - a[:, 2] * b[:, 1]          # np.cross(a, b), term for term
                c[:, 1] = a[:, 2] * b[:, 0] - a[:, 0] * b[:, 2]
                c[:, 2] = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
                n += c
            half = 0.5 * np.sqrt((n * n).sum(axis=1))
            kept = half >= limit
            for r in np.nonzero(np.abs(half - limit) <= 1e-6 * limit)[0]:
                kept[r] = 0.5 * float(np.linalg.norm(n[r])) >= limit
            keep[np.asarray(rows)] = kept
        keep = keep.tolist()
    removed = keep.count(False)
    if not removed:
        return 0
    for name in ('faces', 'roles', 'bands', 'uvs') + tuple(extra):
        seq = getattr(res, name, None)
        if seq is not None and len(seq) == len(keep):
            setattr(res, name, [x for x, k in zip(seq, keep) if k])
    return removed


def _face_kept(S, f, limit):
    """Whether face `f` of the snapped vertices S keeps an area of at least `limit`, a face at a time."""
    import numpy as np
    P = S[list(f)]
    n = np.zeros(3)
    for i in range(len(P)):
        a, b = P[i], P[(i + 1) % len(P)]
        n += np.cross(a, b)
    return 0.5 * float(np.linalg.norm(n)) >= limit


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------

FILL_LABELS = {'RINGS': "Rings", 'LATTICE': "Lattice"}


def ground_faults(context, ground):
    """Check Level Mesh's faults in a Ground just built, counted in words ('2 T-junctions'), '' when clean.
    Hidden faces are left to Check Level Mesh itself: that test is the slow one on a large ground."""
    import bmesh
    from . import edit_common as E, mesh_workshop
    bm = bmesh.new()
    try:
        bm.from_mesh(ground.data)
        bm.normal_update()
        bm.faces.ensure_lookup_table()
        found = mesh_workshop.level_audit(context, ground, bm, hidden=False)
    except (RuntimeError, ValueError):
        return ''
    finally:
        bm.free()
    return E.fault_counts(found, [k for k in E.GEOMETRY_CHECKS if k != 'hidden'])


def ground_fill_of(ob):
    """The fill a Ground was built with ('RINGS' or 'LATTICE'), or None for anything else."""
    if ob is None or ob.get('ps1_op') != 'ps1.build_ground':
        return None
    try:
        return json.loads(ob.get('ps1_recipe', '{}')).get('fill', 'RINGS')
    except (TypeError, ValueError):
        return None


def draw_build_ground(layout, context, text="Build Ground"):
    """The Build Ground button with the fill it will use beside it: Rings or Lattice, chosen here and named
    on the button, and the fill a selected Ground was built with."""
    st = context.scene.ps1_settings
    ob = context.active_object
    built = ground_fill_of(ob)
    if built is not None:
        try:
            areas = json.loads(ob.get('ps1_ground_fill_areas', '{}'))
        except (TypeError, ValueError):
            areas = {}
        ringed, total = areas.get('ringed', 0), areas.get('lattice', 0) + areas.get('ringed', 0)
        note = f" (rings on {ringed} of {total} areas)" if built == 'LATTICE' and ringed else ""
        layout.label(text=f"This Ground: {FILL_LABELS.get(built, built)} fill{note}", icon='MESH_GRID')
    row = layout.row(align=True)
    row.label(text="Fill")
    row.prop(st, "ground_fill", expand=True)
    col = layout.column()
    col.scale_y = 1.3
    op = col.operator("ps1.build_ground", text=f"{text} ({FILL_LABELS[st.ground_fill]})", icon='MESH_GRID')
    op.fill = st.ground_fill


class PS1_PT_ground(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_main"
    bl_label = "Ground & Water"
    bl_order = 2
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        ob = context.active_object
        col = layout.column(align=True)
        col.label(text="Closed curves in top view; each", icon='INFO')
        col.label(text="curve's height sets its level.")
        row = layout.row(align=True)
        row.operator("ps1.region_curve_add", text="Land", icon='CURVE_NCIRCLE').kind = 'LAND'
        row.operator("ps1.region_curve_add", text="Water", icon='MOD_OCEAN').kind = 'WATER'
        row.operator("ps1.region_curve_add", text="Hole", icon='SELECT_SUBTRACT').kind = 'HOLE'
        layout.operator("ps1.stair_marker_add", icon='SORT_ASC')
        if live_guide(ob):
            box = layout.box()
            box.label(text=f"'{ob.name}' is {live_guide(ob)},", icon='CURVE_DATA')
            box.label(text='not a region. Land, Water or Hole above adds one')
        elif ob is not None and ob.type == 'CURVE':
            box = layout.box()
            rs = ob.ps1_region
            box.label(text=level_label(context, ob, last_level_step(context)), icon='CURVE_DATA')
            row = box.row(align=True)
            for k, label in (('LAND', "Land"), ('WATER', "Water"), ('HOLE', "Hole")):
                row.operator("ps1.region_set", text=label, depress=rs.kind == k).kind = k
            if rs.kind != 'HOLE':
                box.prop(rs, "edge")
                if rs.edge == 'BANK':
                    box.prop(rs, "bank")
                else:
                    box.prop(rs, "lean")
            if rs.kind in {'WATER', 'HOLE'}:
                box.prop(rs, "depth")
            if rs.kind == 'HOLE':
                box.prop(rs, "lean")
            sub = box.column(align=True)
            sub.prop(rs, "rings")
            if rs.rings:
                sub.row(align=True).prop(rs, "ring_dir", expand=True)
                sub.prop(rs, "ring_width")
                sub.prop(rs, "ring_edge")
                if rs.ring_edge == 'BANK' and rs.edge != 'BANK':
                    sub.prop(rs, "bank")
        if is_marker(ob):
            box = layout.box()
            box.label(text="Stair marker", icon='SORT_ASC')
            for p in ("width", "max_rise", "tread", "across"):
                box.prop(ob.ps1_stair, p)
        draw_build_ground(layout, context)
        if ground_fill_of(ob) == 'RINGS':
            layout.operator('ps1.fit_ground_outlines', icon='CURVE_DATA')
        layout.prop(context.scene.ps1_settings, "ground_live")
        if ob is not None and ob.get(STATUS_KEY):
            box = layout.box()
            from .planner import _wrapped_labels
            _wrapped_labels(box, ob[STATUS_KEY], width=42, icon='INFO')
        layout.label(text="Select outlines and stair markers")
        # change a ground already built (or made by hand) without building it again
        box = layout.box()
        box.label(text="Change a ground in place", icon='MOD_BOOLEAN')
        col = box.column(align=True)
        col.operator("ps1.step_from_outline", icon='SORT_DESC')
        col.operator("ps1.join_into_ground", icon='AUTOMERGE_ON')
        box.label(text="Pieces first, then the ground")



# ---------------------------------------------------------------------------
# Rebuild While Editing
# ---------------------------------------------------------------------------
# A Ground rebuilds in place when one of the objects it was built from changes and Rebuild While Editing is on:
# the depsgraph handler notes which Grounds are affected and a timer rebuilds them once the changes stop for a
# moment (so a G drag rebuilds when you pause, not on every step). The Ground keeps its object, name, modifiers
# and materials; its mesh is replaced. A Ground whose mesh, UVs or colours differ from what its last build left
# (hand edits, a piece baked into it, Sprotile tiling) is never rebuilt: its fingerprint is checked first.

FP_KEY = 'ps1_ground_fp'
STATUS_KEY = 'ps1_ground_live_status'
_pending = {}          # (scene name, Ground name) -> the name of the view layer it was noticed in ('' = any)
_busy = [False]
DELAY = 0.35
_BUILT = 'ps1.build_ground'
_index = {}            # scene name -> _GroundIndex: which Grounds each source object feeds (note_changed)


def mesh_fingerprint(me):
    """A hash of everything a rebuild would replace: positions, faces and every user-visible attribute."""
    import hashlib
    import numpy as np
    h = hashlib.sha1()
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get('co', co)
    h.update(np.round(co, 4).tobytes())
    lv = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get('vertex_index', lv)
    h.update(lv.tobytes())
    for attr in sorted(me.attributes, key=lambda a: a.name):
        if attr.name.startswith('.') or attr.name in {'position', 'sharp_face'}:
            continue
        field = {'FLOAT': 'value', 'INT': 'value', 'BOOLEAN': 'value', 'FLOAT_VECTOR': 'vector',
                 'FLOAT2': 'vector', 'FLOAT_COLOR': 'color', 'BYTE_COLOR': 'color', 'INT8': 'value'}.get(attr.data_type)
        if field is None:
            continue
        width = {'vector': 3 if attr.data_type == 'FLOAT_VECTOR' else 2, 'color': 4}.get(field, 1)
        buf = np.empty(len(attr.data) * width, dtype=np.float64)
        try:
            attr.data.foreach_get(field, buf)
        except (TypeError, RuntimeError):
            continue
        h.update(attr.name.encode())
        h.update(np.round(buf, 4).astype(np.float32).tobytes())
    return h.hexdigest()


def remember_build(ground):
    ground[FP_KEY] = mesh_fingerprint(ground.data)
    if STATUS_KEY in ground:
        del ground[STATUS_KEY]
    forget_index()                                # a Ground built or rebuilt: its sources are read again


def _layer(scene, view_layer=None):
    """The view layer a scene is seen in: the one given, the context's when it shows that scene, a window's, or
    the scene's first."""
    if view_layer is not None:
        return view_layer
    context = bpy.context
    try:
        if context.scene == scene and context.view_layer is not None:
            return context.view_layer
    except (AttributeError, ReferenceError):
        pass
    wm = getattr(context, 'window_manager', None)
    for window in (wm.windows if wm is not None else ()):
        if window.scene == scene:
            return window.view_layer
    return scene.view_layers[0] if len(scene.view_layers) else None


def _shown(o, layer):
    """In the view layer and not hidden there (what contract.in_view_layer and hide_get say for the context's)."""
    try:
        return layer is not None and o.name in layer.objects and not o.hide_get(view_layer=layer)
    except (AttributeError, ReferenceError, RuntimeError):
        return False


def _grounds(scene, view_layer=None):
    layer = _layer(scene, view_layer)
    return [o for o in scene.objects if o.get('ps1_op') == _BUILT and o.type == 'MESH' and _shown(o, layer)]


class _GroundIndex:
    """Which Grounds of a scene each source object name feeds, so a drag does not read every object's recorded
    sources on every frame. Read again when a Ground is built or rebuilt, a file loads, an undo or redo happens, the
    scene's object count changes, or a Ground it knows has gone, been renamed or had its sources rewritten."""

    def __init__(self, scene):
        self.count = len(scene.objects)
        self.sources = {}                         # Ground name -> its ps1_sources text, as read
        self.by_source = {}                       # source name -> [Ground names]
        for o in scene.objects:
            if o.get('ps1_op') != _BUILT or o.type != 'MESH':
                continue
            text = o.get('ps1_sources', '[]')
            self.sources[o.name] = text
            try:
                names = set(json.loads(text))
            except (TypeError, ValueError):
                continue
            for n in names:
                self.by_source.setdefault(n, []).append(o.name)

    def current(self, scene):
        if len(scene.objects) != self.count:
            return False
        objects = scene.objects
        for name, text in self.sources.items():
            o = objects.get(name)
            if o is None or o.get('ps1_op') != _BUILT or o.get('ps1_sources', '[]') != text:
                return False
        return True


def _ground_index(scene):
    index = _index.get(scene.name)
    if index is None or not index.current(scene):
        index = _index[scene.name] = _GroundIndex(scene)
    return index


@persistent
def forget_index(*_args):
    _index.clear()


@persistent
def _on_depsgraph(scene, depsgraph):
    if _busy[0] or not getattr(getattr(scene, 'ps1_settings', None), 'ground_live', False):
        return
    changed = set()
    index = None
    for u in depsgraph.updates:
        if not (u.is_updated_transform or u.is_updated_geometry):
            continue                              # a selection, visibility or shading change is not an edit
        idb = getattr(u.id, 'original', u.id)
        if isinstance(idb, bpy.types.Object):
            changed.add(idb.name)
        elif isinstance(idb, bpy.types.Curve):
            # Only a Ground's sources matter: look at those, not at every object in the file
            index = index or _ground_index(scene)
            for n in index.by_source:
                o = bpy.data.objects.get(n)
                if o is not None and o.data == idb:
                    changed.add(n)
    if changed:
        note_changed(scene, changed, getattr(depsgraph, 'view_layer', None))


def note_changed(scene, changed, view_layer=None):
    """Queue the Grounds built from any of the objects named in `changed` and (re)start the timer. Each is queued
    with its scene, so it rebuilds with that scene's settings."""
    layer = _layer(scene, view_layer)
    index = _ground_index(scene)
    for name in {g for n in changed for g in index.by_source.get(n, ())}:
        g = scene.objects.get(name)
        if g is not None and g.type == 'MESH' and _shown(g, layer):
            _pending[(scene.name, name)] = layer.name if layer is not None else ''
    if _pending:
        if bpy.app.timers.is_registered(_rebuild_pending):
            bpy.app.timers.unregister(_rebuild_pending)
        bpy.app.timers.register(_rebuild_pending, first_interval=DELAY)


def _rebuild_pending():
    context = bpy.context
    if context.mode not in {'OBJECT', 'EDIT_CURVE'}:
        return DELAY                              # wait (keeping the queue): nothing is rebuilt under an edit
    queued = list(_pending.items())
    _pending.clear()
    for (scene_name, name), layer_name in queued:
        scene = bpy.data.scenes.get(scene_name)
        g = bpy.data.objects.get(name)
        if scene is not None and g is not None:
            _rebuild_queued(scene, layer_name, g)  # each on its own: one that fails never stops the others
    return None


def _rebuild_queued(scene, layer_name, ground):
    """Rebuild one queued Ground with its own scene's settings. Any failure is kept on the Ground (the panel shows
    it) and whatever the attempt changed is put back, so no stray '(rebuilt)' object is left."""
    objects, meshes = set(bpy.data.objects), set(bpy.data.meshes)
    context = bpy.context
    layer = (scene.view_layers.get(layer_name) if layer_name else None) or _layer(scene)
    before, protected = [], {}
    rollback_ok = True
    try:
        water = contract.water_of(ground)
        before.append(_RebuildObjectBefore(ground))
        if water is not None:
            before.append(_RebuildObjectBefore(water))
        for saved in before:
            if saved.mesh not in protected:
                protected[saved.mesh] = saved.mesh.use_fake_user
                saved.mesh.use_fake_user = True
        if context.scene == scene and (layer is None or context.view_layer == layer):
            rebuild_in_place(context, ground)
        else:
            # Another scene (or view layer): its own Tile Size, Snap and colour settings, its own depsgraph
            with context.temp_override(**dict(scene=scene, **({'view_layer': layer} if layer is not None else {}))):
                rebuild_in_place(bpy.context, ground)
    except Exception as exc:
        errors = []
        for saved in reversed(before):
            try:
                saved.restore()
            except Exception as error:
                errors.append(f'object restore: {error}')
        for o in [o for o in bpy.data.objects if o not in objects]:
            try:
                bpy.data.objects.remove(o, do_unlink=True)
            except Exception as error:
                errors.append(f'new object cleanup: {error}')
        for me in [me for me in bpy.data.meshes if me not in meshes and me.users == 0]:
            try:
                bpy.data.meshes.remove(me)
            except Exception as error:
                errors.append(f'new mesh cleanup: {error}')
        rollback_ok = not errors
        try:
            detail = f"; rollback incomplete ({'; '.join(errors)})" if errors else ''
            ground[STATUS_KEY] = f"Not rebuilt: {exc}{detail}"
        except (AttributeError, ReferenceError, TypeError):
            pass
    finally:
        for mesh, had_fake_user in protected.items():
            try:
                if not rollback_ok and mesh.users == 1:
                    continue               # only our fake user remains: keep the old data if restore failed
                mesh.use_fake_user = had_fake_user
                if mesh.users == 0:
                    bpy.data.meshes.remove(mesh)
            except Exception:
                continue                   # never stop the next queued Ground on a cleanup error


class _RebuildObjectBefore:
    """Keep the old mesh and object settings until a live rebuild succeeds.

    `_swap_mesh` normally deletes an unused old mesh. The caller gives it a temporary fake user for rollback.
    Vertex-group definitions live on the object, while their weights live on the mesh, so restore the definitions
    before putting the old mesh back. Only properties the rebuild changes need restoring.
    """

    _KEYS = ('ps1_surface_roles', contract.CLICK_THROUGH, 'ps1_water', 'ps1_water_object',
             'ps1_water_of', 'ps1_water_owner', 'ps1_baseline', 'ps1_ports', 'ps1_ground_fill_areas', FP_KEY,
             STATUS_KEY)

    def __init__(self, ob):
        self.ob = ob
        self.mesh = ob.data
        self.props = {key: ob[key] for key in self._KEYS if key in ob}
        self.groups = [(g.name, g.lock_weight) for g in ob.vertex_groups]
        self.active_group_index = ob.vertex_groups.active_index
        self.hide_surface_pick = ob.hide_surface_pick
        self.hide_render = ob.hide_render
        self.hidden = {vl: ob.hide_get(view_layer=vl) for scene in ob.users_scene for vl in scene.view_layers
                       if ob.name in vl.objects}
        self.selected = {vl: ob.select_get(view_layer=vl) for vl in self.hidden}

    def restore(self):
        ob = self.ob
        if ob.data != self.mesh:
            for group in list(ob.vertex_groups):
                ob.vertex_groups.remove(group)
            for name, locked in self.groups:
                group = ob.vertex_groups.new(name=name)
                group.lock_weight = locked
            if self.groups:
                ob.vertex_groups.active_index = min(max(self.active_group_index, 0), len(self.groups) - 1)
            ob.data = self.mesh
        for key in self._KEYS:
            if key in self.props:
                ob[key] = self.props[key]
            elif key in ob:
                del ob[key]
        ob.hide_surface_pick = self.hide_surface_pick
        ob.hide_render = self.hide_render
        for vl, hidden in self.hidden.items():
            ob.hide_set(hidden, view_layer=vl)
        for vl, selected in self.selected.items():
            ob.select_set(selected, view_layer=vl)


class _Settings:
    """The Build Ground settings a Ground recorded, with the operator's defaults for anything missing."""

    def __init__(self, recipe):
        # the operator's own settings: the class's bl_rna lists only the generic Operator properties
        for p in bpy.ops.ps1.build_ground.get_rna_type().properties:
            if p.identifier != 'rna_type' and hasattr(p, 'default'):
                setattr(self, p.identifier, getattr(p, 'default'))
        for k, v in recipe.items():
            setattr(self, k, v)


def rebuild_in_place(context, ground):
    """Rebuild one Ground from its recorded sources and settings, replacing its mesh. Returns True when rebuilt;
    otherwise the reason is kept on the Ground (the panel shows it)."""
    fp = ground.get(FP_KEY)
    if fp and fp != mesh_fingerprint(ground.data):
        ground[STATUS_KEY] = ("Edited since it was built, so Rebuild While Editing leaves it alone. Select its curves "
                              "and Build Ground to make a new one")
        return False
    sources = contract.recorded_sources(ground)
    curves = [o for o in sources if is_region_curve(o)]
    markers = [o for o in sources if is_marker(o)]
    cutters = [o for o in sources if o not in curves and o not in markers]
    if not curves:
        ground[STATUS_KEY] = ("Its region curves are gone, so it can't rebuild. Draw new region curves and use "
                              "Build Ground")
        return False
    try:
        s = _Settings(json.loads(ground.get('ps1_recipe', '{}')))
    except ValueError:
        s = _Settings({})
    notes = []
    try:
        res = compute(context, s, curves, markers, cutters, lambda level, msg: notes.append(msg))
    except G.GroundError as exc:
        ground[STATUS_KEY] = "Not rebuilt: " + str(exc)
        return False
    _busy[0] = True
    try:
        fresh = PS1_OT_build_ground._make_object(s, context, ground.name + " (rebuilt)", res.verts, res.faces,
                                                 res.light, res.roles, res.bands, res.uvs)
        _swap_mesh(context, ground, fresh)
        contract.set_roles(context, ground, None)
        ports = contract.set_ports(ground, dict(res.ports))
        # as a fresh build records them (contract.stamp): Export Correction Bundle saves these next to the rebuilt
        # mesh, and kept the first build's, which no longer matched its vertices
        ground['ps1_ports'] = json.dumps({k: list(v) for k, v in ports.items()})
        water = contract.water_of(ground)
        if res.water_faces:
            wet = PS1_OT_build_ground._make_object(s, context, ground.name + "_Water", res.water_verts,
                                                   res.water_faces, [1.0] * len(res.water_verts),
                                                   ['water'] * len(res.water_faces))
            if water is not None:
                _swap_mesh(context, water, wet)
            else:
                water = wet
                contract.link_water(ground, water)
                _take_place_of(context, water, ground)          # beside its ground, not in the active one
            contract.set_roles(context, water, ['water'] * len(water.data.polygons))
        elif water is not None:
            contract.retire(water)
        snap = {'vertices': [list(v.co) for v in ground.data.vertices],
                'faces': [list(p.vertices) for p in ground.data.polygons]}
        ground['ps1_baseline'] = json.dumps(snap, separators=(',', ':'))
        remember_build(ground)
        # as a fresh build: the fill each area got, and what Check Level Mesh would find, on its status line
        ground['ps1_ground_fill_areas'] = json.dumps({k: res.stats[k] for k in ('lattice', 'ringed')
                                                      if k in res.stats})
        faults = ground_faults(context, ground)
        if faults:
            notes.insert(0, f"Check Level Mesh finds {faults} in it.")
        if notes:
            ground[STATUS_KEY] = "Rebuilt. " + " ".join(notes[:3])
    finally:
        _busy[0] = False
    return True


def _swap_mesh(context, target, fresh):
    """Give `target` the mesh of the freshly made object `fresh` (removed), keeping the target's own materials."""
    old = target.data
    me = fresh.data
    overrides = [(i, slot.material) for i, slot in enumerate(target.material_slots) if slot.link == 'OBJECT']
    own = [m for m in old.materials if m is not None and not m.name.startswith(('PS1_Untextured', 'PS1 Role:'))]
    if own:
        me.materials.clear()
        for m in old.materials:
            me.materials.append(m)
    target.data = me
    for i, mat in overrides:
        if i < len(target.material_slots):
            target.material_slots[i].link = 'OBJECT'
            target.material_slots[i].material = mat
    bpy.data.objects.remove(fresh, do_unlink=True)
    if old.users == 0:
        bpy.data.meshes.remove(old)
    me.name = target.name


CLASSES = (PS1_RegionSettings, PS1_StairSettings, PS1_OT_region_set, PS1_OT_region_curve_add,
           PS1_OT_stair_marker_add, PS1_OT_build_ground, PS1_PT_ground)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Object.ps1_region = PointerProperty(type=PS1_RegionSettings)
    bpy.types.Object.ps1_stair = PointerProperty(type=PS1_StairSettings)
    if _on_depsgraph not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph)
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if forget_index not in handlers:
            handlers.append(forget_index)


def unregister():
    if _on_depsgraph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph)
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if forget_index in handlers:
            handlers.remove(forget_index)
    forget_index()
    if bpy.app.timers.is_registered(_rebuild_pending):
        bpy.app.timers.unregister(_rebuild_pending)
    del bpy.types.Object.ps1_stair
    del bpy.types.Object.ps1_region
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
