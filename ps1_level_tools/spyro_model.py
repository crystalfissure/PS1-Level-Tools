"""Spyro's own model for Play Test: baked from an Unreal export, posed from Unreal's animations, drawn by the GPU.

The model comes from the game, not from this add-on. `tools/unreal/export_character_model.py` (run in Unreal 4.27)
writes the character's skeletal mesh (FBX), its textures (TGA) and `character_model.json`: the capsule, the mesh
component's offset and turn, the materials, and each animation as its bones' local transforms frame by frame
(Unreal's own pose, retargeted to the mesh as the game plays it). Load Spyro Model bakes that folder once into one
file in the add-on's user folder; a background Blender does the FBX import, so the open file is never touched.
Play Test then poses and draws the model every frame with no armature, no action and nothing added to the scene,
the way libsm64-blender shows Mario (and without its mesh rewritten through bmesh every tick).

Spaces (all in centimetres until Play Test scales to tiles):
- FBX space: Blender's import of the FBX (Unreal's left-handed space with Y mirrored).
- Unreal mesh space = S @ FBX space, S mirroring Y. The mesh component's offset, rotator and scale put the mesh in
  the actor, whose origin is the middle of the capsule; adding the capsule's half height puts the origin at the
  feet, and mirroring Y again gives Play Test's frame: x forward, y left, z up. `Model.model` is that whole chain.
- Animations arrive as Unreal bone-local transforms and are mirrored into FBX space when baked (t.y, q.x, q.z
  negated), so skinning is bind-inverse times posed bone, all in FBX space.

This file has no relative imports: the background bake runs it as a script.

    blender --background --factory-startup --python spyro_model.py -- character_model.json out.npz
"""
import json
import math
import os
import sys

import numpy as np

FORMAT = 1
CACHE_NAME = 'spyro_model.npz'

# Play Test's roles. Looping ones repeat; the others play once and hold their last frame until the animator
# moves on. Unknown roles in a pack are baked too and simply not used.
LOOPS = {'idle', 'run', 'slow_walk', 'jump_loop', 'fall', 'glide', 'glide_slow', 'hover', 'charge', 'charge_jump'}
FIDGET_PREFIX = 'fidget_'
# The anim blueprint (ABP_Spyro) blends between its states in 0.1-0.2 s.
FADE = {'glide': 0.2, 'glide_slow': 0.2, 'hover': 0.1, 'charge': 0.1, 'charge_jump': 0.2}
FADE_DEFAULT = 0.12


# ---------------------------------------------------------------------------
# Small maths (numpy; no mathutils so the runtime half can be tested anywhere)
# ---------------------------------------------------------------------------

def ue_rotator_matrix(pitch, yaw, roll):
    """Unreal's FRotationMatrix (degrees) as a column-vector 3x3: column i is where axis i goes."""
    p, y, r = (math.radians(a) for a in (pitch, yaw, roll))
    sp, cp, sy, cy, sr, cr = math.sin(p), math.cos(p), math.sin(y), math.cos(y), math.sin(r), math.cos(r)
    x_axis = (cp * cy, cp * sy, sp)
    y_axis = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    z_axis = (-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
    return np.array([x_axis, y_axis, z_axis], dtype=np.float64).T


def model_matrix(mesh_component, half_height):
    """FBX space (cm) to Play Test's frame (cm, x forward, y left, z up, origin at the feet)."""
    S = np.diag([1.0, -1.0, 1.0, 1.0])
    rot = mesh_component.get('rotation', {})
    M = np.eye(4)
    M[:3, :3] = ue_rotator_matrix(rot.get('pitch', 0.0), rot.get('yaw', 0.0), rot.get('roll', 0.0)) @ \
        np.diag(mesh_component.get('scale', [1.0, 1.0, 1.0]))
    M[:3, 3] = mesh_component.get('location', [0.0, 0.0, 0.0])
    feet = np.eye(4)
    feet[2, 3] = half_height
    return S @ feet @ M @ S


def quat_to_matrix(q):
    """(..., 4) quaternions (x, y, z, w) to (..., 3, 3) rotation matrices."""
    q = q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)
    x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    m = np.empty(q.shape[:-1] + (3, 3))
    m[..., 0, 0] = 1 - 2 * (y * y + z * z)
    m[..., 0, 1] = 2 * (x * y - z * w)
    m[..., 0, 2] = 2 * (x * z + y * w)
    m[..., 1, 0] = 2 * (x * y + z * w)
    m[..., 1, 1] = 1 - 2 * (x * x + z * z)
    m[..., 1, 2] = 2 * (y * z - x * w)
    m[..., 2, 0] = 2 * (x * z - y * w)
    m[..., 2, 1] = 2 * (y * z + x * w)
    m[..., 2, 2] = 1 - 2 * (x * x + y * y)
    return m


def blend_poses(a, b, t):
    """Blend two (B, 10) local poses (translation, quaternion x y z w, scale): lerp, shortest-way nlerp, lerp."""
    if t <= 0.0:
        return a
    if t >= 1.0:
        return b
    out = a + (b - a) * t
    qa, qb = a[:, 3:7], b[:, 3:7].copy()
    flip = np.sum(qa * qb, axis=1) < 0.0
    qb[flip] *= -1.0
    q = qa + (qb - qa) * t
    out[:, 3:7] = q / np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-12)
    return out


def local_matrices(pose):
    """(B, 10) local poses to (B, 4, 4) matrices: translate @ rotate @ scale."""
    m = np.zeros((len(pose), 4, 4))
    m[:, :3, :3] = quat_to_matrix(pose[:, 3:7]) * pose[:, None, 7:10]
    m[:, :3, 3] = pose[:, :3]
    m[:, 3, 3] = 1.0
    return m


# ---------------------------------------------------------------------------
# The runtime model
# ---------------------------------------------------------------------------

class Model:
    """A baked model: rest mesh, skin weights, bind-inverse matrices, clips and textures."""

    def __init__(self, path):
        with np.load(path, allow_pickle=False) as data:
            self.meta = json.loads(str(data['meta']))
            if self.meta.get('format') != FORMAT:
                raise ValueError(f"{os.path.basename(path)} is format {self.meta.get('format')}, not {FORMAT}: "
                                 "load the model again")
            self.positions = data['positions'].astype(np.float64)
            self.corner_vert = data['corner_vert'].astype(np.int64)
            self.uv = data['uv'].astype(np.float32)
            self.colour = data['colour'].astype(np.float32)
            self.tri_texture = data['tri_texture'].astype(np.int64)
            self.w_index = data['weight_index'].astype(np.int64)
            self.w_value = data['weight_value'].astype(np.float64)
            self.bind_inv = data['bind_inv'].astype(np.float64)
            self.parents = data['parents'].astype(np.int64)
            self.model = data['model'].astype(np.float64)
            self.clips = {role: data['clip_' + role].astype(np.float64) for role in self.meta['clips']}
            self.textures = [data[f'texture_{i}'] for i in range(len(self.meta['textures']))]
        self.path = path
        self.name = self.meta.get('name', 'model')
        self._homog = np.c_[self.positions, np.ones(len(self.positions))]

    # -- facts
    @property
    def roles(self):
        return set(self.clips)

    def clip_length(self, role):
        """Seconds one play of `role` takes at the game's rate (its frames over the sequence's rate scale)."""
        c = self.meta['clips'][role]
        return c['length'] / max(c.get('rate', 1.0), 1e-6)

    def loops(self, role):
        return bool(self.meta['clips'][role].get('loop', False))

    # -- posing
    def sample(self, role, t):
        """The (B, 10) local pose of `role` at `t` seconds into it (looping or held at the end)."""
        clip = self.clips[role]
        c = self.meta['clips'][role]
        n = len(clip)
        if n == 1:
            return clip[0]
        f = t * c.get('rate', 1.0) * c['fps']
        if c.get('loop', False):
            f = f % (n - 1) if n > 1 else 0.0
        else:
            f = min(max(f, 0.0), n - 1.0)
        i0 = int(math.floor(f))
        i1 = min(i0 + 1, n - 1)
        return blend_poses(clip[i0], clip[i1], f - i0)

    def skin(self, pose):
        """Vertices (V, 3) in Play Test's frame (cm) for a (B, 10) local pose."""
        local = local_matrices(pose)
        world = np.empty_like(local)
        for b, p in enumerate(self.parents):
            world[b] = local[b] if p < 0 else world[p] @ local[b]
        skin = self.model @ (world @ self.bind_inv)                      # (B, 4, 4)
        mats = np.einsum('vk,vkij->vij', self.w_value, skin[self.w_index])
        return np.einsum('vij,vj->vi', mats, self._homog)[:, :3]

    def bounds(self, pose=None):
        v = self.skin(pose if pose is not None else self.sample(self.rest_role(), 0.0))
        return v.min(axis=0), v.max(axis=0)

    def idle_height_cm(self):
        """Median mesh extent, independent of floor offset. Cache with the loaded model."""
        if not hasattr(self, '_idle_cm'):
            frames = self.clips.get('idle')
            self._idle_cm = None
            if frames is not None and len(frames):
                # Bound the one-time cost for unusually long custom clips.
                sample = np.linspace(0, len(frames) - 1, min(len(frames), 120), dtype=int)
                heights = [np.ptp(self.skin(frames[i])[:, 2]) for i in sample]
                height = float(np.median(heights))
                if math.isfinite(height) and height > 0.0:
                    self._idle_cm = height
        return self._idle_cm

    def rest_role(self):
        return 'idle' if 'idle' in self.clips else sorted(self.clips)[0]


class Animator:
    """Picks the clip Spyro's state calls for, as ABP_Spyro's state machines do, and crossfades between clips.

    Ground: idle; moving, the run at 200 cm/s and over (ABP_SlowWalkThreshhold) and the slow walk under it; the stop
    while skidding to a halt (and when a run ends); charge while charging; the landing after a flop; an idle fidget
    every `fidget_after` seconds of standing. Air: the jump, then its loop (also after walking off); the fall while
    flopping; the charge jump; glide, slow glide and hover. A role the model lacks falls back along `FALLBACK`."""

    FALLBACK = {'run': ['slow_walk', 'idle'], 'slow_walk': ['run', 'idle'], 'stop': ['idle'], 'land': ['idle'],
                'charge': ['run', 'idle'], 'jump': ['jump_loop', 'fall', 'idle'],
                'jump_loop': ['fall', 'jump', 'idle'], 'fall': ['jump_loop', 'jump', 'idle'],
                'charge_jump': ['jump', 'jump_loop', 'fall', 'idle'],
                'glide': ['glide_slow', 'jump_loop', 'fall', 'idle'], 'glide_slow': ['glide', 'jump_loop', 'idle'],
                'hover': ['glide', 'jump_loop', 'idle'], 'idle': []}
    SLOW_WALK = 200.0                   # cm/s: ABP_SlowWalkThreshhold

    def __init__(self, model, fidget_after=6.0, seed=1):
        self.model = model
        self.role, self.t = self.pick('idle'), 0.0
        self.prev, self.prev_t, self.fade, self.fade_len = None, 0.0, 0.0, FADE_DEFAULT
        self.idle_time, self.fidget_after = 0.0, fidget_after
        self.fidgets = sorted(r for r in model.roles if r.startswith(FIDGET_PREFIX))
        self._rng = seed
        self._ground = True
        self._landed = False

    def pick(self, role):
        for r in [role] + self.FALLBACK.get(role, ['idle']):
            if r in self.model.roles:
                return r
        return self.model.rest_role()

    def finished(self):
        return not self.model.loops(self.role) and self.t >= self.model.clip_length(self.role) - 1e-6

    def play(self, role):
        role = self.pick(role)
        if role == self.role:
            return
        self.prev, self.prev_t = self.role, self.t
        self.fade_len = FADE.get(role, FADE_DEFAULT)
        self.fade = self.fade_len
        self.role, self.t = role, 0.0

    def _random_fidget(self):
        self._rng = (self._rng * 1103515245 + 12345) & 0x7FFFFFFF
        return self.fidgets[self._rng % len(self.fidgets)]

    def want(self, ground, state, speed, jumped=True):
        """The role for this tick from Spyro's state (`spyro_motion.Spyro`): on the ground or not, its state name,
        the horizontal speed in cm/s and whether the time in the air began with a jump."""
        if not ground:
            air = {'GLIDING': 'glide', 'SLOW_GLIDING': 'glide_slow', 'HOVERING': 'hover', 'FLOPPING': 'fall',
                   'CHARGING': 'charge_jump'}.get(state)
            if air:
                return air
            if not jumped:
                return 'jump_loop'
            return 'jump_loop' if self.role == 'jump_loop' or (self.role == 'jump' and self.finished()) else 'jump'
        if state == 'CHARGING':
            return 'charge'
        if state == 'SKIDDING':
            return 'stop'
        if speed > 1.0:
            return 'run' if speed >= self.SLOW_WALK else 'slow_walk'
        if self._landed:
            return 'land'
        if self.role in ('run', 'slow_walk', 'charge'):
            return 'stop'
        if self.role in ('stop', 'land') or self.role.startswith(FIDGET_PREFIX):
            return 'idle' if self.finished() else self.role
        if self.fidgets and self.idle_time >= self.fidget_after:
            self.idle_time = 0.0
            return self._random_fidget()
        return 'idle'

    def tick(self, dt, ground, state, speed, vz=0.0, jumped=True, flop_landing=False):
        """Advance by `dt` with this tick's state; `flop_landing`: he has just landed from a flop (the landing
        clip plays when he lands from one standing still, as ABP_Spyro's isLandingFromAFlop)."""
        if ground and not self._ground:
            self._landed = flop_landing and speed <= 1.0 and state != 'CHARGING'
        role = self.want(ground, state, speed, jumped)
        if role == 'land':
            self._landed = False
        self.play(role)
        self._ground = ground
        self.t += dt
        if self.prev is not None:
            self.prev_t += dt
            self.fade -= dt
            if self.fade <= 0.0:
                self.prev = None
        if self.role == 'idle' and ground:
            self.idle_time += dt
        else:
            self.idle_time = 0.0

    def pose(self):
        cur = self.model.sample(self.role, self.t)
        if self.prev is None or self.fade_len <= 0.0:
            return cur
        old = self.model.sample(self.prev, self.prev_t)
        return blend_poses(old, cur, 1.0 - max(0.0, self.fade) / self.fade_len)


# ---------------------------------------------------------------------------
# Drawing (Play Test's POST_VIEW handler)
# ---------------------------------------------------------------------------

_SHADER = None
VERTEX_SOURCE = """
void main()
{
    v_uv = uv;
    v_col = col;
    gl_Position = mvp * vec4(pos, 1.0);
}
"""
# Spyro as Blowhard's Revenge draws him (read from Unreal): M_Mesh_Master_BunnsEdit is unlit and masked,
# its emissive the texture (sRGB, nearest) times the vertex colour times the vertex colour again, times the material's
# Brightness (Spyro_Mat: 3.5), desaturated by minus its Saturation (Spyro_Mat: 0). Unreal then runs UE4's filmic
# tonemapper (the default curve: slope 0.88, toe 0.55, shoulder 0.26, black clip 0, white clip 0.04, at exposure 1)
# before sRGB. Drawn as texture x colour x 2 without the curve he came out about 2.4 times as bright as in the game.
# The tonemapper is applied per channel here, without ACES' colour-space steps: the brightness matches, the tint of
# very saturated colours may differ a little.
FRAGMENT_SOURCE = """
vec3 to_linear(vec3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c)); }
vec3 to_display(vec3 c) { return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c)); }
vec3 filmic(vec3 x)
{
    const float slope = 0.88, toe = 0.55, shoulder = 0.26, black = 0.0, white = 0.04;
    float toe_scale = 1.0 + black - toe;
    float shoulder_scale = 1.0 + white - shoulder;
    float bt = (0.18 + black) / toe_scale - 1.0;
    float toe_match = log(0.18) / log(10.0) - 0.5 * log((1.0 + bt) / (1.0 - bt)) * (toe_scale / slope);
    float straight_match = (1.0 - toe) / slope - toe_match;
    float shoulder_match = shoulder / slope - straight_match;
    vec3 l = log(max(x, vec3(1e-10))) / log(10.0);
    vec3 straight = slope * (l + straight_match);
    vec3 toe_c = -black + (2.0 * toe_scale) / (1.0 + exp((-2.0 * slope / toe_scale) * (l - toe_match)));
    vec3 shoulder_c = (1.0 + white) - (2.0 * shoulder_scale) / (1.0 + exp((2.0 * slope / shoulder_scale) * (l - shoulder_match)));
    toe_c = mix(straight, toe_c, vec3(lessThan(l, vec3(toe_match))));
    shoulder_c = mix(straight, shoulder_c, vec3(greaterThan(l, vec3(shoulder_match))));
    vec3 blend = clamp((l - toe_match) / (shoulder_match - toe_match), 0.0, 1.0);
    blend = (shoulder_match < toe_match) ? vec3(1.0) - blend : blend;
    blend = (3.0 - 2.0 * blend) * blend * blend;
    return max(vec3(0.0), mix(toe_c, shoulder_c, blend));
}
void main()
{
    ivec2 size = textureSize(image, 0);
    ivec2 texel = clamp(ivec2(fract(v_uv) * vec2(size)), ivec2(0), size - 1);
    vec4 t = texelFetch(image, texel, 0);
    if (t.a < clip) {
        discard;
    }
    vec3 lit = to_linear(t.rgb) * v_col.rgb * v_col.rgb * brightness;
    float grey = dot(lit, vec3(0.3, 0.59, 0.11));
    lit = mix(lit, vec3(grey), -saturation);
    fragColor = vec4(to_display(clamp(filmic(lit * exposure), 0.0, 1.0)), 1.0);
}
"""
# Spyro_Mat's values, for a model loaded before the look was read from the export
UE_BRIGHTNESS, UE_SATURATION = 3.5, 0.0


def ue4_filmic(x, slope=0.88, toe=0.55, shoulder=0.26, black=0.0, white=0.04):
    """UE4's filmic tonemapper curve (TonemapCommon.ush FilmToneMap, per channel), linear in, linear out."""
    x = np.maximum(np.asarray(x, dtype=np.float64), 1e-10)
    toe_scale, shoulder_scale = 1 + black - toe, 1 + white - shoulder
    bt = (0.18 + black) / toe_scale - 1
    toe_match = np.log10(0.18) - 0.5 * np.log((1 + bt) / (1 - bt)) * (toe_scale / slope)
    straight_match = (1 - toe) / slope - toe_match
    shoulder_match = shoulder / slope - straight_match
    log_x = np.log10(x)
    straight = slope * (log_x + straight_match)
    toe_c = -black + (2 * toe_scale) / (1 + np.exp((-2 * slope / toe_scale) * (log_x - toe_match)))
    shoulder_c = (1 + white) - (2 * shoulder_scale) / (1 + np.exp((2 * slope / shoulder_scale) * (log_x - shoulder_match)))
    toe_c = np.where(log_x < toe_match, toe_c, straight)
    shoulder_c = np.where(log_x > shoulder_match, shoulder_c, straight)
    blend = np.clip((log_x - toe_match) / (shoulder_match - toe_match), 0, 1)
    if shoulder_match < toe_match:
        blend = 1 - blend
    blend = (3 - 2 * blend) * blend * blend
    return np.maximum(0, toe_c + (shoulder_c - toe_c) * blend)


def ue_look(texel_srgb, vertex_colour, brightness=UE_BRIGHTNESS, saturation=UE_SATURATION, exposure=1.0):
    """The colour Play Test draws for a texel (sRGB, 0-1) and vertex colour, as FRAGMENT_SOURCE does: what
    Blowhard's Revenge shows at exposure 1. Returns display (sRGB) values."""
    c = np.asarray(texel_srgb, dtype=np.float64)
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    v = np.asarray(vertex_colour, dtype=np.float64)
    lit = lin * v * v * brightness
    grey = (lit * np.array([0.3, 0.59, 0.11])).sum(axis=-1, keepdims=True)
    lit = lit + (grey - lit) * -saturation
    out = np.clip(ue4_filmic(lit * exposure), 0, 1)
    return np.where(out <= 0.0031308, out * 12.92, 1.055 * out ** (1 / 2.4) - 0.055)


def shader():
    global _SHADER
    if _SHADER is None:
        import gpu
        info = gpu.types.GPUShaderCreateInfo()
        info.vertex_in(0, 'VEC3', 'pos')
        info.vertex_in(1, 'VEC2', 'uv')
        info.vertex_in(2, 'VEC4', 'col')
        iface = gpu.types.GPUStageInterfaceInfo('ps1_spyro_model')
        iface.smooth('VEC2', 'v_uv')
        iface.smooth('VEC4', 'v_col')
        info.vertex_out(iface)
        info.push_constant('MAT4', 'mvp')
        info.push_constant('FLOAT', 'clip')
        info.push_constant('FLOAT', 'brightness')
        info.push_constant('FLOAT', 'saturation')
        info.push_constant('FLOAT', 'exposure')
        info.sampler(0, 'FLOAT_2D', 'image')
        info.fragment_out(0, 'VEC4', 'fragColor')
        info.vertex_source(VERTEX_SOURCE)
        info.fragment_source(FRAGMENT_SOURCE)
        _SHADER = gpu.shader.create_from_info(info)
    return _SHADER


class Drawer:
    """GPU textures for one model, made on first draw (a draw handler has the GPU context)."""

    def __init__(self, model, exposure=1.0):
        self.model = model
        self.textures = None
        self.exposure = exposure          # 1: as Blowhard's Revenge shows him; Play Test's Spyro Brightness

    def _make_textures(self):
        import gpu
        out = []
        for pixels in self.model.textures:
            h, w = pixels.shape[:2]
            buf = gpu.types.Buffer('FLOAT', w * h * 4, (pixels.astype(np.float32) / 255.0).ravel())
            out.append(gpu.types.GPUTexture((w, h), format='RGBA16F', data=buf))
        self.textures = out

    def draw(self, verts_world, mvp):
        """Draw the posed model; `verts_world` (V, 3) is already in world space. Depth-tested, so the level hides
        Spyro where it stands in front of him."""
        import gpu
        from gpu_extras.batch import batch_for_shader
        if self.textures is None:
            self._make_textures()
        m = self.model
        sh = shader()
        corners = np.ascontiguousarray(verts_world[m.corner_vert], dtype=np.float32)
        gpu.state.depth_test_set('LESS_EQUAL')
        gpu.state.depth_mask_set(True)
        gpu.state.blend_set('NONE')
        try:
            sh.bind()
            sh.uniform_float('mvp', mvp)
            sh.uniform_float('exposure', float(self.exposure))
            for ti, tex in enumerate(self.textures):
                tris = np.nonzero(m.tri_texture == ti)[0]
                if not len(tris):
                    continue
                c = (tris[:, None] * 3 + np.arange(3)).ravel()
                tm = m.meta['textures'][ti]
                sh.uniform_float('clip', float(tm.get('clip', 0.3333)))
                sh.uniform_float('brightness', float(tm.get('brightness', UE_BRIGHTNESS)))
                sh.uniform_float('saturation', float(tm.get('saturation', UE_SATURATION)))
                sh.uniform_sampler('image', tex)
                batch_for_shader(sh, 'TRIS', {'pos': corners[c], 'uv': np.ascontiguousarray(m.uv[c]),
                                              'col': np.ascontiguousarray(m.colour[c])}).draw(sh)
        finally:
            gpu.state.depth_mask_set(False)
            gpu.state.depth_test_set('NONE')


def to_world(verts_cm, position, yaw, scale, tilt=None):
    """Play Test frame (cm) to world: scale to scene units, turn by `yaw`, tilt by the 3x3 `tilt` (the slope the
    game leans the mesh to, about the feet), move to `position` (the feet)."""
    c, s = math.cos(yaw), math.sin(yaw)
    v = verts_cm * scale
    out = np.empty_like(v)
    out[:, 0] = v[:, 0] * c - v[:, 1] * s
    out[:, 1] = v[:, 0] * s + v[:, 1] * c
    out[:, 2] = v[:, 2]
    if tilt is not None:
        out = out @ np.asarray(tilt, dtype=out.dtype).reshape(3, 3).T
    out += np.asarray(position[:3], dtype=out.dtype)
    return out


# ---------------------------------------------------------------------------
# Where the baked model lives, and loading it once
# ---------------------------------------------------------------------------

_LOADED = {}


def cache_dir(package=None, create=False):
    """The add-on's user folder (an extension's own; otherwise Blender's user config). Made only when `create`."""
    import bpy
    if package:
        try:
            return bpy.utils.extension_path_user(package, path='spyro_model', create=create)
        except (ValueError, AttributeError, RuntimeError, TypeError):
            pass
    path = os.path.join(bpy.utils.user_resource('CONFIG'), 'ps1_level_tools', 'spyro_model')
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def cache_path(package=None, create=False):
    return os.path.join(cache_dir(package, create), CACHE_NAME)


def load_cached(path):
    """The Model in `path`, read once per file version; None when there is none. Raises on a broken file."""
    if not path or not os.path.isfile(path):
        return None
    key = (path, os.path.getmtime(path))
    if key not in _LOADED:
        _LOADED.clear()
        _LOADED[key] = Model(path)
    return _LOADED[key]


def forget():
    _LOADED.clear()


def summary(path):
    """One line about the baked model in `path` (for the sidebar), or None."""
    try:
        m = load_cached(path)
    except Exception as exc:                # a broken or older file: say so, Play Test falls back to the capsule
        return f'Spyro model unreadable ({exc})'
    if m is None:
        return None
    return f"{m.name}: {len(m.tri_texture)} triangles, {len(m.clips)} animations"


# ---------------------------------------------------------------------------
# The bake (runs in a background Blender, or in a throwaway test session)
# ---------------------------------------------------------------------------

def _mirror_ue_poses(poses):
    """Unreal bone-local transforms to FBX space: t.y, q.x and q.z change sign."""
    out = np.array(poses, dtype=np.float64)
    out[..., 1] *= -1.0
    out[..., 3] *= -1.0
    out[..., 5] *= -1.0
    return out


def _decompose(m):
    t = m[:3, 3]
    sx, sy, sz = (np.linalg.norm(m[:3, i]) for i in range(3))
    r = m[:3, :3] / np.array([sx, sy, sz])
    # rotation matrix to quaternion (x, y, z, w)
    tr = r[0, 0] + r[1, 1] + r[2, 2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        q = [(r[2, 1] - r[1, 2]) / s, (r[0, 2] - r[2, 0]) / s, (r[1, 0] - r[0, 1]) / s, 0.25 * s]
    elif r[0, 0] > r[1, 1] and r[0, 0] > r[2, 2]:
        s = math.sqrt(1.0 + r[0, 0] - r[1, 1] - r[2, 2]) * 2
        q = [0.25 * s, (r[0, 1] + r[1, 0]) / s, (r[0, 2] + r[2, 0]) / s, (r[2, 1] - r[1, 2]) / s]
    elif r[1, 1] > r[2, 2]:
        s = math.sqrt(1.0 + r[1, 1] - r[0, 0] - r[2, 2]) * 2
        q = [(r[0, 1] + r[1, 0]) / s, 0.25 * s, (r[1, 2] + r[2, 1]) / s, (r[0, 2] - r[2, 0]) / s]
    else:
        s = math.sqrt(1.0 + r[2, 2] - r[0, 0] - r[1, 1]) * 2
        q = [(r[0, 2] + r[2, 0]) / s, (r[1, 2] + r[2, 1]) / s, 0.25 * s, (r[1, 0] - r[0, 1]) / s]
    return np.array([t[0], t[1], t[2], q[0], q[1], q[2], q[3], sx, sy, sz])


def _image_pixels(path):
    """(H, W, 4) uint8, bottom row first (OpenGL's order, as UVs read it)."""
    import bpy
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        return np.clip(np.round(px.reshape(h, w, 4) * 255.0), 0, 255).astype(np.uint8)
    finally:
        bpy.data.images.remove(img)


def bake(json_path, out_path, log=print):
    """Bake an Unreal export (character_model.json beside its FBX and textures) into `out_path` (.npz).
    Imports the FBX into the current Blender session: run it in a background Blender or a throwaway file."""
    import bpy
    with open(json_path, encoding='utf-8') as f:
        pack = json.load(f)
    root = os.path.dirname(os.path.abspath(json_path))
    mesh_info = pack.get('mesh') or {}
    fbx = os.path.join(root, mesh_info.get('file', ''))
    if not os.path.isfile(fbx):
        raise FileNotFoundError(f"no mesh FBX beside {os.path.basename(json_path)} ({mesh_info.get('file')})")
    if not pack.get('animations'):
        raise ValueError(f"{os.path.basename(json_path)} has no animations")
    if not hasattr(bpy.ops.import_scene, 'fbx'):
        import addon_utils
        addon_utils.enable('io_scene_fbx', default_set=True)
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=fbx)
    new = [o for o in bpy.data.objects if o not in before]
    arms = [o for o in new if o.type == 'ARMATURE']
    meshes = [o for o in new if o.type == 'MESH']
    if not arms or not meshes:
        raise ValueError(f'{os.path.basename(fbx)} has no armature and skinned mesh')
    arm = arms[0]
    mesh_ob = max(meshes, key=lambda o: len(o.data.vertices))
    me = mesh_ob.data

    # bones: the pack's order (Unreal's reference skeleton), then any bone the FBX has and the animations do not.
    # Unreal's root bone (Armature_Skeletal for Spyro) is the FBX's root node, which Blender makes the armature
    # object itself: it stays as bone 0 with an identity bind, and the armature's top bones hang from it.
    names = list(pack.get('bones') or [])
    known = {b.name for b in arm.data.bones}
    root_bone = names[0] if names and names[0] not in known else None
    for b in arm.data.bones:
        if b.name not in names:
            names.append(b.name)
    keep = [n for n in names if n in known or n == root_bone]
    index = {n: i for i, n in enumerate(keep)}
    bind = np.zeros((len(keep), 4, 4))
    parents = np.full(len(keep), -1, dtype=np.int64)
    for i, n in enumerate(keep):
        if n in known:
            bone = arm.data.bones[n]
            bind[i] = np.array(bone.matrix_local)
            if bone.parent is not None:
                parents[i] = index[bone.parent.name]
            elif root_bone is not None:
                parents[i] = index[root_bone]
        else:
            bind[i] = np.eye(4)
    # parents before children, as the posing loop needs
    order, placed = [], set()
    while len(order) < len(keep):
        moved = False
        for i in range(len(keep)):
            if i not in placed and (parents[i] < 0 or parents[i] in placed):
                order.append(i)
                placed.add(i)
                moved = True
        if not moved:
            raise ValueError('the skeleton has a loop in its parents')
    keep = [keep[i] for i in order]
    remap = {old: new_i for new_i, old in enumerate(order)}
    bind = bind[order]
    parents = np.array([remap[parents[i]] if parents[i] >= 0 else -1 for i in order], dtype=np.int64)
    index = {n: i for i, n in enumerate(keep)}
    rest_local = np.zeros((len(keep), 10))
    for i in range(len(keep)):
        p = parents[i]
        rest_local[i] = _decompose(np.linalg.inv(bind[p]) @ bind[i] if p >= 0 else bind[i])

    # mesh in armature (FBX) space, one corner per triangle corner
    to_arm = np.array(arm.matrix_world.inverted() @ mesh_ob.matrix_world)
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get('co', co)
    co = co.reshape(-1, 3) @ to_arm[:3, :3].T + to_arm[:3, 3]
    me.calc_loop_triangles()
    tri_loops = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
    me.loop_triangles.foreach_get('loops', tri_loops)
    tri_mat = np.empty(len(me.loop_triangles), dtype=np.int64)
    me.loop_triangles.foreach_get('material_index', tri_mat)
    loop_vert = np.empty(len(me.loops), dtype=np.int64)
    me.loops.foreach_get('vertex_index', loop_vert)
    corner_vert = loop_vert[tri_loops]
    uv = np.zeros((len(me.loops), 2), dtype=np.float32)
    if me.uv_layers:
        layer = me.uv_layers[0]
        flat = np.empty(len(me.loops) * 2, dtype=np.float32)
        layer.data.foreach_get('uv', flat)
        uv = flat.reshape(-1, 2)
    colour = np.full((len(me.loops), 4), 0.5, dtype=np.float32)
    colour[:, 3] = 1.0
    attrs = [a for a in me.color_attributes]
    if attrs:
        a = me.color_attributes.active_color or attrs[0]
        n = len(a.data)
        flat = np.empty(n * 4, dtype=np.float32)
        a.data.foreach_get('color_srgb' if a.data_type == 'BYTE_COLOR' else 'color', flat)
        flat = flat.reshape(-1, 4)
        colour = flat if a.domain == 'CORNER' else flat[loop_vert]
    uv, colour = uv[tri_loops], colour[tri_loops]

    # skin weights: up to four bones a vertex, normalised
    group_bone = {g.index: index.get(g.name, -1) for g in mesh_ob.vertex_groups}
    w_index = np.zeros((len(me.vertices), 4), dtype=np.int64)
    w_value = np.zeros((len(me.vertices), 4))
    unweighted = 0
    for v in me.vertices:
        pairs = sorted(((g.weight, group_bone.get(g.group, -1)) for g in v.groups
                        if group_bone.get(g.group, -1) >= 0 and g.weight > 0.0), reverse=True)[:4]
        total = sum(w for w, _b in pairs)
        if total <= 0.0:
            unweighted += 1
            w_index[v.index, 0] = 0
            w_value[v.index, 0] = 1.0
            continue
        for k, (w, b) in enumerate(pairs):
            w_index[v.index, k] = b
            w_value[v.index, k] = w / total

    # clips
    pack_bones = list(pack.get('bones') or [])
    clips, clip_meta = {}, {}
    for role, anim in pack['animations'].items():
        poses = anim.get('poses')
        if not poses:
            continue
        ue = _mirror_ue_poses(poses)
        full = np.repeat(rest_local[None], len(ue), axis=0)
        for j, n in enumerate(pack_bones):
            if n in index and j < ue.shape[1]:
                full[:, index[n]] = ue[:, j]
        frames, length = len(full), float(anim.get('length', 0.0))
        clips[role] = full.astype(np.float32)
        clip_meta[role] = {'frames': frames, 'length': length,
                           'fps': (frames - 1) / length if length > 0 and frames > 1 else 25.0,
                           'rate': float(anim.get('rate_scale', 1.0) or 1.0),
                           'loop': role in LOOPS, 'sequence': anim.get('sequence', '')}

    # textures: one per distinct (texture, alpha clip) among the material slots
    textures, tex_meta, slot_texture, made = [], [], [], {}
    by_name = {(m.get('material') or '').split('.')[-1]: m for m in pack.get('materials', [])}
    tex_files = pack.get('textures', {})
    for slot in me.materials:
        name = slot.name if slot else ''
        if name not in by_name and len(name) > 4 and name[-4] == '.' and name[-3:].isdigit():
            name = name[:-4]                    # Blender's .001 when the name was taken
        entry = by_name.get(name, {})
        tex = next((t for t in (entry.get('textures') or {}).values() if t in tex_files), None)
        if tex is None and len(tex_files) == 1:
            tex = next(iter(tex_files))
        masked = entry.get('blend_mode', 'BLEND_MASKED') == 'BLEND_MASKED'
        key = (tex, round(float(entry.get('opacity_mask_clip', 0.3333)), 4) if masked else 0.0)
        if key not in made:
            path = os.path.join(root, tex_files[tex]['file']) if tex else None
            textures.append(_image_pixels(path) if path and os.path.isfile(path)
                            else np.full((1, 1, 4), 255, dtype=np.uint8))
            scalars = entry.get('scalars') or {}
            tex_meta.append({'name': tex or 'white', 'clip': key[1],
                             'brightness': float(scalars.get('Brightness', 2.0)),       # the base material's 2.0
                             'saturation': float(scalars.get('Saturation', 0.2))})      # and its 0.2
            made[key] = len(textures) - 1
        slot_texture.append(made[key])
    if not slot_texture:
        textures.append(np.full((1, 1, 4), 255, dtype=np.uint8))
        tex_meta.append({'name': 'white', 'clip': 0.0})
        slot_texture = [0]
    tri_texture = np.array([slot_texture[min(i, len(slot_texture) - 1)] for i in tri_mat], dtype=np.int64)

    cap = pack.get('capsule') or {'radius': 48.0, 'half_height': 48.0}
    model = model_matrix(pack.get('mesh_component') or {}, cap['half_height'])
    meta = {'format': FORMAT, 'name': mesh_info.get('name', 'model'), 'character': pack.get('character', ''),
            'source': os.path.abspath(json_path), 'capsule': cap, 'bones': keep, 'clips': clip_meta,
            'textures': tex_meta, 'unweighted': unweighted, 'movement': pack.get('movement', {})}
    arrays = {'meta': np.array(json.dumps(meta)), 'positions': co.astype(np.float32),
              'corner_vert': corner_vert.astype(np.int32), 'uv': uv.astype(np.float32),
              'colour': colour.astype(np.float32), 'tri_texture': tri_texture.astype(np.int16),
              'weight_index': w_index.astype(np.int16), 'weight_value': w_value.astype(np.float32),
              'bind_inv': np.linalg.inv(bind).astype(np.float32), 'parents': parents.astype(np.int16),
              'model': model.astype(np.float32)}
    for role, clip in clips.items():
        arrays['clip_' + role] = clip
    for i, px in enumerate(textures):
        arrays[f'texture_{i}'] = px
    tmp = out_path + '.part.npz'
    np.savez_compressed(tmp, **arrays)
    os.replace(tmp, out_path)
    log(f"baked {meta['name']}: {len(tri_texture)} triangles, {len(keep)} bones, {len(clips)} animations "
        f"-> {out_path}")
    return meta


def main(argv):
    args = argv[argv.index('--') + 1:] if '--' in argv else argv[1:]
    if len(args) != 2:
        print('usage: blender -b --factory-startup --python spyro_model.py -- character_model.json out.npz')
        return 2
    try:
        bake(args[0], args[1])
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(f'PS1_BAKE_FAILED: {exc}')
        return 1
    print('PS1_BAKE_OK')
    return 0


if __name__ == '__main__':
    code = main(sys.argv)
    sys.stdout.flush()
    os._exit(code)
