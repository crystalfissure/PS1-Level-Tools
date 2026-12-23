"""Play Test: run, jump, charge, glide and hover Spyro round the level in the 3D Viewport.

The idea comes from libsm64-blender (Mario 64 in Blender's viewport); the loop does not. That plugin ticks from a
frame-change handler, so a slow viewport runs the game in slow motion. Here a window timer feeds a fixed 1/60 s
step through an accumulator, as libsm64's own host does, and the display is interpolated between the last two
steps. No ROM and no native library: every step is Blowhard's Revenge's own movement, read from its Blueprints and
Unreal's Character Movement (`spyro_motion`): the run's speed-up and slide to a stop, the jump held up to 0.2 s and
the speed it keeps (30 %, then the stick sets 350 cm/s in the air), the glide, the hover, the charge, its steering
and its jump, coyote time, the flop at the end of a long fall, and the slope that slows a walk uphill and speeds a
charge downhill. Spyro Reach draws the same model's arcs.

The body is Unreal's capsule (48 cm round, 96 cm tall) cast against one BVH of the level (every visible evaluated
mesh, or the mesh in Edit Mode as it is now):
- walking steps up nothing over 18.5 cm and stands on slopes up to 32.8 degrees; it sticks to the ground over
  drops up to 18.5 cm and falls off anything deeper;
- in the air the capsule's round bottom rides up over a corner less than its radius above the feet, anything
  higher is a wall, and hitting a wall stops the speed into it (gliding into one ends the glide);
- a ceiling stops the jump; falling a long way below the lowest surface goes back to the start.

What is drawn is Spyro himself once Load Spyro Model has baked him from the game (`spyro_model`): the mesh, texture
and animations of Blowhard's Revenge's BP_Spyro, placed on the capsule as the Blueprint places them, tilted to the
slope as the game tilts his mesh, and animated as its anim blueprint picks. Without one, the capsule.
"""
import math
import time

import bmesh
import bpy
from bpy.props import BoolProperty, FloatProperty
from mathutils import Quaternion, Vector

from .core_settings import PORT_TILE_CM, game_tile_cm
from . import edit_common as E
from . import gamepad as GP
from . import spyro_model as SM
from . import spyro_motion as MO
from . import spyro_reach as SR

DT = MO.DT
DRAW_DT = 1.0 / 30.0
VIEW_TURNED = 0.05     # degrees: the view's yaw off the game camera's by more than this was turned by hand
UP = Vector((0.0, 0.0, 1.0))
RING = [Vector((math.cos(k * math.pi / 4), math.sin(k * math.pi / 4), 0.0)) for k in range(8)]
# walls are felt for along 16 directions: between 8, the corners of a gap narrower than he is came into him unseen
SIDES = [Vector((math.cos(k * math.pi / 8), math.sin(k * math.pi / 8), 0.0)) for k in range(16)]
STATE_COLOUR = {'NORMAL': (1.0, 0.55, 0.1, 1.0), 'SKIDDING': (1.0, 0.75, 0.3, 1.0), 'CHARGING': (1.0, 0.25, 0.3, 1.0),
                'GLIDING': (0.2, 0.75, 1.0, 1.0), 'SLOW_GLIDING': (0.3, 0.55, 0.9, 1.0),
                'HOVERING': (0.6, 0.9, 1.0, 1.0), 'FLOPPING': (1.0, 0.9, 0.2, 1.0)}
STATE_LABEL = {'NORMAL': 'Normal', 'SKIDDING': 'Skidding', 'CHARGING': 'Charging', 'GLIDING': 'Gliding',
               'SLOW_GLIDING': 'Slow Glide', 'HOVERING': 'Hovering', 'FLOPPING': 'Flopping'}


# The Spyro 1-3 level ports in Unreal (Blowhard's Revenge) are the Blender levels exported at 1.22, so one
# 2.048-unit tile is 2.048 x 100 x 1.22 = 249.856 cm there: Play Test's default, as Spyro Reach's (spyro_reach).


def port_tile_cm(context=None):
    return PORT_TILE_CM if context is None else game_tile_cm(context)


def view_forward(r3d):
    """Where a 3D view looks, flattened onto the level; looking straight down, the way its top points."""
    f = r3d.view_rotation @ Vector((0.0, 0.0, -1.0))
    if math.hypot(f.x, f.y) < 0.05:
        f = r3d.view_rotation @ Vector((0.0, 1.0, 0.0))
    return Vector((f.x, f.y, 0.0))


def game_yaw(forward):
    """A level direction's yaw in the game's degrees (its Y axis is the level's -Y); straight up or down: +Y."""
    f = Vector((forward.x, forward.y))
    return -math.degrees(math.atan2(f.y, f.x)) if f.length > 1e-6 else -90.0


def scene_forward(yaw):
    """The level direction (flat) a game yaw faces."""
    a = -math.radians(yaw)
    return Vector((math.cos(a), math.sin(a), 0.0))


class Body:
    """Spyro's capsule in Blender units, one tile being `tile_cm` game centimetres; `scale` is Blender units per cm."""

    def __init__(self, tile, tile_cm=None):
        tile_cm = tile_cm or port_tile_cm()
        s = tile / tile_cm
        self.tile, self.tile_cm, self.scale = tile, tile_cm, s
        self.step, self.radius, self.height = MO.STEP * s, MO.RADIUS * s, 2.0 * MO.HALF_HEIGHT * s
        self.walkable = math.cos(math.radians(MO.WALKABLE))
        self.eps = 0.002 * tile
        self.walk_heights, self.air_heights = self.heights(self.step), self.heights(self.radius)

    def heights(self, low):
        """The heights above the feet walls are felt for at: from `low` to the top, at most a quarter of his radius
        apart. At three (the bottom, the middle and the top) a slab 15 to 30 cm thick between two went through him."""
        lo, hi = low + self.eps, self.height - self.eps
        n = max(2, math.ceil((hi - lo) / (0.25 * self.radius) - 1e-9) + 1)
        return [lo + (hi - lo) * i / (n - 1) for i in range(n)]


class World:
    """One world-space BVH of the level. `cast` faces every normal back at the ray, so one-sided faces work."""

    def __init__(self, tree, lowest):
        self.tree, self.lowest = tree, lowest

    @classmethod
    def from_context(cls, context):
        ob = context.edit_object
        bm = None
        if ob is not None and ob.type == 'MESH':
            bm = bmesh.from_edit_mesh(ob.data)
            bm.normal_update()
        tree, lowest, faces = SR.level_tree(context, ob, bm)
        if tree is None:
            raise E.Refuse('There is no visible mesh to play on. Unhide the level (Alt+H) or build a floor first')
        return cls(tree, lowest)

    def cast(self, origin, direction, distance):
        if distance <= 0.0:
            return None
        hit, normal, _i, dist = self.tree.ray_cast(origin, direction, distance)
        if hit is None:
            return None
        if normal.dot(direction) > 0.0:
            normal = -normal
        return hit, normal, dist


def find_floor(world, B, xy, top, bottom, ring=True):
    """Highest walkable floor between `bottom` and `top` under the capsule (its centre and a ring at half its
    radius, so it can stand on a ledge's edge): (z, normal) or None."""
    best = None
    points = [Vector((xy.x, xy.y, 0.0))]
    if ring:
        points += [points[0] + d * (0.5 * B.radius) for d in RING]
    for p in points:
        hit = world.cast(Vector((p.x, p.y, top)), -UP, top - bottom)
        if hit is not None and hit[1].z >= B.walkable and (best is None or hit[0].z > best[0]):
            best = (hit[0].z, hit[1])
    return best


def surfaces_under(world, B, xy, top, bottom):
    """What lies under the capsule between `top` and `bottom`, at its centre and a ring at half its radius:
    [(point, normal)], the first surface each ray meets."""
    out = []
    for d in [None] + RING:
        p = Vector((xy.x, xy.y, top)) if d is None else Vector((xy.x, xy.y, top)) + d * (0.5 * B.radius)
        hit = world.cast(p, -UP, top - bottom)
        if hit is not None:
            out.append((hit[0], hit[1]))
    return out


def push_out(world, B, pos, low, heights=None):
    """Move the capsule out of walls (and slopes too steep to stand on) between `low` above the feet and its top:
    returns the new position, the horizontal normals it was pushed along, and whether it fits there (walls that still
    push it after the last pass are two sides of a gap narrower than he is)."""
    heights = heights or B.heights(low)
    pushed = []
    for _it in range(4):
        start, before = pos.copy(), len(pushed)
        for h in heights:
            o = pos + UP * h
            for d in SIDES:
                hit = _wall(world, B, o, d)
                if hit is not None and hit[1] < B.radius - 1e-7:
                    n, gap = hit
                    pos = pos + n * (B.radius - gap)
                    o = pos + UP * h
                    pushed.append(n)
        if len(pushed) == before:
            return pos, pushed, True                # nothing was inside him
        if (pos - start).length <= 0.01 * B.radius:
            break
    # Two walls of a gap narrower than he is push him to and fro, and a pass can end where it began: he fits only if
    # no wall is more than a hair inside him where the pushes left him.
    return pos, pushed, all(hit is None or hit[1] >= 0.98 * B.radius
                            for h in heights for hit in (_wall(world, B, pos + UP * h, d) for d in SIDES))


def _wall(world, B, origin, d):
    """The wall a ray from `origin` along `d` meets within his radius: (its level normal, its distance square to the
    wall), or None. Floors and slopes he can stand on are not walls."""
    hit = world.cast(origin, d, B.radius)
    if hit is None or abs(hit[1].z) >= B.walkable:
        return None
    n = Vector((hit[1].x, hit[1].y, 0.0))
    if n.length < 1e-9:
        return None
    n.normalize()
    return n, hit[2] * max(0.0, -d.dot(n))


def _blocked(old, horizontal):
    """Where the capsule stays when it does not fit where it was going, and the wall that stops its speed there."""
    return old.copy(), [-horizontal.normalized()] if horizontal.length_squared > 1e-18 else []


class Level:
    """`spyro_motion`'s world: the capsule moved through the level's BVH. It is asked in game centimetres along
    Unreal's axes; the scene is Blender units with Y the other way (the level exports as x, -y, z)."""

    def __init__(self, world, B):
        self.world, self.B, self.s = world, B, B.scale

    def to_scene(self, p):
        return Vector((p.x * self.s, -p.y * self.s, p.z * self.s))

    def to_game(self, p):
        return Vector((p.x / self.s, -p.y / self.s, p.z / self.s))

    @staticmethod
    def direction(n):
        """A direction (a normal) between the two frames: Y flips, no scale."""
        return Vector((n.x, -n.y, n.z))

    @staticmethod
    def facing(yaw):
        """The scene direction of a game yaw (degrees)."""
        a = math.radians(yaw)
        return Vector((math.cos(a), -math.sin(a), 0.0))

    def walk(self, pos, delta):
        B, w = self.B, self.world
        old, d = self.to_scene(pos), self.to_scene(delta)
        horizontal = Vector((d.x, d.y, 0.0))
        # standing still too: a wall he stands in (from the start, or one that came into him) puts him out of it
        p, walls, fits = push_out(w, B, old + horizontal, B.step, B.walk_heights)
        if not fits:
            p, walls = _blocked(old, horizontal)
        walls = [self.direction(n) for n in walls]
        floor = find_floor(w, B, p, old.z + B.step, old.z - B.step - B.eps)
        if floor is None:
            return self.to_game(p), None, walls
        p.z = floor[0]
        return self.to_game(p), self.direction(floor[1]), walls

    def fall(self, pos, delta, vel):
        B, w = self.B, self.world
        old, d = self.to_scene(pos), self.to_scene(delta)
        horizontal = Vector((d.x, d.y, 0.0))
        # (going straight up or down too: with no speed across, nothing put him out of a platform he rose into)
        p, walls, fits = push_out(w, B, old + horizontal, B.radius, B.air_heights)
        if not fits:
            p, walls = _blocked(old, horizontal)
        walls = [self.direction(n) for n in walls]
        dz, ceiling = d.z, False
        if dz > 0.0:
            # a ceiling over any of him (his centre and a ring at half his radius) stops the jump: the centre alone
            # let him rise into a platform whose edge was over half of him
            top = old.z + B.height - B.eps
            for q in [p] + [p + e * (0.5 * B.radius) for e in RING]:
                hit = w.cast(Vector((q.x, q.y, top)), UP, dz + B.eps)
                if hit is not None:
                    dz, ceiling = min(dz, max(0.0, hit[2] - 2.0 * B.eps)), True
        z_new = old.z + dz
        top = max(old.z, z_new) + B.radius
        under = surfaces_under(w, B, p, top, z_new - B.eps)
        floor = max(((q.z, n) for q, n in under if n.z >= B.walkable), key=lambda f: f[0], default=None)
        p.z = z_new
        landed = None
        # rising, he stands on nothing above his feet: a ray from inside a platform he had risen into met its
        # underside (every face is turned to the ray) and carried him up through it
        if floor is not None and vel.z <= 0.0 and z_new - B.eps <= floor[0] <= top:
            p.z = floor[0]
            landed = self.direction(floor[1])
        elif dz <= 0.0:
            p, slopes = self._slide_off(p, under)
            walls += slopes
        return self.to_game(p), landed, walls, ceiling

    def _slide_off(self, p, under):
        """His round bottom on slopes too steep to stand on (`under`, from `surfaces_under`): put out of each along
        its normal, so he slides down it. The walls are felt for from his radius up, and with no speed across he fell
        straight through a 40-degree hillside. Returns the position and the slopes' normals, along which his speed
        into them turns (`spyro_motion` `_slide`)."""
        B, r = self.B, self.B.radius
        c = p + UP * r
        slopes = []
        for _it in range(3):
            worst = None
            for q, n in under:
                if n.z >= B.walkable or n.z <= 1e-6:
                    continue
                depth = r - (c - q).dot(n)          # how far his round bottom is into the slope's plane
                if depth > 1e-7 and (worst is None or depth > worst[0]):
                    worst = (depth, n)
            if worst is None:
                break
            depth, n = worst
            c = c + n * depth
            slopes.append(self.direction(n))
        return c - UP * r, slopes

    def ground_near(self, pos, depth):
        c = self.to_scene(pos) + UP * (MO.HALF_HEIGHT * self.s)
        return self.world.cast(c, -UP, depth * self.s) is not None

    def floor_normal(self, pos, yaw):
        c = self.to_scene(pos) + UP * (MO.HALF_HEIGHT * self.s) - self.facing(yaw) * (20.0 * self.s)
        hit = self.world.cast(c, -UP, 100.0 * self.s)
        return None if hit is None else self.direction(hit[1])

    def wall_ahead(self, pos, yaw):
        """Glide Conditions Met?'s wall check: a wall within two capsule radii in front."""
        p, f = self.to_scene(pos), self.facing(yaw)
        for h in (MO.HALF_HEIGHT - 20.0, MO.HALF_HEIGHT + 20.0):
            hit = self.world.cast(p + UP * (h * self.s), f, 2.0 * MO.RADIUS * self.s)
            if hit is not None and abs(hit[1].z) < self.B.walkable:
                return True
        return False


def spawn_point(world, B, point):
    """The floor under (or just above) `point`: cast down from half a tile above it."""
    floor = find_floor(world, B, point, point.z + 0.5 * B.tile, point.z - 200.0 * B.tile, ring=False)
    return Vector((point.x, point.y, floor[0])) if floor is not None else None


# ---------------------------------------------------------------------------
# The interactive session (window timer + draw handlers)
# ---------------------------------------------------------------------------

MOVE_KEYS = {'W': (0, 1), 'UP_ARROW': (0, 1), 'S': (0, -1), 'DOWN_ARROW': (0, -1),
             'A': (-1, 0), 'LEFT_ARROW': (-1, 0), 'D': (1, 0), 'RIGHT_ARROW': (1, 0)}
JUMP_KEYS = {'SPACE', 'PAD_A'}
CHARGE_KEYS = {'LEFT_SHIFT', 'RIGHT_SHIFT', 'PAD_X'}
HOVER_KEYS = {'F', 'PAD_Y'}
# A controller's buttons as keys (gamepad: Blowhard's Revenge's DefaultInput.ini); Back and Start are handled apart
PAD_KEYS = {'A': 'PAD_A', 'X': 'PAD_X', 'Y': 'PAD_Y'}
PAD_TURN, PAD_PITCH = 150.0, 90.0       # the right stick (and the triggers) turn the view, degrees a second
STOP_KEYS = {'ESC', 'RIGHTMOUSE'}
NAVIGATION = {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE',
              'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE', 'MOUSESMARTZOOM', 'NDOF_MOTION', 'WINDOW_DEACTIVATE'}
TILT_EASE = 1.0 - (1.0 - min(DT * MO.TILT_SPEED, 1.0)) ** (DT / MO.TILT_TICK)


CAMERA_PROBES = ((0., 0.),) + tuple((p.x, p.y) for p in RING)
LAG = .6               # tiles: the furthest the followed view's pivot trails the player


def clear_camera_distance(world, focus, direction, reach, tile, clip_start=0.):
    """Check the sight line and a small ring around it in the current collision mesh.

    Direction points towards the viewer. Use parallel probes to catch narrow posts
    and the edge of a doorway while the centre is still clear.
    """
    if reach <= 0.:
        return 0.
    axis = direction.normalized()
    right = UP.cross(axis)
    if right.length_squared < 1.e-8:
        right = Vector((1., 0., 0.))
    right.normalize()
    vertical = axis.cross(right)
    pad = max(.055 * tile, 1.2 * clip_start)
    width = min(.12 * tile, pad)
    allowed = reach
    for x, y in CAMERA_PROBES:
        start = focus + width * (right * x + vertical * y)
        hit = world.cast(start, axis, allowed + pad)
        if hit:
            allowed = min(allowed, max(.001 * tile, hit[2] - pad))
    return allowed


class FollowView:
    """Play Test's view distance is temporary. Keep the user's preferred zoom separately."""
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.wanted = self.written = None
        self.fresh = True
        self.near = False
        self.status = ''

    def update(self, world, body, feet, region, elapsed, clip_start=0.):
        mode = getattr(region, 'view_perspective', 'PERSP')
        tile = body.tile
        target = feet + UP * (.5 * tile)
        self.status = ''
        if mode != 'PERSP':
            # An orthographic distance sets the scale. Never zoom it for a wall,
            # or edit the scene camera when switching to its view in mid-test.
            if mode == 'ORTHO':
                region.view_location = region.view_location.lerp(target, .2)
            self.fresh = True
            return
        distance = region.view_distance
        if self.written is None or abs(distance - self.written) > 1.e-5 * max(tile, distance):
            self.wanted = distance  # includes deliberate zoom changes under a low roof
        dt = max(0., min(elapsed, .2))
        if self.enabled:
            # A jump can take the usual aim point above a lintel. Start the
            # upward probe inside the body, not at the previous frame's camera.
            centre = feet + UP * (.5 * body.height)
            headroom = world.cast(centre, UP, max(0., target.z - centre.z) + .055 * tile)
            if headroom:
                target.z = centre.z + max(0., headroom[2] - .055 * tile)
        focus = target
        lag = region.view_location - target
        if not self.fresh and lag.length > 0.:
            # Ease towards the player, then trail at most LAG tiles behind (capped after easing, so the trail
            # is the same at any frame rate). Dropping the easing past 0.6 tile instead makes the view
            # jump forward several times a second from about 940 cm/s at 30 frames a second: a charge jump, an
            # air boost, a long fall.
            eased = lag * math.exp(-7. * dt)
            if eased.length > LAG * tile:
                eased *= LAG * tile / eased.length
            if not self.enabled or not world.cast(target, lag.normalized(), min(lag.length, LAG * tile)):
                focus = target + eased
        self.fresh = False
        region.view_location = focus
        self.near = False
        if self.enabled:
            back = region.view_rotation @ UP
            clear = clear_camera_distance(world, focus, back, self.wanted, tile, clip_start)
            # Don't let the trailing pivot hide the player round a corner.
            sight = focus + back * clear - target
            if (focus - target).length > .005 * tile and sight.length and world.cast(
                    target, sight.normalized(), sight.length):
                region.view_location = target
                clear = clear_camera_distance(world, target, back, self.wanted, tile, clip_start)
            # Pull in before drawing this frame. On the way out, limit the speed
            # as well as easing so a distant overview doesn't pop back into view.
            distance = min(clear, distance + min(5. * tile * dt,
                           max(0., self.wanted - distance) * (1. - math.exp(-6. * dt))))
            if self.wanted - distance < .0001 * tile and clear == self.wanted:
                distance = self.wanted
            self.near = distance + .001 * tile < self.wanted
        else:
            distance = self.wanted
        region.view_distance = distance
        self.written = region.view_distance
        state = 'close' if self.near else 'on' if self.enabled else 'off'
        self.status = f'V  Wall clearance {state}   ·   View {self.written/tile:.2f} tiles   ·   Home  Frame player'


class Session:
    """Everything a running Play Test holds; the operator only routes events to it (and tests drive it directly)."""

    def __init__(self, world, body, start, yaw=0.0, model=None, options=None, camera=None, exposure=1.0):
        self.world, self.body = world, body
        self.level = Level(world, body)
        self.options = options or MO.Options()
        self.start, self.start_yaw = Vector(start), yaw
        self.spyro = MO.Spyro(self.level.to_game(self.start), -math.degrees(yaw), self.options)
        self.pos, self.yaw, self.up = self.start.copy(), yaw, UP.copy()
        self.prev, self.prev_yaw, self.prev_up = self.pos.copy(), yaw, UP.copy()
        self.model = model
        self.animator = SM.Animator(model) if model is not None else None
        self.drawer = SM.Drawer(model, exposure) if model is not None else None
        # the game's camera turning the view behind Spyro (spyro_motion.Camera), or None: the view stays as it is
        self.camera = camera
        self.follow_view = FollowView()
        self.acc = 0.0
        self.keys = set()
        self.edges = []
        self.stick = (0.0, 0.0)          # a controller's left stick past its dead zone (x right, y forward)
        self.pad_held = frozenset()
        self.pad_connected = False
        self.trail = [self.pos.copy()]
        self.ticks = 0
        self.best = self.last = self.takeoff = None
        self.falls = 0

    @staticmethod
    def view_axes(forward):
        f = Vector((forward.x, forward.y, 0.0))
        if f.length < 1e-6:
            f = Vector((0.0, 1.0, 0.0))
        f.normalize()
        return f, Vector((f.y, -f.x, 0.0))

    def inputs(self, forward):
        """This tick's controller: the keys relative to the view, at most one jump edge (so a tap shorter than a
        tick still jumps, a tick later lets go) and one hover press."""
        f, _r = self.view_axes(forward)
        mx = max(-1, min(1, sum(MOVE_KEYS[k][0] for k in self.keys if k in MOVE_KEYS)))
        my = max(-1, min(1, sum(MOVE_KEYS[k][1] for k in self.keys if k in MOVE_KEYS)))
        if not (mx or my) and (self.stick[0] or self.stick[1]):
            mx, my = self.stick                  # the stick is analogue: a light push walks, as in the game
        pressed = released = hover = False
        rest = []
        for kind, down in self.edges:
            if kind == 'jump' and not (pressed or released):
                pressed, released = down, not down
            elif kind == 'hover' and not hover:
                hover = True
            else:
                rest.append((kind, down))
        self.edges = rest
        held = bool(self.keys & JUMP_KEYS) or pressed or any(k == 'jump' for k, _d in rest)
        return MO.Inputs(forward=my, right=mx, cam_yaw=game_yaw(f), jump_pressed=pressed,
                         jump_released=released, jump_held=held and not released,
                         charge_held=bool(self.keys & CHARGE_KEYS), hover_pressed=hover)

    def key(self, kind, value):
        if value == 'PRESS':
            if kind in JUMP_KEYS and not self.keys & JUMP_KEYS:
                self.edges.append(('jump', True))
            if kind in HOVER_KEYS and kind not in self.keys:
                self.edges.append(('hover', True))
            self.keys.add(kind)
        elif value == 'RELEASE':
            held = bool(self.keys & JUMP_KEYS)
            self.keys.discard(kind)
            if kind in JUMP_KEYS and held and not self.keys & JUMP_KEYS:
                self.edges.append(('jump', False))

    def release_all(self):
        """Keys let go in another window never reach us."""
        if self.keys & JUMP_KEYS:
            self.edges.append(('jump', False))
        self.keys.clear()
        self.stick, self.pad_held = (0.0, 0.0), frozenset()

    def pad(self, state):
        """A controller reading (gamepad.Pad, or None when it is unplugged): its buttons pressed and let go since the
        last reading become key presses, the left stick the movement. Returns the buttons newly pressed."""
        held = frozenset() if state is None else state.buttons
        self.stick = (0.0, 0.0) if state is None else state.move
        for name, key in PAD_KEYS.items():
            if name in held and name not in self.pad_held:
                self.key(key, 'PRESS')
            elif name not in held and name in self.pad_held:
                self.key(key, 'RELEASE')
        pressed = held - self.pad_held
        self.pad_held = held
        return pressed

    def respawn(self, fell=False):
        self.follow_view.fresh = True
        self.spyro.place(self.level.to_game(self.start), -math.degrees(self.start_yaw))
        self.pos, self.yaw, self.up = self.start.copy(), self.start_yaw, UP.copy()
        self.prev, self.prev_yaw, self.prev_up = self.pos.copy(), self.yaw, UP.copy()
        self.takeoff = None
        if fell:
            self.falls += 1

    def _events(self, events):
        B = self.body
        for kind, pos, how in events:
            p = self.level.to_scene(pos)
            if kind == 'takeoff':
                self.takeoff = p
            elif kind == 'land' and self.takeoff is not None:
                d = p - self.takeoff
                self.last = (self.spyro.how or how, Vector((d.x, d.y)).length / B.tile, d.z / B.tile)
                self.takeoff = None
                if self.last[1] > 0.25 and (self.best is None or self.last[1] > self.best[1]):
                    self.best = self.last

    def _tilt(self):
        """The model's up: the game's mesh roll (slope along his facing) and pitch (across it), already eased."""
        sp = self.spyro
        f = Vector((math.cos(self.yaw), math.sin(self.yaw), 0.0))
        left = Vector((-f.y, f.x, 0.0))
        up = UP - f * math.tan(math.radians(-sp.tilt)) + left * math.tan(math.radians(-sp.side_tilt))
        self.up = up.normalized()

    def advance(self, real_dt, forward, looking=False):
        """Run as many fixed steps as `real_dt` holds (at most 8, so a stall does not make a burst). With the game
        camera, `forward` (the view) is where it starts from, the camera turns it tick by tick and `view_forward()`
        is the view to show after; `looking`: the player is turning the view (the camera then leaves it)."""
        self.acc = min(self.acc + max(0.0, real_dt), 8 * DT)
        cam = self.camera
        if cam is not None:
            yaw = game_yaw(forward)
            if MO.rot_difference(yaw, cam.yaw) > VIEW_TURNED:
                cam.yaw, looking = yaw, True      # orbited by hand since the last step (the mouse, the right stick)
        n = 0
        while self.acc >= DT - 1e-9:
            self.prev, self.prev_yaw, self.prev_up = self.pos.copy(), self.yaw, self.up.copy()
            sp = self.spyro
            inp = self.inputs(scene_forward(cam.yaw) if cam is not None else forward)
            sp.step(inp, self.level)
            if cam is not None:
                cam.step(sp, inp, looking)
            self.pos, self.yaw = self.level.to_scene(sp.pos), -math.radians(sp.yaw)
            self._events(sp.events)
            self._tilt()
            if self.animator is not None:
                self.animator.tick(DT, sp.walking, sp.state, sp.horizontal_speed(), sp.vel.z, sp.player_jumped,
                                   sp.landed_from_flop)
            self.acc -= DT
            self.ticks += 1
            n += 1
            if self.ticks % 2 == 0:
                self.trail.append(self.pos.copy())
                del self.trail[:-300]
            if self.pos.z < self.world.lowest - 8.0 * self.body.tile:
                self.respawn(fell=True)
        return n

    def view_forward(self):
        """The game camera's facing as a level direction (None without the game camera)."""
        return None if self.camera is None else scene_forward(self.camera.yaw)

    def display(self):
        a = self.acc / DT
        return self.prev.lerp(self.pos, max(0.0, min(1.0, a)))

    def display_yaw(self):
        a = max(0.0, min(1.0, self.acc / DT))
        d = (self.yaw - self.prev_yaw + math.pi) % (2.0 * math.pi) - math.pi
        return self.prev_yaw + d * a

    def display_up(self):
        a = max(0.0, min(1.0, self.acc / DT))
        return self.prev_up.lerp(self.up, a).normalized()

    def model_vertices(self):
        """The posed model in world space at the displayed position, facing and tilt, or None without a model."""
        if self.model is None:
            return None
        B = self.body
        tilt = UP.rotation_difference(self.display_up()).to_matrix()
        return SM.to_world(self.model.skin(self.animator.pose()), self.display(), self.display_yaw(), B.scale, tilt)

    def hud_lines(self):
        sp, B = self.spyro, self.body
        speed = sp.horizontal_speed() / B.tile_cm
        lines = [f"Play Test  {STATE_LABEL.get(sp.state, sp.state)}{'' if sp.walking else ' (air)':6}  "
                 f"{speed:4.2f} tiles/s   height {(self.pos.z - self.start.z) / B.tile:+.2f} tiles"]
        if self.last is not None:
            how, out, dz = self.last
            lines.append(f"Last: {how}, {out:.2f} tiles out, " +
                         ('level' if abs(dz) < 0.01 else f"{abs(dz):.2f} {'up' if dz > 0 else 'down'}"))
        if self.best is not None:
            lines.append(f"Longest: {self.best[0]}, {self.best[1]:.2f} tiles out")
        dj = self.options.double_jump
        lines.append('WASD / arrows move  Space jump (again in the air: glide)  F hover  Shift charge (A/D steer)  '
                     + ('Space held + Shift, no direction: double jump  ' if dj else '') +
                     'R start  ' + ('C capsule  ' if self.model is not None else '') + 'Esc stop  MMB orbits')
        if self.follow_view.status:
            lines.append(self.follow_view.status)
        if self.pad_connected:
            lines.append('Controller: left stick move  A jump / glide  Y hover  X charge  ' +
                         ('A held + X, stick let go: double jump  ' if dj else '') +
                         'right stick or triggers turn the view  Back start  Start stop')
        return lines


def _draw_model(s, B, p):
    """Spyro, depth-tested against the level, and his round shadow on the floor below (the game's drop shadow)."""
    import gpu
    from gpu_extras.batch import batch_for_shader
    s.drawer.draw(s.model_vertices(), gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix())
    floor = find_floor(s.world, B, p, p.z + B.eps * 4, p.z - 50 * B.tile, ring=False)
    if floor is None:
        return
    seg, r, z = 20, B.radius * 0.85, floor[0] + B.eps
    tris = []
    for k in range(seg):
        a0, a1 = 2 * math.pi * k / seg, 2 * math.pi * (k + 1) / seg
        tris += [(p.x, p.y, z), (p.x + math.cos(a0) * r, p.y + math.sin(a0) * r, z),
                 (p.x + math.cos(a1) * r, p.y + math.sin(a1) * r, z)]
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.depth_test_set('LESS_EQUAL')
    gpu.state.blend_set('ALPHA')
    try:
        shader.bind()
        shader.uniform_float('color', (0.0, 0.0, 0.0, 0.45))
        batch_for_shader(shader, 'TRIS', {'pos': tris}).draw(shader)
    finally:
        gpu.state.blend_set('NONE')
        gpu.state.depth_test_set('NONE')


def _draw_3d(op, viewport=None):
    """Spyro (or the capsule), the shadow on the floor and the trail, in the current view. `viewport`: the
    region's (width, height) in pixels, which the lines' width needs (the 3D view's region when not given). The
    polyline shader draws them 2 pixels wide on every graphics backend (Metal and Vulkan ignore
    gpu.state.line_width_set). The model is drawn when one is loaded and Show Model is on; the capsule when there
    is none, or with Show Capsule (C while playing) to compare the body with the collision."""
    import gpu
    from gpu_extras.batch import batch_for_shader
    s = op.session
    if s is None:
        return
    if viewport is None:
        region = bpy.context.region
        if region is None:
            return
        viewport = (region.width, region.height)
    B = s.body
    p = s.display()
    colour = STATE_COLOUR.get(s.spyro.state, (1, 1, 1, 1))
    model = s.model is not None and getattr(op, 'show_model', True)
    if model:
        _draw_model(s, B, p)
    capsule = not model or getattr(op, 'show_capsule', False)
    lines = []
    seg = 16
    for h in (B.radius * 0.1, B.height * 0.5, B.height) if capsule else ():
        for k in range(seg):
            a0, a1 = 2 * math.pi * k / seg, 2 * math.pi * (k + 1) / seg
            lines += [p + Vector((math.cos(a0) * B.radius, math.sin(a0) * B.radius, h)),
                      p + Vector((math.cos(a1) * B.radius, math.sin(a1) * B.radius, h))]
    if capsule:
        for d in RING[::2]:
            lines += [p + d * B.radius + UP * (B.radius * 0.1), p + d * B.radius + UP * B.height]
        f = Vector((math.cos(s.yaw), math.sin(s.yaw), 0.0))
        tip = p + UP * (B.height * 0.5) + f * (B.radius * 2.2)
        lines += [p + UP * (B.height * 0.5), tip, tip,
                  tip - f * (B.radius * 0.6) + Vector((-f.y, f.x, 0)) * (B.radius * 0.4),
                  tip, tip - f * (B.radius * 0.6) - Vector((-f.y, f.x, 0)) * (B.radius * 0.4)]
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('ALPHA')
    # Restore the state Blender handed the handler even if a step below raises, as Draw on the Level does.
    try:
        shader.bind()
        shader.uniform_float('viewportSize', viewport)
        shader.uniform_float('lineWidth', 2.0)
        shader.uniform_float('color', colour)
        if lines:
            batch_for_shader(shader, 'LINES', {'pos': [tuple(v) for v in lines]}).draw(shader)
        floor = find_floor(s.world, B, p, p.z + B.eps * 4, p.z - 50 * B.tile, ring=False) if not model else None
        if floor is not None:
            ring = []
            for k in range(seg):
                a0, a1 = 2 * math.pi * k / seg, 2 * math.pi * (k + 1) / seg
                ring += [(p.x + math.cos(a0) * B.radius, p.y + math.sin(a0) * B.radius, floor[0] + B.eps),
                         (p.x + math.cos(a1) * B.radius, p.y + math.sin(a1) * B.radius, floor[0] + B.eps)]
            shader.uniform_float('color', (0.05, 0.05, 0.05, 1.0))
            batch_for_shader(shader, 'LINES', {'pos': ring}).draw(shader)
        if len(s.trail) > 1:
            shader.uniform_float('color', (colour[0], colour[1], colour[2], 0.6))
            pts = [tuple(v + UP * B.eps) for v in s.trail] + [tuple(p + UP * B.eps)]
            batch_for_shader(shader, 'LINE_STRIP', {'pos': pts}).draw(shader)
    finally:
        gpu.state.blend_set('NONE')
        gpu.state.depth_test_set('NONE')


def _draw_hud(op):
    import blf
    s = op.session
    if s is None:
        return
    blf.size(0, 14)
    y = 60
    for line in reversed(s.hud_lines()):
        blf.position(0, 20, y, 0)
        blf.color(0, 1.0, 1.0, 1.0, 0.9)
        blf.draw(0, line)
        y += 20


def model_path(create=False):
    return SM.cache_path(__package__, create)


def load_model(report=None):
    """The baked Spyro model, or None (none loaded yet, or a file this version cannot read: then the capsule)."""
    try:
        return SM.load_cached(model_path())
    except Exception as exc:
        if report is not None:
            report({'WARNING'}, f"Spyro model not read ({exc}); playing as the capsule. Load Spyro Model again")
        return None


class PS1_OT_play_test(bpy.types.Operator):
    """Play the level as Spyro from the 3D cursor with Blowhard's Revenge's own movement: run, jump, glide, hover,
charge and charge jump, against every visible mesh (in Edit Mode, the mesh as it is now). WASD or the arrow keys
move relative to the view, Space jumps (press again in the air to glide), F hovers at the end of a glide, Shift
charges (A and D steer it), Shift with Space still held and no direction double jumps, R goes back to the start, C
shows the capsule, Esc or right-click stops. With a model loaded (Load Spyro Model) it is Spyro himself, animated as
in the game; otherwise his capsule. The view follows Spyro and turns behind him as the game's camera does; orbit and
zoom it as usual. V toggles wall clearance in perspective. Home frames the player. On Windows an Xbox-style controller plays too, with the game's buttons: left stick, A jump and
glide, Y hover, X charge, right stick or triggers turn the view, Back start, Start stop. Nothing in the file
changes"""
    bl_idname = 'ps1.play_test'
    bl_label = 'Play Test Spyro'
    bl_options = {'REGISTER'}

    fast_glide: BoolProperty(name='Fast Glide', default=False,
                             description="Blowhard's Revenge's Fast Glide option: glides at 850 cm/s (3.4 tiles a "
                                         "second). Off, as in the shipped game: 690")
    hover: BoolProperty(name='Hover', default=True,
                        description="The game's Hover option: F after a tenth of a second of gliding pops Spyro up "
                                    "(600 cm/s once he has glided 0.3 s, 200 before) and on at 200, then he falls. "
                                    "Off, as in a save with Hover off: F just ends the glide")
    charge_air_boost: BoolProperty(name='Charge Air Boost', default=True,
                                   description="The game's Charge Air Boost option: charging in mid-air stops Spyro and "
                                               "throws him forward at 1200 cm/s. Off: 200 (600 out of a glide)")
    double_jump: BoolProperty(name='Double Jump', default=True,
                              description="The game's double jump: charge (Shift, X on a controller) while still "
                                          "holding jump, with no direction held, before the top of the jump: up at "
                                          "650 cm/s, once a jump. Holding a direction 0.25 s into the jump locks it "
                                          "out for that jump. Off, as in a save with Double Jump off")
    charge_air_cancel: BoolProperty(name='Charge Air Cancel', default=False,
                                    description="The game's Charge Air Cancel option: a charge let go in mid-air ends "
                                                "0.2 s later. Off: it lasts until Spyro lands (a double jump starts "
                                                "one, so he charges on through the air)")
    game_camera: BoolProperty(name='Game Camera', default=True,
                              description="Turn the view behind Spyro as Blowhard's Revenge's camera does: fast while "
                                          "charging (so a held turn keeps turning), slowly on a sideways run, after "
                                          "a jump and in a glide. Orbiting by hand overrides it. Off: the view only "
                                          "follows him")
    wall_clearance: BoolProperty(name='Wall Clearance', default=True,
                                 description="In perspective, bring the view closer at walls and under roofs, then "
                                             "ease back to the chosen zoom. V toggles this while playing")
    active_camera: BoolProperty(name='Active Camera', default=False,
                                description="The game's Active camera option: the camera also swings behind Spyro "
                                            "standing still and running (over 200 cm/s). Needs Game Camera")
    exposure: FloatProperty(name='Spyro Brightness', default=1.3, min=0.25, max=4.0, step=5, precision=2,
                            description="How bright the model is drawn: 1 is Blowhard's Revenge's material at "
                                        "exposure 1, over 1 lighter (the default 1.3), under 1 darker")
    tile_cm: FloatProperty(name='Tile in Game (cm)', default=PORT_TILE_CM, options={'SKIP_SAVE'}, min=1.0, max=100000.0,
                           description='Defaults to Level Units → Unreal Target. An explicit value overrides it for this session')
    follow: BoolProperty(name='Follow with the View', default=True, description="Keep the view following Spyro as he moves")
    show_model: BoolProperty(name='Show Spyro Model', default=True,
                             description='Draw the model Load Spyro Model baked from the game. Off, or with no '
                                         'model loaded: the capsule')
    show_capsule: BoolProperty(name='Show Capsule', default=False,
                               description="Also draw the collision capsule (48 cm round, 96 cm tall) over the model "
                                           "(C while playing)")
    use_gamepad: BoolProperty(name='Controller', default=True,
                              description="Play with an Xbox-style controller as well as the keys (Windows; a "
                                          "PlayStation pad through Steam Input or DS4Windows): left stick moves, A "
                                          "jumps and glides, Y hovers, X charges, the right stick or the triggers turn "
                                          "the view, Back goes to the start and Start stops, as in Blowhard's Revenge")

    @classmethod
    def poll(cls, context):
        if context.area is None or context.area.type != 'VIEW_3D':
            cls.poll_message_set('Run it from the 3D Viewport (its sidebar button, or F3 with the mouse over the viewport)')
            return False
        if context.mode not in {'OBJECT', 'EDIT_MESH'}:
            cls.poll_message_set('Works in Object Mode or mesh Edit Mode: switch with the mode menu at the top left of '
                                 'the viewport')
            return False
        return True

    def invoke(self, context, event):
        try:
            tile = E.tile_of(context, context.edit_object) if context.edit_object else E.core().tile_size(context)
            cm = self.tile_cm if self.properties.is_property_set('tile_cm') else game_tile_cm(context)
            body = Body(tile, cm)
            world = World.from_context(context)
        except E.Refuse as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        start = spawn_point(world, body, context.scene.cursor.location.copy())
        if start is None:
            self.report({'WARNING'}, 'Put the 3D cursor over a floor to start from (Shift+right-click on it)')
            return {'CANCELLED'}
        r3d = context.region_data or getattr(getattr(context, 'space_data', None), 'region_3d', None)
        if r3d is None:
            self.report({'WARNING'}, 'Run Play Test from a 3D Viewport (exit Quad View or move the mouse over a 3D '
                                     'view first)')
            return {'CANCELLED'}
        if getattr(r3d, 'view_perspective', '') == 'CAMERA':
            self.report({'WARNING'}, 'Leave Camera View before playing (Numpad 0)')
            return {'CANCELLED'}
        forward = view_forward(r3d)
        model = load_model(self.report) if self.show_model else None
        options = MO.Options(fast_glide=self.fast_glide, hover=self.hover, charge_air_boost=self.charge_air_boost,
                             double_jump=self.double_jump, charge_air_cancel=self.charge_air_cancel)
        camera = MO.Camera(game_yaw(view_forward(r3d)), self.active_camera) if self.game_camera else None
        self.session = Session(world, body, start, math.atan2(forward.y, forward.x), model, options, camera,
                               self.exposure)
        self.session.follow_view.enabled = self.wall_clearance
        self._clip_start = getattr(context.space_data, 'clip_start', 0.)
        self._area, self._r3d = context.area, r3d
        self._view = (r3d.view_location.copy(), r3d.view_distance)
        self._view_rotation = r3d.view_rotation.copy() if camera is not None else None
        self._time = time.perf_counter()
        # Keep physics at 60 Hz; redraw the potentially heavy Blender viewport at 30 Hz.
        self._timer = context.window_manager.event_timer_add(DRAW_DT, window=context.window)
        self._h3d = bpy.types.SpaceView3D.draw_handler_add(_draw_3d, (self,), 'WINDOW', 'POST_VIEW')
        self._h2d = bpy.types.SpaceView3D.draw_handler_add(_draw_hud, (self,), 'WINDOW', 'POST_PIXEL')
        context.window_manager.modal_handler_add(self)
        self._area.tag_redraw()
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        try:
            s = self.session
            if event.type in STOP_KEYS and event.value == 'PRESS':
                return self.finish(context)
            if event.type == 'TIMER':
                if getattr(self._r3d, 'view_perspective', '') == 'CAMERA':
                    return self.finish(context)
                now = time.perf_counter()
                forward = view_forward(self._r3d)
                real_dt = now - self._time
                looking = False
                if self.use_gamepad:
                    state = GP.read()
                    s.pad_connected = state is not None
                    pressed = s.pad(state)
                    if 'START' in pressed:
                        return self.finish(context)
                    if 'BACK' in pressed:
                        s.respawn()
                    if state is not None and s.spyro.state != 'CHARGING':   # Camera Input Conditions: not in a charge
                        looking = self._turn_view(state, real_dt)
                        forward = view_forward(self._r3d)
                s.advance(real_dt, forward, looking)
                turned = s.view_forward()
                if turned is not None:
                    d = math.atan2(turned.y, turned.x) - math.atan2(forward.y, forward.x)
                    if abs(d) > 1e-7:
                        self._r3d.view_rotation = (Quaternion(UP, d) @ self._r3d.view_rotation).normalized()
                self._time = now
                if self.follow:
                    s.follow_view.update(s.world, s.body, s.display(), self._r3d, real_dt,
                                         getattr(self, '_clip_start', 0.))
                self._area.tag_redraw()
                return {'PASS_THROUGH'}
            if event.type == 'WINDOW_DEACTIVATE':
                s.release_all()
            if event.type == 'NUMPAD_0' and event.value == 'PRESS':
                # Stop before Blender enters a possibly locked scene camera.
                self.finish(context)
                return {'FINISHED', 'PASS_THROUGH'}
            if event.type in NAVIGATION or event.type.startswith('NUMPAD') or event.type.startswith('NDOF'):
                return {'PASS_THROUGH'}
            if self.follow and event.type in {'V', 'HOME'} and event.value == 'PRESS':
                if not getattr(event, 'is_repeat', False):
                    view = s.follow_view
                    if event.type == 'V':
                        view.enabled = not view.enabled
                    elif getattr(self._r3d, 'view_perspective', '') != 'CAMERA':
                        self._r3d.view_distance = 2.5 * s.body.tile
                        view.written = None
                        view.fresh = True
                return {'RUNNING_MODAL'}
            if event.type == 'R' and event.value == 'PRESS':
                s.respawn()
                return {'RUNNING_MODAL'}
            if event.type == 'C' and event.value == 'PRESS' and s.model is not None:
                self.show_capsule = not self.show_capsule
                self._area.tag_redraw()
                return {'RUNNING_MODAL'}
            if event.type in MOVE_KEYS or event.type in JUMP_KEYS or event.type in CHARGE_KEYS or event.type in HOVER_KEYS:
                s.key(event.type, event.value)
                return {'RUNNING_MODAL'}
            if event.type in {'LEFTMOUSE'} or event.value in {'PRESS', 'RELEASE', 'CLICK', 'DOUBLE_CLICK'}:
                return {'RUNNING_MODAL'}        # keep every other key and click away from the scene while playing
            return {'PASS_THROUGH'}
        except Exception:
            # a fault mid-play must not leave the timer running and the HUD drawn over the viewport: end the
            # session as Esc does, then let the error show
            if getattr(self, 'session', None) is not None:
                self.finish(context)
            raise

    def _turn_view(self, state, dt):
        """The right stick (and the triggers) turn the view round Spyro; up and down tilt it, kept off the poles."""
        yaw = -(state.look[0] + state.turn) * math.radians(PAD_TURN) * dt
        pitch = state.look[1] * math.radians(PAD_PITCH) * dt
        if not (yaw or pitch):
            return False
        r3d = self._r3d
        rot = Quaternion(UP, yaw) @ r3d.view_rotation
        if pitch:
            side = rot @ Vector((1.0, 0.0, 0.0))
            tilted = Quaternion(side, pitch) @ rot
            look = tilted @ Vector((0.0, 0.0, -1.0))
            if abs(look.z) < 0.97:
                rot = tilted
        r3d.view_rotation = rot.normalized()
        return True

    def finish(self, context):
        wm = context.window_manager
        if getattr(self, '_timer', None) is not None:
            try:
                wm.event_timer_remove(self._timer)
            except (ReferenceError, RuntimeError):
                pass
            self._timer = None
        for h in ('_h3d', '_h2d'):
            handle = getattr(self, h, None)
            if handle is not None:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
                except (ReferenceError, ValueError):
                    pass
                setattr(self, h, None)
        s, self.session = getattr(self, 'session', None), None
        r3d = getattr(self, '_r3d', None)
        if r3d is not None:
            try:
                if getattr(r3d, 'view_perspective', '') == 'CAMERA':
                    r3d = None
                if r3d is not None and self.follow and getattr(self, '_view', None) is not None:
                    r3d.view_location, r3d.view_distance = self._view
                if r3d is not None and getattr(self, '_view_rotation', None) is not None:
                    r3d.view_rotation = self._view_rotation
            except (ReferenceError, AttributeError):
                pass
        area = getattr(self, '_area', None)
        if area is not None:
            try:
                area.tag_redraw()
            except (ReferenceError, AttributeError):
                pass
        if s is not None:
            msg = f"Play Test: {s.ticks * DT:.0f} s"
            if s.best is not None:
                msg += f"; longest {s.best[0]} {s.best[1]:.2f} tiles out"
            if s.falls:
                msg += f"; fell off {E.plural(s.falls, 'time')}"
            self.report({'INFO'}, msg)
        return {'FINISHED'}

    def cancel(self, context):
        self.finish(context)


class PS1_OT_load_spyro_model(bpy.types.Operator):
    """Bake Spyro's model for Play Test from an Unreal export: pick the character_model.json that
tools/unreal/export_character_model.py wrote (beside the mesh FBX and its textures). A background Blender imports
the FBX, so the open file is not changed; the model is kept in the add-on's user folder and Play Test draws it from
then on, animated with the game's own animations. Load another export to replace it"""
    bl_idname = 'ps1.load_spyro_model'
    bl_label = 'Load Spyro Model'
    bl_options = {'REGISTER'}

    filepath: bpy.props.StringProperty(name='Character Model', subtype='FILE_PATH',
                                       description='character_model.json from the Unreal export')
    filter_glob: bpy.props.StringProperty(default='*.json', options={'HIDDEN'})

    def invoke(self, context, event):
        prefs = _prefs(context)
        if prefs is not None and prefs.spyro_model_source and not self.filepath:
            self.filepath = prefs.spyro_model_source
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        import os
        import subprocess
        src = bpy.path.abspath(self.filepath)
        if not os.path.isfile(src) or not src.lower().endswith('.json'):
            self.report({'WARNING'}, "Pick the character_model.json the Unreal export wrote")
            return {'CANCELLED'}
        blender = bpy.app.binary_path
        if not blender or not os.path.isfile(blender):
            self.report({'WARNING'}, 'This Blender cannot start a background copy of itself to bake the model')
            return {'CANCELLED'}
        out = model_path(create=True)
        cmd = [blender, '--background', '--factory-startup', '--python', SM.__file__, '--', src, out]
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        window = context.window
        if window is not None:
            window.cursor_set('WAIT')               # a few seconds while the background Blender bakes
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=300, creationflags=flags)
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.report({'WARNING'}, f'The bake did not finish: {exc}')
            return {'CANCELLED'}
        finally:
            if window is not None:
                window.cursor_set('DEFAULT')
        text = (done.stdout or '') + (done.stderr or '')
        if 'PS1_BAKE_OK' not in text:
            lines = text.strip().splitlines()
            why = next((ln.split('PS1_BAKE_FAILED:', 1)[1].strip() for ln in lines if 'PS1_BAKE_FAILED:' in ln),
                       next((ln.strip() for ln in reversed(lines) if 'Error' in ln), 'the background Blender said nothing'))
            self.report({'WARNING'}, f'Could not bake the model: {why}')
            return {'CANCELLED'}
        SM.forget()
        model = load_model(self.report)
        if model is None:
            return {'CANCELLED'}
        if _prefs(context) is not None:
            _prefs(context).spyro_model_source = src
        height = model.idle_height_cm()
        label = "Median idle"
        if height is None:
            lo, hi = model.bounds()
            height = float(hi[2] - lo[2])
            label = "Rest pose"
        self.report({'INFO'}, f"Spyro model loaded · {SM.summary(out)} · {label} {height:.2f} cm tall "
                              f"({height / game_tile_cm(context):.3f} tile)")
        return {'FINISHED'}


def _prefs(context):
    return E.core().preferences(context)


def draw_model_status(layout, context):
    """The model line and button under Play Test (sidebar and preferences)."""
    layout.label(text='Play Test · V for walls · Home to frame')
    line = SM.summary(model_path())
    row = layout.row(align=True)
    row.label(text=line or 'Shows a capsule: no model', icon='OUTLINER_OB_ARMATURE')
    layout.operator('ps1.load_spyro_model', icon='IMPORT')


CLASSES = (PS1_OT_play_test, PS1_OT_load_spyro_model)


register, unregister = bpy.utils.register_classes_factory(CLASSES)
