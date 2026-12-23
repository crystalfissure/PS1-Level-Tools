# SPDX-License-Identifier: GPL-3.0-or-later
"""Setpieces: adjustable look-alikes of the small pieces Spyro levels are dressed with.

Each one started from a measured Spyro 1 Artisans piece (ArtisansSetpieces.blend) and was then
rebuilt as a recipe with settings, so the look can be kept while the size, sides, heights and
extras change. The 1.5 Workshop recipes (ring piece, stone cluster, garden border,
shoulder tower) are ported here with more controls; the peak and jetty are new.

  Platform        small octagon platform, hex plinth, glide ledge (platform + towers): Live Revolve Profiles (live)
  Shoulder Tower  the Artisans courtyard post: flared foot, tapered shaft, shoulder, inset cap (live)
  Stone Cluster   the Artisans stepping-stone group (four hex stones, 0.8/0.5/0.3/1.0 heights)
  Ruined Pillar   a column with a broken top and fallen drums, seeded (ruined_pillar.py)
  (Flared Bridge   not built: Add Live Bridge's Artisans Start Bridge preset has its measured values)
  Peak            a lathed mountain (Colossus-style), or a row of them along a curve: Live Revolve Profiles (live)
  Jetty           a Live Bridge set up as a jetty: deck, piles beside it, an entry ramp (live)

Everything is in tiles, one quad per tile where there is a choice, faces carry 'ps1_part'
names (so a tile tool can select by part) and whole-tile UVs the right way up, like the Towers.
"""
import math
import random

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import contract, kits


def core():
    return kits.core()


kits.PART_ROLE.update({
    'apron': 'grass', 'lawn': 'grass', 'lawn_top': 'grass', 'deck': 'paving', 'kerb': 'rock',
    'kerb_top': 'paving', 'skirt': 'rock', 'underside': 'exterior', 'pad': 'paving', 'post': 'rock',
    'post_top': 'paving', 'shoulder': 'rock', 'cap': 'paving', 'cap_slope': 'rock', 'spire': 'exterior',
    'peak_skirt': 'rock', 'peak': 'rock', 'peak_top': 'grass', 'crater': 'rock', 'wedge': 'paving',
    'wedge_side': 'rock', 'arch': 'rock', 'arch_under': 'rock', 'arch_top': 'paving', 'stone': 'rock',
    'stone_top': 'paving',
    # Ruined Pillar (ruined_pillar.py): stone sides and broken faces Rock, the plinth's step and whole drum ends Paving
    'ruin_plinth': 'rock', 'ruin_step': 'paving', 'ruin_torus': 'rock', 'ruin_shaft': 'rock', 'ruin_capital': 'rock',
    'ruin_abacus': 'rock', 'ruin_break': 'rock', 'ruin_drum': 'rock', 'ruin_end': 'paving',
})


# ---------------------------------------------------------------------------
# Geometry in tiles

class G(kits._Geo):
    """kits._Geo plus single faces, caps and offsets."""

    def face(self, ids, part):
        self.faces.append(tuple(ids))
        self.parts.append(part)

    def cap(self, ring, style, part):
        n = len(ring)
        if style == 'NGON' or n == 4:
            self.face(ring, part)
        elif style == 'QUADS' and n == 6:            # Artisans hex: two quads, no centre point
            self.face(ring[:4], part)
            self.face([ring[0], ring[3], ring[4], ring[5]], part)
        elif style == 'QUADS' and n % 2 == 0:        # 1.5 octagon cap: n/2 quads round a centre
            c = self._centre(ring)
            for j in range(0, n, 2):
                self.face([ring[j], ring[j + 1], ring[(j + 2) % n], c], part)
        else:
            c = self._centre(ring)
            for j in range(n):
                self.face([ring[j], ring[(j + 1) % n], c], part)

    def _centre(self, ring):
        n = len(ring)
        co = tuple(sum(self.verts[i][a] for i in ring) / n for a in range(3))
        self.verts.append(co)
        return len(self.verts) - 1

    def add(self, other, dx=0.0, dy=0.0, dz=0.0, rot=0.0):
        base = len(self.verts)
        c, s = math.cos(rot), math.sin(rot)
        for x, y, z in other.verts:
            self.verts.append((dx + c * x - s * y, dy + s * x + c * y, dz + z))
        self.faces.extend(tuple(i + base for i in f) for f in other.faces)
        self.parts.extend(other.parts)

    def scaled(self, k, rot=0.0):
        c, s = math.cos(rot), math.sin(rot)
        return [((c * x - s * y) * k, (s * x + c * y) * k, z * k) for x, y, z in self.verts]


def ring_pts(n, r, z, phase=0.0, cx=0.0, cy=0.0, jit=None):
    return [(cx + r * (jit[i] if jit else 1.0) * math.cos(phase + math.tau * i / n),
             cy + r * (jit[i] if jit else 1.0) * math.sin(phase + math.tau * i / n), z) for i in range(n)]


def _rows(h, course):
    return max(1, math.ceil(h / max(course, 1e-6) - 1e-6))


def lathe(g, anchors, sides, phase, course, part_of):
    """Stack of rings through (radius, z, part) anchors; each run split into courses."""
    rings = [g.ring(ring_pts(sides, anchors[0][0], anchors[0][1], phase))]
    for (r0, z0, _), (r1, z1, part) in zip(anchors, anchors[1:]):
        n = _rows(abs(z1 - z0), course) if abs(z1 - z0) > 1e-6 else 1
        for k in range(1, n + 1):
            f = k / n
            nxt = g.ring(ring_pts(sides, r0 + (r1 - r0) * f, z0 + (z1 - z0) * f, phase))
            g.band(rings[-1], nxt, lambda i, part=part: part_of(part, i))
            rings.append(nxt)
    return rings


def platform_geo(sides=8, radius=1.0, height=0.38, taper=0.25, course=1.0, apron='NONE', apron_width=0.0,
                 cap='FAN', tiers=0, tier_height=0.25, tier_inset=0.5, grass_top=False):
    """One lathed stone for the Stone Cluster: sloped coursed sides, optional tiers, a cap. (The Platform and the
    Shoulder Tower are Live Revolve Profiles ; `apron` is not built.)"""
    g = G()
    phase = math.pi / sides
    top_r = radius * (1 - taper)
    rings = lathe(g, [(radius, 0.0, ''), (top_r, height, 'wall')], sides, phase, course,
                  lambda part, i: part)
    cur, r, z = rings[-1], top_r, height
    for k in range(tiers):
        r_in = r - tier_inset
        if r_in < 0.1:
            break                               # no room for another tier: stop, don't stack flat rings
        inner = g.ring(ring_pts(sides, r_in, z, phase))
        g.band(cur, inner, lambda i: 'lawn' if grass_top else 'tier_top')
        z += tier_height
        up = g.ring(ring_pts(sides, r_in, z, phase))
        g.band(inner, up, lambda i: 'tier_riser')
        cur, r = up, r_in
    g.cap(cur, cap, 'lawn_top' if grass_top else 'top')
    return g, z, r


# ---------------------------------------------------------------------------
# Shared operator plumbing

def _apply_preset(op, presets):
    if op.preset != 'CUSTOM':
        for k, v in presets[op.preset].items():
            setattr(op, k, v)
        op.preset = 'CUSTOM'


def _preset_items(presets, labels):
    return [('CUSTOM', "Custom", "Use the values below")] + [(k, labels[k][0], labels[k][1]) for k in presets]


def _emit(op, context, name, g, prev, rot=0.0, source=None, footprint=None, light=(0.62, 1.0)):
    """Mesh from G (tiles) at the cursor (or where the previous output stood, or on a source curve)."""
    api = core()
    t = api.tile_size(context)
    me, names, roles = kits.part_mesh(name, g.scaled(t, rot), g.faces, g.parts)
    ob = api._new_generated_object(context, source, name, me, hide_source=False)
    if prev is not None and source is None:
        ob.matrix_world = prev.matrix_world.copy()
    fp = None
    if footprint:
        c, s = math.cos(rot), math.sin(rot)
        fp = [((c * x - s * y) * t, (s * x + c * y) * t) for x, y in footprint]
    kits._finish_part_object(context, op, ob, me, names, roles, prev,
                             kits._height_light(me, *light) if getattr(op, 'shade', True) else None, fp)
    if source is not None:
        contract.stamp(context, ob, op, [source], roles=roles, previous=None)
        api._activate(context, ob)
    return ob, me, names


def _curve_source(op, context, prev):
    """The curve this run follows: the recorded one on Rebuild, else the active curve if asked."""
    if prev is not None:
        srcs = contract.recorded_sources(prev)
        cu = srcs[0] if srcs else None
        if cu is not None:
            contract.reveal([cu])
        return cu
    ob = context.active_object
    if getattr(op, 'along_curve', False) and ob is not None and ob.type == 'CURVE':
        return ob
    return None


# ---------------------------------------------------------------------------
# Live revolved pieces: Platform and Shoulder Tower (and Add Pedestal, in kits.py). Before, these built
# fixed lathed meshes; the glide ledge's towers stood through its lawn, many-sided tops and the square apron were
# n-gons, and tall feet or shoulders folded the shell (54 of 105 platform and 45 of 93 tower settings failed Check
# Level Mesh in a seeded sweep). Each is now a Live Revolve Profile: the same measured profile, one strip per course,
# Tab edits it, and Sides, Rotation and the roles are on the modifier. Pieces made before are plain meshes and stay as
# they are; Rebuild or Adjust Settings on one makes the live piece in its place (the old mesh is hidden, not deleted).

GAP = 1.0 / 16.0            # the narrowest ring step: well clear of Check Level Mesh's 0.02 tile


def clean_profile(pts, sides):
    """A profile [(radius, height)] in tiles made safe to revolve: heights never go down, every ring (but a last one
    on the axis) wide enough that its edges are at least 0.05 tile, a point closer than 1/16 tile to the one before
    it dropped, and a level run never folding back over the one before it, so the shell cannot cross itself."""
    r_min = max(2 * GAP, 0.025 / math.sin(math.pi / max(sides, 3)))
    out = []
    for i, (r, z) in enumerate(pts):
        last = i == len(pts) - 1
        r = 0.0 if last and r < 1e-6 else max(r, r_min)
        if out:
            z = max(z, out[-1][1])
            if math.dist((r, z), out[-1]) < GAP:
                if not last or len(out) < 2:
                    continue
                out.pop()                       # the last point (the axis, the top) wins over a crowding one
            if len(out) >= 2 and abs(z - out[-1][1]) < 1e-9 and abs(out[-1][1] - out[-2][1]) < 1e-9 \
                    and (r - out[-1][0]) * (out[-1][0] - out[-2][0]) < 0:
                continue                        # a level run turning back on the one before it
        out.append((r, z))
    return out


def coursed(anchors, course):
    """Each run between (radius, height) anchors split into rows at most `course` tall, as the lathe did."""
    out = [anchors[0]]
    for (r0, z0), (r1, z1) in zip(anchors, anchors[1:]):
        n = _rows(abs(z1 - z0), course) if abs(z1 - z0) > 1e-6 else 1
        out += [(r0 + (r1 - r0) * k / n, z0 + (z1 - z0) * k / n) for k in range(1, n + 1)]
    return out


def live_shell(context, label, prof, sides, rotation, top_role, side_role, centre_role=None, matrix=None):
    """A Live Revolve Profile with these roles, seated by its base (a shoulder or roof overhang cuts no ground)."""
    from . import live_revolve
    roles = contract.ROLES
    values = {'Sides': sides, 'Rotation (degrees)': math.fmod(rotation, 360.0), 'Top Role': roles.index(top_role),
              'Side Role': roles.index(side_role), 'Centre Role': roles.index(centre_role) if centre_role else -1}
    ob = live_revolve.add_shell(context, label, prof, values,
                                matrix=matrix if matrix is not None else core()._cursor_matrix(context))
    ob.ps1_seat_base = True
    return ob


def platform_profile(sides=8, radius=1.0, height=0.38, taper=0.25, course=1.0, apron='NONE', apron_width=0.0,
                     tiers=0, tier_height=0.25, tier_inset=0.5):
    """The platform's profile in tiles, its top height and its top radius: sloped coursed sides, a ring apron at the
    foot, shallow tiers stepping in (a tier with no room left is not built), then the top to the axis."""
    top_r = radius * (1 - taper)
    pts = coursed([(radius, 0.0), (top_r, height)], course)
    if apron == 'RING' and apron_width > 0:
        pts.insert(0, (radius + apron_width / math.cos(math.pi / sides), 0.0))
    r, z = top_r, height
    for _k in range(tiers):
        r_in = r - tier_inset
        if r_in < 0.1:
            break
        pts += [(r_in, z), (r_in, z + tier_height)]
        z += tier_height
        r = r_in
    prof = clean_profile(pts + [(0.0, z)], sides)
    return prof, prof[-1][1], prof[-2][0]


def shoulder_tower_profile(sides=6, radius=0.95, height=2.85, flare=0.3, foot=0.6, taper=0.1, shoulder=0.18,
                           shoulder_height=0.5, cap_height=0.37, cap_ratio=0.74, top='FLAT', spire=1.5, course=1.0):
    """The Artisans courtyard post's profile in tiles: flared foot, tapered coursed shaft, shoulder band, inset cap,
    then a flat top, a spire or nothing (open)."""
    shaft_top = max(foot + 0.1, height - shoulder_height - cap_height)
    r_top = radius * (1 - taper)
    pts = coursed([(radius * (1 + flare), 0.0), (radius, foot), (r_top, shaft_top),
                   (r_top * (1 + shoulder), shaft_top + shoulder_height), (radius * cap_ratio, height)], course)
    top_z = max(z for _r, z in pts)
    if top == 'POINT' and spire > 0:
        pts.append((0.0, top_z + spire))
    elif top != 'NONE':
        pts.append((0.0, top_z))
    return clean_profile(pts, sides)


def glide_tower_profile(radius, height):
    """A glide ledge's tower: the shoulder tower the static platform stood on its lawn, scaled to its height."""
    k = min(1.0, height / 2)
    return shoulder_tower_profile(6, radius, height, flare=0.25, foot=min(0.4, 0.3 * height),
                                  shoulder_height=0.3 * k, cap_height=0.25 * k)


# ---------------------------------------------------------------------------
# Platform

PLATFORM_PRESETS = {
    'ARTISANS_OCTAGON': dict(sides=8, radius=1.0, height=0.38, taper=0.25, apron='NONE', apron_width=0.0,
                             tiers=0, grass_top=False, towers=0),
    'HEX_PLINTH': dict(sides=6, radius=0.6, height=1.0, taper=0.17, apron='NONE', tiers=0,
                       grass_top=False, towers=0),
    'GLIDE_LEDGE': dict(sides=8, radius=2.3, height=1.0, taper=0.08, apron='NONE', tiers=1,
                        tier_height=0.25, tier_inset=0.6, grass_top=True, towers=2, tower_radius=0.55,
                        tower_height=1.6, tower_angle=20.0, tower_spread=110.0),
    'STEPPED_DAIS': dict(sides=8, radius=2.5, height=0.5, taper=0.0, apron='RING', apron_width=0.5,
                         tiers=2, tier_height=0.5, tier_inset=0.75, grass_top=False, towers=0),
}
PLATFORM_LABELS = {
    'ARTISANS_OCTAGON': ("Artisans octagon", "2x2 tiles, 3/8 tile high, sloped sides"),
    'HEX_PLINTH': ("Hex plinth", "One hex stone: 1 tile high"),
    'GLIDE_LEDGE': ("Glide ledge", "Wide octagon with a lawn tier and two shoulder towers on it (Artisans)"),
    'STEPPED_DAIS': ("Stepped dais", "Three shallow octagon tiers on a ring apron"),
}


class PS1_OT_platform_add(bpy.types.Operator):
    """Add a live polygon platform at the 3D cursor (a Live Revolve Profile): sloped coursed sides, optional tiers,
a ring apron to meet the ground, and up to six shoulder towers on top (the glide ledge), each its own live piece
parented to the platform. Tab edits the profile; Sides, Rotation and the roles are on the Revolve Profile modifier"""
    bl_idname = "ps1.platform_add"
    bl_label = "Add Platform"
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name="Preset", items=_preset_items(PLATFORM_PRESETS, PLATFORM_LABELS),
                         default='ARTISANS_OCTAGON')
    sides: IntProperty(name="Sides", default=8, min=3, max=32,
                       description='Sides of the polygon; they stay editable on the Revolve Profile modifier')
    radius: FloatProperty(name="Radius (tiles)", default=1.0, min=0.1, max=100.0, description="Centre to corner, at the base")
    height: FloatProperty(name="Height (tiles)", default=0.38, min=0.0, max=100.0,
                          description='Height of the sloped sides, from the ground to the top; tiers stand on top of '
                                      'it')
    taper: FloatProperty(name="Taper", default=0.25, min=0.0, max=0.95,
                         description="How much narrower the top is (0 = straight sides)")
    course: FloatProperty(name="Course Height (tiles)", default=1.0, min=0.05, max=20.0,
                          description="Tall sides are split into rows this high")
    apron: EnumProperty(name="Apron", items=[('NONE', "None", "Open base"),
                                             ('RING', "Ring", "A flat ring round the base")], default='NONE')
    apron_width: FloatProperty(name="Apron Width (tiles)", default=0.0, min=0.0, max=20.0,
                               description='Apron Ring: how far the flat ring reaches out round the foot')
    grass_top: BoolProperty(name="Grass Top", default=False, description='Grass on the top instead of paving')
    tiers: IntProperty(name="Tiers", default=0, min=0, max=6,
                       description='Shallow steps on top, each stepping in from the one below (a tier with no room '
                                   'left is not built). 0: a flat top')
    tier_height: FloatProperty(name="Tier Height (tiles)", default=0.25, min=0.0, max=10.0,
                               description='How high each tier steps up')
    tier_inset: FloatProperty(name="Tier Inset (tiles)", default=0.5, min=0.05, max=10.0,
                              description='How far each tier steps in from the edge of the one below')
    towers: IntProperty(name="Towers", default=0, min=0, max=6,
                        description='Shoulder towers standing on top (a glide ledge), each its own live piece '
                                    'parented to the platform. 0: none')
    tower_radius: FloatProperty(name="Tower Radius (tiles)", default=0.55, min=0.1, max=10.0,
                                description="Each tower's radius at the foot of its shaft")
    tower_height: FloatProperty(name="Tower Height (tiles)", default=1.6, min=0.2, max=50.0,
                                description="How tall each tower stands above the platform's top")
    tower_angle: FloatProperty(name="Tower Angle (degrees)", default=20.0, min=-720.0, max=720.0,
                               description='Where the first tower stands round the platform; Tower Spread is the '
                                           'angle to the next')
    tower_spread: FloatProperty(name="Tower Spread (degrees)", default=110.0, min=0.0, max=360.0,
                                description="Angle between neighbouring towers")
    rotation: FloatProperty(name="Rotation (degrees)", default=0.0, min=-720.0, max=720.0,
                            description='Turn the polygon so a corner or a flat side faces +X')
    rebuild: contract.rebuild_prop()

    def draw(self, context):
        lay = self.layout
        lay.prop(self, "preset")
        col = lay.column(align=True)
        for k in ("sides", "radius", "height", "taper", "course"):
            col.prop(self, k)
        col = lay.column(align=True)
        col.prop(self, "apron")
        if self.apron != 'NONE':
            col.prop(self, "apron_width")
        col = lay.column(align=True)
        col.prop(self, "grass_top")
        col.prop(self, "tiers")
        if self.tiers:
            col.prop(self, "tier_height")
            col.prop(self, "tier_inset")
        col = lay.column(align=True)
        col.prop(self, "towers")
        if self.towers:
            for k in ("tower_radius", "tower_height", "tower_angle", "tower_spread"):
                col.prop(self, k)
        lay.prop(self, "rotation")

    def execute(self, context):
        from mathutils import Matrix
        api = core()
        api._to_object_mode(context)
        _apply_preset(self, PLATFORM_PRESETS)
        prev = contract.previous_output(context, self)      # a platform mesh from before: the live one takes its place
        t = api.tile_size(context)
        prof, z, r = platform_profile(self.sides, self.radius, self.height, self.taper, self.course, self.apron,
                                      self.apron_width, self.tiers, self.tier_height, self.tier_inset)
        matrix = prev.matrix_world.copy() if prev is not None else api._cursor_matrix(context)
        ob = live_shell(context, 'Platform', prof, self.sides, 180.0 / self.sides + self.rotation,
                        'grass' if self.grass_top else 'paving', 'rock', matrix=matrix)
        ob['ps1_platform'] = True
        turn = Matrix.Rotation(math.radians(self.rotation), 4, 'Z')
        if self.towers:
            tp = glide_tower_profile(self.tower_radius, self.tower_height)
            for k in range(self.towers):
                a = math.radians(self.tower_angle + k * self.tower_spread)
                d = max(0.0, (r - self.tower_radius * 1.3) * math.cos(math.pi / self.sides))
                local = turn @ Matrix.Translation((d * t * math.cos(a), d * t * math.sin(a), z * t)) \
                    @ Matrix.Rotation(a, 4, 'Z')
                tw = live_shell(context, 'Platform Tower', tp, 6, 30.0, 'paving', 'rock', matrix=matrix @ local)
                tw.parent = ob
                tw.matrix_parent_inverse = matrix.inverted()
                tw['ps1_rides_parent'] = True        # stands on the platform: it cuts no ground of its own
        if prev is not None:
            contract.retire(prev)
        api._activate(context, ob)
        self.report({'INFO'}, f"{ob.name}: live platform, top at {z:.3g} tiles. Tab edits its profile; Sides, Rotation "
                              "and roles are on its Revolve Profile modifier")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Shoulder tower

TOWER_PRESETS = {
    'ARTISANS_POST': dict(sides=6, radius=0.95, height=2.85, flare=0.3, foot=0.6, taper=0.1, shoulder=0.18,
                          shoulder_height=0.5, cap_height=0.37, cap_ratio=0.74, top='FLAT'),
    'ARTISANS_SPIRE': dict(sides=6, radius=0.6, height=2.2, flare=0.25, foot=0.4, taper=0.1, shoulder=0.15,
                           shoulder_height=0.3, cap_height=0.25, cap_ratio=0.8, top='POINT', spire=1.6),
    'LOW_BOLLARD': dict(sides=8, radius=0.4, height=1.0, flare=0.2, foot=0.25, taper=0.05, shoulder=0.2,
                        shoulder_height=0.2, cap_height=0.15, cap_ratio=0.7, top='FLAT'),
}
TOWER_LABELS = {
    'ARTISANS_POST': ("Artisans courtyard post", "Hex, 3 tiles: flared foot, shoulder band, inset flat cap"),
    'ARTISANS_SPIRE': ("Artisans spire", "Thin hex post with a pointed top (hedge garden)"),
    'LOW_BOLLARD': ("Low bollard", "Knee-high octagon post for edges and gateways"),
}


class PS1_OT_shoulder_tower_add(bpy.types.Operator):
    """Add a live shoulder tower (Artisans courtyard post) at the 3D cursor, a Live Revolve Profile: a flared foot, a
tapered shaft split into courses, a projecting shoulder band and an inset cap - flat, pointed or open. Tab edits the
profile; Sides, Rotation and the roles are on the Revolve Profile modifier"""
    bl_idname = "ps1.shoulder_tower_add"
    bl_label = "Add Shoulder Tower"
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name="Preset", items=_preset_items(TOWER_PRESETS, TOWER_LABELS), default='ARTISANS_POST')
    sides: IntProperty(name="Sides", default=6, min=3, max=32,
                       description='Sides of the polygon; they stay editable on the Revolve Profile modifier')
    radius: FloatProperty(name="Radius (tiles)", default=0.95, min=0.05, max=50.0,
                          description="The shaft's radius where it leaves the flared foot, centre to corner; Foot "
                                      'Flare and Cap Width scale from it')
    height: FloatProperty(name="Height (tiles)", default=2.85, min=0.2, max=100.0,
                          description="From the ground to the top of the cap; a Point top's spire rises above it")
    flare: FloatProperty(name="Foot Flare", default=0.3, min=0.0, max=2.0, description="Foot radius = radius x (1 + flare)")
    foot: FloatProperty(name="Foot Height (tiles)", default=0.6, min=0.0, max=20.0,
                        description='Height of the flared foot at the base')
    taper: FloatProperty(name="Shaft Taper", default=0.1, min=-0.5, max=0.9,
                         description='How much narrower the shaft is at its top: 0.1 is a tenth')
    shoulder: FloatProperty(name="Shoulder", default=0.18, min=-0.5, max=2.0,
                            description="How far the shoulder band sticks out past the shaft top")
    shoulder_height: FloatProperty(name="Shoulder Height (tiles)", default=0.5, min=0.0, max=20.0,
                                   description='Height of the band that flares out at the top of the shaft')
    cap_height: FloatProperty(name="Cap Height (tiles)", default=0.37, min=0.0, max=20.0,
                              description='Height of the inset cap above the shoulder')
    cap_ratio: FloatProperty(name="Cap Width", default=0.74, min=0.05, max=2.0, description="Cap top radius / radius")
    top: EnumProperty(name="Top", items=[('FLAT', "Flat", "A flat top to the axis"),
                                         ('POINT', "Point", "A spire of triangles"),
                                         ('NONE', "Open", "No top")], default='FLAT')
    spire: FloatProperty(name="Spire Height (tiles)", default=1.5, min=0.0, max=50.0,
                         description='Top Point: how far the spire rises above the cap')
    course: FloatProperty(name="Course Height (tiles)", default=1.0, min=0.05, max=20.0,
                          description='Tall sides are split into rows this high')
    rebuild: contract.rebuild_prop()

    def execute(self, context):
        api = core()
        api._to_object_mode(context)
        _apply_preset(self, TOWER_PRESETS)
        prev = contract.previous_output(context, self)      # a tower mesh from before: the live one takes its place
        prof = shoulder_tower_profile(self.sides, self.radius, self.height, self.flare, self.foot, self.taper,
                                      self.shoulder, self.shoulder_height, self.cap_height, self.cap_ratio, self.top,
                                      self.spire, self.course)
        ob = live_shell(context, 'Shoulder Tower', prof, self.sides, 180.0 / self.sides, 'paving', 'rock',
                        'exterior' if self.top == 'POINT' and self.spire > 0 else None,
                        matrix=prev.matrix_world.copy() if prev is not None else None)
        ob['ps1_shoulder_tower'] = True
        if prev is not None:
            contract.retire(prev)
            api._activate(context, ob)
        self.report({'INFO'}, f"{ob.name}: live shoulder tower. Tab edits its profile; Sides, Rotation and roles are "
                              "on its Revolve Profile modifier")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Stone cluster

ARTISANS_STONES = [(-0.98, 0.36), (0.32, 1.12), (1.33, 0.0), (0.02, -0.72)]


def stone_limits(sides, radius, taper, height):
    """(sides, taper, height) a stone can be built with, clean: every edge round it at least 0.05 tile (Check Level
    Mesh counts a corner closer than 0.02 to another edge as a T-junction), its top too, and at least 1/16 tile tall.
    A small stone gets fewer sides, a sharp taper stops where the top would crowd."""
    need = 0.025                                # half the shortest edge allowed
    if radius < need / math.sin(math.pi / sides):
        sides = max(3, min(sides, int(math.pi / math.asin(min(1.0, need / radius)))))
    top_min = need / math.sin(math.pi / sides)
    taper = min(taper, max(0.0, 1.0 - top_min / radius))
    return sides, taper, max(height, 1.0 / 16.0)


class PS1_OT_stone_cluster_add(bpy.types.Operator):
    """Add a cluster of separate stone pillars at the 3D cursor (Artisans stepping-stone group):
each a tapered polygon with a quad top, heights following a rhythm you type. The stones never touch: in the
Artisans layout a Spread too small for the Stone Radius is opened up; Scatter builds the stones it finds room for
and says how many"""
    bl_idname = "ps1.stone_cluster_add"
    bl_label = "Add Stone Cluster"
    bl_options = {'REGISTER', 'UNDO'}

    layout_kind: EnumProperty(name="Layout", items=[
        ('ARTISANS', "Artisans", "The four measured Artisans positions, scaled by Spread"),
        ('ROW', "Row", "In a line along +Y"),
        ('RING', "Ring", "Round a circle"),
        ('SCATTER', "Scatter", "Random, no overlaps (Seed)")], default='ARTISANS')
    count: IntProperty(name="Stones", default=4, min=1, max=64, description="Ignored by the Artisans layout (4)")
    spread: FloatProperty(name="Spread (tiles)", default=1.0, min=0.1, max=50.0,
                          description="Artisans: scale of the layout. Row/Ring: the gap between neighbouring stones "
                                      "(their centres are Spread + 2 x Stone Radius apart). Scatter: area radius")
    height: FloatProperty(name="Height (tiles)", default=1.25, min=0.05, max=50.0, description="The tallest stone")
    rhythm: StringProperty(name="Height Rhythm", default="0.8, 0.5, 0.3, 1.0",
                           description="Heights as fractions of Height, repeated in order")
    sides: IntProperty(name="Sides", default=6, min=3, max=16,
                       description='Sides of each stone; a small stone gets fewer, so its edges stay long enough to '
                                   'build clean')
    radius: FloatProperty(name="Stone Radius (tiles)", default=0.6, min=0.05, max=20.0,
                          description="Each stone's radius at its foot, centre to corner")
    taper: FloatProperty(name="Taper", default=0.17, min=0.0, max=0.9,
                         description='How much narrower each stone is at its top (a sharp taper stops where the top '
                                     'would crowd)')
    cap: EnumProperty(name="Top", items=[('QUADS', "Quads", "Two quads on a hex (the Artisans stones), quads round "
                                                           "a centre point on other even sides, a fan on odd"),
                                         ('FAN', "Fan", "Triangles round a centre point")],
                      default='QUADS')
    course: FloatProperty(name="Course Height (tiles)", default=1.5, min=0.05, max=20.0,
                          description="Artisans stones are one row each; lower this for coursed stones")
    seed: IntProperty(name="Seed", default=0, min=0,
                      description='Scatter layout: another number gives the stones other places and turns')
    shade: BoolProperty(name="Tint Shading", default=True,
                        description="Give the stones a Tint layer at neutral, so their texture shows unchanged. "
                                    "Off: no Tint layer")
    rebuild: contract.rebuild_prop()

    def _centres(self):
        s = self.spread
        if self.layout_kind == 'ARTISANS':
            # the measured layout, scaled by Spread, opened up until no two stones are closer than a tenth of a tile
            closest = min(math.dist(a, b) for i, a in enumerate(ARTISANS_STONES) for b in ARTISANS_STONES[i + 1:])
            s = max(s, (2 * self.radius + 0.1) / closest)
            return [(x * s, y * s) for x, y in ARTISANS_STONES]
        n = self.count
        if self.layout_kind == 'ROW':
            return [(0.0, k * (s + 2 * self.radius)) for k in range(n)]
        if self.layout_kind == 'RING':
            gap = s + 2 * self.radius
            R = gap / (2 * math.sin(math.pi / n)) if n > 1 else 0.0
            return [(R * math.cos(math.tau * k / n), R * math.sin(math.tau * k / n)) for k in range(n)]
        rnd = random.Random(self.seed)
        out = []
        area = max(s, self.radius * 2)
        tries = 0
        while len(out) < n and tries < 4000:
            tries += 1
            a, d = rnd.random() * math.tau, area * math.sqrt(rnd.random())
            p = (d * math.cos(a), d * math.sin(a))
            if all(math.dist(p, q) >= 2.1 * self.radius for q in out):
                out.append(p)
        return out

    def execute(self, context):
        core()._to_object_mode(context)
        prev = contract.previous_output(context, self)
        fr = []
        for x in self.rhythm.replace(';', ',').split(','):
            try:
                fr.append(max(0.02, float(x)))
            except ValueError:
                pass
        fr = fr or [1.0]
        centres = self._centres()
        g = G()
        rnd = random.Random(self.seed)
        for k, (x, y) in enumerate(centres):
            sides, taper, h = stone_limits(self.sides, self.radius, self.taper, self.height * fr[k % len(fr)])
            st, _, _ = platform_geo(sides, self.radius, h, taper, self.course, 'NONE', 0.0, self.cap)
            st.parts = ['stone' if p == 'wall' else 'stone_top' for p in st.parts]
            g.add(st, x, y, 0.0, rnd.random() * math.tau / self.sides if self.layout_kind == 'SCATTER' else 0.0)
        ob, me, names = _emit(self, context, "StoneCluster", g, prev)
        said = f"Stone cluster: {len(centres)} stones, {len(me.polygons)} faces"
        if self.layout_kind == 'SCATTER' and len(centres) < self.count:
            # Scatter leaves out the stones it finds no room for clear of the others (within Spread of the centre, or
            # two Stone Radii if that is more): say how many and what gives them room
            said += (f"; {self.count - len(centres)} of {self.count} found no room within "
                     f"{max(self.spread, 2 * self.radius):g} tiles of the centre: raise Spread, lower Stone Radius "
                     "or try another Seed")
        self.report({'INFO'}, said)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Ruined pillar

class PS1_OT_ruined_pillar_add(bpy.types.Operator):
    """Add a ruined pillar at the 3D cursor: a column of 6 to 12 sides with a chipped, broken top, and drums (and its
capital) lying on their sides nearby. Seeded, so each one differs. Open underneath, its foot flat at the cursor, so
Join Into Ground welds it into a ground"""
    bl_idname = "ps1.ruined_pillar_add"
    bl_label = "Add Ruined Pillar"
    bl_options = {'REGISTER', 'UNDO'}

    sides: IntProperty(name="Sides", default=8, min=6, max=12,
                       description='Sides round the column and its fallen pieces (twice the corners with Fluting)')
    radius: FloatProperty(name="Radius (tiles)", default=0.55, min=0.3, max=4.0,
                          description="The shaft's radius, centre to corner")
    height: FloatProperty(name="Height (tiles)", default=3.5, min=1.0, max=16.0,
                          description="How tall the column stood before it broke (a base and a capital need a little "
                                      "room: a lower one is raised to fit them)")
    break_amount: FloatProperty(name="Break", default=0.5, min=0.0, max=1.0, subtype='FACTOR',
                                description="How much of the top is broken away: 0 only chips the top, 1 snaps the "
                                            "column off near its foot. With the Capital on top, how deep its top "
                                            "block is chipped")
    jaggedness: FloatProperty(name="Jaggedness", default=0.5, min=0.0, max=1.0, subtype='FACTOR',
                              description="0: a clean, tilted snap. 1: a ragged break with chipped corners. Fallen "
                                          "drums' broken ends follow it")
    seed: IntProperty(name="Seed", default=0, min=0,
                      description="Another number gives another break and other places for the fallen pieces")
    fluting: BoolProperty(name="Fluting", default=False,
                          description="Grooves down the shaft and the drums (twice the corners round)")
    base: BoolProperty(name="Base", default=True,
                       description="A wider plinth and a step at the foot of the column")
    capital: EnumProperty(name="Capital", items=[
        ('FALLEN', "Fallen", "The capital lies on its side near the column, broken off with a stub of the shaft"),
        ('TOP', "On Top", "The column stands whole with its capital; Break only chips the capital's top"),
        ('NONE', "None", "No capital: a plain broken shaft")], default='FALLEN')
    drums: IntProperty(name="Fallen Drums", default=2, min=0, max=3,
                       description="Drums of the shaft lying on their sides near the column (one end of the first "
                                   "snapped off). 0: none")
    scatter: FloatProperty(name="Scatter Radius (tiles)", default=3.0, min=0.5, max=30.0,
                           description="How far from the column's centre the fallen pieces lie. A radius too small "
                                       "for them is opened up: they never touch each other or the column")
    shade: BoolProperty(name="Tint Shading", default=True,
                        description="Give the pillar a Tint layer, darker low down. Off: no Tint layer")
    rebuild: contract.rebuild_prop()

    def draw(self, context):
        lay = self.layout
        col = lay.column(align=True)
        for k in ("sides", "radius", "height"):
            col.prop(self, k)
        col = lay.column(align=True)
        for k in ("break_amount", "jaggedness", "seed"):
            col.prop(self, k)
        col = lay.column(align=True)
        col.prop(self, "fluting")
        col.prop(self, "base")
        col.prop(self, "capital")
        col = lay.column(align=True)
        col.prop(self, "drums")
        if self.drums or self.capital == 'FALLEN':
            col.prop(self, "scatter")
        lay.prop(self, "shade")

    def execute(self, context):
        from . import ruined_pillar
        core()._to_object_mode(context)
        prev = contract.previous_output(context, self)
        g, notes = ruined_pillar.build(G, self.sides, self.radius, self.height, self.break_amount, self.jaggedness,
                                       self.seed, self.fluting, self.base, self.capital, self.drums, self.scatter)
        ob, me, names = _emit(self, context, "RuinedPillar", g, prev)
        ob['ps1_ruined_pillar'] = True
        said = [f"Ruined pillar: {notes['pieces']} fallen {'piece' if notes['pieces'] == 1 else 'pieces'}, "
                f"{len(me.polygons)} faces"]
        if notes['height'] > self.height + 1e-6:
            said.append(f"raised to {notes['height']:.2f} tiles to fit its base and capital")
        if notes['pieces'] and notes['scatter'] > self.scatter + 1e-6:
            said.append(f"Scatter Radius opened up to {notes['scatter']:.1f} tiles to fit the fallen pieces")
        self.report({'INFO'}, '; '.join(said) + ". Join Into Ground welds it into the ground under it")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Peak

PEAK_PRESETS = {
    'COLOSSUS': dict(sides=14, radius=4.0, height=8.0, skirt=4.5, skirt_taper=0.06, rings=2, top='CRATER',
                     top_ratio=0.18, crater_depth=0.3, irregular=0.12, lean=0.05, stretch=1.3, course=1.5),
    'SPIKE': dict(sides=10, radius=4.0, height=10.0, skirt=1.5, skirt_taper=0.0, rings=4, top='POINT',
                  top_ratio=0.25, irregular=0.18, lean=0.12, stretch=1.0, course=1.5),
    'MESA': dict(sides=9, radius=5.0, height=5.0, skirt=2.0, skirt_taper=0.05, rings=1, top='FLAT', irregular=0.12,
                 lean=0.0, top_ratio=0.7, stretch=1.2, course=1.5),
    'VOLCANO': dict(sides=12, radius=6.0, height=6.0, skirt=1.0, skirt_taper=0.0, rings=3, top='CRATER',
                    irregular=0.12, lean=0.05, top_ratio=0.45, crater_depth=1.5, stretch=1.0, course=1.5),
    'ROUNDED': dict(sides=10, radius=4.0, height=5.0, skirt=1.0, skirt_taper=0.0, rings=4, top='ROUND',
                    irregular=0.1, lean=0.08, top_ratio=0.25, stretch=1.1, course=1.5),
}
PEAK_LABELS = {
    'COLOSSUS': ("Colossus peak", "Tall coursed skirt under a low cone with a small dark top: the peaks round Colossus"),
    'SPIKE': ("Pointed peak", "Short skirt, tall pointed cone"),
    'MESA': ("Mesa", "Flat-topped butte"),
    'VOLCANO': ("Volcano", "Wide cone with a sunken crater"),
    'ROUNDED': ("Rounded hill", "Dome profile for gentle backdrop hills"),
}


def peak_profile(sides, radius, height, skirt, rings, top, top_ratio, crater_depth, irregular=0.0, course=1.5,
                 skirt_taper=0.0, stretch=1.0):
    """The peak's profile in tiles, (radius, height) bottom to top, for a Live Revolve Profile: a coursed, nearly
    vertical skirt (one ring per course), then `rings` bands up to a pointed, rounded, flat or crater top. A ring too
    small for its sides to stay apart (its edges under 0.05 tile with the Irregular columns pulled in and Stretch
    applied) or too close to
    the ring below it is left out, and a crater stays inside the peak, so the shell never crowds or folds."""
    gap = 1.0 / 16.0
    squeeze = min(stretch, 1.0 / math.sqrt(max(stretch, 1e-3)), 1.0)      # Stretch narrows one way across
    r_min = max(2 * gap, 0.025 / math.sin(math.pi / max(sides, 3)) / max(1.0 - irregular, 0.3) / squeeze)
    skirt = max(0.0, min(skirt, height * 0.5))
    R = max(radius, r_min * 1.5)
    r_sk = R * (1 - skirt_taper)
    pts = [(R, 0.0)]
    if skirt > 0:
        m = _rows(skirt, course)
        pts += [(R + (r_sk - R) * k / m, skirt * k / m) for k in range(1, m + 1)]
    rise = height - skirt
    n = max(1, rings)
    for k in range(1, n + 1):
        f = k / n
        if top in ('POINT', 'ROUND') and k == n:
            break
        if top == 'POINT':
            r = r_sk * (1 - f) ** 0.85
        elif top == 'ROUND':
            r = r_sk * math.cos(f * math.pi / 2) ** 0.6
        else:
            r = r_sk * (1 - f * (1 - top_ratio))
        pts.append((r, skirt + rise * (f if top != 'ROUND' else math.sin(f * math.pi / 2))))
    tail = [(0.0, height)]
    if top == 'CRATER':
        r_top = pts[-1][0]
        depth = min(crater_depth, height * 0.9)
        inner = min(r_top * 0.7, R * 0.9, r_top - gap)
        if depth > gap and inner >= r_min:
            tail = [(inner, height - depth), (0.0, height - depth)]
    out = [pts[0]]
    for r, z in pts[1:]:
        if r >= r_min and math.dist((r, z), out[-1]) >= gap:
            out.append((r, z))
    while len(out) > 1 and math.dist(out[-1], tail[0]) < gap:
        out.pop()
    return out + tail


class PS1_OT_peak_add(bpy.types.Operator):
    """Add a live mountain peak at the 3D cursor - or a row of separate peaks along the active curve, varying in size.
A Live Revolve Profile: coarse faces, a vertical skirt at the foot, a pointed, flat, rounded or crater top, its columns
pushed in and out (Irregular) and its top leaning. These are the separate peaks that ring Colossus. Tab edits the
profile; Sides, Irregular, Lean and Stretch are on the Revolve Profile modifier"""
    bl_idname = "ps1.peak_add"
    bl_label = "Add Peak"
    bl_options = {'REGISTER', 'UNDO'}

    preset: EnumProperty(name="Preset", items=_preset_items(PEAK_PRESETS, PEAK_LABELS), default='COLOSSUS')
    sides: IntProperty(name="Sides", default=14, min=3, max=48,
                       description='Sides round the peak; they stay editable on the Revolve Profile modifier')
    radius: FloatProperty(name="Radius (tiles)", default=4.0, min=0.2, max=500.0,
                          description="Radius at the foot, centre to corner. Along a curve, varied by Size Variation "
                                      "and scaled by the curve's point radius")
    height: FloatProperty(name="Height (tiles)", default=8.0, min=0.2, max=500.0,
                          description="From the foot to the top (a crater's rim). Along a curve it varies with the "
                                      'radius')
    skirt: FloatProperty(name="Skirt (tiles)", default=4.5, min=0.0, max=100.0,
                         description="The near-vertical wall at the foot, one ring per course (at most half the "
                                     "height)")
    skirt_taper: FloatProperty(name="Skirt Taper", default=0.06, min=-0.5, max=0.9,
                               description='How much the nearly upright skirt at the foot narrows going up. 0: '
                                           'straight sides')
    stretch: FloatProperty(name="Stretch", default=1.3, min=0.3, max=4.0,
                           description="Plan shape: above 1 is longer along the piece's X")
    rings: IntProperty(name="Rings", default=2, min=1, max=32, description="Bands between the skirt and the top")
    top: EnumProperty(name="Top", items=[('POINT', "Point", ""), ('ROUND', "Rounded", ""), ('FLAT', "Flat", ""),
                                         ('CRATER', "Crater", "A small sunken top")], default='CRATER',
                      description='The shape of the top: a point, rounded over, flat (grass) or a small sunken crater')
    top_ratio: FloatProperty(name="Top Width", default=0.18, min=0.02, max=1.0,
                             description="Flat/crater: top radius / radius")
    crater_depth: FloatProperty(name="Crater Depth (tiles)", default=0.3, min=0.0, max=100.0,
                                description='Top Crater: how deep the crater sinks inside the rim')
    irregular: FloatProperty(name="Irregular", default=0.12, min=0.0, max=0.6,
                             description="How far each column round the peak moves in or out")
    lean: FloatProperty(name="Lean", default=0.05, min=0.0, max=0.9, description="How far the top drifts off centre")
    lean_angle: FloatProperty(name="Lean Direction (degrees)", default=0.0, min=-720.0, max=720.0,
                              description='Which way the top drifts when Lean is above 0 (0: +X)')
    course: FloatProperty(name="Course Height (tiles)", default=1.5, min=0.1, max=50.0,
                          description='The skirt is cut into rings this high, one ring per course')
    seed: IntProperty(name="Seed", default=0, min=0, max=1000000,
                      description="Another arrangement of the irregular columns and, along a curve, of the peaks' "
                                  'sizes')
    along_curve: BoolProperty(name="Along Active Curve", default=True,
                              description='With a curve active: a row of separate peaks along it instead of one peak '
                                          'at the 3D cursor')
    spacing: FloatProperty(name="Spacing (tiles)", default=7.0, min=0.5, max=500.0, description="Along a curve")
    size_variation: FloatProperty(name="Size Variation", default=0.35, min=0.0, max=0.9, description="Along a curve")
    rebuild: contract.rebuild_prop()

    def execute(self, context):
        from mathutils import Matrix
        from . import live_revolve
        api = core()
        api._to_object_mode(context)
        _apply_preset(self, PEAK_PRESETS)
        t = api.tile_size(context)
        prev = contract.previous_output(context, self)      # a peak mesh from before: live peaks take its place
        cu = _curve_source(self, context, prev)
        if cu is not None:
            sp = api.sample_curve_splines(cu)
            if not sp:
                self.report({'ERROR'}, "The curve has no spline with two or more points. Extrude (E) more points in "
                                       "Edit Mode, then try again")
                return {'CANCELLED'}
            pts, rad, cyc = sp[0]
            st, _ = api.stations_along(pts, rad, cyc, spacing=self.spacing * t)
            spots = [(cu.matrix_world @ p, r) for p, tg, r, s in st]
        else:
            base = prev.matrix_world.copy() if prev is not None else api._cursor_matrix(context)
            spots = [(None, 1.0)]
        rnd = random.Random(self.seed)
        made = []
        for k, (at, r) in enumerate(spots):
            v = 1.0 + self.size_variation * (2 * rnd.random() - 1) if len(spots) > 1 else 1.0
            turn = rnd.random() * math.tau if len(spots) > 1 else 0.0
            prof = peak_profile(self.sides, self.radius * v * r, self.height * v * r, self.skirt, self.rings, self.top,
                                self.top_ratio, self.crater_depth, self.irregular, self.course, self.skirt_taper,
                                self.stretch)
            seed = self.seed * 131 + k
            values = {'Sides': self.sides, 'Rotation (degrees)': (seed * 137.508) % 360.0,
                      'Top Role': contract.ROLES.index('grass' if self.top == 'FLAT' else 'rock'),
                      'Side Role': contract.ROLES.index('rock'), 'Irregular': self.irregular, 'Seed': seed,
                      'Lean': self.lean, 'Lean Direction (degrees)': math.fmod(self.lean_angle, 360.0),
                      'Stretch': self.stretch}
            matrix = base if at is None else Matrix.Translation(at) @ Matrix.Rotation(turn, 4, 'Z')
            ob = live_revolve.add_shell(context, 'Peak', prof, values, tile=t, matrix=matrix)
            ob['ps1_peak'] = True
            made.append(ob)
        if prev is not None:
            contract.retire(prev)
        for o in context.selected_objects:
            o.select_set(False)
        for ob in made:
            ob.select_set(True)
        api._activate(context, made[0])
        self.report({'INFO'}, f"{len(made)} live peak(s). Tab edits a peak's profile; Sides, Irregular, Lean and "
                              "Stretch are on its Revolve Profile modifier")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Jetty: a Live Bridge set up as a jetty. Add Jetty once built a fixed mesh with posts pushed through
# the deck and an arch gate; it had T-junctions where the posts and the entry wedge met the deck, and faces through
# each other where the posts passed the deck. It is now the Live Bridge (one deck generator, all its settings) with
# Piles beside the deck and its path ramping down to the ground for the entry: clean topology, and the path and every
# setting stay editable. Jetties made before are plain meshes and stay as they are; Rebuild or Adjust Settings on one
# makes a live jetty in its place (the old mesh is hidden, not deleted). The arch gate is not part of it.

def jetty_path(length, deck_height, wedge):
    """The jetty's path in tiles, along +Y from the cursor: up from the ground over the entry wedge (when there is a
    wedge and a deck height), then level at the deck height. Every point is a corner (Vector handles)."""
    if wedge > 1e-6 and deck_height > 1e-6:
        wedge = max(wedge, deck_height)          # no steeper than 1 in 1: a ramp, not a wall
        return [(0.0, -wedge, 0.0), (0.0, 0.0, deck_height), (0.0, length, deck_height)]
    return [(0.0, -wedge, deck_height), (0.0, length, deck_height)]


class PS1_OT_jetty_add(bpy.types.Operator):
    """Add a jetty at the 3D cursor, running along +Y: a Live Bridge started from its Jetty preset, a plank deck one
quad per tile, piles beside both sides standing in the water, and an entry ramp up from the ground. Edit its path (Tab)
and its settings in the Live Bridge sidebar like any live bridge"""
    bl_idname = "ps1.jetty_add"
    bl_label = "Add Jetty"
    bl_options = {'REGISTER', 'UNDO'}

    length: FloatProperty(name="Length (tiles)", default=5.0, min=0.5, max=200.0,
                          description='How far the deck runs along +Y from the 3D cursor; the Entry Wedge is added '
                                      'before it')
    width: FloatProperty(name="Width (tiles)", default=2.0, min=0.3, max=50.0,
                         description='Width of the deck, about one quad per tile across')
    deck_height: FloatProperty(name="Deck Height (tiles)", default=0.5, min=0.0, max=50.0,
                               description="Deck top above the cursor (the water or ground)")
    thickness: FloatProperty(name="Deck Thickness (tiles)", default=0.2, min=0.05, max=5.0,
                             description="How far the deck's sides hang below its top (the Live Bridge's Skirt)")
    post_every: FloatProperty(name="Post Every (tiles)", default=3.0, min=0.0, max=50.0,
                              description="Piles beside both sides about this far apart (0 = no piles)")
    post_size: FloatProperty(name="Post Size (tiles)", default=0.2, min=0.02, max=5.0,
                             description='Width of each square pile')
    post_up: FloatProperty(name="Post Above Deck (tiles)", default=0.1, min=0.0, max=10.0,
                           description='How far each pile stands above the deck')
    post_down: FloatProperty(name="Post Below Deck (tiles)", default=0.4, min=0.0, max=50.0,
                             description="How far the piles reach below the deck's underside (into the water)")
    wedge: FloatProperty(name="Entry Wedge (tiles)", default=1.0, min=0.0, max=50.0,
                         description="A ramp from the ground up to the deck at the start, at least as long as the "
                                     "deck is high (0 = none)")
    edit: BoolProperty(name="Edit the Path", default=False,
                       description="Go into the jetty path's Edit Mode with its far end selected")
    rebuild: contract.rebuild_prop()

    def execute(self, context):
        from . import live_bridge, live_curves
        from .build_session import BuildSession
        api = core()
        api._to_object_mode(context)
        prev = contract.previous_output(context, self)      # a jetty mesh from before: the live one takes its place
        t = api.tile_size(context)
        pts = jetty_path(self.length, self.deck_height, self.wedge)
        with BuildSession(context) as session:
            data = live_curves.new_bezier_curve('Jetty Path', [[p + (1.0,) for p in pts]], t)
            for k, p in enumerate(data.splines[0].bezier_points):
                p.handle_left_type = p.handle_right_type = 'VECTOR'
                p.select_control_point = p.select_left_handle = p.select_right_handle = k == len(pts) - 1
            ob = bpy.data.objects.new('Jetty', data)
            api._link(context, ob)
            ob.matrix_world = prev.matrix_world.copy() if prev is not None else api._cursor_matrix(context)
            for o in context.selected_objects:
                o.select_set(False)
            api._activate(context, ob)
            live_bridge.enable(context, ob)
            live_bridge.apply_preset(ob, 'JETTY', context)      # Add Live Bridge's Jetty preset, then this sizing
            s = ob.ps1_live_bridge
            s.enabled = False                       # fill in without a sync per value
            s.width = self.width
            s.deck_quads = max(1, min(32, round(self.width)))
            s.skirt = self.thickness
            s.pile_spacing = self.post_every
            s.pile_size = self.post_size
            s.pile_height = self.post_up
            s.pile_depth = self.thickness + self.post_down
            s.enabled = True
            live_bridge.sync(ob, context)
            ob['ps1_jetty'] = True
            if prev is not None:
                contract.retire(prev)
            session.commit()
        if self.edit:
            bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'}, f"{ob.name}: live jetty, {self.length:.1f} tiles. Its path and settings are in the "
                              "Live Bridge sidebar")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Menu and panel

SETPIECES = [
    ('ps1.arch_arcade_add','Arch Doorway','MOD_SCREW','A live single arch gate (Arch Arcade, Terrace Village Doorway)'),
    ('ps1.stone_cluster_add','Stone Cluster','MESH_ICOSPHERE','A group of stone pillars'),
    ('ps1.ruined_pillar_add','Ruined Pillar','MESH_CYLINDER','A column with a broken top and fallen drums'),
    ('ps1.jetty_add','Jetty','MOD_FLUIDSIM','A live deck on piles with an entry ramp'),
    ('ps1.peak_add','Peak','RNDCURVE','A live lathed skyline peak (Revolve Profile)'),
    ('ps1.fountain_add','Fountain','MOD_FLUIDSIM','A live basin, bowl and water (Revolve Profile)'),
]


class PS1_MT_setpieces(bpy.types.Menu):
    bl_idname = "PS1_MT_setpieces"
    bl_label = "Add Setpiece"

    def draw(self, context):
        for idname, label, icon, _ in SETPIECES:
            self.layout.operator(idname, text=label, icon=icon)
        self.layout.separator()
        self.layout.operator_menu_enum('ps1.live_bridge_add', 'preset', text='Bridge', icon='CURVE_BEZCURVE')
        self.layout.operator_menu_enum('ps1.mountain_range_add', 'shape', text='Mountain Range', icon='WORLD')
        self.layout.operator_menu_enum('ps1.live_room_add', 'preset', text='Room / Hall', icon='HOME')


class PS1_PT_setpieces(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "PS1 Tools"
    bl_parent_id = "PS1_PT_main"
    bl_label = "Setpieces"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 3

    def draw(self, context):
        lay=self.layout
        lay.operator_menu_enum('ps1.live_prop_add','kind',text='Tower / Pedestal',icon='ADD')
        lay.operator('ps1.spiral_walkway',text='Spiral Walkway',icon='ADD')
        lay.operator('ps1.grove_add',text='Plant Grove',icon='ADD')
        lay.operator_menu_enum('ps1.live_revolve_add','preset',text='Revolved Shape',icon='ADD')
        lay.operator_menu_enum('ps1.live_room_add','preset',text='Room / Hall',icon='ADD')
        lay.operator('ps1.live_stairs_add',text='Stair Flight',icon='ADD')
        lay.operator('ps1.live_battlement_add',text='Battlement',icon='ADD')
        lay.operator_menu_enum('ps1.live_fence_add','style',text='Fence',icon='ADD')
        lay.operator_menu_enum('ps1.live_bridge_add','preset',text='Bridge',icon='ADD')
        for name,label,icon,_ in SETPIECES:
            lay.operator(name,text=label,icon=icon)


classes = (PS1_OT_platform_add, PS1_OT_shoulder_tower_add, PS1_OT_stone_cluster_add, PS1_OT_ruined_pillar_add,
           PS1_OT_peak_add, PS1_OT_jetty_add, PS1_MT_setpieces, PS1_PT_setpieces)


def _menu(self, context):
    self.layout.menu(PS1_MT_setpieces.bl_idname, icon='PACKAGE')


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.VIEW3D_MT_mesh_add.append(_menu)


def unregister():
    bpy.types.VIEW3D_MT_mesh_add.remove(_menu)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
