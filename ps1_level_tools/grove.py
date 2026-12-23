# SPDX-License-Identifier: GPL-3.0-or-later
"""Plant Grove: copies of one piece scattered the way the levels place their trees, posts and rocks.

The piece is a Revolved Shape (a Pine Tree unless another is chosen) or, in Object Mode, the selected live piece or
mesh. The copies go round the 3D cursor, along a selected curve, or over the selected faces of a mesh in Edit Mode,
never closer together than Spacing, each its own size (Smallest to Largest) and turn (Seed). They are linked copies:
they share the first one's data, so Tab on any of them reshapes them all, and each keeps its own place and size.
On faces each copy is attached to that mesh, as a Revolved Shape placed on faces is, so Bake and Join welds it in.

The levels measured for the trees (Summer Forest, Glimmer, Gnasty's Loot, Crystal Glacier, Bentley's Outpost,
Charmed Ridge) group them in loose clumps and rows a little more than a canopy apart, each a slightly different size:
Spacing, Smallest and Largest start there."""
import bisect
import math
import random

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Matrix, Vector
from mathutils.geometry import interpolate_bezier

from .package import core
from . import live_revolve

SOURCES = ([('SELECTED', "Selected Piece", "Copies of the selected live piece or mesh (Object Mode: the active "
                                           "object, or the selected one that is not the guide curve)")]
           + [(key, value[0], value[1]) for key, value in live_revolve.PRESETS.items()])
TRIES = 80          # random places tried per copy wanted, before giving up on the rest


def disc_points(rnd, count, radius, spacing):
    """Up to `count` points (x, y) in a disc of `radius`, no two closer than `spacing` (darts, seeded)."""
    out = []
    for _ in range(count * TRIES):
        if len(out) >= count:
            break
        angle, reach = rnd.random() * math.tau, radius * math.sqrt(rnd.random())
        p = (reach * math.cos(angle), reach * math.sin(angle))
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= spacing for q in out):
            out.append(p)
    return out


def face_points(rnd, triangles, count, spacing):
    """Up to `count` points on the triangles [(a, b, c)] (world Vectors), area-weighted, no two closer than `spacing`
    in plan."""
    areas = [((b - a).cross(c - a)).length / 2 for a, b, c in triangles]
    total = sum(areas)
    if total <= 0:
        return []
    running, acc = [], 0.0
    for area in areas:
        acc += area
        running.append(acc)
    out = []
    for _ in range(count * TRIES):
        if len(out) >= count:
            break
        a, b, c = triangles[min(bisect.bisect_left(running, rnd.random() * total), len(triangles) - 1)]
        u, v = rnd.random(), rnd.random()
        if u + v > 1:
            u, v = 1 - u, 1 - v
        p = a + (b - a) * u + (c - a) * v
        if all((p.xy - q.xy).length >= spacing for q in out):
            out.append(p)
    return out


def curve_polyline(ob):
    """[[world Vector]] per spline of a curve object, Bezier segments sampled finely."""
    lines = []
    M = ob.matrix_world
    for spline in ob.data.splines:
        if spline.type == 'BEZIER':
            pts = spline.bezier_points
            n = len(pts)
            line = []
            for i in range(n if spline.use_cyclic_u else n - 1):
                p, q = pts[i], pts[(i + 1) % n]
                seg = interpolate_bezier(p.co, p.handle_right, q.handle_left, q.co, 16)
                line += seg if not line else seg[1:]
        else:
            line = [Vector(p.co[:3]) for p in spline.points]
            if spline.use_cyclic_u and line:
                line.append(line[0])
        if len(line) >= 2:
            lines.append([M @ Vector(p) for p in line])
    return lines


def along_points(rnd, lines, spacing, wander):
    """Points along the polylines, one every `spacing` from half a spacing in, each moved up to a quarter spacing along
    and up to `wander` sideways (seeded)."""
    out = []
    for line in lines:
        seglen = [(line[i + 1] - line[i]).length for i in range(len(line) - 1)]
        length = sum(seglen)
        k = 0
        while (k + 0.5) * spacing <= length + 1e-9:
            s = min(max((k + 0.5) * spacing + (rnd.random() - 0.5) * 0.5 * spacing, 0.0), length)
            i = 0
            while i < len(seglen) - 1 and s > seglen[i]:
                s -= seglen[i]
                i += 1
            d = line[i + 1] - line[i]
            p = line[i] + d * (s / seglen[i] if seglen[i] else 0.0)
            side = Vector((-d.y, d.x, 0.0))
            if side.length > 1e-9:
                p = p + side.normalized() * (rnd.random() * 2 - 1) * wander
            out.append(p)
            k += 1
    return out


class PS1_OT_grove_add(bpy.types.Operator):
    """Plant a grove: copies of a Pine Tree (or any Revolved Shape, or the selected piece) round the 3D cursor, along
a selected curve, or over the selected faces in Edit Mode, never closer than Spacing, each its own size and turn.
They share one shape: Tab on any of them edits them all. On faces each is attached to the mesh, so Bake and Join
welds it in"""
    bl_idname = 'ps1.grove_add'
    bl_label = 'Plant Grove'
    bl_options = {'REGISTER', 'UNDO'}

    source: EnumProperty(name='Piece', items=SOURCES, default='PINE_TREE',
                         description='What is planted: a Revolved Shape, or the selected piece (Object Mode)')
    count: IntProperty(name='Count', default=7, min=1, max=200,
                       description='How many, round the cursor or over the faces (along a curve: one every Spacing)')
    radius: FloatProperty(name='Radius (tiles)', default=6.0, min=0.5, max=200.0,
                          description='Round the cursor: how far from it the copies may stand')
    spacing: FloatProperty(name='Spacing (tiles)', default=3.0, min=0.25, max=100.0,
                           description='The least distance between two copies\' centres; along a curve, the distance '
                                       'from one to the next')
    wander: FloatProperty(name='Wander (tiles)', default=0.75, min=0.0, max=50.0,
                          description='Along a curve: how far each copy may stand to one side of it')
    smallest: FloatProperty(name='Smallest', default=0.8, min=0.1, max=10.0,
                            description='The smallest size, as a scale of the piece')
    largest: FloatProperty(name='Largest', default=1.2, min=0.1, max=10.0,
                           description='The largest size, as a scale of the piece')
    turn: BoolProperty(name='Turn Each', default=True, description='Turn each copy about its upright axis')
    seed: IntProperty(name='Seed', default=0, min=0, description='Another number, another arrangement')

    @classmethod
    def poll(cls, context):
        if context.mode in {'OBJECT', 'EDIT_MESH'}:
            return True
        cls.poll_message_set('Works in Object Mode (round the cursor, or along a selected curve) or mesh Edit Mode '
                             '(over the selected faces)')
        return False

    def draw(self, context):
        lay = self.layout
        lay.prop(self, 'source')
        col = lay.column(align=True)
        col.prop(self, 'count')
        col.prop(self, 'radius')
        col.prop(self, 'spacing')
        col.prop(self, 'wander')
        col = lay.column(align=True)
        col.prop(self, 'smallest')
        col.prop(self, 'largest')
        lay.prop(self, 'turn')
        lay.prop(self, 'seed')

    def _guide(self, context):
        """A selected plain curve (no modifiers, not a live piece) to plant along, or None."""
        for ob in context.selected_objects:
            if ob.type == 'CURVE' and not ob.modifiers and not ob.get('ps1_live_asset'):
                return ob
        return None

    def execute(self, context):
        api = core()
        rnd = random.Random(self.seed)
        lo, hi = sorted((self.smallest, self.largest))
        target = None
        if context.mode == 'EDIT_MESH':
            import bmesh
            from . import edit_common as E
            target = context.edit_object
            tile = E.tile_of(context, target)
            bm = bmesh.from_edit_mesh(target.data)
            M = target.matrix_world
            tris = [tuple(M @ loop.vert.co for loop in tri) for tri in bm.calc_loop_triangles() if tri[0].face.select]
            if not tris:
                self.report({'WARNING'}, 'No faces are selected. Select the faces to plant on (Face Select, 3), or Tab '
                                         'to Object Mode to plant round the 3D cursor')
                return {'CANCELLED'}
            if self.source == 'SELECTED':
                self.report({'WARNING'}, 'Selected Piece works in Object Mode: there, select the piece (and a curve to '
                                         'plant along). On faces, choose a Revolved Shape')
                return {'CANCELLED'}
            bpy.ops.object.mode_set(mode='OBJECT')
            spots = face_points(rnd, tris, self.count, self.spacing * tile)
            where = f'on the selected faces of {target.name}'
            wanted = self.count
        else:
            tile = api.tile_size(context)
            guide = self._guide(context)
            if guide is not None:
                spots = along_points(rnd, curve_polyline(guide), self.spacing * tile, self.wander * tile)
                where = f'along {guide.name}'
                wanted = len(spots)
            else:
                c = context.scene.cursor.location.copy()
                spots = [c + Vector((x, y, 0.0)) for x, y in
                         disc_points(rnd, self.count, self.radius * tile, self.spacing * tile)]
                where = 'round the 3D cursor'
                wanted = self.count
        if not spots:
            self.report({'WARNING'}, 'Nothing could be planted: the curve is shorter than half the Spacing, or the faces '
                                     'have no area')
            return {'CANCELLED'}
        if self.source == 'SELECTED':
            guide = self._guide(context)
            first = context.active_object if context.active_object is not None and context.active_object != guide \
                and context.active_object.select_get() else next(
                    (ob for ob in context.selected_objects if ob != guide and ob.type in {'MESH', 'CURVE'}), None)
            if first is None or first.type not in {'MESH', 'CURVE'}:
                self.report({'WARNING'}, 'Select the piece to plant copies of (a live piece or a mesh), and a curve to '
                                         'plant along if you want one; or choose a Revolved Shape as the Piece')
                return {'CANCELLED'}
            label = first.name
            base = first.matrix_world.copy()
            made = []
        else:
            label, profile, values = live_revolve.preset_values(self.source)
            first = live_revolve.add_shell(context, label, profile, values, tile=tile, location=spots[0])
            first['ps1_revolve_preset'] = self.source
            base = first.matrix_world.copy()
            made = [first]
        from .live_from_edges import ATTACH, STAND_IN
        # the piece's own size as Blender splits it from the turn (a mirrored piece's flip goes in the turn), kept
        # before the first copy is placed
        own = first.matrix_basis.decompose()[2]
        planted = []
        for i, spot in enumerate(spots):
            size = lo + (hi - lo) * rnd.random()
            angle = rnd.random() * math.tau if self.turn else 0.0
            if made and i == 0:
                ob = first
            else:
                ob = first.copy()                      # a linked copy: the same data, its own place
                for collection in first.users_collection:
                    collection.objects.link(ob)
            loc, rot, scale = base.decompose()
            # the piece's own turn and size, then this copy's, set in the world in one step: a copy keeps the piece's
            # parent, so a location written alone landed in the parent's space, and a turn written to rotation_euler
            # did nothing on a piece turned by quaternion or axis angle (as a glTF import is)
            ob.matrix_world = Matrix.LocRotScale(spot, Matrix.Rotation(angle, 3, 'Z') @ rot.to_matrix(), scale * size)
            ob.scale = own * size                      # exactly: read back from the world matrix, it carries rounding
            if target is not None:
                ob[ATTACH] = target
            elif ob is not first or not made:
                # a copy of a selected piece placed on a mesh's faces would keep its attachment to that mesh, and
                # Bake and Join would weld a tree standing elsewhere into it: copies off the faces stand on their own
                for key in (ATTACH, STAND_IN):
                    if key in ob:
                        del ob[key]
            ob['ps1_grove_seed'] = self.seed
            planted.append(ob)
        for ob in context.selected_objects:
            ob.select_set(False)
        for ob in planted:
            ob.select_set(True)
        context.view_layer.objects.active = planted[0]
        said = [f'{len(planted)} {"copy" if len(planted) == 1 else "copies"} of {label} {where}, sized {lo:g} to {hi:g}']
        if len(spots) < wanted:
            said.append(f'only {len(spots)} of {wanted} fit {self.spacing:g} tiles apart: lower Spacing, or widen the '
                        f'Radius or the faces')
        said.append('they share one shape, so Tab on any edits them all' + (
            f'; Bake and Join welds each into {target.name}' if target is not None else ''))
        self.report({'INFO'}, 'Grove: ' + '; '.join(said))
        return {'FINISHED'}


def register():
    bpy.utils.register_class(PS1_OT_grove_add)


def unregister():
    bpy.utils.unregister_class(PS1_OT_grove_add)
