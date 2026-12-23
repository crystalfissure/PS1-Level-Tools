# SPDX-License-Identifier: GPL-3.0-or-later
"""Edit Mode tools for selected vertices and curve points.

Mesh Edit Mode (selected vertices):
* Selected Vertex Heights - Level (all to one height), Ramp (an even slope between the two ends of the
  selection), Slope (flatten on a slant, in a direction, by angle, 1-in-N or total rise) or Snap to
  Steps (each height to the nearest whole step: stair riser, level step or your own).
* Snap Selected to Lattice - the selected vertices only, on the scene lattice (Level Units).
* Drop to Surface - each selected vertex straight down (or up) onto the surface under it.

Curve Edit Mode, any curve (cave curves, spline shapes, paths, plain curves), selected control points:
* Even Out Points - slide the points between the ends of each selected run so they are evenly spaced
  along it; Straighten puts them on the straight line between the ends instead.
* Snap Points to Lattice.

Everything is measured in world space (tiles), so a moved or rotated object behaves the same. Nothing
is added or deleted: only positions change (curve handles move with their point).
"""
import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty
from mathutils import Vector

from . import edit_common as E
from .mesh_workshop import Button as B, draw_buttons


def _selected_verts(bm):
    return [v for v in bm.verts if v.select and not v.hide]


def _snap(x, q):
    """`x` to the nearest multiple of `q`, one half way between always up. round() took a half to the even step,
    and a quarter tile is not exact in binary, so a height half way between two steps went up or down by float noise:
    an even ramp snapped to treads 0 to 2 tiles long."""
    return math.floor(x / q + 0.5 + 1e-4) * q


_NO_LATTICE = 'Lattice is 0 in Level Units, so there is nothing to snap to; set Lattice above 0 in the Level Units panel'


# ---------------------------------------------------------------------------
# Mesh vertices
# ---------------------------------------------------------------------------

class PS1_OT_vertex_heights(bpy.types.Operator):
    """Set the height of the selected vertices: level them, ramp them evenly between the two ends of the
selection, tilt them into a slope in a direction you choose, or snap each to the nearest whole step. Only
heights change"""
    bl_idname = 'ps1.vertex_heights'
    bl_label = 'Selected Vertex Heights'
    bl_options = {'REGISTER', 'UNDO'}
    # a wall's top and foot selected together were levelled into faces of no area, reported as done
    check_generated_geometry = True
    geometry_fault_hint = ("Leave out the vertices that would flatten or fold the faces between them (a wall's top "
                           "or foot), or choose another Mode")

    mode: EnumProperty(name='Mode', items=[
        ('LEVEL', 'Level', 'Move every selected vertex to one height'),
        ('RAMP', 'Ramp', 'An even slope between the two selected vertices farthest apart (or from the active '
                         'vertex to the farthest one)'),
        ('SLOPE', 'Slope', 'Flatten on a slant: tilt the whole selection into an even slope that rises in a '
                           'direction you choose, by angle, 1-in-N or total rise'),
        ('STEPS', 'Snap to Steps', 'Move each selected vertex to the nearest whole step')], default='LEVEL')
    target: EnumProperty(name='Level To', items=[
        ('ACTIVE', 'Active Vertex', 'The height of the last vertex you clicked (the average if there is none)'),
        ('AVERAGE', 'Average', 'The average height of the selection'),
        ('LOWEST', 'Lowest', 'The lowest selected vertex'),
        ('HIGHEST', 'Highest', 'The highest selected vertex'),
        ('VALUE', 'Height', 'The height below, in tiles (world)')], default='ACTIVE')
    value: FloatProperty(name='Height (tiles)', step=25, default=0.0, min=-10000.0, max=10000.0, description="The height to level to, in tiles above the world's zero. Used when Level To is Height")
    step: EnumProperty(name='Step', items=[
        ('RISER', 'Stair Riser', 'Half a tile in Spyro 1 (rulebook rule 28)'),
        ('LEVEL', 'Level Step', "The game's step between terrace levels"),
        ('CUSTOM', 'Custom', 'The size below')], default='RISER')
    custom: FloatProperty(name='Step (tiles)', step=25, default=0.5, min=0.01, max=100.0, description="The step size in tiles. Used when Step is Custom")
    heading: EnumProperty(name='Rises Toward', items=[
        ('X+', '+X', 'The slope climbs toward +X (east on the ground plan)'),
        ('X-', '-X', 'The slope climbs toward -X'),
        ('Y+', '+Y', 'The slope climbs toward +Y (north on the ground plan)'),
        ('Y-', '-Y', 'The slope climbs toward -Y'),
        ('ANGLE', 'Angle', 'Any compass angle on the ground plan: 0 is +X, 90 is +Y'),
        ('FAR', 'Active to Far End', 'From the active vertex (or one end of the selection) toward the selected '
                                     'vertex farthest from it')], default='X+')
    direction: FloatProperty(name='Direction (degrees)', default=0.0, min=-360.0, max=360.0,
                             description='Compass angle the slope climbs toward: 0 is +X, 90 is +Y, 180 is -X')
    slope_by: EnumProperty(name='Slope By', items=[
        ('ANGLE', 'Angle', 'The slope in degrees'),
        ('RATIO', '1 in N', 'One tile of rise for every N tiles across'),
        ('RISE', 'Total Rise', 'How far the top of the selection stands above its bottom, in tiles')],
        default='ANGLE')
    degrees: FloatProperty(name='Angle (degrees)', default=20.0, min=0.0, max=80.0,
                           description='Spyro 1 walkable banks are about 37 degrees at the median; ground is '
                                       'mostly flat or steep, with little between 5 and 30')
    ratio: FloatProperty(name='1 in', default=3.0, min=0.5, max=200.0,
                         description='N tiles across for every tile of rise: 1 in 3 is about 18 degrees')
    rise: FloatProperty(name='Total Rise (tiles)', step=25, default=1.0, min=0.0, max=1000.0,
                        description='The height difference between the lowest and highest edge of the selection '
                                    'measured along the direction')
    pivot: EnumProperty(name='Keeps Its Height', items=[
        ('CENTRE', 'Middle', 'The average height stays: one end goes up, the other goes down'),
        ('LOW_END', 'Downhill Edge', 'The downhill edge keeps the lowest height, so nothing is dug below it'),
        ('HIGH_END', 'Uphill Edge', 'The uphill edge keeps the highest height, so nothing rises above it'),
        ('ACTIVE', 'Active Vertex', 'The last vertex you clicked stays where it is (the middle if there is none)')],
        default='CENTRE')
    keep_bumps: BoolProperty(name='Keep Bumps', default=False,
                             description='Only tilt: every vertex keeps its own height variation and the slope '
                                         'is added on top. Off flattens everything onto one even slope')
    reverse: BoolProperty(name='Tilt Other Way', default=False,
                          description='Climb the opposite way (downhill becomes uphill)')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'mode', expand=True)
        if self.mode == 'SLOPE':
            lay.prop(self, 'heading')
            if self.heading == 'ANGLE':
                lay.prop(self, 'direction')
            lay.prop(self, 'slope_by', expand=True)
            lay.prop(self, {'ANGLE': 'degrees', 'RATIO': 'ratio', 'RISE': 'rise'}[self.slope_by])
            lay.prop(self, 'pivot')
            lay.prop(self, 'keep_bumps')
            lay.prop(self, 'reverse')
            return
        if self.mode == 'LEVEL':
            lay.prop(self, 'target')
            if self.target == 'VALUE':
                lay.prop(self, 'value')
        elif self.mode == 'STEPS':
            lay.prop(self, 'step')
            if self.step == 'CUSTOM':
                lay.prop(self, 'custom')

    @E.guarded
    def execute(self, context):
        ob, bm = E.begin(context)
        E.require_invertible(ob, 'changing heights')
        t = E.tile_of(context, ob)
        M = ob.matrix_world
        inv = M.inverted_safe()
        verts = _selected_verts(bm)
        if not verts:
            raise E.Refuse('Select vertices first (Vertex Select, 1)')
        W = {v: M @ v.co for v in verts}
        active = bm.select_history.active
        active = active if isinstance(active, bmesh.types.BMVert) and active in W else None
        new_z = {}
        if self.mode == 'LEVEL':
            zs = [p.z for p in W.values()]
            z = {'ACTIVE': W[active].z if active else sum(zs) / len(zs), 'AVERAGE': sum(zs) / len(zs),
                 'LOWEST': min(zs), 'HIGHEST': max(zs), 'VALUE': self.value * t}[self.target]
            new_z = {v: z for v in verts}
            what = f"levelled at {z / t:g} tiles"
        elif self.mode == 'RAMP':
            if len(verts) < 3:
                raise E.Refuse('Select the two ends and the vertices between them (at least 3)')
            if active:
                a = active
                b = max(verts, key=lambda v: E.flat(W[v] - W[a]).length)
            else:
                pairs = ((p, q) for i, p in enumerate(verts) for q in verts[i + 1:])
                a, b = max(pairs, key=lambda pq: E.flat(W[pq[0]] - W[pq[1]]).length) if len(verts) < 400 else \
                    _far_pair(verts, W)
            axis = E.flat(W[b] - W[a])
            if axis.length < 1e-9:
                raise E.Refuse('The ends of the selection are on top of each other; select vertices along a line')
            L = axis.length
            axis.normalize()
            za, zb = W[a].z, W[b].z
            for v in verts:
                s = max(0.0, min(1.0, E.flat(W[v] - W[a]).dot(axis) / L))
                new_z[v] = za + (zb - za) * s
            what = f"ramped from {za / t:g} to {zb / t:g} tiles over {L / t:g} tiles"
        elif self.mode == 'SLOPE':
            if len(verts) < 2:
                raise E.Refuse('Select the faces or vertices to tilt (at least two vertices)')
            axis, where = _slope_axis(self, verts, W, active)
            d = {v: W[v].x * axis.x + W[v].y * axis.y for v in verts}
            lo, hi = min(d.values()), max(d.values())
            if self.slope_by == 'RISE':
                if hi - lo < 1e-9 * t:
                    raise E.Refuse('The selection has no width in that direction, so there is nothing to tilt. '
                                   'Change Rises Toward')
                grade = self.rise * t / (hi - lo)
            elif self.slope_by == 'RATIO':
                grade = 1.0 / self.ratio
            else:
                grade = math.tan(math.radians(self.degrees))
            zs = [p.z for p in W.values()]
            pivot = self.pivot if self.pivot != 'ACTIVE' or active else 'CENTRE'
            d_ref, z_ref = {'CENTRE': (sum(d.values()) / len(d), sum(zs) / len(zs)),
                            'LOW_END': (lo, min(zs)), 'HIGH_END': (hi, max(zs)),
                            'ACTIVE': (d[active], W[active].z) if active else (0.0, 0.0)}[pivot]
            for v in verts:
                base = W[v].z if self.keep_bumps else z_ref
                new_z[v] = base + grade * (d[v] - d_ref)
            low, high = min(new_z.values()), max(new_z.values())
            angle = math.degrees(math.atan(grade))
            what = (f"{'tilted' if self.keep_bumps else 'sloped'} {angle:.0f} degrees"
                    + (f" (1 in {1 / grade:.1f})" if grade > 1e-9 else '')
                    + f", rising toward {where}; heights now {low / t:g} to {high / t:g} tiles")
        else:
            _sp, _course, level_step, rise = E.game_profile(context)
            size = {'RISER': rise, 'LEVEL': level_step, 'CUSTOM': self.custom}[self.step] * t
            if size <= 0:
                raise E.Refuse('The chosen Step is 0 tiles for this game; pick another Step, or Custom')
            new_z = {v: _snap(W[v].z, size) for v in verts}
            what = f"snapped to {size / t:g}-tile steps"
        moved = 0
        for v, z in new_z.items():
            if abs(W[v].z - z) > 1e-9:
                E.set_world(ob, v, Vector((W[v].x, W[v].y, z)), inv)
                moved += 1
        E.finish(ob, bm)
        E.record(ob, 'vertex_heights', self)
        self._said = ({'INFO'}, f"{E.plural(moved, 'vertex', 'vertices')} of {len(verts)} {what}")   # once it stands
        return {'FINISHED'}


_COMPASS = {'X+': (1.0, 0.0, '+X'), 'X-': (-1.0, 0.0, '-X'), 'Y+': (0.0, 1.0, '+Y'), 'Y-': (0.0, -1.0, '-Y')}


def _slope_axis(op, verts, W, active):
    """(unit plan vector the slope climbs toward, a short name for reports)."""
    if op.heading in _COMPASS:
        x, y, name = _COMPASS[op.heading]
        axis = Vector((x, y, 0.0))
    elif op.heading == 'ANGLE':
        a = math.radians(op.direction)
        axis, name = Vector((math.cos(a), math.sin(a), 0.0)), f"{op.direction:g} degrees"
    else:
        if active:
            a = active
            b = max(verts, key=lambda v: E.flat(W[v] - W[a]).length)
        else:
            a, b = _far_pair(verts, W)
            if W[a].z > W[b].z:                 # with no active vertex, climb toward the higher end
                a, b = b, a
        axis, name = E.flat(W[b] - W[a]), 'the far end'
        if axis.length < 1e-9:
            raise E.Refuse('The ends of the selection are on top of each other; pick a direction instead')
        axis.normalize()
    if op.reverse:
        axis, name = -axis, ('the other way' if op.heading in ('ANGLE', 'FAR') else
                             _COMPASS[{'X+': 'X-', 'X-': 'X+', 'Y+': 'Y-', 'Y-': 'Y+'}[op.heading]][2])
    return axis, name


def _far_pair(verts, W):
    """Two vertices far apart, cheaply: farthest from any, then farthest from that."""
    a = max(verts, key=lambda v: E.flat(W[v] - W[verts[0]]).length)
    b = max(verts, key=lambda v: E.flat(W[v] - W[a]).length)
    return a, b


SNAP_AXES = [('XYZ', 'All', 'Snap world X, Y and Z'),
             ('XY', 'Plan Only', 'Snap world X and Y and keep the current heights'),
             ('Z', 'Height Only', 'Snap world Z and keep the outline in place')]


def _snap_point(point, q, axes):
    return Vector((point.x if axes == 'Z' else _snap(point.x, q),
                   point.y if axes == 'Z' else _snap(point.y, q),
                   point.z if axes == 'XY' else _snap(point.z, q)))


class PS1_OT_vertex_snap_lattice(bpy.types.Operator):
    """Snap only the selected vertices onto the scene lattice (Level Units), in world space"""
    bl_idname = 'ps1.vertex_snap_lattice'
    bl_label = 'Snap Selected to Lattice'
    bl_options = {'REGISTER', 'UNDO'}

    axes: EnumProperty(name='Axes', items=SNAP_AXES, default='XYZ')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.guarded
    def execute(self, context):
        ob, bm = E.begin(context)
        E.require_invertible(ob, 'snapping')
        q = E.core().quantum(context)
        if q <= 0:
            raise E.Refuse(_NO_LATTICE)
        verts = _selected_verts(bm)
        if not verts:
            raise E.Refuse('Select vertices first (Vertex Select, 1)')
        M = ob.matrix_world
        inv = M.inverted_safe()
        moved = 0
        for v in verts:
            p = M @ v.co
            s = _snap_point(p, q, self.axes)
            if (s - p).length > 1e-9:
                E.set_world(ob, v, s, inv)
                moved += 1
        E.finish(ob, bm)
        E.record(ob, 'vertex_snap_lattice', self)
        self.report({'INFO'}, f"Moved {E.plural(moved, 'vertex', 'vertices')} onto the {q:g} lattice")
        return {'FINISHED'}


class _SurfaceTree:
    """A shared local-space BVH, queried with world-space rays and distances."""

    def __init__(self, tree, matrix=None):
        self.tree = tree
        self.matrix = matrix.copy() if matrix is not None else None
        self.inverse = matrix.inverted() if matrix is not None else None
        self.normal_matrix = E.normal_matrix(matrix) if matrix is not None else None

    def ray_cast(self, origin, direction):
        if self.matrix is None:
            return self.tree.ray_cast(origin, direction)
        local_direction = self.inverse.to_3x3() @ direction
        if local_direction.length_squared < 1e-24:
            return None, None, None, None
        hit, normal, index, _distance = self.tree.ray_cast(
            self.inverse @ origin, local_direction.normalized())
        if hit is None:
            return None, None, None, None
        point = self.matrix @ hit
        normal = (self.normal_matrix @ normal).normalized()
        return point, normal, index, (point - origin).length


def _bounds_overlap(points, bounds):
    if bounds is None:
        return True
    (x0, y0), (x1, y1) = bounds
    return not (max(p.x for p in points) < x0 or min(p.x for p in points) > x1 or
                max(p.y for p in points) < y0 or min(p.y for p in points) > y1)


def _surface_trees(context, ob, bm, M, skip, others, bounds=None):
    """Own stationary faces, plus visible evaluated mesh objects and their instances.

    Instance visibility belongs to its instancer, not its source object: a source
    can be outside the scene or hidden while its collection instance is visible.
    Geometry Nodes instances already expose their evaluated mesh and transform
    through the depsgraph; converting the host with to_mesh() loses those faces.
    """
    from mathutils.bvhtree import BVHTree
    trees = []
    faces = [f for f in bm.faces if not f.hide and not any(v in skip for v in f.verts)]
    if faces:
        index = {}
        points, polys = [], []
        for f in faces:
            poly = []
            for v in f.verts:
                if v not in index:
                    index[v] = len(points)
                    points.append(M @ v.co)
                poly.append(index[v])
            polys.append(poly)
        trees.append(_SurfaceTree(BVHTree.FromPolygons(points, polys)))
    if others:
        depsgraph = context.evaluated_depsgraph_get()
        visible = {other.original for other in context.visible_objects}
        moving = ob.original
        geometry = {}
        for instance in depsgraph.object_instances:
            other = instance.object
            if other.type != 'MESH' or not instance.show_self:
                continue
            source = other.original
            parent = instance.parent.original if instance.parent is not None else None
            owner = parent if instance.is_instance else source
            if owner not in visible or source == moving or parent == moving:
                continue
            # A linked copy or collection instance of the moving mesh contains
            # the same selected vertices. It must not catch its own drop ray.
            if source.type == 'MESH' and source.data == moving.data:
                continue
            mesh = other.data
            if not mesh.polygons:
                continue
            W = instance.matrix_world.copy()
            if not instance.is_instance and not _bounds_overlap(
                    [W @ Vector(c) for c in other.bound_box], bounds):
                continue
            key = mesh.as_pointer()
            cached = geometry.get(key)
            if cached is None:
                points = [v.co.copy() for v in mesh.vertices]
                low = [min(p[k] for p in points) for k in range(3)]
                high = [max(p[k] for p in points) for k in range(3)]
                corners = [Vector((x, y, z)) for x in (low[0], high[0])
                           for y in (low[1], high[1]) for z in (low[2], high[2])]
                # Build a BVH only for geometry whose transformed bounds reach
                # the selected plan area; reuse it for every visible instance.
                cached = geometry[key] = [points, corners, None, None]
            points, corners, polys, tree = cached
            if not _bounds_overlap([W @ p for p in corners], bounds):
                continue
            if polys is None:
                polys = cached[2] = [tuple(p.vertices) for p in mesh.polygons]
            if E.is_singular(W):
                # A target plane may legitimately have a zero Z scale. Its
                # world surface can still be raycast even without an inverse.
                trees.append(_SurfaceTree(BVHTree.FromPolygons([W @ p for p in points], polys)))
            else:
                if tree is None:
                    tree = cached[3] = BVHTree.FromPolygons(points, polys)
                trees.append(_SurfaceTree(tree, W))
    return trees


def _cast(trees, origin, direction):
    best = None
    for tree in trees:
        hit = tree.ray_cast(origin, direction)
        if hit[0] is not None and (best is None or hit[3] < best[3]):
            best = hit
    return best


class PS1_OT_vertex_drop_surface(bpy.types.Operator):
    """Drop the selected vertices straight down onto the surface under them: a chain, path or ledge drawn
above the ground settles onto it. Each vertex keeps its plan position; only heights change"""
    bl_idname = 'ps1.vertex_drop_surface'
    bl_label = 'Drop to Surface'
    bl_options = {'REGISTER', 'UNDO'}

    look: EnumProperty(name='Look', items=[
        ('BELOW', 'Below First', 'The surface under each vertex; above it only where there is nothing below'),
        ('DOWN', 'Below Only', 'Only the surface under each vertex; vertices with nothing below stay'),
        ('NEAREST', 'Nearest', 'The nearer surface, above or below')], default='BELOW')
    surface: EnumProperty(name='Surface', items=[
        ('ALL', 'All Visible Meshes', 'Faces of this mesh that do not use a selected vertex, and every other visible '
                                      'mesh surface under the selection, including collection and Geometry Nodes instances'),
        ('SELF', 'This Mesh Only', 'Only faces of the mesh you are editing that do not use a selected vertex')],
        default='ALL')
    offset: FloatProperty(name='Height Above (tiles)', step=25, default=0.0, min=-50.0, max=50.0,
                          description='Leave the vertices this far above the surface they land on')

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    @E.guarded
    def execute(self, context):
        ob, bm = E.begin(context)
        verts = _selected_verts(bm)
        if not verts:
            raise E.Refuse('Select vertices, edges or faces first')
        t = E.tile_of(context, ob)
        M = ob.matrix_world
        E.require_invertible(ob, 'dropping vertices')
        inv = M.inverted()
        world = [M @ v.co for v in verts]
        bounds = ((min(p.x for p in world) - 1e-4, min(p.y for p in world) - 1e-4),
                  (max(p.x for p in world) + 1e-4, max(p.y for p in world) + 1e-4))
        trees = _surface_trees(context, ob, bm, M, set(verts), self.surface == 'ALL', bounds)
        if not trees:
            raise E.Refuse('There is no surface to drop onto: no faces lie under or over the selection apart from '
                           'its own' + (' (Surface: This Mesh Only)' if self.surface == 'SELF' else ''))
        down, up = Vector((0, 0, -1)), Vector((0, 0, 1))
        targets, missed = [], 0
        for v in verts:
            p = M @ v.co
            start = p + up * 1e-4
            below = _cast(trees, start, down)
            above = None if self.look == 'DOWN' else _cast(trees, p - up * 1e-4, up)
            if self.look == 'BELOW':
                hit = below or above
            elif self.look == 'DOWN':
                hit = below
            else:
                hit = min((h for h in (below, above) if h), key=lambda h: abs(h[0].z - p.z), default=None)
            if hit is None:
                missed += 1
                continue
            targets.append((v, Vector((p.x, p.y, hit[0].z + self.offset * t))))
        if not targets:
            raise E.Refuse('No surface was found straight above or below the selected vertices; move them over a floor'
                           + (', or set Surface to All Visible Meshes' if self.surface == 'SELF' else '')
                           + (', or set Look to Nearest' if self.look == 'DOWN' else ''))
        moved = 0
        for v, s in targets:
            if abs((M @ v.co).z - s.z) > 1e-9:
                E.set_world(ob, v, s, inv)
                moved += 1
        E.finish(ob, bm)
        E.record(ob, 'vertex_drop_surface', self)
        self.report({'INFO'}, f"Dropped {E.plural(moved, 'vertex', 'vertices')} onto the surface"
                              + (f"; {E.plural(missed, 'vertex', 'vertices')} had none below or above and stayed"
                                 if missed else ''))
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Curve points (any curve in Edit Mode)
# ---------------------------------------------------------------------------

def curve_poll(context, cls=None):
    ob = context.active_object
    why = None
    if ob is None or ob.type != 'CURVE':
        why = 'Select a curve and press Tab for Edit Mode'
    elif ob.data.library is not None:
        why = 'This curve is linked from another file; make it local (Object > Relations > Make Local) to edit it'
    elif context.mode != 'EDIT_CURVE':
        why = 'Works on curve points in Edit Mode: press Tab with the curve selected'
    if why is not None and cls is not None:
        cls.poll_message_set(why)
    return why is None


def _points(sp):
    return list(sp.bezier_points) if sp.type == 'BEZIER' else list(sp.points)


def _is_sel(sp, p):
    return p.select_control_point if sp.type == 'BEZIER' else p.select


def _co(sp, p):
    return p.co.copy() if sp.type == 'BEZIER' else p.co.xyz.copy()


def _move(sp, p, new):
    """Move a control point; Bézier handles keep their offsets."""
    if sp.type == 'BEZIER':
        d = new - p.co
        p.co = new
        p.handle_left = p.handle_left + d
        p.handle_right = p.handle_right + d
    else:
        p.co = (new.x, new.y, new.z, p.co[3])


def selected_runs(sp):
    """Runs of consecutive selected points in a spline: [[index, ...]] (a cyclic spline wraps)."""
    pts = _points(sp)
    n = len(pts)
    sel = [_is_sel(sp, p) for p in pts]
    if all(sel):
        return [list(range(n)) + ([0] if sp.use_cyclic_u and n > 2 else [])]
    runs, cur = [], []
    for i in range(n):
        if sel[i]:
            cur.append(i)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    if sp.use_cyclic_u and len(runs) > 1 and runs[0][0] == 0 and runs[-1][-1] == n - 1:
        runs[0] = runs.pop() + runs[0]
    return runs


class PS1_OT_curve_points_even(bpy.types.Operator):
    """Space the selected curve points evenly between the two ends of each selected run (the ends stay);
Straighten also puts them on the straight line between the ends. Works on any curve"""
    bl_idname = 'ps1.curve_points_even'
    bl_label = 'Even Out Points'
    bl_options = {'REGISTER', 'UNDO'}

    straighten: BoolProperty(name='Straighten', default=False,
                             description='Put the points on the straight line between the ends of the run')
    heights: BoolProperty(name='Even Out Heights Too', default=True,
                          description='Off: points slide in plan only and keep their own heights')

    @classmethod
    def poll(cls, context):
        return curve_poll(context, cls)

    def execute(self, context):
        from .live_curves import _edit_curve_roundtrip
        ob = context.active_object
        if E.is_singular(ob.matrix_world):
            self.report({'WARNING'}, E.singular_message('moving points'))
            return {'CANCELLED'}
        M = ob.matrix_world
        inv = M.inverted_safe()

        def run(_ob):
            moved = runs_done = closed = 0
            for sp in ob.data.splines:
                pts = _points(sp)
                for r in selected_runs(sp):
                    if len(r) < 3:
                        continue
                    if self.straighten and r[0] == r[-1]:
                        # every point of a closed curve: the run ends where it starts, so there is no line between
                        # its ends (straightened onto it, every point went to the first)
                        closed += 1
                        continue
                    W = [M @ _co(sp, pts[i]) for i in r]
                    runs_done += 1
                    if self.straighten:
                        targets = [W[0] + (W[-1] - W[0]) * (k / (len(r) - 1)) for k in range(len(r))]
                    else:
                        path = W if self.heights else [p.xy for p in W]
                        cum = E.cumulative(path)
                        total = cum[-1]
                        if total < 1e-9:
                            continue
                        targets = [W[0]]
                        j = 0
                        for k in range(1, len(r) - 1):
                            d = total * k / (len(r) - 1)
                            while j < len(W) - 2 and cum[j + 1] < d:
                                j += 1
                            seg = cum[j + 1] - cum[j]
                            f = 0.0 if seg < 1e-12 else (d - cum[j]) / seg
                            targets.append(W[j] + (W[j + 1] - W[j]) * f)
                        targets.append(W[-1])
                    for k in range(1, len(r) - 1):
                        tgt = targets[k]
                        if not self.heights:
                            tgt = Vector((tgt.x, tgt.y, W[k].z))
                        if (tgt - W[k]).length > 1e-9:
                            _move(sp, pts[r[k]], inv @ tgt)
                            moved += 1
            return moved, runs_done, closed

        moved, runs, closed = _edit_curve_roundtrip(context, ob, run)
        if not runs:
            self.report({'WARNING'}, "A closed curve's points go all the way round, so there are no two ends to "
                        "straighten between: leave one point unselected, or turn Straighten off to space them evenly "
                        "round the loop" if closed else
                        'Select three or more points in a row on a curve (the two ends stay put)')
            return {'CANCELLED'}
        self.report({'INFO'}, f"{E.plural(moved, 'point')} moved in {E.plural(runs, 'run')}"
                              + (f"; {E.plural(closed, 'closed curve')} left alone (no two ends to straighten "
                                 f"between: leave one point unselected)" if closed else ''))
        return {'FINISHED'}


class PS1_OT_curve_points_snap(bpy.types.Operator):
    """Snap the selected curve points onto the scene lattice (Level Units); handles move with them"""
    bl_idname = 'ps1.curve_points_snap'
    bl_label = 'Snap Points to Lattice'
    bl_options = {'REGISTER', 'UNDO'}

    axes: EnumProperty(name='Axes', items=SNAP_AXES, default='XY')

    @classmethod
    def poll(cls, context):
        return curve_poll(context, cls)

    def execute(self, context):
        from .live_curves import _edit_curve_roundtrip
        ob = context.active_object
        if E.is_singular(ob.matrix_world):
            self.report({'WARNING'}, E.singular_message('moving points'))
            return {'CANCELLED'}
        q = E.core().quantum(context)
        if q <= 0:
            self.report({'ERROR'}, _NO_LATTICE)
            return {'CANCELLED'}
        M = ob.matrix_world
        inv = M.inverted_safe()

        def run(_ob):
            # Check all runs before touching any point. A short edge can disappear
            # against an unselected neighbour, including across the closing segment.
            moves, seen = [], 0
            for sp in ob.data.splines:
                points = _points(sp)
                before = [M @ _co(sp, p) for p in points]
                after = list(before)
                for i, p in enumerate(points):
                    if p.hide or not _is_sel(sp, p):
                        continue
                    seen += 1
                    target = _snap_point(before[i], q, self.axes)
                    if (target - before[i]).length > 1e-9:
                        after[i] = target
                        moves.append((sp, p, inv @ target))
                for i in range(0 if sp.use_cyclic_u else 1, len(points)):
                    if ((after[i] - after[i - 1]).length < 1e-7
                            and (before[i] - before[i - 1]).length >= 1e-7):
                        return None, seen
            for sp, p, target in moves:
                _move(sp, p, target)
            return len(moves), seen

        moved, seen = _edit_curve_roundtrip(context, ob, run)
        if moved is None:
            self.report({'WARNING'}, 'Snapping would put neighbouring points together. Use a finer lattice '
                                      'or move the points apart. The guide is unchanged')
            return {'CANCELLED'}
        if not seen:
            self.report({'WARNING'}, 'Select curve points first')
            return {'CANCELLED'}
        self.report({'INFO'}, f"Moved {E.plural(moved, 'point')} of {seen} onto the {q:g} lattice")
        return {'FINISHED'}


def draw_curve_point_tools(lay):
    """Selected-point tools for any curve in Edit Mode (Edit Mode Workshop and the right-click menu)."""
    row = lay.row(align=True)
    row.operator('ps1.curve_points_even', text='Even Out', icon='IPO_LINEAR').straighten = False
    row.operator('ps1.curve_points_even', text='Straighten').straighten = True
    lay.operator('ps1.curve_points_snap', icon='SNAP_GRID')


VERTEX_TOOLS = (
    (B('ps1.vertex_heights', 'Level Heights...', text='Level', mode='LEVEL'),
     B('ps1.vertex_heights', 'Ramp between Ends...', text='Ramp', mode='RAMP'),
     B('ps1.vertex_heights', 'Slope in a Direction...', text='Slope', mode='SLOPE'),
     B('ps1.vertex_heights', 'Snap Heights to Steps...', text='Steps', mode='STEPS')),
    B('ps1.vertex_snap_lattice', 'Snap to Lattice...', icon='SNAP_GRID'),
    B('ps1.vertex_drop_surface', 'Drop to Surface...', icon='SNAP_FACE'),
)


def draw_vertex_tools(lay):
    """Selected-vertex tools for mesh Edit Mode: the sidebar group (the right-click menu draws the same list)."""
    draw_buttons(lay, VERTEX_TOOLS)
    from .viewport_preset import draw_weld_toggle
    draw_weld_toggle(lay, bpy.context)


CLASSES = (PS1_OT_vertex_heights, PS1_OT_vertex_snap_lattice, PS1_OT_vertex_drop_surface, PS1_OT_curve_points_even, PS1_OT_curve_points_snap)


register, unregister = bpy.utils.register_classes_factory(CLASSES)

