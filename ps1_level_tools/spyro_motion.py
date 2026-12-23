"""Spyro's movement in Blowhard's Revenge, one game tick at a time: Unreal 4.27's Character Movement Component with
the BP_Spyro Blueprint on top. Play Test steps it every 1/60 s against the level; Spyro Reach steps it in open air
for its arcs.

Read from the game's Blueprints (BP_Base_Playable, BP_Spyro, their curves and timelines) and from
Unreal 4.27's UCharacterMovementComponent and ACharacter (CalcVelocity, ApplyVelocityBraking, PhysFalling, the
jump), with the options in the reference preset as Play In Editor showed them: Reignited turning, left stick 100 %, Fast
Glide and Charge Air Boost on, double jump off. Hover is off in that save; it is an option here and on by default.
Play Test and Spyro Reach start with Fast Glide off, as the shipped game has it. The double jump
(BP_Spyro's Double Jump?) is an option too, on by default: the preset uses it. A double jump
starts a charge, and with Charge Air Cancel off (the save's other charge option) that charge lasts until he lands.

Units are the game's: centimetres, seconds, degrees, in Unreal's axes (X forward, Y right, Z up; yaw turns X towards
Y). Callers convert positions and the camera.

One tick runs in the game's order:
1. input. Jump pressed is the Blueprint's Invoked Jump: the speed is multiplied by 0.3 when the stick is held (set
   to 0 when it is not), then Jump; in the air it is the glide. Jump released stops the jump. Then the movement
   axes: they are movement input on the ground and while gliding, but in the air in the Normal state they SET the
   speed: 350 cm/s along the stick, each world axis clamped to 350 (Reignited Movement Inputs);
2. the movement component (it ticks before the Blueprint): the jump (Jump Z 489.5, held up to 0.2 s), the launch,
   force or impulse the Blueprint queued last tick, then walking (CalcVelocity: acceleration 1400, ground friction 8
   with the stick held and 1 without, braking 500 x friction factor 2) or falling (gravity 980 x the scale the
   Blueprint sets, midpoint integration, the stick steering only as much as Air Control allows), then turning to
   face the stick (700 deg/s on the ground, 175 in the air, 85 gliding);
3. the Blueprint's tick: the states (Normal, Skidding, Charging, Gliding, Slow Gliding, Hovering, Flopping) and the
   settings for the next tick: walk speed from the slope underfoot (S1_Walk_Speed, S1_Charge_Speed), gravity scale,
   air control, acceleration; the glide's pull (towards 850 cm/s forward and 215 down, 690 without Fast Glide), the
   charge's push and steering;
4. timers: coyote time (0.1 s), the glide clock (0.1 s), the flop countdown (0.25 s), the slope tilt (0.01 s).
"""
import math

from mathutils import Vector

DT = 1.0 / 60.0
UP = Vector((0.0, 0.0, 1.0))

# ---- Unreal 4.27 Character Movement, as BP_Spyro's component sets it ------------------------------------------
MASS = 100.0
MAX_ACCEL = 1400.0
BRAKING_DECEL = 500.0             # BrakingDecelerationWalking (falling: 0)
BRAKING_FACTOR = 2.0              # BrakingFrictionFactor (the Blueprint: 0 on ice)
BRAKING_STEP = 1.0 / 33.0         # BrakingSubStepTime
BRAKE_TO_STOP = 10.0              # UE's BRAKE_TO_STOP_VELOCITY
GRAVITY = -980.0                  # the engine's default; the project does not change it
TERMINAL = 4000.0                 # the default physics volume's terminal velocity
JUMP_Z = 489.5
JUMP_MAX_COUNT = 1
WALK = 500.0
RADIUS, HALF_HEIGHT = 48.0, 48.0
STEP = 18.5
WALKABLE = 32.8

# ---- BP_Base_Playable / BP_Spyro ---------------------------------------------------------------------------------
GRAVITY_SCALE = 1.5               # Default_Gravity
JUMP_HOLD = 0.2                   # Players_Max_Jump_Hold_Time
CHARGE_HOLD, CHARGE_HOLD_FAST = 0.09, 0.25   # Manage Jump Max Hold Time (FAST: charge walk speed over 850)
CHARGE_JUMP_Z = 0.7               # Manage Base Player's Jump Z Velocity while charging
JUMP_KEEP = 0.3                   # Invoked Jump: Velocity x 0.3 with the stick held (else 0)
AIR_STICK = 350.0                 # Reignited Movement Inputs: Launch Character, each world axis clamped to 350
TURN = 700.0                      # Set Rotation Rate: Reignited turning (x left stick speed %)
AIR_TURN, AIR_TURN_BACK, AIR_TURN_BACK_AT = 175.0, 25.0, 130.0   # Air_Rotation_Rate, +25 at 130 deg or more
GLIDE_TURN, SLOW_GLIDE_TURN = 85.0, 30.0
CHARGE_TURN, CHARGE_TURN_AIR = 115.0, 300.0  # unused while charging (it does not turn to face the movement)
SLOW_GLIDE_AT, SLOW_GLIDE_STILL_AT = 110.0, 170.0
FRICTION_RUN, FRICTION_LOW = 8.0, 1.0        # Set Ground Friction: 8 with the stick fully held, else max(1, 4 x it)
SKID_SPEED = 200.0
STICK_DEAD = 0.11                 # Get Target Rotation: the stick counts above |forward| + |right| 0.11
COYOTE_TICK = 0.1
FLOP_TICK, FLOP_AFTER_JUMP, FLOP_AFTER_HOVER = 0.25, 3, 2
FLOP_KEEP, FLOP_GRAVITY, FLOP_AIR_CONTROL = 0.25, 2.5, 0.5
GLIDE_PULL = 825.0 / MASS         # Calculate Gliding Vector: (target - velocity) x 825 on a 100 kg body
GLIDE_TICK, GLIDE_TICKS_MAX = 0.1, 9
# Start Gliding calls Lerp S1 Glide / Lerp S2 Glide, but nothing is wired to those events (the timelines that would
# ramp 700->850, 0->650 and 0->200 are never played), so the glide aims at the variables' defaults all along, as
# Play In Editor showed: S1_Glide_Speed 850 (Fast Glide), Gliding_Forward_Speed 690, Glide_Descent_Speed
# 215 for both.
FAST_GLIDE, GLIDE, GLIDE_SINK = 850.0, 690.0, 215.0
SLOW_GLIDE_SPEED, SLOW_GLIDE_SINK = 0.45, 0.75
HOVER_UP, HOVER_UP_EARLY, HOVER_FORWARD, HOVER_LATE = 600.0, 200.0, 200.0, 2
HOVER_AIR_CONTROL = 0.15
CHARGE = 850.0                    # Charge_Speed
CHARGE_ACCEL_FROM, CHARGE_ACCEL_RAMP, CHARGE_ACCEL_MAX = 1.5, 1000.0, 9999.0
CHARGE_STEER, CHARGE_STEER_AIR = 2.0, 2.5   # Manage Charging Rotation: lerp per second towards the camera's side
CHARGE_KEEP = 0.15                # Drop Charge Speed: the forward push lasts 0.15 s after letting go
AIR_BOOST_OPTION, AIR_BOOST_GLIDE, AIR_BOOST_PLAIN, AIR_BOOST_UP = 1200.0, 600.0, 200.0, 200.0
AIR_BOOST_FLOAT, AIR_BOOST_GRAVITY, AIR_BOOSTS = 0.1, 2.0, 3
# Double Jump? (BP_Spyro, Start Charging): charge pressed in the air with jump still held, the stick let go and the
# top of the jump not reached: a launch that sets the vertical speed to DJ_Up_Velocity and adds DJ_Forward_Velocity
# along his facing. Double_Jumping lasts 0.25 s (End Double Jump Bool: no glide, no Charge Air Boost); holding the
# stick 0.25 s into the jump locks it out for that jump (Double Jump Lock Countdown); once a jump, until he lands
DJ_UP, DJ_FORWARD, DJ_TIME, DJ_LOCK_AT = 650.0, 100.0, 0.25, 0.25
AIR_CANCEL_DELAY = 0.2            # Charge Air Canceling: a charge let go in the air ends 0.2 s later (option)
CHARGE_BUFFER, CHARGE_LAND_KICK = 200.0, 400.0
TILT_TICK, TILT_SPEED, TILT_MAX, TILT_SIDE_MAX = 0.01, 10.0, 35.0, 30.0
ENV_PROBE = 50.0                  # Set Environmental State: a 50 cm trace down from the capsule's centre
STATES = ('NORMAL', 'SKIDDING', 'CHARGING', 'GLIDING', 'SLOW_GLIDING', 'HOVERING', 'FLOPPING')


def walk_speed(roll):
    """S1_Walk_Speed: the mesh's roll on the slope (negative uphill) -35..0 -> 100..500 cm/s, held beyond."""
    return WALK + max(-35.0, min(0.0, roll)) * (400.0 / 35.0)


def charge_scale(roll):
    """S1_Charge_Speed: roll -35..35 -> 0.33..1.66 (0.995 on the flat), held beyond."""
    return 0.33 + (max(-35.0, min(35.0, roll)) + 35.0) * (1.33 / 70.0)


def forward(yaw):
    a = math.radians(yaw)
    return Vector((math.cos(a), math.sin(a), 0.0))


def _clamp_axis(a):
    a = math.fmod(a, 360.0)
    return a + 360.0 if a < 0.0 else a


def _normalize(a):
    a = _clamp_axis(a)
    return a - 360.0 if a > 180.0 else a


def fixed_turn(current, desired, delta):
    """UE's FixedTurn: turn `current` towards `desired` by at most `delta` degrees (a negative rate is instant)."""
    if delta == 0.0:
        return _clamp_axis(current)
    if delta < 0.0 or delta >= 360.0:
        return _clamp_axis(desired)
    result = current = _clamp_axis(current)
    desired = _clamp_axis(desired)
    if current > desired:
        if current - desired < 180.0:
            result -= min(current - desired, abs(delta))
        else:
            result += min(desired + 360.0 - current, abs(delta))
    else:
        if desired - current < 180.0:
            result += min(desired - current, abs(delta))
        else:
            result -= min(current + 360.0 - desired, abs(delta))
    return _clamp_axis(result)


def lerp_yaw(a, b, alpha):
    """FMath::Lerp of rotators with the shortest path: a + (b - a).GetNormalized() x alpha."""
    return a + _normalize(b - a) * alpha


def rot_difference(a, b):
    """Current Vs Target Rot Difference: 0..180 degrees."""
    d = abs(a - b)
    d = math.fmod(d, 360.0)
    return 360.0 - d if d > 180.0 else d


def _exceeding(v, max_speed):
    return v.length_squared > max(0.0, max_speed) ** 2 * 1.01


def apply_braking(v, dt, friction, decel, factor=BRAKING_FACTOR):
    """UCharacterMovementComponent::ApplyVelocityBraking."""
    if v.length_squared == 0.0 or dt < 1e-6:
        return v
    friction = max(0.0, friction * max(0.0, factor))
    decel = max(0.0, decel)
    if friction == 0.0 and decel == 0.0:
        return v
    step_max = min(max(BRAKING_STEP, 1.0 / 75.0), 1.0 / 20.0)
    prev = v.copy()
    rev = -decel * v.normalized() if decel else Vector()
    remaining = dt
    while remaining >= 1e-6:
        step = min(step_max, remaining * 0.5) if (remaining > step_max and friction) else remaining
        remaining -= step
        v = v + (-friction * v + rev) * step
        if v.dot(prev) <= 0.0:
            return Vector()
    if v.length_squared <= 1e-8 or (decel and v.length_squared <= BRAKE_TO_STOP ** 2):
        return Vector()
    return v


def calc_velocity(v, accel, dt, friction, decel, max_speed, max_accel, analog, factor=BRAKING_FACTOR):
    """UCharacterMovementComponent::CalcVelocity for a player (no path following, no fluid, braking friction = the
    friction given). `analog` is the tick's AnalogInputModifier (the input's length, 0..1)."""
    friction = max(0.0, friction)
    max_input = max(max_speed * analog, 0.0)
    zero = accel.length_squared == 0.0
    over = _exceeding(v, max_input)
    if zero or over:
        old = v.copy()
        v = apply_braking(v, dt, friction, decel, factor)
        if over and v.length_squared < max_input ** 2 and accel.dot(old) > 0.0:
            v = old.normalized() * max_input
    elif not zero:
        d = accel.normalized()
        v = v - (v - d * v.length) * min(dt * friction, 1.0)
    if not zero:
        cap = v.length if _exceeding(v, max_input) else max_input
        v = v + accel * dt
        if v.length > cap:
            v = v.normalized() * cap if cap > 0.0 else Vector()
    return v


class Options:
    """The game options that change movement (BR's options menu, saved per player)."""

    def __init__(self, fast_glide=True, hover=True, charge_air_boost=True, left_stick=100.0, double_jump=True,
                 charge_air_cancel=False):
        self.fast_glide, self.hover, self.charge_air_boost = fast_glide, hover, charge_air_boost
        self.left_stick, self.double_jump, self.charge_air_cancel = left_stick, double_jump, charge_air_cancel


class Inputs:
    """One tick of the controller: `forward`/`right` the stick (-1..1 each; keys give -1, 0 or 1), `cam_yaw` the
    camera's yaw in degrees (Unreal's axes), the button edges of this tick and what is held."""

    def __init__(self, forward=0.0, right=0.0, cam_yaw=0.0, jump_pressed=False, jump_released=False,
                 jump_held=False, charge_held=False, hover_pressed=False):
        self.forward, self.right, self.cam_yaw = forward, right, cam_yaw
        self.jump_pressed, self.jump_released, self.jump_held = jump_pressed, jump_released, jump_held
        self.charge_held, self.hover_pressed = charge_held, hover_pressed


class _Timer:
    """A looping Blueprint timer: fires every `rate` seconds of game time after the moment it was set."""

    def __init__(self, now, rate):
        self.rate, self.next = rate, now + rate

    def due(self, now):
        n = 0
        while self.next <= now + 1e-9:
            n += 1
            self.next += self.rate
        return n


class OpenAir:
    """No level at all: for arcs (Spyro Reach traces them against the level itself)."""

    def walk(self, pos, delta):
        return pos + Vector((delta.x, delta.y, 0.0)), None, []

    def fall(self, pos, delta, vel):
        return pos + delta, None, [], False

    def ground_near(self, pos, depth):
        return False

    def floor_normal(self, pos, yaw):
        return None

    def wall_ahead(self, pos, yaw):
        return False


class Flat(OpenAir):
    """An endless flat floor at `z`."""

    def __init__(self, z=0.0):
        self.z = z

    def walk(self, pos, delta):
        return Vector((pos.x + delta.x, pos.y + delta.y, self.z)), UP.copy(), []

    def fall(self, pos, delta, vel):
        p = pos + delta
        if p.z <= self.z and vel.z <= 0.0:
            p.z = self.z
            return p, UP.copy(), [], False
        return p, None, [], False

    def ground_near(self, pos, depth):
        return pos.z + HALF_HEIGHT - depth <= self.z + 1e-6

    def floor_normal(self, pos, yaw):
        return UP.copy()


class Spyro:
    """BP_Spyro's movement state. `pos` is the bottom of the capsule (cm, Unreal's axes), `yaw` in degrees."""

    def __init__(self, pos=(0.0, 0.0, 0.0), yaw=0.0, options=None):
        self.opts = options or Options()
        self.place(pos, yaw)

    def place(self, pos, yaw):
        """Standing still at `pos`, as if the level had just started (timers from now)."""
        self.pos, self.vel, self.yaw = Vector(pos), Vector(), float(yaw)
        self.walking, self.state, self.env = True, 'NORMAL', 'LAND'
        self.time = 0.0
        # Character Movement settings the Blueprint keeps
        self.max_walk, self.ground_friction, self.max_accel = WALK, FRICTION_LOW, MAX_ACCEL
        self.air_control, self.gravity_scale, self.braking_factor = 0.0, 0.0, BRAKING_FACTOR
        self.jump_z, self.jump_hold_max, self.turn_rate, self.orient = JUMP_Z, JUMP_HOLD, TURN, True
        # ACharacter's jump
        self.pressed_jump, self.jump_key_hold, self.jump_force = False, 0.0, 0.0
        self.was_jumping, self.jump_count = False, 0
        # the Blueprint's variables
        self.player_jumped, self.jump_once, self.apex, self.notify_apex = False, False, False, False
        self.kill_armed, self.coyote, self.coyote_timer = True, 1, None
        self.flop_countdown, self.flop_timer = 0, _Timer(0.0, FLOP_TICK)
        self.gliding_time, self.glide_timer, self.glide_once, self.stop_glide_once = 0, None, False, True
        self.s1_glide, self.glide_fwd, self.glide_sink = FAST_GLIDE, GLIDE, GLIDE_SINK
        self.charge_glided, self.chargeglide_window, self.chargeglide_timer = False, 0, None
        self.charged_out_of_glide, self.was_gliding_landing, self.was_charging_in_air = False, False, False
        self.maintain_charge, self.charge_drop_at, self.charge_once, self.done_charging_once = False, None, False, True
        self.air_boosted, self.air_boosts_left, self.boost_float_end, self.boost_gravity_done = False, AIR_BOOSTS, None, False
        self.was_charging_when_jumped, self.charge_buffer_once, self.double_jumping = False, False, False
        self.dj_done, self.dj_locked, self.dj_lock_at, self.dj_end_at = False, False, None, None
        self.air_cancel_at = None
        self.wall_stop_end = None
        self.tilt, self.side_tilt, self.tilt_timer = 0.0, 0.0, _Timer(0.0, TILT_TICK)
        self.pending_input, self.pending_force, self.pending_impulse = Vector(), Vector(), Vector()
        self.pending_launch = None
        self.analog, self.move, self.input_vector, self.accel, self.cam_yaw = 0.0, Vector(), Vector(), Vector(), 0.0
        self.floor_n = UP.copy()
        self.how, self.events, self.dt = '', [], DT
        self.landed_from_flop = False

    @classmethod
    def running(cls, yaw=0.0, charging=False, charge_time=1.0, options=None, pos=(0.0, 0.0, 0.0)):
        """At full speed on flat ground, holding forward (or charging for `charge_time` s): Spyro Reach's take-off."""
        sp = cls(pos, yaw, options)
        sp.ground_friction = FRICTION_RUN
        if charging:
            sp.state, sp.maintain_charge, sp.charge_once, sp.done_charging_once = 'CHARGING', True, True, False
            sp.max_accel = min(CHARGE_ACCEL_MAX, MAX_ACCEL * CHARGE_ACCEL_FROM + CHARGE_ACCEL_RAMP * charge_time)
            sp.max_walk, sp.orient, sp.jump_hold_max = CHARGE * charge_scale(0.0), False, CHARGE_HOLD
            sp.air_control = 1.0
            sp.pending_input = forward(yaw)
        sp.vel = forward(yaw) * sp.max_walk
        return sp

    # ---- small Blueprint helpers -----------------------------------------------------------------------------
    def horizontal_speed(self):
        return math.hypot(self.vel.x, self.vel.y)

    def gravity_z(self):
        return GRAVITY * self.gravity_scale

    def _should_have_movement_input(self):
        return self.analog > 0.0 or self.state == 'CHARGING' or self.maintain_charge

    def _target_yaw(self, inp):
        if abs(inp.forward) + abs(inp.right) > STICK_DEAD and self.move.length_squared > 0.0:
            return math.degrees(math.atan2(self.move.y, self.move.x))
        return self.yaw

    def _launch(self, v, xy_override, z_override):
        """ACharacter::LaunchCharacter: applied at the next movement tick (a zero result is ignored there)."""
        final = Vector(v)
        if not xy_override:
            final.x += self.vel.x
            final.y += self.vel.y
        if not z_override:
            final.z += self.vel.z
        self.pending_launch = final

    def _reset_jump_state(self):
        self.pressed_jump, self.was_jumping, self.jump_key_hold, self.jump_force = False, False, 0.0, 0.0
        if self.walking:
            self.jump_count = 0

    def stop_jumping(self):
        self._reset_jump_state()

    def _parent_can_jump(self):
        if not self.was_jumping or self.jump_hold_max <= 0.0:
            if self.jump_count == 0 and not self.walking:
                return self.jump_count + 1 < JUMP_MAX_COUNT
            return self.jump_count < JUMP_MAX_COUNT
        held = self.pressed_jump and self.jump_key_hold < self.jump_hold_max
        return held and (self.jump_count < JUMP_MAX_COUNT or (self.was_jumping and self.jump_count == JUMP_MAX_COUNT))

    def can_jump(self):
        """CanJumpInternal as BP_Base_Playable overrides it: also during coyote time (not while gliding)."""
        if self.state not in ('GLIDING', 'SLOW_GLIDING') and self.coyote > 0:
            return True
        return self._parent_can_jump()

    def _state_gravity(self):
        if self.state in ('GLIDING', 'SLOW_GLIDING'):
            return 0.0
        if self.state == 'FLOPPING':
            return FLOP_GRAVITY
        if self.state == 'CHARGING':
            return GRAVITY_SCALE * (AIR_BOOST_GRAVITY if self.air_boosted else 1.0)
        return GRAVITY_SCALE

    def _set_gravity(self):
        """Set Gravity: the state's scale; 0 in coyote time (unless jumped) and for 0.1 s after a charge air boost."""
        if self.air_boosted:
            if self.env == 'AIR' and not self.boost_gravity_done:
                if self.boost_float_end is None:
                    self.boost_float_end = self.time + AIR_BOOST_FLOAT
                self.gravity_scale = 0.0
            else:
                self.gravity_scale = self._state_gravity()
            return
        coyote = self.coyote > 0 and not self.player_jumped and self.state in ('NORMAL', 'SKIDDING', 'CHARGING')
        self.gravity_scale = 0.0 if coyote else self._state_gravity()

    def _reset_jump(self):
        """Reset Jump: Player_Jumped off, coyote time back (on the ground), the jump's Do Once open again."""
        self.player_jumped = False
        if self.walking:
            self.coyote = 1
        self.jump_once = False

    def _set_falling(self, how=None):
        if self.walking:
            self.walking = False
            self.gliding_time = 0                         # Spyro Leave Ground Events
            self.coyote_timer = _Timer(self.time, COYOTE_TICK)   # Start Coyote Timer
            self.events.append(('takeoff', self.pos.copy(), how or self.how))
            if how:
                self.how = how

    # ---- 1. input ------------------------------------------------------------------------------------------------
    def _input(self, inp, world):
        f, r = max(-1.0, min(1.0, inp.forward)), max(-1.0, min(1.0, inp.right))
        self.analog = abs(f) + abs(r)
        self.cam_yaw = inp.cam_yaw
        self.move = forward(inp.cam_yaw) * f + forward(inp.cam_yaw + 90.0) * r
        if inp.jump_pressed:
            self._jump_button_pressed(inp)
            self._invoked_jump(inp)
            self._jump_input_received(inp, world)
        if inp.jump_released:
            self.stop_jumping()
        if inp.hover_pressed:
            self._hover()
        self.input_vector = Vector()
        if self._should_have_movement_input() and self.state != 'CHARGING':
            self.input_vector = self.move.copy()
            if self.state == 'NORMAL' and self.env == 'AIR':
                lv = self.move * AIR_STICK
                self._launch(Vector((max(-AIR_STICK, min(AIR_STICK, lv.x)), max(-AIR_STICK, min(AIR_STICK, lv.y)),
                                     0.0)), True, False)

    def _jump_button_pressed(self, inp):
        """BP_Spyro's Jump Button Pressed: charging in the air after a jump, a push of 200 forward (once)."""
        if (inp.charge_held and self.env == 'AIR' and self.state == 'CHARGING' and self.player_jumped
                and not self.charge_buffer_once):
            self.charge_buffer_once = True
            self._launch(forward(self.yaw) * CHARGE_BUFFER, False, False)

    def _invoked_jump(self, inp, from_ticks=False):
        if not inp.jump_held or not self.can_jump():
            return
        self.vel = self.vel * JUMP_KEEP if (self.analog > 0.0 or self.state == 'CHARGING') else Vector()
        self.jump_z = JUMP_Z * (CHARGE_JUMP_Z if self.state == 'CHARGING' else 1.0)
        if self.jump_once:
            return
        self.jump_once = True
        self.pressed_jump = True
        self.player_jumped = True
        self._set_gravity()
        self.notify_apex = True
        self.was_charging_when_jumped = self.state == 'CHARGING'
        self.dj_locked, self.dj_lock_at = False, self.time + DJ_LOCK_AT     # Unique Actions On Start Of Jump
        self.how = ('charge jump' if self.state == 'CHARGING' else
                    'running jump' if self.horizontal_speed() > 1.0 else 'jump')

    def _glide_conditions(self, inp, world):
        if self.env != 'AIR' or self.double_jumping or self.coyote > 0:
            return False
        if not (self.state in ('NORMAL', 'FLOPPING') or
                (self.state == 'CHARGING' and (not inp.charge_held or self.chargeglide_window > 0))):
            return False
        return not world.wall_ahead(self.pos, self.yaw)

    def _jump_input_received(self, inp, world):
        if not self._glide_conditions(inp, world):
            return
        if (inp.charge_held or self.state == 'CHARGING') and self.chargeglide_window > 0:
            self.charge_glided = True
        self.state = 'GLIDING'
        self.how = (self.how + ' + glide') if self.how else 'glide'

    def _hover(self):
        if self.state not in ('GLIDING', 'SLOW_GLIDING') or self.gliding_time <= 0:
            return
        self.flop_countdown = FLOP_AFTER_HOVER
        self.state = 'HOVERING'
        self.how = (self.how + ' + hover') if self.how else 'hover'
        if self.opts.hover:
            wall = self.wall_stop_end is not None
            up = (HOVER_UP if self.gliding_time > HOVER_LATE else HOVER_UP_EARLY) * (1.1 if wall else 1.0)
            f = forward(self.yaw) * (250.0 if wall else HOVER_FORWARD)
            self._launch(Vector((f.x, f.y, up)), True, True)
        else:
            self._launch(Vector(), True, True)               # a zero launch: the game ignores it

    # ---- 2. the movement component --------------------------------------------------------------------------------
    def _check_jump_input(self, inp):
        if not self.pressed_jump:
            return
        if self.jump_count == 0 and not self.walking:
            self.jump_count += 1
        did = False
        if self.can_jump():
            self.vel.z = max(self.vel.z, self.jump_z)        # DoJump
            self._set_falling()
            did = True
        if did and not self.was_jumping:
            self.jump_count += 1
            self.jump_force = self.jump_hold_max
            if self.state != 'CHARGING':                     # BP_Spyro's On Jumped
                self.flop_countdown = FLOP_AFTER_JUMP
        self.was_jumping = did

    def _movement(self, inp, world, dt):
        self._check_jump_input(inp)
        iv = self.input_vector + self.pending_input
        self.pending_input = Vector()
        if iv.length > 1.0:
            iv.normalize()
        accel = iv * self.max_accel
        analog = min(1.0, accel.length / self.max_accel) if self.max_accel > 0.0 and accel.length_squared else 0.0
        self.accel = accel
        # ApplyAccumulatedForces, then HandlePendingLaunch (a launch replaces the velocity)
        imp, frc = self.pending_impulse, self.pending_force
        if imp.z or frc.z:
            if self.walking and imp.z + (frc.z + self.gravity_z()) * dt > 1e-4:
                self._set_falling()
        self.vel = self.vel + imp + frc * dt
        self.pending_impulse, self.pending_force = Vector(), Vector()
        if self.pending_launch is not None:
            if self.pending_launch.length_squared > 0.0:
                self.vel = self.pending_launch.copy()
                self._set_falling()
            self.pending_launch = None
        # ClearJumpInput
        if self.pressed_jump:
            self.jump_key_hold += dt
            if self.jump_key_hold >= self.jump_hold_max:
                self.pressed_jump = False
        else:
            self.jump_force, self.was_jumping = 0.0, False
        if self.walking:
            self._phys_walking(world, dt, accel, analog)
        else:
            self._phys_falling(world, dt, accel, analog)
        if self.orient and accel.length_squared > 1e-8:     # PhysicsRotation, orient to movement
            want = math.degrees(math.atan2(accel.y, accel.x))
            self.yaw = fixed_turn(self.yaw, want, self.turn_rate * dt if self.turn_rate >= 0.0 else -1.0)

    def _phys_walking(self, world, dt, accel, analog):
        self.vel.z = 0.0
        self.vel = calc_velocity(self.vel, accel, dt, self.ground_friction, BRAKING_DECEL, self.max_walk,
                                 self.max_accel, analog, self.braking_factor)
        pos, floor, walls = world.walk(self.pos, self.vel * dt)
        self._slide(walls)
        self.pos = pos
        if floor is None:
            self._set_falling('walked off')
        else:
            self.floor_n = floor

    def _slide(self, walls):
        """Take the speed into each wall off. A wall's normal is level and stops only his speed across. A slope too
        steep to stand on (a normal turned up, from a fall onto one) takes off his speed into it, falling included, so
        he slides down it (Unreal's slide in the air, and its HandleSlopeBoosting: no higher than he was going)."""
        for n in walls:
            h = Vector((n.x, n.y, 0.0))
            if h.length_squared < 1e-12:
                continue
            h.normalize()
            if n.z > 1e-6:
                into = self.vel.dot(n)
                if into >= 0.0:
                    continue
                v = self.vel - n * into
                if v.z > 0.0 and v.z - self.vel.z > 1e-6:
                    kept = v * (self.vel.z / v.z) if self.vel.z > 0.0 else Vector()
                    rest = Vector((v.x - kept.x, v.y - kept.y, 0.0))
                    side = rest.dot(h)
                    if side < 0.0:
                        rest -= h * side
                    v = kept + rest
                self.vel = v
                continue
            into = self.vel.x * h.x + self.vel.y * h.y
            if into < 0.0:
                self.vel.x -= h.x * into
                self.vel.y -= h.y * into

    def _phys_falling(self, world, dt, accel, analog):
        old = self.vel.copy()
        fa = Vector((accel.x, accel.y, 0.0))
        if fa.length_squared:
            fa = fa * self.air_control
            if fa.length > self.max_accel:
                fa = fa.normalized() * self.max_accel
        v2 = calc_velocity(Vector((self.vel.x, self.vel.y, 0.0)), fa, dt, 0.0, 0.0, self.max_walk, self.max_accel,
                           analog, self.braking_factor)
        self.vel.x, self.vel.y = v2.x, v2.y
        grav_t, ending = dt, False
        if self.jump_force > 0.0:
            jt = min(self.jump_force, dt)
            grav_t = max(0.0, dt - jt)
            self.jump_force -= jt
            if self.jump_force <= 0.0:
                self._reset_jump_state()
                ending = True
        self.vel.z = max(-TERMINAL, self.vel.z + self.gravity_z() * grav_t)
        if self.notify_apex and self.vel.z < 0.0:
            self.notify_apex, self.apex = False, True        # On Reached Jump Apex
        if ending:
            delta = old * (dt - grav_t) + (old + self.vel) * (0.5 * grav_t)
        else:
            delta = (old + self.vel) * (0.5 * dt)
        pos, landed, walls, ceiling = world.fall(self.pos, delta, self.vel)
        self._slide(walls)
        if ceiling and self.vel.z > 0.0:
            self.vel.z = 0.0
        if self.state in ('GLIDING', 'SLOW_GLIDING') and walls and self.wall_stop_end is None:
            f = forward(self.yaw)
            if any(f.x * n.x + f.y * n.y < -0.7 for n in walls):
                self.wall_stop_end = self.time + 0.15         # Touched Wall, Stop Gliding
                self.vel = Vector()
        self.pos = pos
        if landed is not None and self.vel.z <= 0.0:
            self._land(world, landed)

    def _land(self, world, normal):
        self.walking, self.floor_n = True, normal
        self.vel.z = 0.0
        self._reset_jump_state()
        self.jump_count = 0
        self.events.append(('land', self.pos.copy(), self.how))
        self.landed_from_flop = self.state == 'FLOPPING'
        # BP_Base_Playable's Touch Ground Events
        self.kill_armed, self.apex = True, False
        self._reset_jump()
        if (self.analog <= 0.0 and self.state not in ('GLIDING', 'SLOW_GLIDING')
                and not self.was_gliding_landing):
            self.vel = Vector()
        if self.state in ('GLIDING', 'SLOW_GLIDING', 'HOVERING', 'FLOPPING'):
            self.state = 'NORMAL'
        # BP_Spyro's Spyro Touch Ground Events
        self._tilt_update(world, 1, self.dt)
        self.flop_countdown = 0
        self.charge_buffer_once = False
        self.dj_done = False                                  # Reset Double Jump
        self.chargeglide_window, self.chargeglide_timer, self.charge_glided = 0, None, False
        if self.was_gliding_landing:
            self.was_gliding_landing = self.was_charging_in_air = False
        else:
            if self.analog <= 0.5 and self.was_charging_in_air:
                self.pending_impulse += forward(self.yaw) * CHARGE_LAND_KICK
            self.was_charging_in_air = False

    # ---- 3. the Blueprint's tick -----------------------------------------------------------------------------------
    def _blueprint(self, inp, world, dt):
        speed = self.vel.length
        if not self.walking:
            self.env = 'LAND' if world.ground_near(self.pos, ENV_PROBE) else 'AIR'
        else:
            self.env = 'LAND'
        if self.state == 'SKIDDING':
            if self.analog > 0.0 or speed <= 0.0 or self.env != 'LAND':
                self.state = 'NORMAL'
        elif self.state == 'NORMAL' and self.analog <= 0.0 and speed > SKID_SPEED and self.env == 'LAND':
            self.state = 'SKIDDING'
        if self.state in ('NORMAL', 'SKIDDING', 'HOVERING', 'FLOPPING') and not self.maintain_charge:
            self.max_walk = WALK                              # Set Max Walk Speed
        self._set_gravity()
        self.braking_factor = BRAKING_FACTOR
        target = self._target_yaw(inp)
        diff = rot_difference(self.yaw, target)
        k = self.opts.left_stick * 0.01
        if self.state in ('NORMAL', 'SKIDDING', 'FLOPPING'):  # Set Rotation Rate
            base = AIR_TURN + (AIR_TURN_BACK if diff >= AIR_TURN_BACK_AT else 0.0) if self.env == 'AIR' else TURN
            self.turn_rate = base * k
        self.orient = self.state != 'CHARGING'               # Manage Rotation Oriented to Movement
        if self.state == 'CHARGING' or self.maintain_charge:  # Move Forward While Charging (next tick's input)
            self.pending_input = self.pending_input + forward(self.yaw)
        if (not self.apex and self.state != 'FLOPPING' and self.vel.length_squared > 1e-8
                and forward(self.yaw).dot(self.vel.normalized()) < 0.0):
            self.vel.x = self.vel.y = 0.0                     # Moving Backwards Detection
        self.jump_hold_max = ((CHARGE_HOLD_FAST if self.max_walk > CHARGE else CHARGE_HOLD)
                              if self.state == 'CHARGING' else JUMP_HOLD)
        if self.env == 'LAND':
            self.ground_friction = FRICTION_RUN if self.analog >= 1.0 else max(FRICTION_LOW, self.analog * 4.0)
            if self.player_jumped:                            # Manage Reset Jump
                self._reset_jump()
            if self.state == 'CHARGING' and inp.jump_held:    # Manage Jumping: the charge jump
                self._invoked_jump(inp, from_ticks=True)
        elif self.env == 'AIR':
            if (self.analog <= 0.0 and self.apex and self.state not in ('CHARGING', 'GLIDING', 'SLOW_GLIDING')):
                if self.kill_armed:                           # When Analog Released, Kill Lateral Velocity
                    self._launch(Vector(), True, False)
                    self.kill_armed = False
            elif not self.kill_armed:
                self.kill_armed = True
            if self.coyote > 0 and self.coyote_timer is None:
                self.coyote_timer = _Timer(self.time, COYOTE_TICK)
        # BP_Spyro: Set Spyro's Stats
        if self.state == 'NORMAL':
            self.max_walk = walk_speed(self.tilt)
        elif self.state in ('GLIDING', 'SLOW_GLIDING'):
            self.max_walk = 0.0
        elif self.state == 'CHARGING':
            self.max_walk = CHARGE * charge_scale(self.tilt)
        if self.state in ('GLIDING', 'HOVERING'):
            self.turn_rate = GLIDE_TURN * k
        elif self.state == 'SLOW_GLIDING':
            self.turn_rate = (0.0 if diff >= SLOW_GLIDE_STILL_AT else SLOW_GLIDE_TURN) * k
        elif self.state == 'CHARGING':
            self.turn_rate = (CHARGE_TURN_AIR if self.env == 'AIR' else CHARGE_TURN) * k
        self.air_control = {'GLIDING': 1.0, 'SLOW_GLIDING': 1.0, 'CHARGING': 1.0, 'HOVERING': HOVER_AIR_CONTROL,
                            'FLOPPING': FLOP_AIR_CONTROL}.get(self.state, 0.0)
        if self.state == 'CHARGING':
            a = self.max_accel + dt * CHARGE_ACCEL_RAMP
            self.max_accel = min(CHARGE_ACCEL_MAX, max(a, MAX_ACCEL * CHARGE_ACCEL_FROM))
        else:
            self.max_accel = MAX_ACCEL
        self._charging(inp, dt)
        self._gliding(diff)
        if self.air_boosted and self.env != 'AIR':         # Manage Charge When Started Jumping...
            self.air_boosted, self.air_boosts_left = False, AIR_BOOSTS
            self.boost_float_end, self.boost_gravity_done = None, False
        if (self.env == 'AIR' and self.flop_countdown <= 0 and self.state in ('NORMAL', 'HOVERING')
                and not self.walking and (self.coyote <= 0 or self.player_jumped)):
            self.state, self.was_charging_in_air = 'FLOPPING', False         # Flop
            self._launch(self.vel * FLOP_KEEP, True, False)

    def _charging(self, inp, dt):
        if self.air_cancel_at is not None and self.time >= self.air_cancel_at - 1e-9:     # Charge Air Canceling
            self.air_cancel_at = None
            if self.state == 'CHARGING' and not inp.charge_held and self.env == 'AIR':
                self.state = 'NORMAL'
        if self.state == 'CHARGING':
            if inp.charge_held:
                if not self.charge_once:
                    self.charge_once = True
                    self._double_jump(inp)                    # Double Jump? runs before Charge Air Boost?
                    self._charge_air_boost()
                    self.maintain_charge = True
                    self.done_charging_once = False           # Reset Done Charging
            elif self.env != 'AIR':
                self.state = 'NORMAL'                         # let go on the ground: Normal at once
            elif self.opts.charge_air_cancel and self.air_cancel_at is None:
                self.air_cancel_at = self.time + AIR_CANCEL_DELAY   # a Delay: pressing again does not restart it
            self._charge_steer(inp, dt)
            if not self.was_charging_in_air and self.env == 'AIR':
                self.was_charging_in_air = True
            return
        if inp.charge_held and (self.state in ('NORMAL', 'SKIDDING', 'SLOW_GLIDING') or
                                (self.state == 'GLIDING' and self.chargeglide_window <= 0)):
            if self.state in ('GLIDING', 'SLOW_GLIDING') and not self.opts.charge_air_boost:
                self.charged_out_of_glide = True
            self.state = 'CHARGING'
            if self.env == 'AIR':
                self.chargeglide_window, self.chargeglide_timer = 2, _Timer(self.time, 0.1)
        if not self.done_charging_once:                       # Done Charging
            self.done_charging_once = True
            self.charge_drop_at = self.time + CHARGE_KEEP
            self.charged_out_of_glide = False
            self.charge_once = False                          # Reset Start Charging

    def _double_jump(self, inp):
        """Double Jump? (BP_Spyro, Start Charging): see DJ_UP."""
        if (not self.opts.double_jump or self.dj_done or not inp.jump_held or self.env != 'AIR' or self.apex
                or self.analog > 0.0 or self.double_jumping or self.dj_locked):
            return
        self.dj_done = self.double_jumping = True
        self.dj_end_at = self.time + DJ_TIME
        f = forward(self.yaw)
        self._launch(Vector((f.x * DJ_FORWARD, f.y * DJ_FORWARD, DJ_UP)), False, True)
        self.how = 'double jump'

    def _charge_air_boost(self):
        """Charge Air Boost?: a charge started in the air stops Spyro and pushes him forward (and up 200)."""
        if self.double_jumping or self.env != 'AIR' or self.was_charging_when_jumped:
            return
        if not self.air_boosted:
            self.air_boosted, self.air_boosts_left = True, AIR_BOOSTS
        self.stop_jumping()
        self.vel = Vector()
        if self.air_boosts_left > 0:
            k = (AIR_BOOST_OPTION if self.opts.charge_air_boost else
                 AIR_BOOST_GLIDE if self.charged_out_of_glide else AIR_BOOST_PLAIN)
            f = forward(self.yaw)
            self.pending_impulse += Vector((f.x * k, f.y * k, AIR_BOOST_UP))
            self.air_boosts_left -= 1

    def _charge_steer(self, inp, dt):
        """Manage Charging Rotation: right/left turns towards the camera's right/left, a lerp of 2 per second."""
        x = inp.right * self.opts.left_stick * 0.01 * (0.9 if self.opts.left_stick < 99.9 else 1.0)
        if not self._should_have_movement_input() or abs(x) <= 0.1:
            return
        target = self.cam_yaw + (90.0 if x > 0.0 else -90.0)
        rate = CHARGE_STEER if self.env == 'LAND' else CHARGE_STEER_AIR
        self.yaw = _clamp_axis(lerp_yaw(self.yaw, target, dt * rate * min(abs(x), 1.5)))

    def _gliding(self, diff):
        if self.state in ('GLIDING', 'SLOW_GLIDING'):
            if not self.glide_once:                           # Start Gliding
                self.glide_once, self.stop_glide_once = True, False
                self.vel = Vector()
                self.gliding_time, self.glide_timer = 0, _Timer(self.time, GLIDE_TICK)
                self.was_charging_when_jumped = False
            if self.env == 'AIR':                             # During Glide
                if self.wall_stop_end is None:
                    self.pending_force = self.pending_force + self._glide_pull()
            else:
                self.was_gliding_landing, self.state = True, 'NORMAL'
            if self.state == 'GLIDING' and diff > SLOW_GLIDE_AT:
                self.state = 'SLOW_GLIDING'                   # Manage Slow Gliding
            elif self.state == 'SLOW_GLIDING' and diff <= SLOW_GLIDE_AT:
                self.state = 'GLIDING'
        elif not self.stop_glide_once:
            self.stop_glide_once = True
            self.glide_timer, self.glide_once, self.charge_glided = None, False, False

    def _glide_pull(self):
        if self.state == 'SLOW_GLIDING':
            speed, sink = self.glide_fwd * SLOW_GLIDE_SPEED, self.glide_sink * SLOW_GLIDE_SINK
        else:
            speed, sink = (self.s1_glide if self.opts.fast_glide else self.glide_fwd), self.glide_sink
        f = forward(self.yaw)
        return (Vector((f.x * speed, f.y * speed, -sink)) - self.vel) * GLIDE_PULL

    # ---- 4. timers --------------------------------------------------------------------------------------------------
    def _timers(self, world, dt):
        t = self.time
        if self.coyote_timer is not None:
            for _ in range(self.coyote_timer.due(t)):
                self.coyote = max(self.coyote - 1, 0)
                if self.coyote <= 0:
                    self.coyote, self.coyote_timer = 0, None
                    break
        if self.glide_timer is not None:
            for _ in range(self.glide_timer.due(t)):
                if self.gliding_time < GLIDE_TICKS_MAX:
                    self.gliding_time += 1
        for _ in range(self.flop_timer.due(t)):
            if self.env == 'AIR' and self.vel.z < 0.0 and self.flop_countdown > 0:
                self.flop_countdown -= 1
        if self.chargeglide_timer is not None:
            for _ in range(self.chargeglide_timer.due(t)):
                if self.env == 'AIR':
                    self.chargeglide_window = max(self.chargeglide_window - 1, 0)
        if self.charge_drop_at is not None and t >= self.charge_drop_at - 1e-9:
            self.charge_drop_at = None
            if self.state != 'CHARGING':
                self.maintain_charge = False
        if self.dj_lock_at is not None and t >= self.dj_lock_at - 1e-9:       # Double Jump Lock Countdown
            self.dj_lock_at = None
            if not self.dj_locked and self.analog > 0.0 and self.env == 'AIR':
                self.dj_locked = True
        if self.dj_end_at is not None and t >= self.dj_end_at - 1e-9:         # End Double Jump Bool
            self.dj_end_at, self.double_jumping = None, False
        if self.boost_float_end is not None and t >= self.boost_float_end - 1e-9:
            self.boost_float_end, self.boost_gravity_done = None, True
            self.gravity_scale = self._state_gravity()
        if self.wall_stop_end is not None and t >= self.wall_stop_end - 1e-9:
            self.wall_stop_end = None
            if self.state in ('GLIDING', 'SLOW_GLIDING'):
                self.state = 'FLOPPING'
        n = self.tilt_timer.due(t)
        if n:
            self._tilt_update(world, n, dt)

    def _tilt_update(self, world, calls, dt):
        """Timer Floor Detection: on the ground the mesh rolls to the slope along Spyro's facing (negative uphill)
        and tilts to its side slope, eased (RInterpTo, speed 10 a second per 0.01 s call, with the frame's time);
        in the air it stands straight at once (Player Stands Straight)."""
        if self.env == 'AIR' or not self.walking:
            self.tilt = self.side_tilt = 0.0
            return
        n = world.floor_normal(self.pos, self.yaw)
        if n is None:
            return
        roll, side = slope_angles(n, self.yaw)
        roll = max(-TILT_MAX, min(TILT_MAX, roll))
        side = max(-TILT_SIDE_MAX, min(TILT_SIDE_MAX, side))
        a = min(dt * TILT_SPEED, 1.0)
        for _ in range(calls):
            self.tilt += (roll - self.tilt) * a
            self.side_tilt += (side - self.side_tilt) * a

    # ---- one tick ---------------------------------------------------------------------------------------------------
    def step(self, inp, world, dt=DT):
        """Advance one tick; `events` then lists ('takeoff' | 'land', position, how) for this tick."""
        self.events, self.dt = [], dt
        self._input(inp, world)
        self._movement(inp, world, dt)
        self._blueprint(inp, world, dt)
        self.time += dt
        self._timers(world, dt)
        return self


def _ue_cross(a, b):
    return Vector((a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x))


def slope_angles(normal, yaw):
    """Player Rotates to Floor: (roll, pitch) in degrees of the mesh (turned -90 from Spyro) on a floor with this
    normal: roll is the slope along his facing (negative uphill), pitch the slope across it. Unreal's
    MakeRotFromXZ / MakeRotFromYZ and FMatrix::Rotator, in Unreal's axes."""
    n = Vector(normal).normalized()
    mesh_x = forward(yaw - 90.0)
    mesh_y = forward(yaw)

    def rotator(x_axis, y_axis, z_axis):
        pitch = math.degrees(math.atan2(x_axis.z, math.hypot(x_axis.x, x_axis.y)))
        a = math.atan2(x_axis.y, x_axis.x)
        sy = Vector((-math.sin(a), math.cos(a), 0.0))     # FRotationMatrix(pitch, yaw, 0)'s Y axis
        return pitch, math.degrees(math.atan2(z_axis.dot(sy), y_axis.dot(sy)))

    # roll: MakeRotFromXZ(mesh forward, normal)
    x = mesh_x.normalized()
    y = _ue_cross(n, x).normalized()
    z = _ue_cross(x, y)
    _p, roll = rotator(x, y, z)
    # pitch: MakeRotFromYZ(mesh right, normal)
    yy = mesh_y.normalized()
    xx = _ue_cross(yy, n).normalized()
    zz = _ue_cross(xx, yy)
    pitch, _r = rotator(xx, yy, zz)
    return roll, pitch


# ---- the game's camera, its yaw (BP_Base_Playable's Rotate Camera Towards Default and what calls it) --------
# Each call eases the control rotation towards Spyro's facing by CircularOut(multiplier x World Delta Seconds): small
# multipliers still bite (0.5 is 13 % a tick, 0.008 is 1.6 %). The stick moves Spyro relative to that rotation, so the
# camera swinging behind him is what makes a held charge turn keep turning and a sideways run curve round.
CAM_CHARGE = 0.5                  # During Charge: every tick of a charge
CAM_GLIDE = 0.001                 # During Glide
CAM_SIDEWAYS = 0.008              # Horiz Movement Rotates Cam (x Analog Scale x 4, up to 1): on the ground, stick
CAM_SIDEWAYS_FORWARD = 0.75       # mostly sideways (|forward| up to 0.75), once he faces where he is turning to
CAM_FACING_TOLERANCE = 5.0
CAM_ACTIVE = 0.016                # Manage Active Camera: the Active camera option, standing or over 200 cm/s
CAM_JUMP_STILL, CAM_JUMP_MOVING, CAM_JUMP_TICK = 0.01, 0.002, 0.02   # Jump_Cam_Reset: a 0.02 s timer from the jump


def circular_out(alpha):
    """FMath::InterpCircularOut's curve: sqrt(1 - (alpha - 1)^2)."""
    a = min(max(alpha, 0.0), 1.0) - 1.0
    return math.sqrt(max(0.0, 1.0 - a * a))


class Camera:
    """The control rotation's yaw (degrees, the game's axes) as Blowhard's Revenge's camera turns it; `step` after
    each Spyro step. Pitch is left to the view. Not modelled: the idle reset (a few seconds standing still) and the
    camera's own pitch reset."""

    def __init__(self, yaw=0.0, active=False):
        self.yaw, self.active = yaw, active
        self.jump_next, self.was_jumped = None, False

    def relation(self, sp):
        """Player Camera Relation?: 1 Spyro faces the camera, 2 he faces away from it, else 0."""
        d = (forward(self.yaw) - forward(sp.yaw)).length
        return 2 if d < 0.5 else 1 if d > 1.99 else 0

    def _rotate(self, sp, mult, dt):
        if self.relation(sp) == 1 and sp.env == 'AIR' and sp.state != 'CHARGING':
            return                                        # Don't Rotate When These Conditions Are Met
        self.yaw = _clamp_axis(lerp_yaw(self.yaw, sp.yaw, circular_out(mult * dt)))

    def step(self, sp, inp, looking=False, dt=DT):
        """One tick after `sp.step(inp)`; `looking`: the player is turning the camera (no turn of its own then,
        except a charge's, which the game does not let the camera be moved in)."""
        jumped = sp.player_jumped and not self.was_jumped
        self.was_jumped = sp.player_jumped
        if jumped and self.relation(sp) != 1:                 # Set Jumping Camera Reset Timer
            self.jump_next = sp.time + CAM_JUMP_TICK
        if sp.state == 'CHARGING':
            self._rotate(sp, CAM_CHARGE, dt)
            return self.yaw
        if looking:
            self.jump_next = None
            return self.yaw
        if sp.state in ('GLIDING', 'SLOW_GLIDING'):
            self._rotate(sp, CAM_GLIDE, dt)
        speed = sp.vel.length
        if (sp._should_have_movement_input() and sp.env == 'LAND' and abs(inp.forward) <= CAM_SIDEWAYS_FORWARD
                and inp.right != 0.0 and speed > 0.0
                and rot_difference(sp.yaw, sp._target_yaw(inp)) <= CAM_FACING_TOLERANCE):
            self._rotate(sp, CAM_SIDEWAYS * min(sp.analog * 4.0, 1.0), dt)
        if (self.active and sp.state == 'NORMAL' and (speed <= 0.0 or speed > 200.0)
                and (self.relation(sp) != 1 or speed <= 0.0)):
            self._rotate(sp, CAM_ACTIVE, dt)
        while self.jump_next is not None and sp.time >= self.jump_next - 1e-9:      # Jump_Cam_Reset
            self._rotate(sp, CAM_JUMP_STILL if sp.analog <= 0.0 else CAM_JUMP_MOVING, dt)
            self.jump_next += CAM_JUMP_TICK
            if rot_difference(self.yaw, sp.yaw) <= CAM_FACING_TOLERANCE or sp.walking:
                self.jump_next = None
        return self.yaw
