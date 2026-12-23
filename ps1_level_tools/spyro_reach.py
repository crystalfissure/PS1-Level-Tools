"""Spyro Reach: draw where a running jump, a jump-and-glide and a charge jump from a selected ledge edge come down.

The arcs are Blowhard's Revenge's own movement (`spyro_motion`, read from BP_Spyro's Blueprints and Unreal's
Character Movement), stepped in open air at 1/60 s with forward held, as a player would:
- one tile is 249.856 cm (the level ports are Blender x 100 x 1.22; measured 249.9 on the Glimmer port);
- the jump rises at 489.5 cm/s while Space is held, up to 0.2 s, then falls at 980 x 1.5 = 1470 cm/s^2: a jump
  peaks at 179.4 cm (0.72 tile) after 0.53 s and lands after 1.03 s;
- jumping keeps 30 % of the running speed (Invoked Jump), and from the next tick the stick sets the speed in the
  air: 350 cm/s along it. A running jump on the flat lands 358 cm (1.43 tiles) on, and letting go of the stick after
  the top drops Spyro straight down;
- gliding stops Spyro dead and pulls him towards 690 cm/s forward and 215 down (850 forward with Fast Glide, which
  the shipped game has off) at 8.25 per second: with the glide pressed 0.5 s after take-off (just before the top) he
  lands 753 cm (3.01 tiles) on at the take-off height, 886 cm (3.55 tiles) with Fast Glide;
- the charge jump keeps 30 % of the charge speed (846 cm/s on the flat), rises at 343 cm/s for 0.09 s and peaks at
  71 cm, but the charge pushes him back up to full speed in the air: 480 cm (1.92 tiles) on;
- the capsule is 48 cm round and 96 cm tall; walking steps up nothing over 18.5 cm (0.074 tile) and slopes up
  to 32.8 degrees.
Replaying the Play In Editor run (the jump started from code, which skips the Blueprint's input:
no 30 %, no stick in the air) through the same model gives every timed sample within 0.2 cm.
"""
import math

import bmesh
import bpy
from bpy.props import BoolProperty, FloatProperty, StringProperty
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .core_settings import PORT_TILE_CM, game_tile_cm
from . import edit_common as E
from . import spyro_motion as MO

COLLECTION = 'Spyro Reach'
DT = MO.DT
GLIDE_AT = 0.5               # seconds after take-off the glide is pressed (just before the top of the jump)
LET_GO = 0.3                 # Space is let go after its 0.2 s hold

PROFILES = {
    'BLOWHARD': dict(tile_cm=PORT_TILE_CM, run=MO.WALK, charge=MO.CHARGE * MO.charge_scale(0.0), jump=MO.JUMP_Z,
                     hold=MO.JUMP_HOLD, gravity=-MO.GRAVITY * MO.GRAVITY_SCALE, air_speed=MO.AIR_STICK,
                     glide=MO.GLIDE, fast_glide=MO.FAST_GLIDE, sink=MO.GLIDE_SINK, walk_step=MO.STEP,
                     slope=MO.WALKABLE, radius=MO.RADIUS, height=2.0 * MO.HALF_HEIGHT),
}


def jump_peak_tiles(profile='BLOWHARD', *, tile_cm=None):
    """How high a jump peaks above take-off, in tiles: the rise while Space is held, then the climb it carries up
    to the top (179.4 cm, 0.72 tile, for Blowhard's Revenge)."""
    p = PROFILES[profile]
    up, hold, g = p['jump'], p['hold'], p['gravity']
    return (up * hold + up * up / (2.0 * g)) / (tile_cm if tile_cm is not None else p['tile_cm'])


MOVES = (
    ('RUN_JUMP', 'Running Jump', 'Run off the edge holding forward and jump: 30 % of the run, then 350 cm/s in the air',
     (1.0, 0.55, 0.1, 1.0)),
    ('GLIDE', 'Jump + Glide', 'Running jump, glide pressed at the top of the jump (0.5 s)', (0.2, 0.75, 1.0, 1.0)),
    ('CHARGE_JUMP', 'Charge Jump', 'Charge off the edge and jump: the charge pushes Spyro back to full charge speed '
                                   'in the air', (1.0, 0.25, 0.3, 1.0)),
)
MOVE_LABEL = {m[0]: m[1] for m in MOVES}


def simulate(move, prof=None, fast_glide=True, t_max=8.0, dt=DT, glide_at=GLIDE_AT):
    """[(time s, distance out cm, height cm)] for one move from take-off, until t_max: Spyro at full speed on the
    ledge (charging for a second for the charge jump), forward held, Space pressed at 0 and let go at 0.3 s; for the
    glide pressed again at `glide_at`. `prof` is accepted for older callers and ignored (the movement is the game's)."""
    opts = MO.Options(fast_glide=fast_glide)
    charging = move == 'CHARGE_JUMP'
    sp = MO.Spyro.running(charging=charging, options=opts)
    world = MO.OpenAir()
    k_glide = int(round(glide_at / dt)) if move == 'GLIDE' else None
    k_off = int(round(LET_GO / dt))
    out = [(0.0, 0.0, 0.0)]
    for k in range(int(round(t_max / dt))):
        held = k < k_off or (k_glide is not None and k >= k_glide)
        sp.step(MO.Inputs(forward=1.0, charge_held=charging, jump_pressed=(k == 0 or k == k_glide), jump_held=held,
                          jump_released=(k == k_off)), world, dt)
        out.append((sp.time, sp.pos.x, sp.pos.z))
    return out


def replay_pie_glide(glide_at=0.5, t_max=2.0):
    """The Play In Editor run replayed through the model: a second of add_movement_input(+X), then
    Jump() from code each frame of which the Blueprint's input never sees (no 30 %, no stick in the air), and the
    glide asked for (Jump Input Received) on the first frame at or after `glide_at` s. [(time, out, up)] in cm."""
    sp = MO.Spyro()
    world = MO.Flat()
    for _k in range(60):
        sp.pending_input = sp.pending_input + Vector((1.0, 0.0, 0.0))
        sp.step(MO.Inputs(), world)
    x0, z0, t0 = sp.pos.x, sp.pos.z, sp.time
    sp.pressed_jump = True
    out, glided = [(0.0, 0.0, 0.0)], False
    while sp.time - t0 < t_max:
        sp.pending_input = sp.pending_input + Vector((1.0, 0.0, 0.0))
        if not glided and sp.time - t0 > glide_at - 1e-6:
            sp.stop_jumping()
            sp._jump_input_received(MO.Inputs(), world)
            glided = True
        sp.step(MO.Inputs(), world)
        out.append((sp.time - t0, sp.pos.x - x0, sp.pos.z - z0))
        if sp.walking and sp.time - t0 > glide_at:
            break
    return out


def flat_landing(move, prof=None, fast_glide=False):
    """Distance out (cm) where the move comes back down to its take-off height."""
    pts = simulate(move, prof, fast_glide)
    for (_t0, x0, z0), (_t1, x1, z1) in zip(pts, pts[1:]):
        if z0 > 0.0 >= z1:
            return x0 + (x1 - x0) * z0 / (z0 - z1)
    return None


def apex(prof=None):
    pts = simulate('RUN_JUMP', prof, t_max=2.0)
    return max(z for _t, _x, z in pts)


# ---------------------------------------------------------------------------
# Launch points
# ---------------------------------------------------------------------------

def _floor_face(edge, M, N):
    best = None
    for f in edge.link_faces:
        n = (N @ f.normal).normalized()
        if n.z > 0.5 and (best is None or n.z > best[1]):
            best = (f, n.z)
    return best[0] if best else None


def _outward(edge, face, M):
    a, b = M @ edge.verts[0].co, M @ edge.verts[1].co
    d = b - a
    d.z = 0.0
    if d.length < 1e-9:
        return None
    side = Vector((d.y, -d.x, 0.0)).normalized()
    mid = (a + b) * 0.5
    c = M @ face.calc_center_median()
    if side.dot(Vector((c.x - mid.x, c.y - mid.y, 0.0))) > 0.0:
        side = -side
    return side


def _rises(edge, floor, M, eps):
    """True when another face on the edge climbs above it: the edge is the foot of a wall or a slope, not a
    ledge to jump off (jumping from it goes straight into that face)."""
    top = max((M @ v.co).z for v in edge.verts) + eps
    return any(any((M @ v.co).z > top for v in f.verts) for f in edge.link_faces if f is not floor)


def launches(bm, M, every=False, limit=32, tile=2.048, wall_feet=None):
    """[(point, outward direction)] from the selected edges that have a floor face on one side: the middle of
    each connected run (or every edge), pointing horizontally away from the floor. Edges at the foot of a wall
    or slope that rises from them are left out (and appended to `wall_feet` when it is a list)."""
    N = M.to_3x3().inverted_safe().transposed()
    edges = []
    for e in bm.edges:
        if not e.select:
            continue
        f = _floor_face(e, M, N)
        if f is None:
            continue
        if _rises(e, f, M, 0.01 * tile):
            if wall_feet is not None:
                wall_feet.append(e)
            continue
        out = _outward(e, f, M)
        if out is not None:
            edges.append((e, out))
    if every:
        res = [((M @ e.verts[0].co + M @ e.verts[1].co) * 0.5, out) for e, out in edges]
        return res[:limit]
    # connected runs: union-find on vertex indices
    bm.verts.index_update()
    parent = {}

    def find(i):
        root = i
        while parent.get(root, root) != root:
            root = parent[root]
        while parent.get(i, i) != root:
            parent[i], i = root, parent[i]
        return root
    for e, _out in edges:
        ra, rb = find(e.verts[0].index), find(e.verts[1].index)
        if ra != rb:
            parent[ra] = rb
    runs = {}
    for e, out in edges:
        runs.setdefault(find(e.verts[0].index), []).append((e, out))
    res = []
    for run in runs.values():
        mids = [((M @ e.verts[0].co + M @ e.verts[1].co) * 0.5, out) for e, out in run]
        centre = sum((m for m, _o in mids), Vector()) / len(mids)
        mid, out = min(mids, key=lambda mo: (mo[0] - centre).length)
        avg = sum((o for _m, o in mids), Vector())
        if avg.length > 1e-6 and avg.normalized().dot(out) > 0.5:
            out = avg.normalized()
        res.append((mid, out))
    res.sort(key=lambda mo: (round(mo[0].x, 4), round(mo[0].y, 4), round(mo[0].z, 4)))
    return res[:limit]


# ---------------------------------------------------------------------------
# Tracing
# ---------------------------------------------------------------------------

class _Placed:
    """A BVH in an instance's local space, cast with world-space segments (shared by every placement)."""

    def __init__(self, tree, matrix):
        self.tree = tree
        self.matrix = matrix
        self.inverse = matrix.inverted()
        self.normals = matrix.to_3x3().inverted().transposed()

    def ray_cast(self, origin, direction, distance):
        o = self.inverse @ origin
        d = self.inverse.to_3x3() @ (direction * distance)
        length = d.length
        if length < 1e-12:
            return None, None, None, None
        hit, normal, index, _dist = self.tree.ray_cast(o, d / length, length)
        if hit is None:
            return None, None, None, None
        point = self.matrix @ hit
        return point, (self.normals @ normal).normalized(), index, (point - origin).length


def level_instances(context, ob=None):
    """(evaluated mesh, world matrix, object) for every visible mesh the player could touch: modifiers, Geometry
    Nodes output (live pieces) and collection instances through the depsgraph. Hidden objects and the Spyro Reach
    arcs are left out, and so is every mesh in Edit Mode (`ob`, and any other object edited with it), with its linked
    copies and the instances made of it: `edited_instances` reads them as edited now. What the edited mesh's own
    modifiers instance from other objects stays in."""
    dg = context.evaluated_depsgraph_get()
    arcs = bpy.data.collections.get(COLLECTION)
    arcs = {o.original for o in arcs.all_objects} if arcs else set()
    visible = {o.original for o in context.visible_objects}
    for inst in dg.object_instances:
        other = inst.object
        if other.type != 'MESH' or not inst.show_self:
            continue
        source = other.original
        parent = inst.parent.original if inst.parent is not None else None
        owner = parent if inst.is_instance else source
        if owner not in visible or owner in arcs:
            continue
        if _edited(source):
            continue                    # a mesh in Edit Mode, or a copy of it: `edited_instances`
        if not len(other.data.polygons):
            continue
        yield other.data, inst.matrix_world.copy(), other


def _edited(ob):
    """Whether `ob` shows a mesh in Edit Mode: its own, or one it shares with an object being edited. Its evaluated
    data is then a wrapper round the edit mesh, with no faces of its own to read."""
    return ob.type == 'MESH' and ob.data is not None and ob.data.is_editmode


def edited_instances(context, ob):
    """The meshes in Edit Mode as they are now (`ob`, and any other object edited with it), once for each visible
    object or instance showing one (linked copies, and what the edited object's own modifiers make of it, as Edit
    Mode draws them): (world vertices, polygons), without the faces hidden in Edit Mode. Each is read from the object
    showing it (`to_mesh`): an instance its Geometry Nodes make can hold geometry of its own (a cube made in the
    tree), and an edited object's evaluated data has no faces to read. Read from the bmesh alone, the edited object's
    modifiers (an Array's copies) and its linked copies were missing."""
    dg = context.evaluated_depsgraph_get()
    arcs = bpy.data.collections.get(COLLECTION)
    arcs = {o.original for o in arcs.all_objects} if arcs else set()
    visible = {o.original for o in context.visible_objects}
    for inst in dg.object_instances:
        other = inst.object
        if other.type != 'MESH' or not inst.show_self:
            continue
        source = other.original
        parent = inst.parent.original if inst.parent is not None else None
        owner = parent if inst.is_instance else source
        if owner not in visible or owner in arcs or not _edited(source):
            continue
        me = other.to_mesh()
        try:
            hide = me.attributes.get('.hide_poly')
            hidden = [False] * len(me.polygons)
            if hide is not None and hide.domain == 'FACE':
                hide.data.foreach_get('value', hidden)
            W = inst.matrix_world
            yield ([W @ v.co for v in me.vertices],
                   [tuple(p.vertices) for p, off in zip(me.polygons, hidden) if not off])
        finally:
            other.to_mesh_clear()


def obstacle_trees(context, ob, bm):
    """(trees, lowest z): the edited mesh as it is now (`edited_instances`), and every visible evaluated mesh
    (`level_instances`). An arc that falls below the lowest z has missed everything."""
    trees = []
    lowest = math.inf
    for verts, polys in edited_instances(context, ob):
        if polys:
            trees.append(BVHTree.FromPolygons(verts, polys, epsilon=0.0))
            lowest = min(lowest, min(v.z for v in verts))
    cache = {}
    for me, W, other in level_instances(context, ob):
        key = me.as_pointer()
        if key not in cache:
            pts = [v.co.copy() for v in me.vertices]
            cache[key] = (pts, BVHTree.FromPolygons(pts, [tuple(p.vertices) for p in me.polygons], epsilon=0.0))
        pts, tree = cache[key]
        if E.is_singular(W):
            trees.append(BVHTree.FromPolygons([W @ p for p in pts], [tuple(p.vertices) for p in me.polygons],
                                              epsilon=0.0))
        else:
            trees.append(_Placed(tree, W))
        lowest = min(lowest, min((W @ Vector(c)).z for c in other.bound_box))
    return trees, lowest


def level_tree(context, ob=None, bm=None):
    """(one world-space BVH of the whole level, lowest z, face count): the mesh in Edit Mode as it is now, if any
    (`ob` with its `bm`; `edited_instances`), plus every visible evaluated mesh. For Play Test, which casts many
    short rays a tick."""
    verts, polys = [], []
    edited = ob if ob is not None and bm is not None else None
    if edited is not None:
        for some, faces in edited_instances(context, edited):
            base = len(verts)
            verts.extend(some)
            polys.extend([base + i for i in p] for p in faces)
    for me, W, _other in level_instances(context, edited):
        base = len(verts)
        verts.extend(W @ v.co for v in me.vertices)
        polys.extend([base + i for i in p.vertices] for p in me.polygons)
    if not polys:
        return None, 0.0, 0
    return BVHTree.FromPolygons(verts, polys, epsilon=0.0), min(v.z for v in verts), len(polys)


def trace(trees, start, out, pts, scale, lowest=-math.inf):
    """Follow the arc from `start` and return (world points up to the first hit, hit location, hit normal).
    A miss stops once the arc is below `lowest`."""
    up = Vector((0.0, 0.0, 1.0))
    world = [start + out * (x * scale) + up * (z * scale) for _t, x, z in pts]
    lift = up * (0.2 * scale)        # 2 mm in the game, so the take-off floor is not the first hit
    path = [world[0]]
    for a, b in zip(world, world[1:]):
        a2, b2 = a + lift, b + lift
        d = b2 - a2
        length = d.length
        if length < 1e-12:
            continue
        best = None
        for tree in trees:
            hit = tree.ray_cast(a2, d / length, length)
            if hit[0] is not None and (best is None or hit[3] < best[3]):
                best = hit
        if best is not None:
            path.append(best[0] - lift)
            n = best[1]
            if n.dot(d) > 0.0:
                n = -n
            return path, best[0] - lift, n
        path.append(b)
        if b.z < lowest:
            break
    return path, None, None


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _material(name, colour):
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
    mat.diffuse_color = colour
    return mat


def clear_curves():
    coll = bpy.data.collections.get(COLLECTION)
    if coll is None:
        return 0
    n = 0
    for o in list(coll.objects):
        data = o.data
        bpy.data.objects.remove(o, do_unlink=True)
        if data is not None and data.users == 0:
            bpy.data.curves.remove(data)
        n += 1
    return n


def draw_curve(context, move, paths, colour, tile):
    coll = bpy.data.collections.get(COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(COLLECTION)
    if coll.name not in context.scene.collection.children:
        try:
            context.scene.collection.children.link(coll)
        except RuntimeError:
            pass
    name = f'{COLLECTION}: {MOVE_LABEL[move]}'
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    cu.bevel_depth = 0.02 * tile
    for path in paths:
        sp = cu.splines.new('POLY')
        sp.points.add(len(path) - 1)
        for p, co in zip(sp.points, path):
            p.co = (co.x, co.y, co.z, 1.0)
    cu.materials.append(_material(name, colour))
    obj = bpy.data.objects.new(name, cu)
    obj.color = colour
    obj.show_in_front = True
    obj.hide_select = True
    obj['ps1_spyro_reach'] = move
    coll.objects.link(obj)
    return obj


# ---------------------------------------------------------------------------
# Operator
# ---------------------------------------------------------------------------

class PS1_OT_spyro_reach(bpy.types.Operator):
    """Draw where Spyro comes down from the selected ledge edge: a running jump and a running jump with a glide at
its top, traced against this mesh and every visible mesh. Uses Blowhard's Revenge's measured movement (tile size from Level Units → Unreal Target). The arcs go in the Spyro Reach collection and are replaced each time; the mesh is not changed"""
    bl_idname = 'ps1.spyro_reach'
    bl_label = 'Spyro Reach'
    bl_options = {'REGISTER', 'UNDO'}

    run_jump: BoolProperty(name='Running Jump', default=True, description="Include a running jump in the reach")
    glide: BoolProperty(name='Jump + Glide', default=True,
                        description='Running jump, then glide from the top of the jump (pressed 0.5 s after take-off)')
    charge_jump: BoolProperty(name='Charge Jump', default=False,
                              description='Jump out of a charge: it rises only 0.28 tile, but the charge pushes '
                                          'Spyro back to full charge speed in the air (read from the Blueprint; not '
                                          'timed in the game)')
    fast_glide: BoolProperty(name='Fast Glide', default=False,
                             description="Blowhard's Revenge's Fast Glide option: 850 cm/s forward. Off, as in the "
                                         "shipped game: the normal 690")
    every_edge: BoolProperty(name='From Every Edge', default=False,
                             description='One arc from the middle of every selected edge (up to 32) instead of '
                                         'one from the middle of each connected run')
    tile_cm: FloatProperty(name='Tile in Game (cm)', default=PORT_TILE_CM, options={'SKIP_SAVE'}, min=1.0, max=100000.0,
                           description="Starts from Level Units → Unreal Target. Override for this set of arcs")
    clear: BoolProperty(name='Clear', default=False, options={'SKIP_SAVE'},
                        description='Remove the drawn arcs')
    result: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return E.edit_poll(context, cls)

    def draw(self, context):
        lay = self.layout
        row = lay.row(align=True)
        row.prop(self, 'run_jump', toggle=True)
        row.prop(self, 'glide', toggle=True)
        row.prop(self, 'charge_jump', toggle=True)
        sub = lay.row()
        sub.enabled = self.glide
        sub.prop(self, 'fast_glide')
        lay.prop(self, 'every_edge')
        lay.prop(self, 'tile_cm')
        if self.result:
            for line in self.result.split('\n'):
                lay.label(text=line)

    def execute(self, context):
        if self.clear:
            n = clear_curves()
            self.report({'INFO'}, f"Removed {E.plural(n, 'Spyro Reach arc')}")
            return {'FINISHED'}
        ob = context.edit_object or context.active_object
        bm = bmesh.from_edit_mesh(ob.data)
        bm.verts.ensure_lookup_table()
        bm.normal_update()
        try:
            tile = E.tile_of(context, ob)
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        M = ob.matrix_world
        feet = []
        starts = launches(bm, M, self.every_edge, tile=tile, wall_feet=feet)
        if not starts:
            if feet:
                self.report({'WARNING'}, f"The selected {E.plural(len(feet), 'edge')} {'is' if len(feet) == 1 else 'are'} "
                                         'at the foot of a wall or slope that rises from it: select the edge of a '
                                         'ledge, where the ground drops away or ends')
            else:
                self.report({'WARNING'}, 'Select the edge of a floor to jump from (Edge Select, 2): an edge with an '
                                         'up-facing face on one side')
            return {'CANCELLED'}
        moves = [m for m, on in (('RUN_JUMP', self.run_jump), ('GLIDE', self.glide),
                                 ('CHARGE_JUMP', self.charge_jump)) if on]
        if not moves:
            self.report({'WARNING'}, 'Every move is turned off. Turn on Running Jump or Jump + Glide in the Adjust Last '
                                    'Operation panel')
            return {'CANCELLED'}
        prof = PROFILES['BLOWHARD']
        if not self.properties.is_property_set('tile_cm'):
            self.tile_cm = game_tile_cm(context)
        scale = tile / self.tile_cm             # Blender units per game cm
        trees, lowest = obstacle_trees(context, ob, bm)
        lowest -= tile
        clear_curves()
        lines = []
        for move in moves:
            pts = simulate(move, fast_glide=self.fast_glide)
            paths, found = [], []
            for start, out in starts:
                path, hit, n = trace(trees, start, out, pts, scale, lowest)
                if len(path) > 1:
                    paths.append(path)
                if hit is not None:
                    dist = Vector((hit.x - start.x, hit.y - start.y)).length / tile
                    dz = (hit.z - start.z) / tile
                    walkable = n.z >= math.cos(math.radians(prof['slope']))
                    found.append((dist, dz, walkable))
                else:
                    found.append(None)
            colour = next(m[3] for m in MOVES if m[0] == move)
            if paths:
                draw_curve(context, move, paths, colour, tile)
            lines.append(_describe(MOVE_LABEL[move], found))
        lines.append(f"Climbs: walking {prof['walk_step'] / self.tile_cm:.2f} tile; a jump tops out at "
                     f"{apex() / self.tile_cm:.2f} tile")
        self.result = '\n'.join(lines)
        self.report({'INFO'}, '; '.join(lines[:-1]))
        return {'FINISHED'}


def _describe(label, found):
    """One line per move: the first launch's landing, and the range if there are several."""
    hits = [f for f in found if f is not None]
    if not hits:
        return f'{label}: comes down on nothing (falls past the lowest surface)'

    def one(f):
        dist, dz, walkable = f
        where = 'lands' if walkable else 'hits a wall'
        height = 'level' if abs(dz) < 0.005 else (f'{dz:.2f} up' if dz > 0 else f'{-dz:.2f} below')
        return f'{where} {dist:.2f} tiles out, {height}'
    text = f'{label}: {one(hits[0])}'
    if len(found) > 1:
        lo, hi = min(h[0] for h in hits), max(h[0] for h in hits)
        misses = len(found) - len(hits)
        text += f' ({len(found)} arcs, {lo:.2f}-{hi:.2f} tiles out' + (f', {misses} land on nothing' if misses else '') + ')'
    return text


CLASSES = (PS1_OT_spyro_reach,)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
