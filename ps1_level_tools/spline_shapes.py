# SPDX-License-Identifier: GPL-3.0-or-later
"""Edit-mode spline walls and terrain, evaluated natively by Geometry Nodes.

Curve radius controls height only. Width is an independent whole-guide setting.
No polling, handlers, topology-dependent point IDs or edits to shared profiles.
"""
import json
import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from mathutils import Vector

from . import contract
from .build_session import BuildSession, guarded_build
from .package import core

# Group versions. 2: profile courses keep the original corners. 3: irregular peaks (Irregularity 0 = version 2
# exactly). 4: the inputs are grouped into panels (no input or value changed).
# 5: a closed wall loop gets no end caps (they doubled the ring at its start: 3+ face edges), and every shape writes
#    Tint (new Tint input) and ps1_surface_role beside its UVMap, as every other live piece does.
# 6: a cliff's or mountain's cross-section narrows inside a bend tighter than its reach instead of folding.
# 7: Rings at Guide Points (a ring on every guide point, each span cut about Spacing apart; off as before).
# 8: neutral Tint on the output, the Tint input hidden, as on every live piece.
# 9: a Material input instead of a built-in preview material, so a shape takes the scene's Atlas Material (one tile per
#    face, live) or the greybox preview like every other live piece; an older shape keeps its look (keep_material).
# 10: Level Rows (cliffs and mountains): the rows below Level Below of the height stay level all the way round over the
#     peaks, the rows above it rising into them; off as before.
# 11: where a sharp corner holds a cliff's or mountain's cross-section under SLOW of its reach, the narrowing eases back
#     EASE times more slowly, and corners it squeezes within a hair of each other are welded: 16 of 96 corners (60, 90
#     and 120 degrees, sharp or smooth, the cross-section on the inside, Back 2 to 12) left T-junctions or hidden
#     faces, 4 do (sharp 120-degree turns, Back 8 or more). A gentle bend narrows exactly as before.
# 12: an edge the narrowing squeezes under 0.04 tile is collapsed (Merge by Distance, Connected), after the 0.02 weld:
#     of the 4 corners version 11 left with T-junctions, 1 is (a sharp 120-degree turn, Mountain Back 12, inside it).
# 13: a cliff's or mountain's cross-section narrows from 0.7 of a bend's radius (was 0.85): the curvature the group
#     reads from a ring's neighbours runs under the peak of a tight S-bend, where the bench rows folded (7 of 72 wavy
#     guides left T-junctions, none do; 29 of 150 random harsh guides, 16 do). Bends tighter than about 1.4 times the
#     reach narrow a little more than before.
# 14: rings counted as floor(length / Spacing + RING_EPS) + 1 (Resample Curve in Count mode) instead of Resample's
#     Length mode, whose float rounding on a guide a whole number of Spacings long gave one ring more or fewer than the
#     drag arrows counted; the arrows use the same formula. The same rings everywhere else.
# 15: a Mountain Ridge's Saddle input: how far its crest dips inside a tight bend (1: all the way, as before; 0: the
#     crest keeps its height and the inside slope steepens, as a cliff's or mountain's front does). A ridge traced
#     from edges turns sharp corners, where the full dip left it lying on the floor. Walls, cliffs and mountains are
#     built as in 14.
# 16: a wall is mitred at its corners (_wall_mitre): the corner's ring widened along the mitre line and the rings
#     beside it brought onto it, so a wall at least twice as thick as its Ring Spacing no longer folds into hidden
#     faces at a right angle, and the outside of a corner is square. Cliffs, mountains and ridges are built as in 15.
# 17: a cliff's, mountain's or ridge's guide with only sharp points has its rings on them, as a wall's, and its corners
#     of 30 to 120 degrees are mitred inside the turn where the mitres fit the runs beside them (_terrain_corners):
#     each row runs on to the mitre and stops there, where the cross-section was squeezed towards the corner into
#     slivers (a Mountain Ridge's right angle: 48). Outside the turn the rows fan round the corner as before, so the
#     foot keeps its rounded outline. Smooth guides, gentler and sharper corners, and corners whose mitres would not
#     fit narrow as before. Walls are built as in 16.
# 18: a cliff's or mountain's ledge, or a ridge's bench, narrower than LEDGE_MIN (0.12 tile) at a ring folds onto its
#     edge nearer the guide there, and the slope runs on past it: the Backdrop and Hills looks' 0.1-tile ledge, which
#     a bend narrows to 0.05, was a strip of slivers along the whole guide. A ledge narrowed only in a bend comes to a
#     point there. Wider ledges, and walls, are built as in 17.
VERSION=18
VERSIONS={1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,VERSION}   # older guides keep their group until a control needs the newer one (live_refresh still brings a saved one up to date when the file opens)
RING_EPS=1e-4   # in Spacings: moves the count's knife edge off whole-number lengths, for the group and the arrows alike
KINDS=[('WALL','Wall','A capped wall; point radius changes height, not thickness'),
       ('CLIFF','Cliff','A steep cliff with a ledge and short back slope'),
       ('MOUNTAIN','Mountain','A ridge with a broad back slope and optional peaks'),
       ('RIDGE','Mountain Ridge','The guide is the crest: slopes fall away on both sides to the ground, peaks along '
                                'it and the ends running down to the ground (Walkable or Backdrop)')]
SHAPE_FIELDS=('kind','height','width','lean','ledge','ledge_height','ridge','back','back_height',
              'variation','peak_spacing','segment_length','profile_courses','profile_spacing',
              'side','tile','quantum','raw_per_unit','colour_attr','encoding',
              'irregularity','seed','sharpness','spire_chance','style','guide_points','level_rows','level_below',
              'end_taper','end_width','ridge_look','saddle')


def profile_tag(kind):
    """The node group a kind uses: WALL, TERRAIN (cliff and mountain) or RIDGE (Mountain Ridge)."""
    return kind if kind in ('WALL','RIDGE') else 'TERRAIN'


def modifier(ob):
    return next((m for m in ob.modifiers if m.type=='NODES' and m.node_group and
                 m.node_group.get('ps1_spline_shape') in VERSIONS),None) if ob is not None else None


def is_shape(ob):
    return ob is not None and ob.type=='CURVE' and ob.ps1_spline_shape.enabled


SHAPE_INPUTS = ('Height', 'Width', 'Lean', 'Ledge', 'Ledge Height', 'Ridge',
                'Back', 'Back Height', 'Variation', 'Peak Spacing', 'Spacing', 'Side', 'Tile')
COURSE_INPUTS = ('Profile Courses', 'Profile Spacing')
# What each of SHAPE_INPUTS does: the modifier's tooltips (in scene units, as the modifier shows them)
SHAPE_HINTS = {
    'Height': "How tall the shape is; each guide point's radius scales it there",
    'Width': 'Wall thickness (walls only)',
    'Lean': 'Tilt back from upright: how far the top sits back for each unit of height. 0: upright',
    'Ledge': 'How far the ledge part-way up runs back (cliffs and mountains). Under 0.12 tile, as set or where a '
             'bend narrows it, it folds away and the slope runs on past it',
    'Ledge Height': 'Where the ledge sits, as a fraction of the height',
    'Ridge': 'How deep the ridge along the top is',
    'Back': 'How far the slope behind the ridge runs back',
    'Back Height': 'Height where the back slope stops, as a fraction of the height',
    'Variation': 'How much the height rises and falls along the guide, as a fraction of it. 0: no peaks',
    'Peak Spacing': 'About how far apart the peaks are along the guide',
    'Spacing': 'How far apart the rings are along the guide',
    'Side': 'Which side of the guide the cliff or mountain extends: 1 right of the drawing direction, -1 left',
    'Tile': 'Scene units per tile, for the UVs',
}
PEAK_INPUTS = ('Irregularity', 'Seed', 'Sharpness', 'Spire Chance')
SURFACE_INPUTS = ('Tint',)
GUIDE_INPUTS = ('Rings at Guide Points',)
LEVEL_INPUTS = ('Level Rows', 'Level Below')
MATERIAL_INPUTS = ('Material',)
# How far inside a bend a cross-section may reach, as a share of the bend's radius (version 6). A ridge reaches both
# ways, so one side is always on the inside: held further off the bend's centre, its rings do not crowd there.
BEND_MARGIN = {'TERRAIN': .7, 'RIDGE': .6}
# and that narrowing (and a ridge's saddle) eases in along the guide over EASE times as many rings: a ridge's always,
# a cliff's or mountain's while it is held under SLOW of its reach (version 11: only a sharp corner narrows that much)
EASE = 5
SLOW = .6
# and edges squeezed shorter than this share of a tile are collapsed (version 12)
WELD2 = .04
# a ledge or bench narrower than this share of a tile at a ring folds onto its edge nearer the guide (version 18): a
# face under 0.1 tile across is a sliver, and 0.12 is the thickness a Drop Cave's rim keeps
LEDGE_MIN = .12
# The Mountain Ridge's own inputs (its group only): how its open ends come down to the ground
RIDGE_INPUTS = ('End Taper', 'End Width')
RIDGE_BEND_INPUTS = ('Saddle',)        # version 15
# A Mountain Ridge reads some of the shared inputs differently: its tooltips
RIDGE_HINTS = {
    'Height': "How tall the crest is; each guide point's radius scales it there",
    'Ridge': 'How wide the crest is along the top: the guide runs down its middle (a path to walk along)',
    'Back': 'How far each side slopes out from the crest to the foot, on the ground',
    'Ledge': 'How deep the bench part-way down each side is (held under the slope). Under 0.12 tile, as set or '
             'where a bend narrows it, it folds away and the slope runs on past it',
    'Ledge Height': 'Where the benches sit, as a fraction of the height',
    'End Taper': 'How far from each end of an open guide the crest comes down to the ground (a closed guide has no ends)',
    'End Width': 'How wide the very end is, as a fraction of the full width',
    'Saddle': 'How far the crest dips inside a tight bend. 1: all the way, so neither slope gets steeper than on a '
              'straight run. 0: the crest keeps its height and the slope inside the bend steepens',
}
OLD_PREVIEW = 'PS1 Spline Preview '     # + WALL or TERRAIN: the material groups before version 9 had built in


# The modifier shows the inputs in these panels (title, hint, starts closed, inputs in the order shown). A wall and a
# cliff or mountain share their inputs, but each ignores some of the other's: those sit in a closed panel of their own.
PEAK_PANEL=('Peaks','How much the height varies along the guide, and the shape of the peaks',False,
            ('Variation','Peak Spacing','Irregularity','Seed','Sharpness','Spire Chance'))
DETAIL_PANEL=('Detail','How finely the surface is cut into rows, which rows run level, and the texture tile',True,
              ('Spacing','Rings at Guide Points','Profile Courses','Profile Spacing','Level Rows','Level Below','Tile'))
SURFACE_PANEL=('Surface','Vertex colour and material of the surface',True,('Tint',))   # + Material (make_group)
PANELS={
    'RIDGE':(('Ridge','The crest along the guide, the slopes either side and their benches',False,
              ('Height','Ridge','Back','Ledge','Ledge Height')),
             ('Ends','How an open guide\'s ends come down to the ground',False,('End Taper','End Width')),
             ('Bends','What the crest does inside a tight bend or a sharp corner',False,('Saddle',)),
             PEAK_PANEL,DETAIL_PANEL,SURFACE_PANEL,
             ('Not Used by Ridges','Wall and cliff controls: a mountain ridge ignores them',True,
              ('Width','Side','Lean','Back Height'))),
    'WALL':(('Wall','How tall and how thick the wall is',False,('Height','Width')),
            PEAK_PANEL,DETAIL_PANEL,SURFACE_PANEL,
            ('Not Used by Walls','Cliff and mountain controls: a wall ignores them',True,
             ('Side','Lean','Ledge','Ledge Height','Ridge','Back','Back Height'))),
    'TERRAIN':(('Cliff','The front of the cliff or mountain: its height, lean and ledge',False,
                ('Height','Side','Lean','Ledge','Ledge Height')),
               ('Ridge and Back','The ridge along the top and the slope behind it',False,
                ('Ridge','Back','Back Height')),
               PEAK_PANEL,DETAIL_PANEL,SURFACE_PANEL,
               ('Wall Only','Wall thickness: a cliff or mountain ignores it',True,('Width',))),
}


def required_inputs(version, tag=''):
    """The inputs a group of this version must have: version 2 added profile courses, 3 the irregular peaks, 5 Tint,
    7 Rings at Guide Points, 9 Material, 10 Level Rows; a Mountain Ridge's group (tag RIDGE) its end inputs too, and
    Saddle from version 15."""
    return (RIDGE_INPUTS if tag == 'RIDGE' else ()) + (RIDGE_BEND_INPUTS if tag == 'RIDGE' and version >= 15 else ()) + (SHAPE_INPUTS + (COURSE_INPUTS if version >= 2 else ()) + (PEAK_INPUTS if version >= 3 else ())
            + (SURFACE_INPUTS if version >= 5 else ()) + (GUIDE_INPUTS if version >= 7 else ())
            + (MATERIAL_INPUTS if version >= 9 else ()) + (LEVEL_INPUTS if version >= 10 else ()))


def _shape_modifiers(ob):
    """Recognized generators, including a known modifier whose group was cleared.

    An unrelated node group is never claimed merely because its modifier was renamed.
    """
    if ob is None:
        return []
    return [m for m in ob.modifiers if m.type == 'NODES' and (
        (m.node_group is not None and m.node_group.get('ps1_spline_shape') is not None) or
        (m.node_group is None and m.name.startswith('PS1 Live ')))]


def _valid_generator(mod, kind):
    ng = mod.node_group
    return (ng is not None and ng.get('ps1_spline_shape') in VERSIONS and
            ng.get('ps1_shape_profile') == profile_tag(kind) and
            all(core()._iface_identifier(ng, name) is not None for name in
                required_inputs(ng.get('ps1_spline_shape'), profile_tag(kind))) and
            core().captures_wired(ng))


def editable_guide(ob):
    return (is_shape(ob) and ob.library is None and ob.data.library is None and
            ob.override_library is None)


def _valid_generator_shown(mod, kind):
    """_valid_generator for the sidebar, polls and the drag handles, which ask on every redraw: kept until the scene
    changes or the group gains or loses a node, link or input (scene_index)."""
    ng = mod.node_group
    if ng is None:
        return False
    from . import scene_index
    key = ('spline valid', kind, ng.get('ps1_spline_shape'), ng.get('ps1_shape_profile')) + scene_index.group_key(ng)
    return scene_index.kept(key, lambda: _valid_generator(mod, kind))


def generator_state(ob, drawing=False):
    """Inspect only; drawing the sidebar must not rebuild nodes or change the file. drawing: asked on every redraw
    (a panel, a poll), so the group check is kept until the scene changes."""
    mods = _shape_modifiers(ob)
    if not mods:
        return 'MISSING'
    if len(mods) != 1:
        return 'AMBIGUOUS'
    mod = mods[0]
    if not (_valid_generator_shown if drawing else _valid_generator)(mod, ob.ps1_spline_shape.kind):
        return 'INVALID'
    if not ob.ps1_spline_shape.preview or not mod.show_viewport:
        return 'OFF'
    if ob.mode == 'EDIT' and not mod.show_in_editmode:
        return 'EDIT_OFF'
    return 'LIVE'


def make_group(wall,ridge=False):
    """The group for a wall (wall), a Mountain Ridge (ridge) or a cliff / mountain (neither)."""
    from . import node_cache
    tag='RIDGE' if ridge else 'WALL' if wall else 'TERRAIN'
    api=core()
    for ng in bpy.data.node_groups:
        if ng.get('ps1_spline_shape')==VERSION and ng.get('ps1_shape_profile')==tag and node_cache.reusable_output(ng) and api.captures_wired(ng) and all(api._iface_identifier(ng,n) is not None for n in required_inputs(VERSION,tag)):
            return ng
    # Built once and kept in the node cache (self-contained since version 9 took its material as an input)
    return node_cache.built('PS1 Edit Spline '+tag,lambda ng:_build_group(ng,wall,is_ridge=ridge),'spline_%s_%d'%(tag.lower(),VERSION),
                            accept=lambda ng:ng.get('ps1_spline_shape')==VERSION and ng.get('ps1_shape_profile')==tag)


MITRE_FROM=math.radians(15)    # a wall's ring is a corner from this turn up; a gentler bend is swept as it always was
MITRE_TURN=math.radians(152)   # a wall's corner is mitred up to this turn (a sharper one is held at its mitre)
MITRE_ROUNDS=16                # rings either side of a corner that can be brought onto its mitre
MITRE_SNAP=.1                  # tiles: a point this close short of a mitre is brought onto it as well
MITRE_WELD=.02                 # tiles: the points a mitre brings together become one vertex


def _wall_mitre(b,api,guide,I,cap):
    """A wall is mitred at its corners (version 16). Swept as it was, a ring within half the Width times tan(turn / 2)
    of a corner stood across the corner's own ring on the inside, so a wall at least twice as thick as its Ring Spacing
    folded into hidden faces at every right angle (Width 2 at Ring Spacing 1, or Width 1 at 0.5), and the outside of
    the corner was cut short. Now the corner's ring is widened along the mitre line (1 / cos(turn / 2)), and each
    point of a nearby ring that would stand past the mitre is slid along its ring's tangent onto it, at the corner's
    own height: there it meets the corner ring's point exactly and the two are welded (MITRE_WELD), so the inside is
    two flat faces meeting in one edge. Each ring looks MITRE_ROUNDS rings ahead and behind for the corner that
    reaches it furthest. Returns the guide and the fields the sweep's points read: for the corner ahead and the one
    behind, its signed tan(turn / 2) (positive: turning left), its distance, its Base Z and height factor; the ring's
    own widening, centre and tangent; and End, 1 on the first and last ring of an open guide (left as they are: the
    end caps stand on them)."""
    def mul(a,c):return b.math('MULTIPLY',a,c)
    def add(a,c):return b.math('ADD',a,c)
    def sub(a,c):return b.math('SUBTRACT',a,c)
    here=b.node('GeometryNodeInputIndex',(-200,3400)).outputs['Index']
    point=b.node('GeometryNodeInputPosition',(-200,3250)).outputs['Position']
    def neighbour(offset,y):
        n=b.node('GeometryNodeOffsetPointInCurve',(0,y));n.inputs['Offset'].default_value=offset
        pick=b.node('GeometryNodeSwitch',(200,y),input_type='INT')
        b.feed(pick.inputs['Switch'],n.outputs['Is Valid Offset']);b.feed(pick.inputs['True'],n.outputs['Point Index'])
        b.feed(pick.inputs['False'],here)
        return pick.outputs['Output'],n.outputs['Is Valid Offset']
    def at(value,index,y,kind='FLOAT'):
        n=b.node('GeometryNodeFieldAtIndex',(400,y),data_type=kind,domain='POINT')
        b.feed(n.inputs['Index'],index);b.feed(n.inputs['Value'],value)
        return n.outputs['Value']
    def parts(vector,y):
        n=b.node('ShaderNodeSeparateXYZ',(800,y));b.feed(n.inputs['Vector'],vector)
        return n.outputs['X'],n.outputs['Y'],n.outputs['Z']
    def length(vector,y):
        n=b.node('ShaderNodeVectorMath',(600,y),operation='LENGTH');b.feed(n.inputs['Vector'],vector)
        return n.outputs['Value']
    before,has_before=neighbour(-1,3000);after,has_after=neighbour(1,3200)
    chord_in=b.vmath('SUBTRACT',point,at(point,before,3000,'FLOAT_VECTOR'),(600,3000))
    chord_out=b.vmath('SUBTRACT',at(point,after,3200,'FLOAT_VECTOR'),point,(600,3200))
    ix,iy,_z=parts(chord_in,3000);ox,oy,_z=parts(chord_out,3200)
    both=mul(has_before,has_after)
    turn=mul(b.math('ARCTAN2',sub(mul(ix,oy),mul(iy,ox)),add(mul(ix,ox),mul(iy,oy))),both)
    # a turn under MITRE_FROM is a bend, not a corner: its rings stay exactly as they were swept
    turn=mul(turn,b.math('GREATER_THAN',b.math('ABSOLUTE',turn),MITRE_FROM))
    half=b.math('MINIMUM',b.math('MAXIMUM',mul(turn,.5),-MITRE_TURN/2),MITRE_TURN/2)
    tau=b.math('TANGENT',half)                                        # signed: positive where the guide turns left
    reach=mul(I['Width'],.5)
    def state(index,valid,chord,y):
        # (the corner's index, its distance) in one vector, so a round stores both at once
        far=b.node('GeometryNodeSwitch',(1000,y),input_type='FLOAT')
        b.feed(far.inputs['Switch'],valid);b.feed(far.inputs['True'],length(chord,y));far.inputs['False'].default_value=1e9
        return b.xyz(index,far.outputs['Output'],0,(1200,y))
    names=(('_ps1_mitre_ahead',after,has_after,chord_out),('_ps1_mitre_behind',before,has_before,chord_in))
    geometry=guide
    store=b.node('GeometryNodeStoreNamedAttribute',(1400,3000),data_type='FLOAT',domain='POINT')
    store.inputs['Name'].default_value='_ps1_mitre_tau'
    b.feed(store.inputs['Geometry'],geometry);b.feed(store.inputs['Value'],tau);geometry=store.outputs['Geometry']
    for k,(name,index,valid,chord) in enumerate(names):
        store=b.node('GeometryNodeStoreNamedAttribute',(1600+k*200,3000),data_type='FLOAT_VECTOR',domain='POINT')
        store.inputs['Name'].default_value=name
        b.feed(store.inputs['Geometry'],geometry);b.feed(store.inputs['Value'],state(index,valid,chord,3400+k*200))
        geometry=store.outputs['Geometry']
    taus=b.node('GeometryNodeInputNamedAttribute',(1400,3600),data_type='FLOAT')
    taus.inputs['Name'].default_value='_ps1_mitre_tau'
    def need(found,y):
        # how far past this corner's mitre a point on the wall's inside face would stand
        j,d,_z=parts(found,y)
        return sub(mul(reach,b.math('ABSOLUTE',at(taus.outputs['Attribute'],b.math('ROUND',j),y))),d)
    zone_in=b.node('GeometryNodeRepeatInput',(2200,3000));zone_out=b.node('GeometryNodeRepeatOutput',(3400,3000))
    zone_in.pair_with_output(zone_out)
    rounds=b.math('MINIMUM',b.math('MAXIMUM',b.math('CEIL',b.math('DIVIDE',mul(reach,math.tan(MITRE_TURN/2)),
                                                                  b.math('MAXIMUM',I['Spacing'],.0001))),1),MITRE_ROUNDS)
    b.feed(zone_in.inputs['Iterations'],rounds);b.feed(zone_in.inputs['Geometry'],geometry)
    step_geometry=zone_in.outputs['Geometry']
    for k,(name,index,valid,chord) in enumerate(names):
        current=b.node('GeometryNodeInputNamedAttribute',(2400,3300+k*600),data_type='FLOAT_VECTOR')
        current.inputs['Name'].default_value=name
        theirs=at(current.outputs['Attribute'],index,3500+k*600,'FLOAT_VECTOR')
        tj,td,_z=parts(theirs,3500+k*600)
        through=b.xyz(tj,add(td,length(chord,3700+k*600)),0,(2800,3500+k*600))      # their corner, seen from here
        better=mul(b.math('GREATER_THAN',need(through,3700+k*600),need(current.outputs['Attribute'],3300+k*600)),valid)
        pick=b.node('GeometryNodeSwitch',(3000,3300+k*600),input_type='VECTOR')
        b.feed(pick.inputs['Switch'],better);b.feed(pick.inputs['True'],through)
        b.feed(pick.inputs['False'],current.outputs['Attribute'])
        step=b.node('GeometryNodeStoreNamedAttribute',(3200,3000+k*100),data_type='FLOAT_VECTOR',domain='POINT')
        step.inputs['Name'].default_value=name
        b.feed(step.inputs['Geometry'],step_geometry);b.feed(step.inputs['Value'],pick.outputs['Output'])
        step_geometry=step.outputs['Geometry']
    b.feed(zone_out.inputs['Geometry'],step_geometry)
    fields=[]
    for k,(name,label) in enumerate((('_ps1_mitre_ahead','Ahead'),('_ps1_mitre_behind','Behind'))):
        final=b.node('GeometryNodeInputNamedAttribute',(3600,3300+k*400),data_type='FLOAT_VECTOR')
        final.inputs['Name'].default_value=name
        j,d,_z=parts(final.outputs['Attribute'],3300+k*400);j=b.math('ROUND',j)
        fields+=[(label+' Tau',at(taus.outputs['Attribute'],j,3300+k*400)),(label+' D',d),
                 (label+' Z',at(cap['Base Z'],j,3400+k*400)),(label+' F',at(cap['Height Factor'],j,3500+k*400))]
    px,py,_z=parts(point,4200)
    tx,ty,_z=parts(b.node('GeometryNodeInputTangent',(3600,4400)).outputs['Tangent'],4400)
    def unit(x,y):
        size=b.math('MAXIMUM',b.math('SQRT',add(mul(x,x),mul(y,y))),.000001)
        return b.math('DIVIDE',x,size),b.math('DIVIDE',y,size)
    inx,iny=unit(ix,iy);outx,outy=unit(ox,oy)
    fields+=[('Scale',b.math('DIVIDE',1,b.math('COSINE',half))),('Centre X',px),('Centre Y',py),('Tan X',tx),('Tan Y',ty),
             ('End',sub(1,both)),('In X',inx),('In Y',iny),('Out X',outx),('Out Y',outy)]
    mitred,captured=api._capture(b,(3800,3000),zone_out.outputs['Geometry'],fields)
    drop=b.node('GeometryNodeRemoveAttribute',(4000,3000));b.feed(drop.inputs['Geometry'],mitred)
    drop.inputs['Pattern Mode'].default_value='Wildcard'
    drop.inputs['Name'].default_value='_ps1_mitre_*'
    return drop.outputs['Geometry'],captured


def mitre_touched(s,rings,cyclic):
    """For each ring of a wall, True where the mitre moves its points (the drag handles' copy of _wall_mitre's
    reach): the ring is a corner (it turns MITRE_FROM or more), or it stands within half the Width times
    tan(turn / 2), plus MITRE_SNAP, of one. `rings` are the ring points in order."""
    n=len(rings)
    if s.kind!='WALL' or n<3:return [False]*n
    flat=[(p[0],p[1]) for p in rings]
    def near(k,offset):
        j=k+offset
        return j%n if cyclic else (j if 0<=j<n else None)
    taus=[]
    for k in range(n):
        a,c=near(k,-1),near(k,1)
        if a is None or c is None:taus.append(0.0);continue
        ix,iy=flat[k][0]-flat[a][0],flat[k][1]-flat[a][1];ox,oy=flat[c][0]-flat[k][0],flat[c][1]-flat[k][1]
        turn=abs(math.atan2(ix*oy-iy*ox,ix*ox+iy*oy))
        taus.append(math.tan(min(turn,MITRE_TURN)/2) if turn>=MITRE_FROM else 0.0)
    reach=s.width*s.tile*.5;snap=MITRE_SNAP*s.tile
    touched=[tau>0 for tau in taus]
    for k in range(n):
        if not taus[k]:continue
        for step in (-1,1):
            j=k;gone=0.0
            for _ in range(MITRE_ROUNDS):
                nxt=near(j,step)
                if nxt is None or nxt==k:break
                gone+=math.hypot(flat[nxt][0]-flat[j][0],flat[nxt][1]-flat[j][1])
                if gone>reach*taus[k]+snap:break
                touched[nxt]=True;j=nxt
    return touched


JOINT=math.radians(.5)         # (version 17) a guide point turning less than this lies on a straight run
CORNER_FROM=math.radians(30)   # (version 17) a corner of a cliff's, mountain's or ridge's all-sharp guide turning this much...
CORNER_TO=math.radians(120)    # ...up to this is mitred inside the turn (a sharper one narrows as before)
CORNER_SNAP=.5                 # in Spacings: a point this close short of a mitre is brought onto it as well


def _terrain_corners(b,api,guide,I,all_sharp,reach_l,reach_r,end_take=0.):
    """(version 17) Which corners of a cliff's, mountain's or ridge's guide are mitred, and where each ring's nearest
    turn is. A corner is mitred when every point of the guide is sharp (a traced guide, or Sharp Handles on every
    point), it turns CORNER_FROM to CORNER_TO, and its mitres fit the straight runs either side of it: on each side of
    the guide, the stretch of a run this corner's mitre takes (inside the turn, the cross-section's reach on that side
    times tan(turn / 2); none outside it) and the stretch the corner at the run's other end takes come to no more than
    the run (a point turning less than CORNER_FROM ends a run and takes none, as does an open end, except a ridge's,
    which takes its End Taper: `end_take`, so a mitre never reaches the rings a ridge narrows towards its end). Where
    they would not fit, the cross-section narrows to fit as before. Stores on the guide's points _ps1_corner_tau, a mitred
    corner's tan(turn / 2), positive turning left (0 elsewhere), and _ps1_corner_ahead and _ps1_corner_behind:
    (index, distance, 0) of the nearest point ahead (behind) that turns JOINT or more or ends the guide, round a loop
    if need be (index -1 where there is none: past an open guide's end, or round a loop that never turns). The
    nearest is looked up, not searched for: the turning points are counted along each spline, and a ring's count is
    the place of the next one in a list of them all."""
    def mul(a,c):return b.math('MULTIPLY',a,c)
    def add(a,c):return b.math('ADD',a,c)
    def sub(a,c):return b.math('SUBTRACT',a,c)
    y0=7600
    here=b.node('GeometryNodeInputIndex',(-200,y0)).outputs['Index']
    point=b.node('GeometryNodeInputPosition',(-200,y0-150)).outputs['Position']
    def neighbour(offset,y):
        n=b.node('GeometryNodeOffsetPointInCurve',(0,y));n.inputs['Offset'].default_value=offset
        pick=b.node('GeometryNodeSwitch',(200,y),input_type='INT')
        b.feed(pick.inputs['Switch'],n.outputs['Is Valid Offset']);b.feed(pick.inputs['True'],n.outputs['Point Index'])
        b.feed(pick.inputs['False'],here)
        return pick.outputs['Output'],n.outputs['Is Valid Offset']
    def at(value,index,y,kind='FLOAT'):
        n=b.node('GeometryNodeFieldAtIndex',(1800,y),data_type=kind,domain='POINT')
        b.feed(n.inputs['Index'],index);b.feed(n.inputs['Value'],value)
        return n.outputs['Value']
    def parts(vector,y,x=800):
        n=b.node('ShaderNodeSeparateXYZ',(x,y));b.feed(n.inputs['Vector'],vector)
        return n.outputs['X'],n.outputs['Y'],n.outputs['Z']
    def length(vector,y):
        n=b.node('ShaderNodeVectorMath',(600,y),operation='LENGTH');b.feed(n.inputs['Vector'],vector)
        return n.outputs['Value']
    def where(test,yes,no,y):
        n=b.node('GeometryNodeSwitch',(1600,y),input_type='FLOAT')
        b.feed(n.inputs['Switch'],test);b.feed(n.inputs['True'],yes);b.feed(n.inputs['False'],no)
        return n.outputs['Output']
    before,has_before=neighbour(-1,y0-300);after,has_after=neighbour(1,y0-450)
    chord_in=b.vmath('SUBTRACT',point,at(point,before,y0-300,'FLOAT_VECTOR'),(600,y0-300))
    chord_out=b.vmath('SUBTRACT',at(point,after,y0-450,'FLOAT_VECTOR'),point,(600,y0-450))
    ix,iy,_z=parts(chord_in,y0-300);ox,oy,_z=parts(chord_out,y0-450)
    both=mul(has_before,has_after)
    turn=mul(b.math('ARCTAN2',sub(mul(ix,oy),mul(iy,ox)),add(mul(ix,ox),mul(iy,oy))),both)
    size=b.math('ABSOLUTE',turn)
    joint=b.math('MAXIMUM',b.math('GREATER_THAN',size,JOINT),sub(1,both))       # it turns, or it ends the guide
    corner=mul(mul(both,all_sharp),
               mul(b.math('GREATER_THAN',size,CORNER_FROM-1e-4),b.math('LESS_THAN',size,CORNER_TO+1e-4)))
    tau=mul(b.math('TANGENT',mul(size,.5)),corner)
    left=b.math('GREATER_THAN',turn,0)
    # the stretch of each run beside it that a corner's mitre takes, on the left and on the right (inside the turn)
    end=mul(sub(1,both),end_take)
    takes=(add(mul(mul(reach_l,tau),left),end),add(mul(mul(reach_r,tau),sub(1,left)),end))
    # held once, so what reads them at other points does not work them out again
    of_point=b.node('GeometryNodeCurveOfPoint',(-200,y0-600))
    gap=length(chord_in,y0-600)
    held,c=api._capture(b,(1000,y0),guide,[
        ('Joint',joint),('Corner',corner),('Signed',sub(mul(left,2),1)),('Tau',tau),('Take L',takes[0]),
        ('Take R',takes[1]),('Index',here),('Gap',gap),
        ('Step',mul(gap,b.math('GREATER_THAN',of_point.outputs['Index in Curve'],.5)))])
    joint=c['Joint']
    # along each spline: how far each point lies from the spline's first point (the chords between, a loop's closing
    # chord last), how far it is round a loop, and how many points turning JOINT or more there are up to this one, in
    # its spline and in the whole guide...
    run=b.node('GeometryNodeAccumulateField',(1200,y0-600),data_type='FLOAT_VECTOR',domain='POINT')
    b.feed(run.inputs['Value'],b.xyz(c['Step'],c['Gap'],joint,(1000,y0-750)))
    b.feed(run.inputs['Group ID'],of_point.outputs['Curve Index'])
    along,_y,rank=parts(run.outputs['Leading'],y0-600,1400)
    _x,loop,count=parts(run.outputs['Total'],y0-750,1400)
    every=b.node('GeometryNodeAccumulateField',(1200,y0-900),data_type='FLOAT',domain='POINT')
    b.feed(every.inputs['Value'],joint)
    so_far=every.outputs['Leading']
    first=sub(so_far,rank)                          # its spline's first turning point, in the list of them all
    # ...and the list: the turning points alone, in order, each with its index
    only=b.node('GeometryNodeDeleteGeometry',(1400,y0-1050),domain='POINT')
    b.feed(only.inputs['Geometry'],held);b.feed(only.inputs['Selection'],b.math('LESS_THAN',joint,.5))
    def turning(place,y):
        n=b.node('GeometryNodeSampleIndex',(1800,y),data_type='FLOAT',domain='POINT')
        b.feed(n.inputs['Geometry'],only.outputs['Geometry']);b.feed(n.inputs['Value'],c['Index'])
        b.feed(n.inputs['Index'],b.math('ROUND',place))
        return b.math('ROUND',n.outputs['Value'])
    cyclic=b.node('GeometryNodeInputSplineCyclic',(-200,y0-1200)).outputs['Cyclic']
    loops=mul(cyclic,b.math('GREATER_THAN',count,.5))          # a loop that turns somewhere: round it if need be
    on_ahead=b.math('LESS_THAN',rank,sub(count,.5))            # a turning point lies ahead of it in its spline
    on_behind=b.math('GREATER_THAN',sub(rank,joint),.5)        # ...behind it
    ways=[]
    # ahead: the next in the list, else round the loop to the spline's first; behind: the one before it in the list
    # (itself left out), else round the loop to the spline's last
    for k,(on,place,place_round) in enumerate(((on_ahead,so_far,first),
                                               (on_behind,sub(sub(so_far,joint),1),add(first,sub(count,1))))):
        y=y0-1350-k*300
        j=turning(where(on,place,place_round,y),y)
        there=at(along,j,y-100)
        d=where(on,sub(there,along),add(sub(loop,along),there),y-100) if k==0 else \
            where(on,sub(along,there),add(along,sub(loop,there)),y-100)
        ways.append((j,d,b.math('MAXIMUM',on,loops)))
    # a corner is mitred where each run beside it is at least as long as what its two ends take, on each side
    fits=1
    for k,(j,d,found) in enumerate(ways):
        room=add(d,mul(I['Tile'],.01))
        for side,take in enumerate((c['Take L'],c['Take R'])):
            theirs=mul(found,at(take,j,y0-2000-k*200-side*100))
            fits=mul(fits,sub(1,b.math('LESS_THAN',room,add(take,theirs))))
    values=[('Corner Tau',mul(mul(c['Tau'],fits),c['Signed']))]
    for label,(j,d,found) in zip(('Ahead','Behind'),ways):
        values+=[(label+' J',sub(mul(found,add(j,1)),1)),(label+' D',mul(found,d))]
    geometry,v=api._capture(b,(2200,y0),held,values)
    def store(geometry,name,value,x,kind='FLOAT'):
        n=b.node('GeometryNodeStoreNamedAttribute',(x,y0),data_type=kind,domain='POINT')
        n.inputs['Name'].default_value=name
        b.feed(n.inputs['Geometry'],geometry);b.feed(n.inputs['Value'],value)
        return n.outputs['Geometry']
    geometry=store(geometry,'_ps1_corner_tau',v['Corner Tau'],2400)
    for k,(name,label) in enumerate((('_ps1_corner_ahead','Ahead'),('_ps1_corner_behind','Behind'))):
        geometry=store(geometry,name,b.xyz(v[label+' J'],v[label+' D'],0,(2400,y0-300-k*150)),2600+k*200,'FLOAT_VECTOR')
    # none of it is worked out for a guide with no corner to mitre (a smooth one, or every turn gentle or too sharp):
    # the guide goes on as it was, and every field read from these attributes is 0 there
    any_corner=b.node('GeometryNodeAttributeStatistic',(2800,y0-300),data_type='FLOAT',domain='POINT')
    b.feed(any_corner.inputs['Geometry'],held);b.feed(any_corner.inputs['Attribute'],c['Corner'])
    pick=b.node('GeometryNodeSwitch',(3000,y0),input_type='GEOMETRY')
    b.feed(pick.inputs['Switch'],b.math('GREATER_THAN',any_corner.outputs['Max'],.5))
    b.feed(pick.inputs['True'],geometry);b.feed(pick.inputs['False'],guide)
    sharp=b.node('GeometryNodeSwitch',(3200,y0),input_type='GEOMETRY')      # nor looked for on a guide not all sharp
    b.feed(sharp.inputs['Switch'],b.math('GREATER_THAN',all_sharp,.5))
    b.feed(sharp.inputs['True'],pick.outputs['Output']);b.feed(sharp.inputs['False'],guide)
    return sharp.outputs['Output']


def _mitre_fields(b,api,guide,I,cap,is_ridge):
    """(version 17) What the sweep's points need for the mitre inside the nearest mitred corner (_terrain_corners)
    ahead of and behind each ring of a cliff's, mountain's or ridge's guide: the corner's signed tan(turn / 2) (0: no
    mitred corner there), its distance, its Base Z, height factor and narrower fit (a ridge's saddle), a ridge's End
    Factor there, and how much of the cross-section's reach it keeps inside its turn (W: its fit there, a ridge's
    End Width too); the ring's own signed tan(turn / 2) and widening along its mitre (1 / cos(turn / 2)) when it is a
    mitred corner, and the unit chords into and out of it. Read before the fits are dropped."""
    def mul(a,c):return b.math('MULTIPLY',a,c)
    def add(a,c):return b.math('ADD',a,c)
    def sub(a,c):return b.math('SUBTRACT',a,c)
    y0=9800
    def attr(name,y,kind='FLOAT'):
        n=b.node('GeometryNodeInputNamedAttribute',(1000,y),data_type=kind);n.inputs['Name'].default_value=name
        return n.outputs['Attribute']
    def at(value,index,y,kind='FLOAT'):
        n=b.node('GeometryNodeFieldAtIndex',(1200,y),data_type=kind,domain='POINT')
        b.feed(n.inputs['Index'],index);b.feed(n.inputs['Value'],value)
        return n.outputs['Value']
    def parts(vector,y):
        n=b.node('ShaderNodeSeparateXYZ',(1000,y));b.feed(n.inputs['Vector'],vector)
        return n.outputs['X'],n.outputs['Y']
    tau=attr('_ps1_corner_tau',y0)
    fit_l,fit_r=attr('_ps1_fit_left',y0-150),attr('_ps1_fit_right',y0-300)
    fields=[]
    for k,(label,name) in enumerate((('Ahead','_ps1_corner_ahead'),('Behind','_ps1_corner_behind'))):
        y=y0-600-k*900
        j,d=parts(attr(name,y,'FLOAT_VECTOR'),y)
        jj=b.math('ROUND',b.math('MAXIMUM',j,0))
        theirs=mul(at(tau,jj,y),b.math('GREATER_THAN',j,-.5))
        fl,fr=at(fit_l,jj,y-100),at(fit_r,jj,y-200)
        inside=b.node('GeometryNodeSwitch',(1400,y),input_type='FLOAT')
        b.feed(inside.inputs['Switch'],b.math('GREATER_THAN',theirs,0));b.feed(inside.inputs['True'],fl)
        b.feed(inside.inputs['False'],fr)
        keep=inside.outputs['Output']
        if is_ridge:
            end=at(cap['End Factor'],jj,y-300)
            keep=mul(keep,add(I['End Width'],mul(sub(1,I['End Width']),end)))
            fields.append((label+' E',end))
        fields+=[(label+' Tau',theirs),(label+' D',d),(label+' Z',at(cap['Base Z'],jj,y-400)),
                 (label+' F',at(cap['Height Factor'],jj,y-500)),(label+' S',b.math('MINIMUM',fl,fr)),(label+' W',keep)]
    here=b.node('GeometryNodeInputIndex',(400,y0-2400)).outputs['Index']
    point=b.node('GeometryNodeInputPosition',(400,y0-2550)).outputs['Position']
    def chord(offset,y):
        n=b.node('GeometryNodeOffsetPointInCurve',(600,y));n.inputs['Offset'].default_value=offset
        pick=b.node('GeometryNodeSwitch',(800,y),input_type='INT')
        b.feed(pick.inputs['Switch'],n.outputs['Is Valid Offset']);b.feed(pick.inputs['True'],n.outputs['Point Index'])
        b.feed(pick.inputs['False'],here)
        other=at(point,pick.outputs['Output'],y,'FLOAT_VECTOR')
        v=b.vmath('SUBTRACT',other,point,(1400,y)) if offset>0 else b.vmath('SUBTRACT',point,other,(1400,y))
        return parts(b.vmath('NORMALIZE',v,None,(1600,y)),y)
    inx,iny=chord(-1,y0-2400);outx,outy=chord(1,y0-2700)
    fields+=[('Own Tau',tau),('Scale',b.math('SQRT',add(1,mul(tau,tau)))),
             ('In X',inx),('In Y',iny),('Out X',outx),('Out Y',outy)]
    return api._capture(b,(1800,y0),guide,fields)


def all_sharp(curve):
    """True when every point of a Bezier guide is sharp (both handles Vector), as the spline groups read it: a traced
    guide, or Sharp Handles on every point."""
    points=[p for sp in curve.splines for p in sp.bezier_points]
    return bool(points) and all(sp.type=='BEZIER' for sp in curve.splines) and all(
        p.handle_left_type=='VECTOR' and p.handle_right_type=='VECTOR' for p in points)


def rings_on_points(s,curve):
    """True when the group stands its rings on the guide's own points: Rings at Guide Points, or a guide with only
    sharp points (version 16 for a wall, 17 for a cliff, mountain or ridge), as the group reads it."""
    return bool(s.guide_points) or all_sharp(curve)


def terrain_reaches(s):
    """(left, right): how far a cliff's, mountain's or ridge's cross-section reaches from its guide on each side, in
    scene units, as the group builds its profile (a positive x lies right of the guide)."""
    if s.kind=='RIDGE':
        foot=ridge_foot(s)
        return foot,foot
    t=s.tile;h=s.height*t;lean=math.tan(s.lean)*h;lh=s.ledge_height
    shoulder=lean*.85+s.ledge*t;ridge=shoulder+s.ridge*t
    side=1 if s.side=='RIGHT' else -1
    xs=[x*side for x in (0,lean*lh,lean*lh+s.ledge*t,shoulder,ridge,ridge+s.back*t)]
    return max(max(-x for x in xs),0.0),max(max(xs),0.0)


def terrain_mitres(s,rings,cyclic):
    """(version 17) _terrain_corners' copy, for the sidebar and the drag handles: for each ring of a cliff's,
    mountain's or ridge's guide whose points are all sharp (so its rings stand on them), the signed tan(turn / 2) where
    the group mitres it (positive turning left), else 0. `rings` are the ring points in order."""
    n=len(rings)
    if s.kind not in ('CLIFF','MOUNTAIN','RIDGE') or n<3:return [0.0]*n
    flat=[(p[0],p[1]) for p in rings]
    reach_l,reach_r=terrain_reaches(s)
    end=s.end_taper*s.tile if s.kind=='RIDGE' else 0.0
    def near(k,offset):
        j=k+offset
        return j%n if cyclic else (j if 0<=j<n else None)
    joint,taus,takes,turns=[],[],[],[]
    for k in range(n):
        a,c=near(k,-1),near(k,1)
        if a is None or c is None:                  # an open end: it ends a run (a ridge's takes its End Taper)
            joint.append(True);taus.append(0.0);takes.append((end,end));turns.append(0.0)
            continue
        ix,iy=flat[k][0]-flat[a][0],flat[k][1]-flat[a][1];ox,oy=flat[c][0]-flat[k][0],flat[c][1]-flat[k][1]
        turn=math.atan2(ix*oy-iy*ox,ix*ox+iy*oy);size=abs(turn)
        tau=math.tan(size/2) if CORNER_FROM-1e-4<size<CORNER_TO+1e-4 else 0.0
        joint.append(size>JOINT);taus.append(tau);turns.append(turn)
        takes.append((reach_l*tau,0.0) if turn>0 else (0.0,reach_r*tau))
    out=[0.0]*n
    for k in range(n):
        if not taus[k]:continue
        fits=True
        for way in (1,-1):
            # the nearest point ahead (behind) that turns or ends the guide, round a loop if need be (at worst the
            # corner itself, all the way round)
            j=k;d=0.0
            for _ in range(n):
                nxt=near(j,way)
                d+=math.hypot(flat[nxt][0]-flat[j][0],flat[nxt][1]-flat[j][1]);j=nxt
                if joint[j]:break
            room=d+.01*s.tile
            for side in (0,1):
                if room<takes[k][side]+takes[j][side]:fits=False
        if fits:out[k]=taus[k] if turns[k]>0 else -taus[k]
    return out


def terrain_mitre_touched(s,rings,cyclic,mitres):
    """(version 17) For each ring, True where a mitre moves its points (the drag handles keep off them): a mitred
    corner's ring, and a ring within the mitre inside its turn (the reach there times tan(turn / 2), plus CORNER_SNAP
    of a Spacing). `mitres`: terrain_mitres at the rings."""
    n=len(rings)
    touched=[bool(m) for m in mitres]
    if not any(touched):return touched
    reach_l,reach_r=terrain_reaches(s)
    snap=CORNER_SNAP*max(s.segment_length*s.tile,1e-4)
    flat=[(p[0],p[1]) for p in rings]
    def near(k,offset):
        j=k+offset
        return j%n if cyclic else (j if 0<=j<n else None)
    for k,m in enumerate(mitres):
        reach=reach_l if m>0 else reach_r
        if not m or reach<=0:continue
        for step in (-1,1):
            j=k;gone=0.0
            for _ in range(n):
                nxt=near(j,step)
                if nxt is None or nxt==k:break
                gone+=math.hypot(flat[nxt][0]-flat[j][0],flat[nxt][1]-flat[j][1])
                if gone>reach*abs(m)+snap:break
                touched[nxt]=True;j=nxt
    return touched


def group_for(kind):
    """make_group for a shape kind."""
    return make_group(kind=='WALL',kind=='RIDGE')


def _build_group(ng,wall,is_ridge=False):
    """The Wall (wall), Mountain Ridge (is_ridge) or Cliff / Mountain group, built into the new group `ng`. A ridge is
    the terrain group with a cross-section on both sides of the guide (the crest) and its open ends brought down: every
    node a cliff's group has is made the same way, in the same order, so the two stay one design."""
    tag='RIDGE' if is_ridge else 'WALL' if wall else 'TERRAIN'
    api=core()
    ng['ps1_spline_shape']=VERSION;ng['ps1_shape_profile']=tag;ng.is_modifier=True
    ng.interface.new_socket('Geometry',in_out='OUTPUT',socket_type='NodeSocketGeometry')
    ng.interface.new_socket('Geometry',in_out='INPUT',socket_type='NodeSocketGeometry')
    floats={'Height':6,'Width':1,'Lean':.1,'Ledge':1,'Ledge Height':.45,'Ridge':1,'Back':6,'Back Height':.15,
            'Variation':0,'Peak Spacing':10,'Spacing':1.5,'Side':1,'Tile':2.048}
    others={'Profile Courses':('NodeSocketBool',True,None,None,
                'Add rows across each profile span while keeping its original corners. Off: original broad strips'),
            'Profile Spacing':('NodeSocketFloat',0,0,1000000,
                '0: match ring spacing. Otherwise target distance between rows across walls and slopes'),
            'Irregularity':('NodeSocketFloat',0,0,1,
                '0: one regular wave (as version 2). Towards 1: each peak its own height and width, from Seed'),
            'Seed':('NodeSocketInt',0,0,1000000,'Which set of peak heights and widths'),
            'Sharpness':('NodeSocketFloat',.5,0,1,'0: rounded hills. 1: pointed rock peaks'),
            'Spire Chance':('NodeSocketFloat',0,0,1,
                'How often a peak becomes a tall narrow spire (with Irregularity above 0)'),
            'Tint':('NodeSocketColor',(0.5,0.5,0.5,1.0),None,None,
                'Base vertex colour (0.5 grey is neutral in PS1 encoding), lit 0.7 on the sides up to 1.0 on level tops'),
            'Rings at Guide Points':('NodeSocketBool',False,None,None,
                'A ring on every guide point, each span between them cut into rows about Spacing apart: a guide '
                'traced from edges keeps their vertices, so Bake and Join welds the foot onto them. Off: rings '
                'every Spacing along the guide'),
            'Level Rows':('NodeSocketBool',False,None,None,
                'Cliffs and mountains: the rows below Level Below run level all the way round, over the peaks too, '
                'so textures layered up the slope line up; the rows above rise into the peaks. Off: every row rises '
                'and falls with the peaks. Walls ignore it'),
            'Level Below':('NodeSocketFloat',.5,0,1,
                'With Level Rows: the share of the height whose rows stay level, at the height of the lowest peak')}
    if is_ridge:
        others.update({'End Taper':('NodeSocketFloat',12.288,0,1000000,RIDGE_HINTS['End Taper']),
                       'End Width':('NodeSocketFloat',.5,0,1,RIDGE_HINTS['End Width']),
                       'Saddle':('NodeSocketFloat',1.,0,1,RIDGE_HINTS['Saddle'])})
    hints=dict(SHAPE_HINTS,**RIDGE_HINTS) if is_ridge else SHAPE_HINTS
    named=[name for _title,_hint,_closed,names in PANELS[tag] for name in names]
    if sorted(named)!=sorted(list(floats)+list(others)) or len(named)!=len(set(named)):
        raise RuntimeError('PS1 Level Tools: the panels and the inputs of the spline shape group do not match')
    for title,hint,closed,names in PANELS[tag]:
        panel=api._iface_panel(ng,title,hint,closed)
        for name in names:
            if name in floats:api._iface_input(ng,name,'NodeSocketFloat',floats[name],desc=hints[name],parent=panel)
            else:
                kind,default,lo,hi,desc=others[name]
                api._iface_input(ng,name,kind,default,lo,hi,desc,parent=panel)
    b=api._NB(ng)
    # Sockets are addressed by name, never by position: positions change between Blender versions (5.2 put a Mode
    # socket in the middle of Resample Curve and Set Curve Normal, and a Scale socket before Curve to Mesh's Fill Caps).
    # Where a name is not enough, the identifier is the same in both: Boolean Math names its two inputs alike, so the
    # second is 'Boolean_001'; Set Shade Smooth and Set Spline Cyclic have a 'Geometry' socket (5.2 shows it as 'Mesh'
    # and 'Curve'); and a Mix node keeps one 'A', 'B', 'Factor' and 'Result' available for its data type.
    gi=b.node('NodeGroupInput',(-1400,500));go=b.node('NodeGroupOutput',(2100,500));I=gi.outputs
    def mul(a,c):return b.math('MULTIPLY',a,c)
    def add(a,c):return b.math('ADD',a,c)
    def sub(a,c):return b.math('SUBTRACT',a,c)
    def div(a,c):return b.math('DIVIDE',a,c)
    def capture(geometry,fields,loc):return api._capture(b,loc,geometry,fields)   # (geometry, {name: output})
    res=b.node('GeometryNodeResampleCurve',(-1200,500))
    # (version 14) the ring count worked out here, floor(length / Spacing + RING_EPS) + 1 (at least 2), not by Resample
    # Curve's Length mode, whose single-precision division flipped either way on a guide a whole number of Spacings
    # long; the drag arrows use the same formula (live_handles), so they stand on the rings built
    api._set_menu_or_prop(res,'Mode','Count','mode','COUNT')
    span=b.node('GeometryNodeSplineLength',(-1400,350)).outputs['Length']
    count=b.math('MAXIMUM',add(b.math('FLOOR',add(div(span,b.math('MAXIMUM',I['Spacing'],.0001)),RING_EPS)),1),2)
    b.feed(res.inputs['Curve'],I['Geometry']);b.feed(res.inputs['Count'],count)
    # Rings at Guide Points (version 7): the guide's own points stay (Set Spline Type to Poly keeps the control
    # points, and a traced guide's vector handles make its spans straight), each span cut into rows about Spacing
    # long, so the rings stand on the vertices a guide was traced from and the foot welds onto them.
    poly=b.node('GeometryNodeCurveSplineType',(-1400,800),spline_type='POLY')
    b.feed(poly.inputs['Curve'],I['Geometry'])
    following=b.node('GeometryNodeOffsetPointInCurve',(-1600,1000));following.inputs['Offset'].default_value=1
    point_at=b.node('GeometryNodeFieldAtIndex',(-1400,1000),data_type='FLOAT_VECTOR',domain='POINT')
    here_at=b.node('GeometryNodeInputPosition',(-1600,1150)).outputs['Position']
    b.feed(point_at.inputs['Index'],following.outputs['Point Index']);b.feed(point_at.inputs['Value'],here_at)
    span=b.node('ShaderNodeVectorMath',(-1200,1000),operation='DISTANCE')
    b.feed(span.inputs['Vector'],point_at.outputs['Value']);b.feed(api._socket_by_identifier(span.inputs,'Vector_001'),here_at)
    cuts=b.math('MAXIMUM',sub(b.math('ROUND',div(span.outputs['Value'],b.math('MAXIMUM',I['Spacing'],.0001))),1),0)
    cuts=mul(cuts,following.outputs['Is Valid Offset'])      # the last point of an open guide starts no span
    cut=b.node('GeometryNodeSubdivideCurve',(-1000,800))
    b.feed(cut.inputs['Curve'],poly.outputs['Curve']);b.feed(cut.inputs['Cuts'],cuts)
    rings=b.node('GeometryNodeSwitch',(-800,650),input_type='GEOMETRY')
    on_points=I['Rings at Guide Points']
    # (version 16) a wall whose guide has only sharp points (vector handles: a traced guide, or Sharp Handles on
    # every point) has its rings on those points whatever the switch says, so each corner has a ring to mitre.
    # Evenly spaced rings stepped over a corner and cut it short. (version 17) A cliff's, mountain's or ridge's too,
    # so each corner has a ring to mitre the inside of its turn on
    sharp=b.node('GeometryNodeCurveHandleTypeSelection',(-1600,1400),handle_type='VECTOR',mode={'LEFT','RIGHT'})
    fewest=b.node('GeometryNodeAttributeStatistic',(-1400,1400),data_type='FLOAT',domain='POINT')
    b.feed(fewest.inputs['Geometry'],I['Geometry']);b.feed(fewest.inputs['Attribute'],sharp.outputs['Selection'])
    either=b.node('FunctionNodeBooleanMath',(-1000,1400),operation='OR')
    b.feed(either.inputs['Boolean'],I['Rings at Guide Points'])
    all_sharp=b.math('GREATER_THAN',fewest.outputs['Min'],.5)
    b.feed(api._socket_by_identifier(either.inputs,'Boolean_001'),all_sharp)
    on_points=either.outputs['Boolean']
    b.feed(rings.inputs['Switch'],on_points)
    b.feed(rings.inputs['False'],res.outputs['Curve']);b.feed(rings.inputs['True'],cut.outputs['Curve'])
    pos=b.node('GeometryNodeInputPosition',(-1400,200))
    sep=b.node('ShaderNodeSeparateXYZ',(-1200,200));b.feed(sep.inputs['Vector'],pos.outputs['Position'])
    radius=b.node('GeometryNodeInputRadius',(-1400,50))
    distance=b.node('GeometryNodeSplineParameter',(-1400,-100))
    peaks=add(1,mul(I['Variation'],b.math('SINE',mul(div(distance.outputs['Length'],I['Peak Spacing']),math.tau))))
    peaks=_irregular_peaks(b,I,distance.outputs['Length'],peaks)
    ring_fields=[('Base Z',sep.outputs['Z']),('Height Factor',mul(radius.outputs['Radius'],peaks)),
                 ('Distance',distance.outputs['Length'])]
    if is_ridge:
        # An open ridge comes down to the ground within End Taper of each end (smoothstep), so it has no open
        # cross-section to cap: the last ring lies on the ground. A closed ridge (a ring of mountains) has no ends.
        spline_length=b.node('GeometryNodeSplineLength',(-1600,-450)).outputs['Length']
        near_end=b.math('MINIMUM',distance.outputs['Length'],sub(spline_length,distance.outputs['Length']))
        x=b.math('MINIMUM',b.math('MAXIMUM',div(near_end,b.math('MAXIMUM',I['End Taper'],.0001)),0),1)
        eased=mul(mul(x,x),sub(3,mul(x,2)))
        ends=b.node('GeometryNodeSwitch',(-1300,-450),input_type='FLOAT')
        b.feed(ends.inputs['Switch'],b.node('GeometryNodeInputSplineCyclic',(-1600,-550)).outputs['Cyclic'])
        b.feed(ends.inputs['False'],eased);ends.inputs['True'].default_value=1.0
        ring_fields.append(('End Factor',ends.outputs['Output']))
    cap_geo,cap=capture(rings.outputs['Output'],ring_fields,(-1000,500))
    flat=b.node('GeometryNodeSetPosition',(-800,500))
    b.feed(flat.inputs['Geometry'],cap_geo);b.feed(flat.inputs['Position'],b.xyz(sep.outputs['X'],sep.outputs['Y'],0,(-1000,200)))
    normal=b.node('GeometryNodeSetCurveNormal',(-600,500))
    api._set_menu_or_prop(normal,'Mode','Z Up','mode','Z_UP');b.feed(normal.inputs['Curve'],flat.outputs['Geometry'])
    unit=b.node('GeometryNodeSetCurveRadius',(-400,500))
    b.feed(unit.inputs['Curve'],normal.outputs['Curve']);unit.inputs['Radius'].default_value=1
    tilt=b.node('GeometryNodeSetCurveTilt',(-200,500))
    b.feed(tilt.inputs['Curve'],unit.outputs['Curve']);tilt.inputs['Tilt'].default_value=0
    # The profile lies in XY; negative Y becomes vertical up during the sweep.
    h=I['Height'];lh=I['Ledge Height'];lean=mul(I['Lean'],h)
    if wall:
        xs=[mul(I['Width'],-.5),mul(I['Width'],-.5),mul(I['Width'],.5),mul(I['Width'],.5),mul(I['Width'],-.5)]
        zs=[0,h,h,0,0]
    elif is_ridge:
        # Foot to foot across the guide, which runs down the middle of the crest: each side slopes from the crest's edge
        # (half Ridge out) down to a bench at Ledge Height, Ledge deep, and on to the foot, Back from the crest's edge.
        # The bench is held under 80% of Back, so the slope above and below it never runs backwards. Both slopes have
        # the same steepness: Height over (Back - Ledge).
        r=mul(I['Ridge'],.5);reach=I['Back']
        bench=b.math('MINIMUM',I['Ledge'],mul(reach,.8))
        run=sub(reach,bench)
        upper=add(r,mul(run,sub(1,lh)))
        outer=add(upper,bench)
        foot=add(r,reach)
        xs=[mul(foot,-1),mul(outer,-1),mul(upper,-1),mul(r,-1),r,upper,outer,foot]
        zs=[0,mul(h,lh),mul(h,lh),h,h,mul(h,lh),mul(h,lh),0]
    else:
        shoulder=add(mul(lean,.85),I['Ledge'])
        ridge=add(shoulder,I['Ridge'])
        xs=[0,mul(lean,lh),add(mul(lean,lh),I['Ledge']),shoulder,ridge,add(ridge,I['Back'])]
        xs=[mul(x,I['Side']) for x in xs]
        zs=[0,mul(h,lh),mul(h,lh),mul(h,.85),h,mul(h,I['Back Height'])]
    # Subdivide each original straight profile span independently. Resampling the whole
    # profile would move or omit its corners and round the ledge/ridge silhouette.
    course_size=b.math('MAXIMUM',I['Profile Spacing'],.0001)
    spacing=b.node('GeometryNodeSwitch',(-1400,-1100),input_type='FLOAT')
    b.feed(spacing.inputs['Switch'],b.math('GREATER_THAN',I['Profile Spacing'],0))
    b.feed(spacing.inputs['False'],b.math('MAXIMUM',I['Spacing'],.0001))
    b.feed(spacing.inputs['True'],course_size)
    counts=[]
    for i in range(len(xs)-1):
        dx,dz=sub(xs[i+1],xs[i]),sub(zs[i+1],zs[i])
        distance=b.math('SQRT',add(mul(dx,dx),mul(dz,dz)))
        count=b.math('MAXIMUM',b.math('ROUND',div(distance,spacing.outputs['Output'])),1)
        switch=b.node('GeometryNodeSwitch',(-1200,-1100-i*150),input_type='INT')
        b.feed(switch.inputs['Switch'],I['Profile Courses'])
        b.feed(switch.inputs['False'],1);b.feed(switch.inputs['True'],count)
        counts.append(switch.outputs['Output'])
    total=0 if wall else 1
    for count in counts:total=add(total,count)
    line=b.node('GeometryNodeMeshLine',(-1200,-600));b.feed(line.inputs['Count'],total)
    index=b.node('GeometryNodeInputIndex',(-1400,-800)).outputs['Index']
    def at(values):
        result=values[0];start=0
        for i,count in enumerate(counts):
            f=b.math('MINIMUM',b.math('MAXIMUM',div(sub(index,start),count),0),1)
            result=add(result,mul(sub(values[i+1],values[i]),f))
            start=add(start,count)
        return result
    pset=b.node('GeometryNodeSetPosition',(-600,-600))
    b.feed(pset.inputs['Geometry'],line.outputs['Mesh']);b.feed(pset.inputs['Position'],b.xyz(at(xs),mul(at(zs),-1),0,(-800,-800)))
    m2c=b.node('GeometryNodeMeshToCurve',(-400,-600));b.feed(m2c.inputs['Mesh'],pset.outputs['Geometry'])
    cyclic=b.node('GeometryNodeSetSplineCyclic',(-200,-600))
    b.feed(cyclic.inputs['Geometry'],m2c.outputs['Curve']);cyclic.inputs['Cyclic'].default_value=wall
    profile_distance=b.node('GeometryNodeSplineParameter',(-200,-900))
    profile_pos=b.node('GeometryNodeInputPosition',(-200,-1050))
    profile_y=b.node('ShaderNodeSeparateXYZ',(0,-1050));b.feed(profile_y.inputs['Vector'],profile_pos.outputs['Position'])
    pc_geo,pc=capture(cyclic.outputs['Geometry'],[('Profile Height',mul(profile_y.outputs['Y'],-1)),
                               ('Profile Distance',profile_distance.outputs['Length'])],(200,-600))
    # Inside a bend the cross-section's far points would pass the centre of the bend and fold the surface back on
    # itself (a near-fold left a T-junction in the default Mountain; a large one hid hundreds of faces). Where a
    # cliff's or mountain's cross-section would reach past BEND_MARGIN of the bend's radius (0.7 since version 13, 0.85 before), its inside half is narrowed
    # evenly to fit, so away from tight bends nothing moves (version 6). The bend is the turn of the guide's tangent
    # across a point's neighbours.
    guide=tilt.outputs['Curve']          # a wall's thickness is far inside any bend: walls skip this
    if not wall:
        tangent=b.node('GeometryNodeInputTangent',(-200,1100)).outputs['Tangent']
        point=b.node('GeometryNodeInputPosition',(-200,1250)).outputs['Position']
        here=b.node('GeometryNodeInputIndex',(-200,1400)).outputs['Index']
        def neighbour(offset,y):
            n=b.node('GeometryNodeOffsetPointInCurve',(0,y));n.inputs['Offset'].default_value=offset
            pick=b.node('GeometryNodeSwitch',(200,y),input_type='INT')
            b.feed(pick.inputs['Switch'],n.outputs['Is Valid Offset']);b.feed(pick.inputs['True'],n.outputs['Point Index'])
            b.feed(pick.inputs['False'],here)
            return pick.outputs['Output']
        def at(value,index,y):
            n=b.node('GeometryNodeFieldAtIndex',(400,y),data_type='FLOAT_VECTOR',domain='POINT')
            b.feed(n.inputs['Index'],index);b.feed(n.inputs['Value'],value)
            return n.outputs['Value']
        before,after=neighbour(-1,1100),neighbour(1,1300)
        depth=0.
        for x in xs:depth=b.math('MAXIMUM',depth,b.math('ABSOLUTE',x))       # the cross-section's reach from the guide
        # (version 17) and on each side (a positive x lies right of the guide)
        reach_l,reach_r=0.,0.
        for x in xs:
            reach_l=b.math('MAXIMUM',reach_l,mul(x,-1));reach_r=b.math('MAXIMUM',reach_r,x)
        guide=_terrain_corners(b,api,guide,I,all_sharp,reach_l,reach_r,I['End Taper'] if is_ridge else 0.)
        # (version 17) a mitred corner is no bend: its ring keeps its reach, and a ring beside it reads the corner's
        # chord to it in place of the corner's tangent (the bisector)
        mitred=b.node('GeometryNodeInputNamedAttribute',(-200,1550),data_type='FLOAT')
        mitred.inputs['Name'].default_value='_ps1_corner_tau'
        is_mitred=b.math('GREATER_THAN',b.math('ABSOLUTE',mitred.outputs['Attribute']),1e-6)
        def mitred_at(index,y):
            n=b.node('GeometryNodeFieldAtIndex',(400,y),data_type='FLOAT',domain='POINT')
            b.feed(n.inputs['Index'],index);b.feed(n.inputs['Value'],is_mitred)
            return n.outputs['Value']
        def chord_or(tangent_there,mitred_there,chord,y):
            n=b.node('GeometryNodeSwitch',(500,y),input_type='VECTOR')
            b.feed(n.inputs['Switch'],b.math('GREATER_THAN',mitred_there,.5))
            b.feed(n.inputs['True'],b.vmath('NORMALIZE',chord,None,(400,y-50)));b.feed(n.inputs['False'],tangent_there)
            return n.outputs['Output']
        t0=b.node('ShaderNodeSeparateXYZ',(600,1100))
        b.feed(t0.inputs['Vector'],chord_or(at(tangent,before,1100),mitred_at(before,1000),
                                            b.vmath('SUBTRACT',point,at(point,before,950),(300,950)),1100))
        t1=b.node('ShaderNodeSeparateXYZ',(600,1300))
        b.feed(t1.inputs['Vector'],chord_or(at(tangent,after,1300),mitred_at(after,1200),
                                            b.vmath('SUBTRACT',at(point,after,1150),point,(300,1150)),1300))
        turn=b.math('ARCTAN2',sub(mul(t0.outputs['X'],t1.outputs['Y']),mul(t0.outputs['Y'],t1.outputs['X'])),
                    add(mul(t0.outputs['X'],t1.outputs['X']),mul(t0.outputs['Y'],t1.outputs['Y'])))
        span=b.node('ShaderNodeVectorMath',(800,1500),operation='LENGTH')
        b.feed(span.inputs['Vector'],b.vmath('SUBTRACT',at(point,after,1500),at(point,before,1700),(600,1500)))
        chord=span.outputs['Value']
        bend=div(turn,b.math('MAXIMUM',chord,.0001))          # signed: positive where the guide turns left
        bend=mul(bend,sub(1,is_mitred))
        # How much of its reach fits inside the bend at this point (1: all of it), for each side: a left turn narrows
        # what lies to the left of the guide, a right turn what lies to the right...
        fit=b.math('MINIMUM',div(BEND_MARGIN['RIDGE' if is_ridge else 'TERRAIN'],
                                  b.math('MAXIMUM',mul(b.math('ABSOLUTE',bend),depth),.000001)),1)
        left_turn=b.math('GREATER_THAN',bend,0)
        def where(condition,yes,no,y):
            n=b.node('GeometryNodeSwitch',(1000,y),input_type='FLOAT')
            b.feed(n.inputs['Switch'],condition);b.feed(n.inputs['True'],yes);b.feed(n.inputs['False'],no)
            return n.outputs['Output']
        sides=(('_ps1_fit_left',where(left_turn,fit,1.,1900)),('_ps1_fit_right',where(left_turn,1.,fit,2100)))
        geometry_in=guide
        for name,value in sides:
            store=b.node('GeometryNodeStoreNamedAttribute',(1200,1100),data_type='FLOAT',domain='POINT')
            store.inputs['Name'].default_value=name
            b.feed(store.inputs['Geometry'],geometry_in);b.feed(store.inputs['Value'],value)
            geometry_in=store.outputs['Geometry']
        # ...then eased along the guide, so the rows beside a tight bend narrow with it instead of crossing it: each
        # point takes the least fit within a cross-section's reach, plus a step for every point in between.
        steps=b.math('MINIMUM',b.math('MAXIMUM',b.math('CEIL',div(depth,b.math('MAXIMUM',I['Spacing'],.0001))),1),48)
        iterations=steps
        if is_ridge:
            # a ridge's saddle eases in over EASE times as many rings, so its crest dips gently into a bend
            steps=b.math('MINIMUM',mul(steps,EASE),48*EASE)
            iterations=steps
        else:
            # (version 11) while a cliff's or mountain's cross-section is held under SLOW of its reach (a sharp corner),
            # it eases back EASE times more slowly, so the rows beside the corner narrow gradually instead of folding
            # into each other; above that, as before, so a gentle bend narrows exactly as it did
            iterations=b.math('MINIMUM',b.math('CEIL',mul(steps,1+SLOW*(EASE-1))),48*EASE)
        zone_in=b.node('GeometryNodeRepeatInput',(1400,1100));zone_out=b.node('GeometryNodeRepeatOutput',(2200,1100))
        zone_in.pair_with_output(zone_out)
        b.feed(zone_in.inputs['Iterations'],iterations);b.feed(zone_in.inputs['Geometry'],geometry_in)
        geometry_step=zone_in.outputs['Geometry']
        for name,_value in sides:
            current=b.node('GeometryNodeInputNamedAttribute',(1600,1300),data_type='FLOAT')
            current.inputs['Name'].default_value=name
            def eased(offset,y):
                n=b.node('GeometryNodeFieldAtIndex',(1800,y),data_type='FLOAT',domain='POINT')
                b.feed(n.inputs['Index'],neighbour(offset,y));b.feed(n.inputs['Value'],current.outputs['Attribute'])
                if is_ridge:
                    return add(n.outputs['Value'],div(1,steps))
                slow=b.math('LESS_THAN',n.outputs['Value'],SLOW)          # 1 while held under SLOW, else 0
                return add(n.outputs['Value'],div(1,mul(steps,add(1,mul(slow,EASE-1)))))
            lowest=b.math('MINIMUM',current.outputs['Attribute'],b.math('MINIMUM',eased(-1,1500),eased(1,1700)))
            step=b.node('GeometryNodeStoreNamedAttribute',(2000,1100),data_type='FLOAT',domain='POINT')
            step.inputs['Name'].default_value=name
            b.feed(step.inputs['Geometry'],geometry_step);b.feed(step.inputs['Value'],lowest)
            geometry_step=step.outputs['Geometry']
        b.feed(zone_out.inputs['Geometry'],geometry_step)
        finals=[]
        for name,_value in sides:
            final=b.node('GeometryNodeInputNamedAttribute',(2200,1300),data_type='FLOAT')
            final.inputs['Name'].default_value=name
            finals.append(final.outputs['Attribute'])
        txy=b.node('ShaderNodeSeparateXYZ',(600,900));b.feed(txy.inputs['Vector'],tangent)
        pxy=b.node('ShaderNodeSeparateXYZ',(600,700));b.feed(pxy.inputs['Vector'],point)
        eased_guide,bent=capture(zone_out.outputs['Geometry'],[
            ('Fit Left',finals[0]),('Fit Right',finals[1]),('Centre X',pxy.outputs['X']),('Centre Y',pxy.outputs['Y']),
            ('Left X',mul(txy.outputs['Y'],-1)),('Left Y',txy.outputs['X'])],(2400,1100))
        # (version 17) a guide with no mitred corner skips the mitre's fields: they read 0 there
        mitred_max=b.node('GeometryNodeAttributeStatistic',(2400,1500),data_type='FLOAT',domain='POINT')
        b.feed(mitred_max.inputs['Geometry'],eased_guide);b.feed(mitred_max.inputs['Attribute'],is_mitred)
        any_mitred=b.math('GREATER_THAN',mitred_max.outputs['Max'],.5)
        def unless_mitred(made,plain,y):
            n=b.node('GeometryNodeSwitch',(2600,y),input_type='GEOMETRY')
            b.feed(n.inputs['Switch'],any_mitred);b.feed(n.inputs['True'],made);b.feed(n.inputs['False'],plain)
            return n.outputs['Output']
        made,mitre=_mitre_fields(b,api,eased_guide,I,cap,is_ridge)
        eased_guide=unless_mitred(made,eased_guide,1500)
        drop=b.node('GeometryNodeRemoveAttribute',(2600,1100));b.feed(drop.inputs['Geometry'],eased_guide)
        drop.inputs['Pattern Mode'].default_value='Wildcard'
        drop.inputs['Name'].default_value='_ps1_fit_*'
        guide=drop.outputs['Geometry']
    if wall:
        guide,mitre=_wall_mitre(b,api,guide,I,cap)
    sweep=b.node('GeometryNodeCurveToMesh',(500,500))
    b.feed(sweep.inputs['Curve'],guide);b.feed(sweep.inputs['Profile Curve'],pc_geo)
    # Subdivided rectangular profiles need grid caps, rather than a single n-gon.
    sweep.inputs['Fill Caps'].default_value=False
    sweep.inputs['Scale'].default_value=1
    outpos=b.node('GeometryNodeSetPosition',(800,500))
    b.feed(outpos.inputs['Geometry'],sweep.outputs['Mesh'])
    swept=outpos.outputs['Geometry']
    if not wall:
        # (version 18) A ledge (a ridge's bench) narrower than LEDGE_MIN of a tile at a ring, set that thin or narrowed
        # in a bend, folds onto its edge nearer the guide there: its points are moved onto that edge's, the 0.02 weld
        # below joins them, and the faces on it go. Each ring decides for itself, so one that only narrows in a bend
        # comes to a point there, its last faces triangles at least LEDGE_MIN across. The swept mesh's points run ring
        # by ring, each ring's in the profile's order (Curve to Mesh), so a point's place in its ring is its index
        # modulo the profile's point count
        here=b.node('GeometryNodeInputIndex',(850,700)).outputs['Index']
        place=b.math('FLOORED_MODULO',here,total)
        ring=sub(here,place)
        position=b.node('GeometryNodeInputPosition',(850,850)).outputs['Position']
        def corner(n):                      # the place of the profile's corner n (where span n starts)
            start=0
            for count in counts[:n]:start=add(start,count)
            return start
        def ring_point(at,y):
            n=b.node('GeometryNodeFieldAtIndex',(1000,y),data_type='FLOAT_VECTOR',domain='POINT')
            b.feed(n.inputs['Index'],add(ring,at));b.feed(n.inputs['Value'],position)
            return n.outputs['Value']
        # (first corner, last corner, the one nearer the guide): a mountain's ledge runs out from the guide, a ridge's
        # two benches out from the crest
        benches=[(corner(1),corner(2),corner(2)),(corner(5),corner(6),corner(5))] if is_ridge else [(corner(1),corner(2),corner(1))]
        for i,(first,last,near) in enumerate(benches):
            y=700-i*400
            across=b.node('ShaderNodeVectorMath',(1150,y),operation='DISTANCE')
            b.feed(across.inputs['Vector'],ring_point(first,y))
            b.feed(api._socket_by_identifier(across.inputs,'Vector_001'),ring_point(last,y-100))
            thin=b.math('LESS_THAN',across.outputs['Value'],mul(I['Tile'],LEDGE_MIN))
            on=mul(b.math('GREATER_THAN',place,sub(first,.5)),b.math('LESS_THAN',place,add(last,.5)))
            fold=b.node('GeometryNodeSetPosition',(1300,y))
            b.feed(fold.inputs['Geometry'],swept);b.feed(fold.inputs['Selection'],mul(thin,on))
            b.feed(fold.inputs['Position'],ring_point(near,y-200))
            swept=fold.outputs['Geometry']
        # Inside a sharp corner the narrowing can squeeze the corners of neighbouring rings within a hair of each
        # other, each then lying on the other's edge (a T-junction): weld those (version 11). Rows are about a tile
        # apart, so nothing else is that close
        weld=b.node('GeometryNodeMergeByDistance',(950,350))
        b.feed(weld.inputs['Geometry'],swept);b.feed(weld.inputs['Distance'],mul(I['Tile'],.02))
        swept=weld.outputs['Geometry']
        # and an edge the narrowing squeezes under WELD2 of a tile is collapsed (version 12; Connected: only the two
        # ends of an edge merge, so no faces fold onto each other, as a wider weld of every close pair did): a ring a
        # hair before a sharp corner tilts its foot rows onto the row beside it. The shortest edge a shape is meant to
        # have is 0.1 tile (Ridge and Back Slope Depth at their least; a ledge under LEDGE_MIN has folded away above)
        weld2=b.node('GeometryNodeMergeByDistance',(950,200))
        weld2.inputs['Mode'].default_value='Connected'
        b.feed(weld2.inputs['Geometry'],swept);b.feed(weld2.inputs['Distance'],mul(I['Tile'],WELD2))
        swept=weld2.outputs['Geometry']
        drop_corner=b.node('GeometryNodeRemoveAttribute',(1100,200));b.feed(drop_corner.inputs['Geometry'],swept)
        drop_corner.inputs['Pattern Mode'].default_value='Wildcard'
        drop_corner.inputs['Name'].default_value='_ps1_corner_*'
        swept=drop_corner.outputs['Geometry']
    height_factor,base_z=cap['Height Factor'],cap['Base Z']
    if not wall:
        vertex=b.node('ShaderNodeSeparateXYZ',(600,1900))
        b.feed(vertex.inputs['Vector'],b.node('GeometryNodeInputPosition',(400,1900)).outputs['Position'])
        side=add(mul(sub(vertex.outputs['X'],bent['Centre X']),bent['Left X']),
                 mul(sub(vertex.outputs['Y'],bent['Centre Y']),bent['Left Y']))
        # The cross-section is narrowed evenly by its side's fit: its rows keep their spacing.
        on_left=b.math('GREATER_THAN',side,0)
        fitted=where(on_left,bent['Fit Left'],bent['Fit Right'],2300)
        if is_ridge:
            # and narrowed towards an open end, to End Width of itself at the very end
            fitted=mul(fitted,add(I['End Width'],mul(sub(1,I['End Width']),cap['End Factor'])))
        # (version 17) Inside a mitred corner ahead or behind (_terrain_corners), a point past the mitre, or within
        # CORNER_SNAP of a Spacing short of it, is brought back along its run onto it, at the corner's height and reach
        # there: so is every ring's point of that row, and they are welded into one, so the rows of the two runs meet
        # on the mitre. A mitred corner's own ring stands along its bisector: inside the turn it is widened onto the
        # mitre there
        snap=mul(b.math('MAXIMUM',I['Spacing'],.0001),-CORNER_SNAP)
        free=b.math('LESS_THAN',b.math('ABSOLUTE',mitre['Own Tau']),1e-6)
        def past(label):
            tau=mitre[label+' Tau']
            inside=b.math('GREATER_THAN',mul(side,b.math('SIGN',tau)),mul(I['Tile'],1e-5))
            gone=sub(mul(mul(b.math('ABSOLUTE',side),mitre[label+' W']),b.math('ABSOLUTE',tau)),mitre[label+' D'])
            return gone,mul(mul(inside,b.math('GREATER_THAN',gone,snap)),free)
        past_a,at_a=past('Ahead');past_b,at_b=past('Behind')
        use_b=mul(at_b,b.math('MAXIMUM',b.math('GREATER_THAN',past_b,past_a),sub(1,at_a)))
        use_a=mul(at_a,sub(1,use_b))
        def when_mitred(made,plain,y):
            # a guide with no mitred corner takes the plain value, without working out the mitre's at every point
            n=b.node('GeometryNodeSwitch',(1300,y),input_type='FLOAT')
            b.feed(n.inputs['Switch'],any_mitred);b.feed(n.inputs['True'],made);b.feed(n.inputs['False'],plain)
            return n.outputs['Output']
        def mitred(own,ahead,behind,y):
            return when_mitred(add(own,add(mul(use_a,sub(ahead,own)),mul(use_b,sub(behind,own)))),own,y)
        height_factor=mitred(height_factor,mitre['Ahead F'],mitre['Behind F'],2500)
        base_z=mitred(base_z,mitre['Ahead Z'],mitre['Behind Z'],2650)
    factor=height_factor
    if not wall:
        # Level Rows (version 10): a row at profile height p usually sits at p times the local height factor f, so it
        # rises and falls with the peaks. Below Level Below (a share c of the height) it sits at p times the lowest
        # factor anywhere along the guide instead, the same height all the way round; above c it eases from that up to
        # p times f at the top, so each peak still reaches its own height. The height never runs backwards (the factor
        # used only grows with p), so no row folds onto the one below.
        lowest=b.node('GeometryNodeAttributeStatistic',(200,800),data_type='FLOAT',domain='POINT')
        b.feed(lowest.inputs['Geometry'],cap_geo);b.feed(lowest.inputs['Attribute'],cap['Height Factor'])
        least=b.math('MINIMUM',lowest.outputs['Min'],height_factor)
        c=mul(I['Level Below'],h)
        w=b.math('MINIMUM',b.math('MAXIMUM',div(sub(pc['Profile Height'],c),b.math('MAXIMUM',sub(h,c),.0001)),0),1)
        level=add(least,mul(w,sub(height_factor,least)))
        pick=b.node('GeometryNodeSwitch',(400,800),input_type='FLOAT')
        b.feed(pick.inputs['Switch'],I['Level Rows']);b.feed(pick.inputs['True'],level)
        b.feed(pick.inputs['False'],height_factor)
        factor=pick.outputs['Output']
    if is_ridge:
        factor=mul(factor,mitred(cap['End Factor'],mitre['Ahead E'],mitre['Behind E'],2800))   # the ends come down to the ground (after Level Rows' lowest)
        # Inside a tight bend the cross-section is narrowed to fit (version 6), which steepens a cliff's front; a ridge
        # dips into a saddle there instead, its height lowered by the narrower side's fit, so neither slope ever gets
        # steeper than it is on a straight run (a Walkable ridge stays walkable round its bends). Saddle (version 15)
        # is how much of that dip is taken: at 0 the crest keeps its height and the inside slope steepens
        narrower=mitred(b.math('MINIMUM',bent['Fit Left'],bent['Fit Right']),mitre['Ahead S'],mitre['Behind S'],2950)
        factor=mul(factor,sub(1,mul(I['Saddle'],sub(1,narrower))))
    dz=add(base_z,mul(pc['Profile Height'],sub(factor,1)))
    if wall:
        # (version 16) mitred at a corner: see _wall_mitre
        vertex=b.node('ShaderNodeSeparateXYZ',(600,1900))
        b.feed(vertex.inputs['Vector'],b.node('GeometryNodeInputPosition',(400,1900)).outputs['Position'])
        left_x,left_y=mul(mitre['Tan Y'],-1),mitre['Tan X']
        across=add(mul(sub(vertex.outputs['X'],mitre['Centre X']),left_x),
                   mul(sub(vertex.outputs['Y'],mitre['Centre Y']),left_y))       # positive to the left of the guide
        inner=sub(1,mitre['End'])
        # how far past the mitre of the corner ahead (behind) this point stands. One within MITRE_SNAP short of it is
        # brought onto it too: left there it made a sliver against the corner ring, or (exactly on it, at a ring's
        # own height) a face of no area up the inside of the corner
        snap=mul(I['Tile'],-MITRE_SNAP)
        past_a=sub(mul(across,mitre['Ahead Tau']),mitre['Ahead D'])
        past_b=sub(mul(across,mitre['Behind Tau']),mitre['Behind D'])
        at_a=mul(b.math('GREATER_THAN',past_a,snap),inner);at_b=mul(b.math('GREATER_THAN',past_b,snap),inner)
        use_b=mul(at_b,b.math('MAXIMUM',b.math('GREATER_THAN',past_b,past_a),sub(1,at_a)))
        use_a=mul(at_a,sub(1,use_b))
        back=mul(use_a,past_a);on=mul(use_b,past_b)     # back along the chord to the next ring, on along the one from the last
        wider=mul(across,sub(mitre['Scale'],1))
        def at_corner(own,ahead,behind):
            return add(own,add(mul(use_a,sub(ahead,own)),mul(use_b,sub(behind,own))))
        dz=add(at_corner(cap['Base Z'],mitre['Ahead Z'],mitre['Behind Z']),
               mul(pc['Profile Height'],sub(at_corner(factor,mitre['Ahead F'],mitre['Behind F']),1)))
        b.feed(outpos.inputs['Offset'],
               b.xyz(add(sub(mul(on,mitre['In X']),mul(back,mitre['Out X'])),mul(wider,left_x)),
                     add(sub(mul(on,mitre['In Y']),mul(back,mitre['Out Y'])),mul(wider,left_y)),dz,(600,250)))
        # the points brought onto a mitre are the corner ring's own: one vertex each, and the faces between them go
        weld=b.node('GeometryNodeMergeByDistance',(950,350))
        b.feed(weld.inputs['Geometry'],swept);b.feed(weld.inputs['Distance'],mul(I['Tile'],MITRE_WELD))
        swept=weld.outputs['Geometry']
    else:
        kept=add(fitted,add(mul(use_a,sub(mitre['Ahead W'],fitted)),mul(use_b,sub(mitre['Behind W'],fitted))))
        own_inside=mul(sub(1,free),b.math('GREATER_THAN',mul(side,b.math('SIGN',mitre['Own Tau'])),mul(I['Tile'],1e-5)))
        kept=mul(kept,add(1,mul(own_inside,sub(mitre['Scale'],1))))     # a mitred corner's own ring, onto the mitre
        moved=mul(side,sub(kept,1))                     # along Left: towards the guide
        back=mul(use_a,past_a);on=mul(use_b,past_b)    # back along the chord out of the ring, on along the one into it
        move_x=add(mul(moved,bent['Left X']),sub(mul(on,mitre['In X']),mul(back,mitre['Out X'])))
        move_y=add(mul(moved,bent['Left Y']),sub(mul(on,mitre['In Y']),mul(back,mitre['Out Y'])))
        plain=mul(side,sub(fitted,1))
        b.feed(outpos.inputs['Offset'],b.xyz(when_mitred(move_x,mul(plain,bent['Left X']),3100),
                                             when_mitred(move_y,mul(plain,bent['Left Y']),3250),dz,(600,250)))
    uv=b.node('GeometryNodeStoreNamedAttribute',(1100,500),data_type='FLOAT2',domain='CORNER')
    b.feed(uv.inputs['Geometry'],swept);uv.inputs['Name'].default_value='UVMap'
    b.feed(uv.inputs['Value'],b.xyz(div(cap['Distance'],I['Tile']),div(pc['Profile Distance'],I['Tile']),0,(800,-200)))
    geometry=uv.outputs['Geometry']
    if wall:
        grid=b.node('GeometryNodeMeshGrid',(0,-2100))
        b.feed(grid.inputs['Size X'],I['Width']);b.feed(grid.inputs['Size Y'],h)
        b.feed(grid.inputs['Vertices X'],add(counts[1],1));b.feed(grid.inputs['Vertices Y'],add(counts[0],1))
        gpos=b.node('GeometryNodeInputPosition',(-400,-2300))
        gxyz=b.node('ShaderNodeSeparateXYZ',(-200,-2300));b.feed(gxyz.inputs['Vector'],gpos.outputs['Position'])
        upright=b.node('GeometryNodeSetPosition',(200,-2100));b.feed(upright.inputs['Geometry'],grid.outputs['Mesh'])
        b.feed(upright.inputs['Position'],b.xyz(gxyz.outputs['X'],0,add(gxyz.outputs['Y'],mul(h,.5)),(0,-2300)))
        guv=b.node('GeometryNodeStoreNamedAttribute',(400,-2100),data_type='FLOAT2',domain='CORNER')
        b.feed(guv.inputs['Geometry'],grid.outputs['Mesh']);guv.inputs['Name'].default_value='UVMap'
        b.feed(guv.inputs['Value'],b.xyz(div(gxyz.outputs['X'],I['Tile']),div(gxyz.outputs['Y'],I['Tile']),0,(200,-2300)))
        b.feed(upright.inputs['Geometry'],guv.outputs['Geometry'])
        points=b.node('GeometryNodeSetPosition',(200,-2500));b.feed(points.inputs['Geometry'],tilt.outputs['Curve'])
        b.feed(points.inputs['Offset'],b.xyz(0,0,cap['Base Z'],(0,-2500)))
        tangent=b.node('GeometryNodeInputTangent',(-400,-2600))
        txyz=b.node('ShaderNodeSeparateXYZ',(-200,-2600));b.feed(txyz.inputs['Vector'],tangent.outputs['Tangent'])
        turn=sub(b.math('ARCTAN2',txyz.outputs['Y'],txyz.outputs['X']),math.pi/2)
        cyclic_guide=b.node('GeometryNodeInputSplineCyclic',(400,-2900)).outputs['Cyclic']
        ends=[]
        for end in (False,True):
            select=b.node('GeometryNodeCurveEndpointSelection',(400,-2500-int(end)*300))
            select.inputs['Start Size'].default_value=0 if end else 1
            select.inputs['End Size'].default_value=1 if end else 0
            face=upright.outputs['Geometry']
            if end:
                flip=b.node('GeometryNodeFlipFaces',(600,-2100));b.feed(flip.inputs['Mesh'],face);face=flip.outputs['Mesh']
            # A closed loop has no ends: capping its first and last points put two caps across the ring (version 5)
            open_end=b.node('FunctionNodeBooleanMath',(600,-2500-int(end)*300),operation='NIMPLY')
            b.feed(open_end.inputs['Boolean'],select.outputs['Selection']);b.feed(open_end.inputs['Boolean_001'],cyclic_guide)
            inst=b.node('GeometryNodeInstanceOnPoints',(800,-2300-int(end)*400))
            b.feed(inst.inputs['Points'],points.outputs['Geometry']);b.feed(inst.inputs['Selection'],open_end.outputs['Boolean'])
            b.feed(inst.inputs['Instance'],face);b.feed(inst.inputs['Rotation'],b.xyz(0,0,turn,(600,-2500)))
            b.feed(inst.inputs['Scale'],b.xyz(1,1,cap['Height Factor'],(600,-2700)))
            realize=b.node('GeometryNodeRealizeInstances',(1000,-2300-int(end)*400));b.feed(realize.inputs['Geometry'],inst.outputs['Instances'])
            ends.append(realize.outputs['Geometry'])
        merge=b.node('GeometryNodeMergeByDistance',(1200,-2000));merge.inputs['Distance'].default_value=.00001
        b.feed(merge.inputs['Geometry'],b.join([geometry]+ends,(1000,-2000)));geometry=merge.outputs['Geometry']
    # Surface layers, as every other live piece writes them (the UVMap is stored above). ps1_surface_role per face by
    # slope, as Bake's classify_by_slope gives it: level tops grass (paving on a wall), sides rock, undersides
    # exterior. Tint per corner: the Tint input times a gentle light by face slope, 0.7 on the sides up to 1.0 on
    # level tops (the Live Bridge's; the Bake lights a shape about the same, .68 + .35 x up).
    face_z=b.node('GeometryNodeFieldOnDomain',(1200,150),data_type='FLOAT',domain='FACE')
    nxyz=b.node('ShaderNodeSeparateXYZ',(1000,150));b.feed(nxyz.inputs['Vector'],b.node('GeometryNodeInputNormal',(800,150)).outputs['Normal'])
    b.feed(face_z.inputs['Value'],nxyz.outputs['Z']);nz=face_z.outputs['Value']
    roles=contract.ROLES;rock=roles.index('rock')
    top=roles.index('paving' if wall else 'grass')-rock;under=roles.index('exterior')-rock
    role_value=add(rock,add(mul(b.math('GREATER_THAN',nz,.7),top),mul(b.math('LESS_THAN',nz,-.7),under)))
    role=b.node('GeometryNodeStoreNamedAttribute',(1250,500),data_type='INT',domain='FACE')
    role.inputs['Name'].default_value='ps1_surface_role'
    b.feed(role.inputs['Geometry'],geometry);b.feed(role.inputs['Value'],b.math('ROUND',role_value))
    light=add(.7,mul(.3,b.math('MAXIMUM',nz,0)))
    grey=b.node('FunctionNodeCombineColor',(1300,150))
    for channel in ('Red','Green','Blue'):b.feed(grey.inputs[channel],light)
    grey.inputs['Alpha'].default_value=1.0
    shade=b.node('ShaderNodeMix',(1450,150),data_type='RGBA',blend_type='MULTIPLY')
    shade.inputs['Factor'].default_value=1.0
    b.feed(shade.inputs['A'],I['Tint']);b.feed(shade.inputs['B'],grey.outputs['Color'])
    tint=b.node('GeometryNodeStoreNamedAttribute',(1350,500),data_type='FLOAT_COLOR',domain='CORNER')
    tint.inputs['Name'].default_value='Tint'
    b.feed(tint.inputs['Geometry'],role.outputs['Geometry']);b.feed(tint.inputs['Value'],shade.outputs['Result'])
    geometry=tint.outputs['Geometry']
    material=b.node('GeometryNodeSetMaterial',(1400,500));b.feed(material.inputs['Geometry'],geometry)
    flat_shade=b.node('GeometryNodeSetShadeSmooth',(1750,500))
    b.feed(flat_shade.inputs['Geometry'],material.outputs['Geometry']);flat_shade.inputs['Shade Smooth'].default_value=False
    b.feed(go.inputs['Geometry'],flat_shade.outputs['Geometry'])
    from . import node_cache
    node_cache.neutral_tint_output(ng)
    # Made last, so every input an older group had keeps its identifier (a modifier switched to this group keeps its
    # values); it sits in the Surface panel after Tint.
    surface=next(i for i in ng.interface.items_tree if i.item_type=='PANEL' and i.name==SURFACE_PANEL[0])
    api._iface_input(ng,'Material','NodeSocketMaterial',parent=surface,
                     desc="The material on every face. A new shape gets the scene's Atlas Material (each face on one "
                          'tile of it) or the greybox preview; Convert to One Atlas switches it to the atlas')
    ng.links.new(gi.outputs['Material'],material.inputs['Material'])
    return ng


def _random_value(b,ident,seed,loc):
    """A Random Value float in [0, 1) for each ID: Blender's hash of (seed, id), which peak_factor() repeats."""
    rv=b.node('FunctionNodeRandomValue',loc,data_type='FLOAT')
    b.feed(rv.inputs['ID'],ident);b.feed(rv.inputs['Seed'],seed)
    # Min 0, Max 1 by default; the data type leaves only the float sockets available, so the names are unambiguous.
    rv.inputs['Min'].default_value=0;rv.inputs['Max'].default_value=1
    return rv.outputs['Value']


def _irregular_peaks(b,I,distance,old):
    """Height factor along the guide. Irregularity 0 returns `old` (the version-2 sine) untouched.

    Above 0 the guide is cut into peaks about Peak Spacing long (a closed guide into a whole number of them, so
    the loop has no seam), their widths warped. Each peak draws from Seed its height, whether it is a Spire
    (taller and sharper), where its summit sits, and how deep the saddle before it dips (never below the valley,
    1 - Variation, never above the lower neighbour). Sharpness blends a rounded hump (smoothstep: Spyro 3 hills)
    into a pointed one (a power curve: Spyro 1 and 2 rock). The profile is the same on every ring and only ring
    heights change, so the surface stays quads with no T-junctions. peak_factor() is the same model in Python."""
    def m(op,a,c=0.0):return b.math(op,a,c)
    def lerp(a,c,t):return m('ADD',a,m('MULTIPLY',m('SUBTRACT',c,a),t))
    irr=I['Irregularity'];V=I['Variation']
    length=m('MAXIMUM',b.node('GeometryNodeSplineLength',(-1600,-200)).outputs['Length'],.0001)
    cyclic=b.node('GeometryNodeInputSplineCyclic',(-1600,-300)).outputs['Cyclic']
    def choose(when_open,when_closed):
        sw=b.node('GeometryNodeSwitch',(-1500,-250),input_type='FLOAT')
        b.feed(sw.inputs['Switch'],cyclic);b.feed(sw.inputs['False'],when_open);b.feed(sw.inputs['True'],when_closed)
        return sw.outputs['Output']
    nraw=m('DIVIDE',length,m('MAXIMUM',I['Peak Spacing'],.0001))
    ncyc=m('MAXIMUM',m('ROUND',nraw),1)
    n=choose(nraw,ncyc)
    u=m('MULTIPLY',m('DIVIDE',distance,length),n)
    # warp u for uneven peak widths; amplitude x frequency stays below 0.63, so the warp never folds back
    omega=m('DIVIDE',m('MULTIPLY',m('MAXIMUM',m('ROUND',m('DIVIDE',n,3)),1),math.tau),n)
    amp=m('MULTIPLY',m('MULTIPLY',irr,.3),m('MINIMUM',m('DIVIDE',2.1,omega),1))
    w=m('ADD',u,m('MULTIPLY',amp,m('SINE',m('ADD',m('MULTIPLY',omega,u),m('MULTIPLY',I['Seed'],1.7)))))
    k=m('FLOOR',w);f=m('SUBTRACT',w,k)
    def ident(step):
        at=m('ADD',k,step) if step else k
        return choose(at,m('FLOORED_MODULO',at,ncyc))
    def rand(peak,salt,y):
        return _random_value(b,peak,m('ADD',I['Seed'],salt) if salt else I['Seed'],(-1100,y))
    valley=m('SUBTRACT',1,V)
    ids={step:ident(step) for step in (-1,0,1)}
    def peak(step):
        h=m('ADD',1,m('MULTIPLY',V,m('ADD',1,m('MULTIPLY',irr,m('SUBTRACT',m('MULTIPLY',rand(ids[step],0,-200),2),1.5)))))
        spire=m('LESS_THAN',rand(ids[step],101,-300),I['Spire Chance'])
        return lerp(h,m('MULTIPLY',m('MAXIMUM',h,1),1.5),spire),spire
    (h_prev,_),(h,spire),(h_next,_)=peak(-1),peak(0),peak(1)
    def saddle(lower,step):
        return lerp(valley,lower,m('MULTIPLY',m('MULTIPLY',rand(ids[step],202,-400),.7),irr))
    left=saddle(m('MINIMUM',h_prev,h),0);right=saddle(m('MINIMUM',h,h_next),1)
    summit=m('ADD',.5,m('MULTIPLY',m('MULTIPLY',irr,.3),m('SUBTRACT',rand(ids[0],303,-500),.5)))
    rising=m('LESS_THAN',f,summit)
    x=lerp(m('DIVIDE',m('SUBTRACT',1,f),m('SUBTRACT',1,summit)),m('DIVIDE',f,summit),rising)
    base=lerp(right,left,rising)
    sharp=lerp(I['Sharpness'],m('MAXIMUM',I['Sharpness'],.85),spire)
    power=m('POWER',m('MAXIMUM',x,0),m('ADD',m('ADD',1,m('MULTIPLY',sharp,.8)),m('MULTIPLY',spire,.6)))
    smooth=m('MULTIPLY',m('MULTIPLY',x,x),m('SUBTRACT',3,m('MULTIPLY',x,2)))
    new=lerp(base,h,lerp(smooth,power,sharp))
    wave=m('ADD',1,m('MULTIPLY',V,m('SINE',m('MULTIPLY',u,math.tau))))
    blend=lerp(wave,new,irr)
    out=b.node('GeometryNodeSwitch',(-1100,-50),input_type='FLOAT')
    b.feed(out.inputs['Switch'],m('GREATER_THAN',irr,0));b.feed(out.inputs['False'],old);b.feed(out.inputs['True'],blend)
    return out.outputs['Output']


_U32=0xFFFFFFFF


def _rot(x,k):
    return ((x<<k)|(x>>(32-k)))&_U32


def random_value(ident,seed):
    """Blender's Random Value (float, 0..1) for an integer ID and seed: lookup3's hash of (seed, id)."""
    a=b=c=(0xdeadbeef+(2<<2)+13)&_U32
    b=(b+(int(ident)&_U32))&_U32;a=(a+(int(seed)&_U32))&_U32
    c^=b;c=(c-_rot(b,14))&_U32;a^=c;a=(a-_rot(c,11))&_U32;b^=a;b=(b-_rot(a,25))&_U32
    c^=b;c=(c-_rot(b,16))&_U32;a^=c;a=(a-_rot(c,4))&_U32;b^=a;b=(b-_rot(a,14))&_U32
    c^=b;c=(c-_rot(b,24))&_U32
    return c/4294967295.0


def bend_fits(s,rings,cyclic,mitres=None):
    """(fit to the left, fit to the right) of the guide at each ring, as the group narrows a cliff's or mountain's
    cross-section inside a bend tighter than its reach (version 6; the drag handles' copy). `rings` are the ring
    points in order; 1 means nothing narrows. `mitres`: terrain_mitres at the rings, where a mitred corner is no bend
    (version 17): its ring keeps its reach, and a ring beside it reads the corner's chord in place of its tangent."""
    n=len(rings)
    if s.kind=='WALL' or n<2:
        return [(1.0,1.0)]*n
    t=s.tile;h=s.height*t;lean=math.tan(s.lean)*h;lh=s.ledge_height
    shoulder=lean*.85+s.ledge*t;ridge=shoulder+s.ridge*t
    depth=max(abs(x) for x in (0,lean*lh,lean*lh+s.ledge*t,shoulder,ridge,ridge+s.back*t))
    if s.kind=='RIDGE':depth=ridge_foot(s)
    flat=[(p[0],p[1]) for p in rings]
    def near(k,offset):
        j=k+offset
        return j%n if cyclic else (j if 0<=j<n else k)
    def unit(x,y):
        length=math.hypot(x,y)
        return (x/length,y/length) if length>1e-12 else (0.0,0.0)
    def tangent(k):
        # a poly curve's tangent: the bisector of the chords that meet at a point (the one chord at an open end)
        chords=[]
        if cyclic or k>0:chords.append(unit(flat[k][0]-flat[near(k,-1)][0],flat[k][1]-flat[near(k,-1)][1]))
        if cyclic or k<n-1:chords.append(unit(flat[near(k,1)][0]-flat[k][0],flat[near(k,1)][1]-flat[k][1]))
        return unit(sum(c[0] for c in chords),sum(c[1] for c in chords))
    tangents=[tangent(k) for k in range(n)]
    mitred=[bool(m) for m in mitres] if mitres else [False]*n
    left,right=[],[]
    for k in range(n):
        if mitred[k]:
            left.append(1.0);right.append(1.0)
            continue
        i,j=near(k,-1),near(k,1)
        a=unit(flat[k][0]-flat[i][0],flat[k][1]-flat[i][1]) if mitred[i] else tangents[i]
        b=unit(flat[j][0]-flat[k][0],flat[j][1]-flat[k][1]) if mitred[j] else tangents[j]
        turn=math.atan2(a[0]*b[1]-a[1]*b[0],a[0]*b[0]+a[1]*b[1])
        chord=math.hypot(flat[near(k,1)][0]-flat[near(k,-1)][0],flat[near(k,1)][1]-flat[near(k,-1)][1])
        bend=turn/max(chord,1e-4)
        fit=min(BEND_MARGIN[profile_tag(s.kind)]/max(abs(bend)*depth,1e-6),1.0)
        left.append(fit if bend>0 else 1.0);right.append(1.0 if bend>0 else fit)
    # in single precision, as the group divides: a reach of exactly 3 Ring Spacings (a ridge's 9 tiles at 3) is
    # 3.0000000000000004 in doubles and 2.9999998 in the group, so the arrows eased the saddle over one ring more and
    # stood up to 0.37 tile off the surface
    import numpy as np
    steps=min(max(int(np.ceil(np.float32(depth)/np.float32(max(s.segment_length*t,1e-4)))),1),48)
    if s.kind=='RIDGE':
        steps=min(steps*EASE,48*EASE);iterations=steps
        def up(x):return x+1/steps
    else:
        iterations=min(math.ceil(steps*(1+SLOW*(EASE-1))),48*EASE)
        def up(x):return x+1/(steps*(EASE if x<SLOW else 1))
    # Each round eases every fit back towards its neighbours'. A round that changes nothing leaves the next ones
    # nothing to change either, so a side stops there (most guides have no bend that tight: one round).
    around=[(k,near(k,-1),near(k,1)) for k in range(n)]
    def ease(fits):
        for _ in range(iterations):
            eased=[min(fits[k],up(fits[a]),up(fits[b])) for k,a,b in around]
            if eased==fits:break
            fits=eased
        return fits
    left=ease(left);right=ease(right)
    return list(zip(left,right))


def ridge_foot(s):
    """How far a Mountain Ridge's foot lies from its guide on each side, in scene units (the group's cross-section)."""
    return (s.ridge*.5+s.back)*s.tile


def ridge_slope(s,factor=1.0):
    """The steepness of a Mountain Ridge's slopes in degrees, at a height factor (1: the Base Height): Height over the
    run between the crest's edge and the foot, less the bench (held under 80% of Back, as the group holds it)."""
    run=max(s.back-min(s.ledge,s.back*.8),1e-6)
    return math.degrees(math.atan2(s.height*factor,run))


def highest_factor(s):
    """The height factor of the tallest peak the settings can make (Variation, Irregular Peaks, Spire Chance): an
    upper bound over every guide, for the sidebar's steepest-slope note."""
    V=s.variation;irr=s.irregularity
    top=1+V*(1+irr*.5) if irr>0 else 1+V
    return max(top,1)*1.5 if irr>0 and s.spire_chance>0 else top


def end_factor(s,distance,length,cyclic):
    """A Mountain Ridge's End Factor at `distance` along rings `length` long (the group's; the drag handles' copy): 0 at
    an open end, easing up to 1 at End Taper from it. Every other shape, and a closed ridge, has 1 everywhere."""
    if s.kind!='RIDGE' or cyclic:
        return 1.0
    x=min(max(min(distance,length-distance)/max(s.end_taper*s.tile,1e-4),0.0),1.0)
    return x*x*(3-2*x)


def end_fit(s,factor):
    """How much of a Mountain Ridge's width is left at an End Factor (End Width of it at the very end)."""
    return s.end_width+(1-s.end_width)*factor if s.kind=='RIDGE' else 1.0


def peak_factor(s,distance,length,cyclic):
    """The height factor _irregular_peaks gives at `distance` along rings `length` long (the drag handles' copy)."""
    spacing=max(s.peak_spacing*s.tile,1e-4);V=s.variation;irr=s.irregularity
    if irr<=0:
        return 1+V*math.sin(distance/spacing*math.tau)
    length=max(length,1e-4);nraw=length/spacing;ncyc=max(math.floor(nraw+.5),1)
    n=ncyc if cyclic else nraw
    u=distance/length*n
    omega=max(math.floor(n/3+.5),1)*math.tau/n
    w=u+irr*.3*min(2.1/omega,1)*math.sin(omega*u+s.seed*1.7)
    k=math.floor(w);f=w-k
    def ident(step):
        return (k+step)%ncyc if cyclic else k+step
    def peak(step):
        h=1+V*(1+irr*(random_value(ident(step),s.seed)*2-1.5))
        spire=random_value(ident(step),s.seed+101)<s.spire_chance
        return (max(h,1)*1.5 if spire else h),spire
    (h_prev,_),(h,spire),(h_next,_)=peak(-1),peak(0),peak(1)
    valley=1-V
    def saddle(lower,step):
        return valley+(lower-valley)*random_value(ident(step),s.seed+202)*.7*irr
    left=saddle(min(h_prev,h),0);right=saddle(min(h,h_next),1)
    summit=.5+irr*.3*(random_value(ident(0),s.seed+303)-.5)
    if f<summit:x,base=f/summit,left
    else:x,base=(1-f)/(1-summit),right
    sharp=max(s.sharpness,.85) if spire else s.sharpness
    power=max(x,0)**(1+sharp*.8+(.6 if spire else 0))
    smooth=x*x*(3-2*x)
    new=base+(h-base)*(smooth+(power-smooth)*sharp)
    wave=1+V*math.sin(u*math.tau)
    return wave+(new-wave)*irr


def neutral_tint(mod,encoding):
    """Give the modifier's Tint input the neutral grey of the colour encoding (0.5 in PS1 x2, 1.0 direct). The
    socket's own default is the PS1 grey, so a modifier given a group with Tint (new, upgraded or restored) needs this
    or a Direct file's shape comes out half as bright."""
    ident=core()._iface_identifier(mod.node_group,'Tint')
    if ident is None:return
    neutral=.5 if encoding=='PS1' else 1.0
    core().gn_set(mod,ident,(neutral,neutral,neutral,1.0))


def default_material(context=None):
    """What a new shape shows, as every new live piece: the scene's Atlas Material, else the greybox preview."""
    st=(context or bpy.context).scene.ps1_settings
    return st.atlas_material or core().ensure_preview_material(st.colour_attr,st.encoding)


def keep_material(mod,context=None):
    """Give a modifier whose group has just gained the Material input (version 9) the material its shape showed: the
    preview built into the groups before it, so an older file looks the same until Convert to One Atlas moves it to the
    atlas. With no such preview in the file, the scene's default (default_material). A material already set is kept."""
    api=core();ng=mod.node_group
    ident=api._iface_identifier(ng,'Material') if ng is not None else None
    if ident is None or api.gn_get(mod,ident) is not None:return
    old=bpy.data.materials.get(OLD_PREVIEW+(ng.get('ps1_shape_profile') or ''))
    api.gn_set(mod,ident,old or default_material(context))


def sync(ob):
    if not is_shape(ob):return False
    s=ob.ps1_spline_shape
    mods=_shape_modifiers(ob)
    if len(mods)!=1 or not _valid_generator(mods[0],s.kind):return False
    mod=mods[0]
    saved=mod.node_group.get('ps1_spline_shape')
    if ((saved==1 and s.profile_courses) or (saved<3 and s.irregularity>0) or (saved<7 and s.guide_points)
            or (saved<10 and s.level_rows) or (saved<15 and s.kind=='RIDGE' and s.saddle<1)):
        # Old guides keep their group (and surface) until a control that needs the newer one is used:
        # Profile Courses (version 2) or Irregularity (version 3). The old group is kept with a fake user.
        mod.node_group.use_fake_user=True
        mod.node_group=group_for(s.kind)
        neutral_tint(mod,s.encoding)
        keep_material(mod)
    values={'Height':s.height*s.tile,'Width':s.width*s.tile,'Lean':math.tan(s.lean),
            'Ledge':s.ledge*s.tile,'Ledge Height':s.ledge_height,'Ridge':s.ridge*s.tile,
            'Back':s.back*s.tile,'Back Height':s.back_height,'Variation':s.variation,
            'Peak Spacing':s.peak_spacing*s.tile,'Spacing':s.segment_length*s.tile,
            'Side':1 if s.side=='RIGHT' else -1,'Tile':s.tile,
            'Profile Courses':s.profile_courses,'Profile Spacing':s.profile_spacing*s.tile,
            'Irregularity':s.irregularity,'Seed':s.seed,'Sharpness':s.sharpness,'Spire Chance':s.spire_chance,
            'Rings at Guide Points':s.guide_points,'Level Rows':s.level_rows,'Level Below':s.level_below,
            'End Taper':s.end_taper*s.tile,'End Width':s.end_width,'Saddle':s.saddle}
    for name,value in values.items():
        ident=core()._iface_identifier(mod.node_group,name)
        if ident is not None:core().gn_set(mod,ident,value)
    mod.show_in_editmode=True;mod.show_viewport=s.preview;mod.show_on_cage=False
    ob.update_tag()
    return True


def update(self,context):
    if isinstance(self.id_data,bpy.types.Object) and not _applying:sync(self.id_data)


_applying=False
# (identifier, name, description) for the Mountain Style menu; CUSTOM leaves the values as they are.
STYLE_ITEMS=[('CUSTOM','Custom','Keep the values as set'),
             ('MIXED','Mixed Range','Irregular peaks of every size, some pointed, a few spires'),
             ('S1_ROCK','Rock Peaks (Spyro 1)','Steep faceted rock with a ledge and pointed, uneven peaks'),
             ('S2_SPIRES','Spires (Spyro 2)','Tall, narrow, sharp peaks with frequent rock pinnacles'),
             ('S3_HILLS','Rolling Hills (Spyro 3)','Rounded, broad hills with a gentle front and a long back slope'),
             ('BACKDROP','Backdrop Hills','Low, broad, varied hills, like the ring round Town Square')]
# Controls a style does not mention go back to these, so a style always gives the same look.
STYLE_DEFAULTS=dict(irregularity=0,sharpness=.5,spire_chance=0)


def apply_look(s,look):
    """Write a look's values (tiles, radians) onto the settings, then sync once."""
    global _applying
    values=dict(STYLE_DEFAULTS);values.update(LOOKS.get(look,{}))
    _applying=True
    try:
        for key,value in values.items():setattr(s,key,value)
    finally:
        _applying=False
    if isinstance(s.id_data,bpy.types.Object):sync(s.id_data)


def _style_update(self,context):
    if self.style!='CUSTOM' and self.style in LOOKS:apply_look(self,self.style)


# A Mountain Ridge's looks (Ridge Look): starting points, every value stays editable.
RIDGE_LOOK_ITEMS=[('CUSTOM','Custom','Keep the values as set'),
                  ('RIDGE_WALK','Walkable','Slopes Spyro can climb (about 32 degrees at the Base Height, under the '
                                           '45 degrees the builders call steep), benches part-way down and a crest '
                                           'two tiles wide to walk along'),
                  ('RIDGE_BACKDROP','Backdrop','Tall, steep, pointed peaks with a few spires and coarser rows: a '
                                               'mountain chain to look at from the level, not to climb')]


def _ridge_look_update(self,context):
    if self.ridge_look!='CUSTOM' and self.ridge_look in LOOKS:
        apply_look(self,self.ridge_look)
        if isinstance(self.id_data,bpy.types.Object):fit_ridge_ends(self.id_data)


END_SHARE=.25     # where a new ridge's two End Tapers would meet, each is this share of the run: half of it at full height


def shortest_open_run(ob):
    """The length of the guide's shortest open spline, as its node group measures it (in the guide's own space), or
    None when every spline is closed."""
    runs=[sp.calc_length() for sp in ob.data.splines if not sp.use_cyclic_u]
    return min(runs) if runs else None


def crest_share(context,ob):
    """How much of its Height a Mountain Ridge's highest point reaches above its guide, from the built surface (1:
    all of it, more with peaks), or None when there is no surface to measure. A ridge held low everywhere by the dip
    in its tight bends, or by ends that meet, reads well under 1."""
    s=ob.ps1_spline_shape
    if s.kind!='RIDGE' or s.height<=0:return None
    context.view_layer.update()
    graph=context.evaluated_depsgraph_get()
    built=ob.evaluated_get(graph)
    mesh=built.to_mesh()
    try:
        if not len(mesh.vertices):return None
        low=min(p.co.z for sp in ob.data.splines for p in sp.bezier_points) if any(
            len(sp.bezier_points) for sp in ob.data.splines) else 0.0
        return (max(v.co.z for v in mesh.vertices)-low)/(s.height*max(s.tile,1e-6))
    finally:
        built.to_mesh_clear()


def fit_ridge_ends(ob):
    """A Mountain Ridge stands up on a short guide: a look's End Taper (10 tiles at each end for Walkable) is longer
    than half of a guide under 20 tiles, so the two ends met and the crest never left the floor (a ridge traced from
    a few edges, or made on a short curve). When a ridge is made or given a look on a guide that short, its End Taper
    is set to END_SHARE of its shortest open run; it stays editable, and a longer guide keeps the look's. Returns the End Taper in tiles if it was shortened."""
    s=ob.ps1_spline_shape
    if s.kind!='RIDGE':return None
    run=shortest_open_run(ob)
    if run is None:return None
    tiles=run/max(s.tile,1e-6)
    if tiles>=2*s.end_taper-1e-6:return None          # the ends do not meet: the crest reaches its Height as it is
    taper=max(tiles*END_SHARE,.5)
    if taper<s.end_taper-1e-6:
        s.end_taper=taper
        return taper
    return None


class PS1_SplineShapeSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(default=False)
    kind: EnumProperty(name='Shape',items=KINDS,default='WALL')
    height: FloatProperty(name='Base Height (tiles)',default=3,min=.1,max=100,update=update,
                          description="How tall the wall, cliff or mountain is; each guide point's radius scales it "
                                      'there (Set Selected Height)')
    width: FloatProperty(name='Wall Thickness (tiles)',default=1,min=.1,max=30,update=update,
                         description='How thick the wall is (walls only)')
    lean: FloatProperty(name='Cliff Lean',subtype='ANGLE',default=math.radians(7),min=0,max=math.radians(60),update=update,
        description='Tilt back from vertical; zero makes the cliff upright')
    ledge: FloatProperty(name='Ledge Depth (tiles)',default=1,min=.05,max=30,update=update,
                         description='How far the ledge part-way up runs back (cliffs and mountains), or how deep '
                                     'a ridge\'s benches are. Under 0.12 tile, as set or where a bend narrows it, it '
                                     'folds away and the slope runs on past it')
    ledge_height: FloatProperty(name='Ledge Height',default=.45,min=.05,max=.8,update=update,
        description='Where the ledge sits, as a fraction of the height (cliffs and mountains)')
    ridge: FloatProperty(name='Ridge Depth (tiles)',default=1,min=.1,max=40,update=update,
                         description='How deep the ridge along the top is')
    back: FloatProperty(name='Back Slope Depth (tiles)',default=6,min=.1,max=60,update=update,
                        description='How far the slope behind the ridge runs back')
    back_height: FloatProperty(name='Back Slope Ends At',default=.15,min=0,max=.95,update=update,
        description='Height where the back slope stops, as a fraction of the height. The slope is left open: nothing sees behind it')
    variation: FloatProperty(name='Peak Variation',default=0,min=0,max=.75,update=update,
                             description='How much the height rises and falls along the guide, as a fraction of it. '
                                         '0: a level top')
    irregularity: FloatProperty(name='Irregular Peaks',default=0,min=0,max=1,update=update,
        description='0: one regular wave of peaks. Towards 1: every peak its own height and width (from Seed)')
    seed: IntProperty(name='Peak Seed',default=0,min=0,max=1000000,update=update,
        description='Another set of peak heights and widths; the same seed always gives the same range')
    sharpness: FloatProperty(name='Peak Sharpness',default=.5,min=0,max=1,update=update,
        description='0: rounded hills (Spyro 3). 1: pointed rock peaks (Spyro 1 and 2)')
    spire_chance: FloatProperty(name='Spire Chance',default=0,min=0,max=1,update=update,
        description='How often a peak becomes a tall, narrow spire, like the rock pinnacles of Spyro 2')
    style: EnumProperty(name='Mountain Style',items=STYLE_ITEMS,default='CUSTOM',update=_style_update,
        description='Sets a starting look; every value below stays editable')
    peak_spacing: FloatProperty(name='Peak Spacing (tiles)',default=12,min=1,max=100,update=update,
                                description='About how far apart the peaks are along the guide')
    segment_length: FloatProperty(name='Ring Spacing (tiles)',default=1,min=.25,max=10,update=update,
                                  description='Target distance between profile rings along the guide. Rings are spread '
                                              'evenly over the curve, or over each straight span with Rings at Guide Points')
    guide_points: BoolProperty(name='Rings at Guide Points',default=False,update=update,
        description='Build a ring on every control point and space extra rings along the straight spans. '
                    'Off: distribute rings along the evaluated curve. Selected Edges to Spline turns this on to '
                    'preserve traced vertices for a cliff or mountain foot')
    profile_courses: BoolProperty(name='Profile Courses',default=False,update=update,
        description='Divide walls and slopes into balanced panels without moving their profile corners')
    profile_spacing: FloatProperty(name='Profile Row Spacing (tiles)',default=0,min=0,max=100,update=update,
        description='0: match Ring Spacing. A positive value overrides the target row size across the profile')
    level_rows: BoolProperty(name='Level Rows',default=False,update=update,
        description='Cliffs and mountains: the rows below Level Below run level all the way round, over the peaks '
                    'too, so textures layered up the slope line up; the rows above rise into the peaks. Mountains '
                    'around Selection turns it on. Off: every row rises and falls with the peaks')
    level_below: FloatProperty(name='Level Below',default=.5,min=0,max=1,subtype='FACTOR',update=update,
        description='With Level Rows: the share of the height whose rows stay level (at the height of the lowest '
                    'peak); the rows above it rise into the peaks')
    end_taper: FloatProperty(name='End Taper (tiles)',default=6,min=.5,max=200,update=update,
        description='Mountain Ridge: how far from each end of an open guide the crest comes down to the ground. A '
                    'closed guide (a ring of mountains) has no ends')
    end_width: FloatProperty(name='End Width',default=.5,min=.1,max=1,subtype='FACTOR',update=update,
        description='Mountain Ridge: how wide the very end is, as a share of the full width (1: square ends)')
    saddle: FloatProperty(name='Dip in Tight Bends',default=1,min=0,max=1,subtype='FACTOR',update=update,
        description='Mountain Ridge: how far the crest dips inside a tight bend or a sharp corner. 1: all the way, so '
                    'neither slope gets steeper than on a straight run (a Walkable ridge stays walkable). 0: the crest '
                    'keeps its height and the slope inside the bend steepens, as a cliff\'s does. A ridge traced '
                    'from edges starts at 0')
    ridge_look: EnumProperty(name='Ridge Look',items=RIDGE_LOOK_ITEMS,default='CUSTOM',update=_ridge_look_update,
        description='Mountain Ridge: a starting look, Walkable (Spyro climbs its slopes and walks its crest) or '
                    'Backdrop (tall and steep, to look at from the level); every value below stays editable')
    side: EnumProperty(name='Terrain Extends',items=[('RIGHT','Right','Depth extends to the right of the drawing direction'),
                                                   ('LEFT','Left','Depth extends to the left of the drawing direction')],default='RIGHT',update=update)
    preview: BoolProperty(name='Live Surface',default=True,update=update,
                          description='Show the live surface on the guide. Off: just the curve')
    tile: FloatProperty(default=2.048,options={'HIDDEN'})
    quantum: FloatProperty(default=.016,options={'HIDDEN'})
    raw_per_unit: FloatProperty(default=1000,options={'HIDDEN'})
    colour_attr: StringProperty(default='Tint',options={'HIDDEN'})
    encoding: StringProperty(default='PS1',options={'HIDDEN'})


# A look is a starting point for the same live guide, not a different tool: every value stays editable.
# BACKDROP is the Level Planner's backdrop (Mountains around Area, Backdrop Hills): low, broad, strongly varied hills with a long back slope.
LOOKS={'BACKDROP':dict(height=5,lean=math.radians(38),ledge=.1,ridge=2,back=10,back_height=.2,
                       variation=.55,peak_spacing=9,segment_length=2.5),
       # Mountain Styles (Mountains around Area). Ring Spacing stays near a tile so each peak has rings to show it.
       'S1_ROCK':dict(height=7,lean=math.radians(16),ledge=1,ledge_height=.45,ridge=1,back=6,back_height=.2,
                      variation=.45,peak_spacing=8,segment_length=1,irregularity=.85,sharpness=.75,spire_chance=.08),
       'S2_SPIRES':dict(height=8,lean=math.radians(8),ledge=.5,ledge_height=.35,ridge=.5,back=4,back_height=.25,
                        variation=.5,peak_spacing=6,segment_length=1,irregularity=1,sharpness=.9,spire_chance=.35),
       'S3_HILLS':dict(height=5,lean=math.radians(40),ledge=.1,ledge_height=.5,ridge=2,back=12,back_height=.15,
                       variation=.4,peak_spacing=12,segment_length=1.5,irregularity=.7,sharpness=0,spire_chance=0),
       'MIXED':dict(height=7,lean=math.radians(20),ledge=.75,ledge_height=.45,ridge=1.25,back=8,back_height=.2,
                    variation=.5,peak_spacing=9,segment_length=1.25,irregularity=1,sharpness=.55,spire_chance=.15),
       # Mountain Ridge looks. Walkable: Height 4 over a run of 6.5 (Back 8, bench 1.5) is 32 degrees, the peaks
       # (Variation .2, Irregular .5) at most 1.3 times that height, 39 degrees: under the 45 the builders call steep.
       # Its ends come down over 10 tiles: the drop along the guide (at most 1.5 x Height / End Taper, mid-taper)
       # and across it together stay under 45 degrees, a peak there included.
       'RIDGE_WALK':dict(height=4,ridge=2,back=8,ledge=1.5,ledge_height=.5,variation=.2,peak_spacing=14,
                         segment_length=1,irregularity=.5,sharpness=.2,spire_chance=0,end_taper=10,end_width=.5),
       'RIDGE_BACKDROP':dict(height=10,ridge=.5,back=9,ledge=.5,ledge_height=.4,variation=.5,peak_spacing=8,
                             segment_length=2,irregularity=1,sharpness=.8,spire_chance=.15,end_taper=8,end_width=.4)}


def enable(context,ob,kind,width=0,height=0,look=''):
    from . import live_curves
    slot=live_curves.generator_slot(ob)
    live_curves.clear_curve_kind(context,ob)
    s=ob.ps1_spline_shape
    s.enabled=False;s.kind=kind;s.tile=core().tile_size(context)
    st=context.scene.ps1_settings
    s.quantum=core().quantum(context) if st.snap else 0
    s.raw_per_unit=core().raw_scale(context);s.colour_attr=st.colour_attr;s.encoding=st.encoding
    s.height=height or (3 if kind=='WALL' else 6)
    s.width=width or 1;s.ledge=1;s.ridge=1
    s.back=6 if kind=='MOUNTAIN' else 2
    s.lean=math.radians(7);s.variation=.18 if kind=='MOUNTAIN' else 0
    s.ledge_height=.45;s.back_height=.15;s.segment_length=1;s.peak_spacing=12;s.side='RIGHT';s.preview=True
    s.profile_courses=True;s.profile_spacing=0
    s.irregularity=0;s.seed=0;s.sharpness=.5;s.spire_chance=0;s.guide_points=False;s.level_rows=False;s.level_below=.5
    s.end_taper=6;s.end_width=.5;s.saddle=1
    if kind=='RIDGE' and look not in ('RIDGE_WALK','RIDGE_BACKDROP'):
        look='RIDGE_WALK'                     # a new ridge starts walkable
    s.style=look if look in LOOKS and kind=='MOUNTAIN' else 'CUSTOM'   # enabled is off: nothing syncs yet
    s.ridge_look=look if kind=='RIDGE' else 'CUSTOM'
    for key,value in LOOKS.get(look,{}).items():setattr(s,key,value)
    if height:s.height=height
    ob.data.dimensions='3D';ob.data.twist_mode='Z_UP'
    mod=ob.modifiers.new('PS1 Live '+kind.title(),'NODES');mod.node_group=group_for(kind)
    live_curves.place_generators(ob,(mod,),slot)       # where the old one stood, not after the user's own
    from . import ps1_modifier_ui;ps1_modifier_ui(mod)
    neutral_tint(mod,st.encoding)
    core().gn_set(mod,core()._iface_identifier(mod.node_group,'Material'),default_material(context))
    # Make from Curve knows BACKDROP as a kind; a Mountain Style is a Mountain with a look
    s.enabled=True;ob['ps1_curve_kind']='BACKDROP' if look=='BACKDROP' else (kind if look in LOOKS else look or kind)
    if kind=='RIDGE':ob['ps1_curve_kind']='RIDGE'
    ob.show_wire=False
    sync(ob)
    if kind=='RIDGE':
        context.view_layer.update()
        fit_ridge_ends(ob)                    # a ridge on a short guide stands up
    return ob


class PS1_OT_spline_shape_add(bpy.types.Operator):
    """Add a live wall, cliff or mountain and begin shaping its Bezier points in Edit Mode"""
    bl_idname='ps1.spline_shape_add';bl_label='Add Spline Shape';bl_options={'REGISTER','UNDO'}
    kind: EnumProperty(name='Shape',items=KINDS,default='WALL')
    ridge_look: EnumProperty(name='Ridge Look',items=RIDGE_LOOK_ITEMS[1:],default='RIDGE_WALK',
        description='Mountain Ridge: Walkable (Spyro climbs it) or Backdrop (to look at); every value stays editable')
    edit: BoolProperty(name='Start in Edit Mode',default=True,
        description='Go into Edit Mode on the guide straight away, a middle point selected, ready to shape')

    def draw(self,context):
        layout=self.layout
        layout.prop(self,'kind')
        if self.kind=='RIDGE':layout.prop(self,'ridge_look')
        layout.prop(self,'edit')

    @classmethod
    def poll(cls,context):
        if context.mode in {'OBJECT','EDIT_CURVE'}:return True
        cls.poll_message_set('Works in Object Mode: press Tab to leave Edit Mode first')
        return False

    def execute(self,context):
        from . import live_curves
        core()._to_object_mode(context)
        with BuildSession(context) as session:
            t=core().tile_size(context)
            # a ridge reaches about 9 tiles either side: its guide is twice the size, so its bends stay wider than
            # its reach (a bend tighter than that bunches the inner feet into steep slivers)
            k=2 if self.kind=='RIDGE' else 1
            data=live_curves.new_bezier_curve('Shape Guide',[[(0,0,0,1),(5*k,1*k,0,1),(10*k,4*k,0,1),(16*k,4*k,0,1)]],t)
            ob=bpy.data.objects.new(self.kind.title()+' Spline',data)
            core()._link(context,ob);ob.matrix_world=core()._cursor_matrix(context)
            core()._activate(context,ob);enable(context,ob,self.kind,look=self.ridge_look if self.kind=='RIDGE' else '')
            # A single selected middle point invites local shaping immediately.
            for sp in data.splines:
                for i,p in enumerate(sp.bezier_points):
                    p.select_control_point=p.select_left_handle=p.select_right_handle=i==1
            session.commit()
        if self.edit:bpy.ops.object.mode_set(mode='EDIT')
        return {'FINISHED'}


class PS1_OT_spline_point_height(bpy.types.Operator):
    """Set the selected control points' height in tiles; keeps Edit Mode and wall thickness"""
    bl_idname='ps1.spline_point_height';bl_label='Set Selected Height';bl_options={'REGISTER','UNDO'}
    height: FloatProperty(name='Height (tiles)',default=4,min=.05,max=200,
        description="The height the selected points are given, above the curve's base. It starts at the first "
                    "selected point's height")
    reset: BoolProperty(default=False,options={'HIDDEN','SKIP_SAVE'})
    mixed: BoolProperty(default=False,options={'HIDDEN','SKIP_SAVE'})
    confirm_mixed: BoolProperty(name='Set all selected points to this height',default=False,
                               options={'SKIP_SAVE'},
                               description='The selected points have different heights: give them all this one. '
                                           'Off: nothing changes')

    @classmethod
    def poll(cls,context):
        ob=context.active_object
        if not is_shape(ob):
            cls.poll_message_set('Select a wall, cliff or mountain guide curve (Start Here › Wall, Cliff or Mountain makes one)')
            return False
        if not editable_guide(ob):
            cls.poll_message_set('This guide is linked from another file; make it local (Object > Relations > Make Local) first')
            return False
        if context.mode!='EDIT_CURVE':
            cls.poll_message_set('Works in Edit Mode: press Tab on the guide, then select the points to raise or lower')
            return False
        return True

    def invoke(self,context,event):
        from .live_curves import _edit_curve_roundtrip, _selected_points
        if self.reset:
            return self.execute(context)
        ob=context.active_object
        guides=[o for o in context.objects_in_mode_unique_data if is_shape(o)]
        if any(not editable_guide(o) for o in guides):
            self.report({'WARNING'},'One of the guides in Edit Mode is linked from another file; make it local (Object > Relations > Make Local) before resizing')
            return {'CANCELLED'}
        # Store numbers, not RNA point references that outlive the Edit Mode round trip.
        def sizes(_ob):
            return [p.radius*guide.ps1_spline_shape.height for guide in guides
                    for _,_,p in _selected_points(guide)]
        heights=_edit_curve_roundtrip(context,ob,sizes)
        if not heights:
            self.report({'WARNING'},'Select one or more curve control points first')
            return {'CANCELLED'}
        self.height=heights[0]
        self.mixed=any(not math.isclose(h,heights[0],rel_tol=1e-5,abs_tol=1e-5) for h in heights[1:])
        self.confirm_mixed=False
        return context.window_manager.invoke_props_dialog(self,width=420)

    def draw(self,context):
        self.layout.prop(self,'height')
        if self.mixed:
            self.layout.label(text='Selected points have different heights.',icon='INFO')
            self.layout.prop(self,'confirm_mixed')
        self.layout.label(text='Nominal height above the curve base, in tiles.')
        if context.active_object.ps1_spline_shape.variation:
            self.layout.label(text='Peak Variation changes the final skyline.',icon='INFO')

    def execute(self,context):
        from .live_curves import _edit_curve_roundtrip, _selected_points
        if self.mixed and not self.confirm_mixed and not self.reset:
            self.report({'WARNING'},'The selected points have different heights. Tick "Set all selected points to this height" '
                                  'to give them all this one')
            return {'CANCELLED'}
        ob=context.active_object
        guides=[o for o in context.objects_in_mode_unique_data if is_shape(o)]
        if any(not editable_guide(o) for o in guides):
            self.report({'WARNING'},'One of the guides in Edit Mode is linked from another file; make it local (Object > Relations > Make Local) before resizing')
            return {'CANCELLED'}
        def set_height(curve):
            count=0
            for guide in guides:
                points=_selected_points(guide)
                for _,_,p in points:p.radius=1 if self.reset else self.height/guide.ps1_spline_shape.height
                count+=len(points)
            return count
        count=_edit_curve_roundtrip(context,ob,set_height)
        if not count:
            self.report({'WARNING'},'Select one or more curve control points first');return {'CANCELLED'}
        self.report({'INFO'},f'{count} selected point(s): '+('height reset' if self.reset else f'{self.height:g} tiles'))
        return {'FINISHED'}


def _snapshot_inputs(mod):
    """A modifier's node-group input values (real properties, mod.properties.inputs)."""
    inputs=core().gn_inputs(mod)
    out={}
    if inputs is not None and mod.node_group is not None:
        for item in mod.node_group.interface.items_tree:
            if getattr(item,'item_type','SOCKET')=='SOCKET' and item.in_out=='INPUT':
                holder=getattr(inputs,item.identifier,None)
                if holder is not None and hasattr(holder,'value'):
                    value=holder.value
                    out[item.identifier]=value[:] if hasattr(value,'__len__') and not isinstance(value,str) else value
    return out


def _restore_inputs(mod,values):
    inputs=core().gn_inputs(mod)
    if inputs is None:
        return
    for key,value in values.items():
        holder=getattr(inputs,key,None)
        if holder is not None:
            try:holder.value=value
            except (TypeError,AttributeError,ValueError):pass


class PS1_OT_spline_repair(bpy.types.Operator):
    """Restore one recognised live generator and its display from this guide's saved settings.
Keeps curve points and unrelated modifiers; old node groups are not edited"""
    bl_idname='ps1.spline_repair';bl_label='Repair Live Generator';bl_options={'REGISTER','UNDO'}

    @classmethod
    def poll(cls,context):
        ob=context.active_object
        if not is_shape(ob):
            cls.poll_message_set('Select a wall, cliff or mountain guide curve')
            return False
        if not editable_guide(ob):
            cls.poll_message_set('This guide is linked from another file; make it local (Object > Relations > Make Local) first')
            return False
        state=generator_state(ob,drawing=True)
        if state=='LIVE':
            cls.poll_message_set('The live generator is already working; there is nothing to repair')
            return False
        if state=='AMBIGUOUS':
            cls.poll_message_set('This guide has more than one PS1 generator modifier. Remove the extra one in the '
                                 'Modifier properties (wrench tab) first')
            return False
        return True

    def execute(self,context):
        ob=context.active_object
        mods=_shape_modifiers(ob)
        if len(mods)>1:
            self.report({'WARNING'},'This guide has more than one PS1 generator modifier. Remove the extra one in the '
                                  'Modifier properties (wrench tab), then repair again')
            return {'CANCELLED'}
        old=mods[0] if mods else None
        old_group=old.node_group if old else None
        old_display=(old.show_viewport,old.show_in_editmode,old.show_on_cage) if old else None
        old_inputs=_snapshot_inputs(old) if old else {}
        old_preview=ob.ps1_spline_shape.preview
        mod=old
        try:
            group=old_group if old and _valid_generator(old,ob.ps1_spline_shape.kind) else group_for(ob.ps1_spline_shape.kind)
            if mod is None:
                mod=ob.modifiers.new('PS1 Live '+ob.ps1_spline_shape.kind.title(),'NODES')
                # at the top of the stack: added below the user's own modifiers (a Weld, an Array) it was
                # reported restored and live while the piece showed nothing
                from . import live_curves
                live_curves.place_generators(ob,(mod,),0)
            mod.node_group=group
            from . import ps1_modifier_ui;ps1_modifier_ui(mod)
            if old is None or group is not old_group:
                neutral_tint(mod,ob.ps1_spline_shape.encoding)
                keep_material(mod,context)
            ob.ps1_spline_shape.preview=True
            if not sync(ob):
                raise RuntimeError('The restored generator could not be synchronized')
        except Exception as exc:
            if old is None and mod is not None:
                ob.modifiers.remove(mod)
            elif old is not None:
                old.node_group=old_group
            settings=ob.ps1_spline_shape
            enabled=settings.enabled
            settings.enabled=False
            settings.preview=old_preview
            settings.enabled=enabled
            if old is not None:
                _restore_inputs(old,old_inputs)
                old.show_viewport,old.show_in_editmode,old.show_on_cage=old_display
            self.report({'ERROR'},'Generator repair failed: '+str(exc))
            return {'CANCELLED'}
        self.report({'INFO'},'Live generator restored; curve points and saved dimensions kept')
        return {'FINISHED'}


class PS1_OT_spline_shape_bake(bpy.types.Operator):
    """Keep the spline and earlier meshes, create a mesh copy, and enter mesh Edit Mode"""
    bl_idname='ps1.spline_shape_bake';bl_label='Bake and Edit Mesh';bl_options={'REGISTER','UNDO'}
    edit: BoolProperty(name='Enter Mesh Edit Mode',default=True,
        description='Go into Edit Mode on the new mesh straight away')
    rebuild: contract.rebuild_prop()

    @classmethod
    def poll(cls,context):
        if is_shape(context.active_object) or contract.rebuild_poll(context,cls.bl_idname):return True
        cls.poll_message_set('Select a wall, cliff or mountain guide curve (Start Here › Wall, Cliff or Mountain), or a mesh baked from one to rebuild it')
        return False

    @guarded_build
    def execute(self,context):
        from . import identity
        identity.fix_copies()
        original=context.active_object
        was_edit=context.mode in {'EDIT_CURVE','EDIT_MESH'}
        selected=list(context.selected_objects)
        result={'CANCELLED'}
        try:
            result=self._bake(context)
            return result
        finally:
            if result!={'FINISHED'} and was_edit and original is not None and original.name in context.view_layer.objects:
                core()._to_object_mode(context)
                core()._activate(context,original)
                for ob in selected:
                    if ob.name in context.view_layer.objects:ob.select_set(True)
                bpy.ops.object.mode_set(mode='EDIT')

    def _bake(self,context):
        api=core();api._to_object_mode(context)
        source,previous,error=api._source_for(self,context)
        if error or not is_shape(source):
            self.report({'ERROR'},error or 'Select a wall, cliff or mountain guide curve (Start Here › Wall, Cliff or Mountain makes one), then bake again')
            return {'CANCELLED'}
        if not source.ps1_spline_shape.preview:
            self.report({'ERROR'},'Live Surface is off on this guide, so there is nothing to bake. Tick Live Surface in the sidebar, '
                                'then bake again')
            return {'CANCELLED'}
        state=generator_state(source)
        if state=='AMBIGUOUS':
            self.report({'ERROR'},'This guide has more than one PS1 generator modifier. Remove the extra one in the '
                                  'Modifier properties (wrench tab), then bake again')
            return {'CANCELLED'}
        if state!='LIVE':
            self.report({'ERROR'},'The live generator on this guide is missing or switched off. Click Repair Live Generator '
                                  '(or Show in Edit Mode) in the sidebar, then bake again')
            return {'CANCELLED'}
        if scaled(source):
            advice=('Inspect parent, delta transforms or constraints; applying local scale alone is not a fix.'
                    if inherited_scaled(source) else 'Use Apply Scale (Keep Tile Sizes) on the guide.')
            self.report({'WARNING'},f'{source.name} has scale/shear, so world dimensions differ from tile settings. '+advice)
        with BuildSession(context) as session:
            dg=context.evaluated_depsgraph_get()
            me=api.mesh_from_evaluated(source,dg,preserve_all_data_layers=True)
            if not me.polygons:
                self.report({'ERROR'},'The guide made no surface: it needs at least two points apart from each other. '
                                    'In Edit Mode, extrude (E) a second point, then bake again')
                return {'CANCELLED'}
            ob=api._new_generated_object(context,source,source.name+' Mesh',me,True)
            # Generated wall caps are quads; correct winding for both sweep directions.
            # Open cliff and mountain shells face up, closed walls outward, mirrored guides included.
            bm=bmesh.new();bm.from_mesh(me);api._recalc_outside(bm,ob.matrix_world);bm.to_mesh(me);bm.free()
            s=source.ps1_spline_shape
            api._shade_flat(me)
            if s.quantum>0:api.snap_mesh_to_lattice(me,ob.matrix_world,s.quantum)
            api.write_vertex_colours(me,[(1.0, 1.0, 1.0)] * len(me.vertices),s.colour_attr,encoding=s.encoding)
            # the live shape's material stays (the atlas, the greybox preview or the user's own); contract.stamp
            # replaces the greybox preview, and an older shape's built-in preview, with the scene's Atlas Material
            roles=contract.classify_by_slope(me,top='paving' if s.kind=='WALL' else 'grass')
            contract.stamp(context,ob,self,[source],roles=roles)
            ob['ps1_piece_tile']=s.tile;ob['ps1_piece_raw_per_unit']=s.raw_per_unit
            ob['ps1_spline_colour_attr']=s.colour_attr;ob['ps1_spline_encoding']=s.encoding
            ob['ps1_spline_settings']=json.dumps({k:getattr(source.ps1_spline_shape,k) for k in SHAPE_FIELDS},sort_keys=True)
            for old in list(context.scene.objects):
                if old!=ob and contract.is_output_of(old,self.bl_idname) and source in contract.recorded_sources(old):contract.retire(old)
            session.commit()
        # a guide that turns back sharply, with the slopes on the inside of the corner, can still overlap
        # them there (T-junctions, or a face hidden inside another): Check Level Mesh the bake (0.04 s on 3,000
        # faces) and say so, rather than leave it to be found when the mesh is joined. Every check it makes:
        # faces through each other and neighbours facing opposite ways went unsaid
        from . import mesh_workshop
        bm=bmesh.new();bm.from_mesh(ob.data)
        try:found=mesh_workshop.level_audit(context,ob,bm,hidden=True)
        finally:bm.free()
        from .edit_common import GEOMETRY_CHECKS,fault_counts
        said=fault_counts(found,GEOMETRY_CHECKS)
        if said:
            self.report({'WARNING'},f'Baked {ob.name}; Check Level Mesh finds {said}, usually where the guide turns '
                        'back sharply with the slope on the inside of the corner. Ease or open out that corner and bake '
                        'again, or repair them in the mesh (Check Level Mesh in Edit Mode selects them)')
        if self.edit:bpy.ops.object.mode_set(mode='EDIT')
        return {'FINISHED'}


def _matrix_scaled(matrix):
    cols=list(matrix.col)
    return (any(abs(c.length-1)>1e-4 for c in cols) or
            any(abs(cols[i].dot(cols[j]))>1e-4 for i in range(3) for j in range(i)) or
            matrix.determinant()<0)


def local_scaled(ob):
    return ob is not None and any(abs(v-1)>1e-4 for v in ob.scale)


def scaled(ob):
    # Object.scale alone misses parent scale, delta transforms, constraints and shear.
    return ob is not None and _matrix_scaled(ob.matrix_world.to_3x3())


def inherited_scaled(ob):
    if ob is None:return False
    if any(abs(v)<1e-8 for v in ob.scale):return True
    matrix=ob.matrix_world.to_3x3().copy()
    for i in range(3):matrix.col[i]=matrix.col[i]/ob.scale[i]
    return _matrix_scaled(matrix)


class PS1_OT_spline_apply_scale(bpy.types.Operator):
    """Apply local scale to the guide points and restore the surface dimensions shown in tiles.
The route stays in place, object scale becomes 1, and point height factors are kept; a scale that mirrors the route (X
or Y negative, not both) swaps Side, so the terrain stays on its side. For scale inherited from a parent, delta
transform or constraint, correct that transform first"""
    bl_idname='ps1.spline_apply_scale';bl_label='Apply Scale (Keep Tile Sizes)';bl_options={'REGISTER','UNDO'}

    @classmethod
    def poll(cls,context):
        ob=context.active_object
        if not is_shape(ob):
            cls.poll_message_set('Select a live wall, cliff, mountain or ridge guide')
            return False
        if not editable_guide(ob):
            cls.poll_message_set('This guide is linked from another file; make it local (Object > Relations > Make Local) first')
            return False
        if inherited_scaled(ob):
            cls.poll_message_set('The scale comes from a parent, delta transform or constraint, not the guide itself; '
                                 'fix it there')
            return False
        if not local_scaled(ob):
            cls.poll_message_set('The guide has no scale to apply (its Scale is already 1)')
            return False
        return True

    def execute(self,context):
        ob=context.active_object
        if ob.data.users > 1:
            self.report({'WARNING'},'Other objects share this guide\'s curve data. Make it single-user (Object > Relations > '
                                  'Make Single User > Object & Data), then apply scale')
            return {'CANCELLED'}
        mode=context.mode
        core()._to_object_mode(context)
        for other in list(context.selected_objects):
            if other!=ob:other.select_set(False)
        ob.select_set(True)
        # a scale that mirrors the route across (X or Y negative, not both), once applied, turns it the other
        # way round in the guide's own space: the terrain keeps its side of the route only if Side swaps with it (it
        # moved across). Z alone (upside down) or X and Y both (half a turn) leave the side as it is
        mirrored=ob.scale[0]*ob.scale[1]<0
        # properties=False keeps each point's radius (its height factor) unchanged
        bpy.ops.object.transform_apply(location=False,rotation=False,scale=True,properties=False)
        if mirrored:
            s=ob.ps1_spline_shape
            s.side='LEFT' if s.side=='RIGHT' else 'RIGHT'
        sync(ob)
        if mode=='EDIT_CURVE':bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'},'Scale applied; heights and thickness are in tiles again')
        return {'FINISHED'}


class PS1_OT_spline_return(bpy.types.Operator):
    """Keep mesh edits, hide this mesh and return directly to its spline in Edit Mode, showing the spline again if it
is hidden"""
    bl_idname='ps1.spline_return';bl_label='Edit Source Spline';bl_options={'REGISTER','UNDO'}

    @classmethod
    def poll(cls,context):
        if contract.is_output_of(context.active_object,'ps1.spline_shape_bake'):return True
        cls.poll_message_set('Select a mesh baked from a wall, cliff or mountain guide (Bake and Edit Mesh)')
        return False

    def execute(self,context):
        from . import identity
        from .getting_started import _reveal_object,_why_unseen
        identity.fix_copies()
        ob=context.active_object
        # this scene's guides, those in a collection excluded from the view layer too: brought back below
        found=[s for s in contract.recorded_sources(ob) if context.scene.objects.get(s.name)==s]
        sources=[s for s in found if is_shape(s)]
        if not sources:
            # a guide made into something else since (Make from Curve > Path) was said to be missing
            self.report({'WARNING'},_guide_changed(ob,found[0]) if found else
                        'The guide this mesh was baked from is not in this scene (deleted, or in another scene), so '
                        'there is no spline to go back to. Nothing was hidden')
            return {'CANCELLED'}
        core()._to_object_mode(context)
        # the guide brought into sight before the mesh is hidden, as Edit Source does: a guide hidden or turned
        # off in the viewport was opened in Edit Mode out of sight, or, itself turned off, failed with a Python
        # error, and the mesh was hidden all the same
        unseen=[s for s in sources if not _reveal_object(context,s)]
        if unseen:
            self.report({'WARNING'},f'{_why_unseen(context,unseen[0])}. Nothing was hidden')
            return {'CANCELLED'}
        if not editable_guide(sources[0]):
            self.report({'WARNING'},f"'{sources[0].name}' is linked from another file, so it can't be edited here: "
                                    'make it local (Object > Relations > Make Local), then try again. Nothing was '
                                    'hidden')
            return {'CANCELLED'}
        contract.retire(ob)
        contract.reveal(sources);core()._activate(context,sources[0]);bpy.ops.object.mode_set(mode='EDIT')
        return {'FINISHED'}


def _guide_changed(mesh,guide):
    """Edit Source Spline's refusal when `guide`, which `mesh` was baked from, is no longer a wall, cliff, mountain or
    ridge guide (Make from Curve made it something else since): what it is now, and how to bake it."""
    from .live_curves import KIND_LABEL,_live_modifiers
    kind=guide.get('ps1_curve_kind') if guide.type=='CURVE' else None
    now=KIND_LABEL.get(kind) if kind not in ('WALL','CLIFF','MOUNTAIN','RIDGE','BACKDROP') else None
    try:was=KIND_LABEL.get(json.loads(mesh.get('ps1_spline_settings') or '{}').get('kind'))
    except (TypeError,ValueError,AttributeError):was=None
    what=(f"is {'' if now.endswith('s') else 'an ' if now[0] in 'AEIOU' else 'a '}{now} now (Make from Curve)" if now
          else 'is no longer a wall, cliff or mountain guide')
    bake='Convert to Mesh Copies (Finish) bakes it as it is now, or ' if now and _live_modifiers(guide) else ''
    back=f'Make from Curve > {was}' if was else 'Make from Curve (Wall, Cliff or Mountain Face)'
    return (f"'{guide.name}', which this mesh was baked from, {what}, so there is no spline shape to go back to. "
            f'{bake}{back} makes it {"a " + was.lower() if was else "a guide"} again. Nothing was hidden')


class PS1_OT_selected_surface(bpy.types.Operator):
    """Assign a surface role to selected faces in mesh Edit Mode while keeping their materials and UVs"""
    bl_idname='ps1.selected_surface';bl_label='Set Selected Surface';bl_options={'REGISTER','UNDO'}
    role: EnumProperty(name='Surface',items=[(r,r.title(),contract.ROLE_HELP[r]) for r in contract.ROLES])

    @classmethod
    def poll(cls,context):
        if context.mode=='EDIT_MESH':return True
        cls.poll_message_set('Works in Edit Mode on a mesh: select it, press Tab, then select faces (Face Select, 3)')
        return False

    def execute(self,context):
        count=0
        for ob in context.objects_in_mode_unique_data:
            if ob.type!='MESH':continue
            bm=bmesh.from_edit_mesh(ob.data)
            faces=[f for f in bm.faces if f.select and not f.hide]
            if not faces:continue
            layer=bm.faces.layers.int.get('ps1_surface_role')
            if layer is None:
                layer=bm.faces.layers.int.new('ps1_surface_role')
                for f in bm.faces:f[layer]=-1
            st=context.scene.ps1_settings
            attr_name=ob.get('ps1_spline_colour_attr',st.colour_attr)
            encoding=ob.get('ps1_spline_encoding',st.encoding)
            if (bm.loops.layers.float_color.get(attr_name) is None and
                    bm.loops.layers.color.get(attr_name) is None and
                    bm.verts.layers.float_color.get(attr_name) is None and
                    bm.verts.layers.color.get(attr_name) is None):
                tint=bm.loops.layers.float_color.new(attr_name)
                neutral=.5 if encoding=='PS1' else 1
                for f in bm.faces:
                    for loop in f.loops:loop[tint]=(neutral,neutral,neutral,1)
            # Adding custom data can invalidate previously held element wrappers.
            faces=[f for f in bm.faces if f.select and not f.hide]
            layer=bm.faces.layers.int.get('ps1_surface_role')
            for f in faces:f[layer]=contract.ROLES.index(self.role)
            ob['ps1_surface_roles']=json.dumps(contract.ROLES)
            bmesh.update_edit_mesh(ob.data,loop_triangles=False,destructive=False);count+=len(faces)
        if not count:
            self.report({'WARNING'},'No faces are selected. In Face Select (3), select the faces to give this surface')
            return {'CANCELLED'}
        self.report({'INFO'},f'{count} selected faces set to {self.role}');return {'FINISHED'}


def _faces_on_right(order,cyclic,edge_of,positions,matrix):
    """Terrain grows to the RIGHT of the drawing direction (Side = Right). Trace so that the faces
    the edges belong to lie on the LEFT: a cliff or mountain traced from a floor's edge then rises
    away from that floor, facing it. Wire edges with no faces: closed loops run anticlockwise, so
    the terrain grows outwards; open chains keep their order."""
    pairs=list(zip(order,order[1:]))+([(order[-1],order[0])] if cyclic and len(order)>2 else [])
    vote=total=0.0
    for a,b in pairs:
        edge=edge_of.get(frozenset((a,b)))
        if edge is None:continue
        pa,pb=positions[a],positions[b]
        for face in edge.link_faces:
            c=matrix@face.calc_center_median()
            side=(pb.x-pa.x)*(c.y-pa.y)-(pb.y-pa.y)*(c.x-pa.x)
            vote+=side;total+=abs(side)
    # faces on both sides (an edge chain across a floor) cancel out: treat that as no faces,
    # rather than letting rounding noise pick a side
    if abs(vote)>1e-6*total and abs(vote)>1e-12:
        return vote<0
    if cyclic and len(order)>2:
        area=sum(positions[a].x*positions[b].y-positions[b].x*positions[a].y for a,b in pairs)
        return area<0
    return False


def selected_edge_chains(context,leave_upright=False,left_out=None,owners=None):
    """Trace simple selected edge components without changing the source meshes. leave_upright: the edges that
    stand upright (the side of a wall or of an opening, which a rim loop picks up) are left out, for a piece that
    runs along the ground (a fence, a battlement); their number is appended to the list `left_out`, and a selection
    of nothing else raises ValueError. The mesh each chain is on is appended to the list `owners`, in order."""
    from . import edit_common as E
    chains=[]
    for ob in context.objects_in_mode_unique_data:
        if ob.type!='MESH':continue
        bm=bmesh.from_edit_mesh(ob.data);bm.verts.index_update()
        edges=[e for e in bm.edges if e.select and not e.hide]
        if leave_upright:
            level=[e for e in edges if not E.upright(e,ob.matrix_world)]
            if edges and not level:
                raise ValueError('The selected edges stand upright (the side of a wall, or the side of an opening). '
                                 'Select level or sloping edges to run along')
            if left_out is not None and len(level)!=len(edges):left_out.append(len(edges)-len(level))
            edges=level
        edge_of={frozenset((e.verts[0].index,e.verts[1].index)):e for e in edges}
        adjacency={};positions={}
        for edge in edges:
            a,b=edge.verts
            adjacency.setdefault(a.index,set()).add(b.index)
            adjacency.setdefault(b.index,set()).add(a.index)
            positions[a.index]=ob.matrix_world@a.co;positions[b.index]=ob.matrix_world@b.co
        if any(len(n)>2 for n in adjacency.values()):
            raise ValueError('Select an edge chain or boundary loop without branches; use Edge Select (2)')
        unused={tuple(sorted((e.verts[0].index,e.verts[1].index))) for e in edges}
        while unused:
            seed=min(unused)[0];component={seed};queue=[seed]
            while queue:
                for v in adjacency[queue.pop()]:
                    if v not in component:component.add(v);queue.append(v)
            ends=sorted(v for v in component if len(adjacency[v])==1)
            start=ends[0] if ends else min(component);current=start;order=[start]
            while True:
                choices=sorted(n for n in adjacency[current] if tuple(sorted((current,n))) in unused)
                if not choices:break
                nxt=choices[0];unused.remove(tuple(sorted((current,nxt))))
                if nxt==start:break
                order.append(nxt);current=nxt
            cyclic=not bool(ends)
            if _faces_on_right(order,cyclic,edge_of,positions,ob.matrix_world):
                order.reverse()
            chains.append(([positions[v].copy() for v in order],cyclic))
            if owners is not None:owners.append(ob)
    if not chains:raise ValueError('Select edges to trace first (Edge Select: 2)')
    return chains


# ---------------------------------------------------------------------------
# Linking guides: one wall round a corner instead of two pieces meeting at a seam
# ---------------------------------------------------------------------------

def _points_of(ob,spline):
    """A Bezier spline's points as dicts in world space (position, radius, handle types and positions)."""
    M=ob.matrix_world
    return [dict(co=M@p.co,radius=p.radius,lt=p.handle_left_type,rt=p.handle_right_type,
                 hl=M@p.handle_left,hr=M@p.handle_right) for p in spline.bezier_points]


def _plain_points(points):
    """World positions as traced points: radius 1, sharp (vector) handles."""
    return [dict(co=Vector(co),radius=1.0,lt='VECTOR',rt='VECTOR',hl=None,hr=None) for co in points]


def _new_spline(ob,points,cyclic,resolution):
    """A new Bezier spline on `ob` through `points` (world-space dicts, as _points_of), in order."""
    inv=ob.matrix_world.inverted_safe()
    new=ob.data.splines.new('BEZIER');new.bezier_points.add(len(points)-1);new.use_cyclic_u=cyclic
    new.resolution_u=resolution
    for q,d in zip(new.bezier_points,points):
        q.co=inv@d['co'];q.radius=d['radius']
        q.handle_left_type=q.handle_right_type='FREE'
        if d['hl'] is not None:q.handle_left=inv@d['hl']
        if d['hr'] is not None:q.handle_right=inv@d['hr']
        q.handle_left_type=d['lt'];q.handle_right_type=d['rt']
    return new


def _write_spline(ob,spline,points,cyclic):
    """Replace a Bezier spline's points with `points` (world-space dicts, as _points_of), in order. A guide whose curve
    other objects share (a linked duplicate, Alt+D) gets a copy of its own first: written into the shared
    curve, the change reached every copy, unselected ones too."""
    if ob.data.users>1:
        k=next(i for i,sp in enumerate(ob.data.splines) if sp==spline)
        ob.data=ob.data.copy();spline=ob.data.splines[k]
    new=_new_spline(ob,points,cyclic,spline.resolution_u)
    ob.data.splines.remove(spline)
    return new


def _open_splines(ob):
    return [sp for sp in ob.data.splines if sp.type=='BEZIER' and not sp.use_cyclic_u and len(sp.bezier_points)>1]


OVERLAP='overlap'
# Join Guides: open ends closer than this share of a tile meet at the active guide's end. Joined by a span, a
# gap of 0.1 tile built a column of faces 0.1 tile across all the way up a cliff (slivers); LEDGE_MIN is the same width.
# The active guide's end stays where it is: traced from a floor, it is on that floor's corner, where Bake and Join
# welds it (meeting half way, a gap near 0.12 put it 0.06 tile off the corner, past the weld, and left a sliver there)
MEET_UNDER=LEDGE_MIN


def _joined(a,b,tol,near,close=0.0):
    """Join two point lists end to end where their ends meet (within `tol`, world units), keeping `a`'s direction:
    (points, cyclic, how far apart the joined ends were); None when no end of `b` meets an end of `a` within `tol`;
    OVERLAP when `b` runs back over `a` (a point of one, other than where they meet or close a ring, within `near` of
    a point of the other), which joined would build the same stretch twice or fold the guide on itself. A meeting point
    is kept once, and ends closer than `close` meet at `a`'s point (`b`'s end is left out); ends further apart are
    joined by a span between them. The guide closes into a ring only where its two new ends meet (within a
    millionth of `tol`)."""
    ends=[]
    for a_end in ('end','start'):
        for b_end in ('start','end'):
            pa=a[-1]['co'] if a_end=='end' else a[0]['co']
            pb=b[0]['co'] if b_end=='start' else b[-1]['co']
            ends.append(((pa-pb).length,a_end,b_end))
    gap,a_end,b_end=min(ends)
    if gap>tol:return None
    b=list(b) if (a_end=='end')==(b_end=='start') else list(reversed(b))
    for d in b:                                        # reversed: a point's two handles swap sides
        if (a_end=='end')!=(b_end=='start'):
            d['lt'],d['rt'],d['hl'],d['hr']=d['rt'],d['lt'],d['hr'],d['hl']
    meet=1e-6*max(1.0,tol)
    merged=gap<=meet or gap<close
    # b in joined order: its first point is the one at a's end (or start, reversed); the far end may close a ring
    inner_b=b[1:] if a_end=='end' else b[:-1]
    if not merged:inner_b=b
    far_a=a[0]['co'] if a_end=='end' else a[-1]['co']
    for d in inner_b:
        hits=[q for q in a if (q['co']-d['co']).length<=near]
        if hits and not (len(hits)==1 and (hits[0]['co']-far_a).length<=near and d is (b[-1] if a_end=='end' else b[0])):
            return OVERLAP
    if a_end=='end':
        joined=a+(b[1:] if merged else b)
    else:
        joined=(b[:-1] if merged else b)+a
    closes=len(joined)>2 and (joined[0]['co']-joined[-1]['co']).length<=meet
    if closes:joined=joined[:-1]
    return joined,closes,gap


def _traced_guides(context,kind,sources):
    """Live guides traced from the same mesh with the same shape, which a new trace can carry on."""
    out=[]
    for ob in context.scene.objects:
        if not is_shape(ob) or ob.ps1_spline_shape.kind!=kind or ob.get('ps1_trace_sources') is None:continue
        # a hidden guide (Bake and Join hides the one it baked; its piece is in the mesh) is left as it is
        if not ob.visible_get(view_layer=context.view_layer):continue
        try:names=json.loads(ob['ps1_trace_sources'])
        except (TypeError,ValueError):continue
        if set(names)&set(sources):out.append(ob)
    return out


class PS1_OT_join_guides(bpy.types.Operator):
    """Join the selected wall, cliff, mountain or ridge guides into the active one, end to end where their ends meet
(or are within Bridge Gaps Up To of each other: a span joins them, or, under 0.12 tile apart, they meet at the active guide's end),
so one piece runs round the corner instead of two meeting at a seam. When the last two free ends meet too, the guide
closes into a ring. A guide's other splines move into the active guide with it. The active guide's settings stay; the
others are removed"""
    bl_idname='ps1.join_guides';bl_label='Join Guides';bl_options={'REGISTER','UNDO'}
    gap: FloatProperty(name='Bridge Gaps Up To (tiles)',default=4.0,min=0.0,max=100.0,step=25,
                       description='Maximum distance between open ends. Ends within the limit get a connecting span; '
                                   'ends under 0.12 tile apart meet at the active guide\'s end instead. At zero, only '
                                   'ends at the same '
                                   'position join')

    @classmethod
    def poll(cls,context):
        if context.mode!='OBJECT':
            cls.poll_message_set('Works in Object Mode on two or more wall, cliff, mountain or ridge guides')
            return False
        ob=context.active_object
        if not is_shape(ob) or len([o for o in context.selected_objects if is_shape(o)])<2:
            cls.poll_message_set('Select two or more wall, cliff, mountain or ridge guides, the one whose settings '
                                 'to keep last (active)')
            return False
        return True

    def execute(self,context):
        target=context.active_object
        t=target.ps1_spline_shape.tile
        others=[o for o in context.selected_objects if is_shape(o) and o is not target]
        kinds={o.ps1_spline_shape.kind for o in others}-{target.ps1_spline_shape.kind}
        if kinds:
            self.report({'WARNING'},'These guides are different shapes ('+', '.join(sorted(kinds|{target.ps1_spline_shape.kind}))
                        +'): join guides of one shape, or set their Shape the same first');return {'CANCELLED'}
        # a guide's heights and widths are in its own tiles: joined into a guide of another tile size it would
        # change size, so refuse rather than resize it silently
        sizes=sorted({round(o.ps1_spline_shape.tile,6) for o in others}-{round(t,6)})
        if sizes:
            self.report({'WARNING'},f'{target.name} is built in {t:g}-unit tiles and '+', '.join(
                o.name for o in others if round(o.ps1_spline_shape.tile,6) in sizes)+' in '+', '.join(
                f'{s:g}' for s in sizes)+'-unit tiles: joined, it would change size. Join guides made with the '
                'same tile size');return {'CANCELLED'}
        joined,bridged,met,ring,overlaps=[],[],[],False,set()
        near=1e-3*t
        for _round in range(len(others)):              # a chain of guides joins in any order
            progress=False
            for other in list(others):
                if any(sp.type!='BEZIER' for sp in other.data.splines):continue
                got=None
                for main in _open_splines(target):
                    for theirs in _open_splines(other):
                        got=_joined(_points_of(target,main),_points_of(other,theirs),self.gap*t,near,MEET_UNDER*t)
                        if got==OVERLAP:overlaps.add(other.name);got=None
                        if got is not None:break
                    if got is not None:break
                if got is None:continue
                overlaps.discard(other.name)
                points,cyclic,gap=got
                # its other splines come too, where they were: read before anything is written, as a linked duplicate
                # shares its curve with the guide written to (its splines then included the join, built twice)
                rest=[(_points_of(other,sp),sp.use_cyclic_u,sp.resolution_u) for sp in other.data.splines
                      if sp!=theirs and len(sp.bezier_points)]
                _write_spline(target,main,points,cyclic)
                for spline_points,spline_cyclic,resolution in rest:
                    _new_spline(target,spline_points,spline_cyclic,resolution)
                if gap>1e-6*t:(met if gap<MEET_UNDER*t else bridged).append(gap/t)
                ring=ring or cyclic
                names=set(json.loads(target.get('ps1_trace_sources','[]') or '[]'))
                names|=set(json.loads(other.get('ps1_trace_sources','[]') or '[]'))
                if names:target['ps1_trace_sources']=json.dumps(sorted(names))
                joined.append(other.name);others.remove(other)
                bpy.data.objects.remove(other);progress=True
            if not progress:break
        if not joined:
            if overlaps:
                self.report({'WARNING'},f"{', '.join(sorted(overlaps))} runs back over {target.name}: joined, the "
                            'same stretch would be built twice. Delete the points they share from one guide first')
                return {'CANCELLED'}
            # the active guide too: with a poly one active, this said no end was near ends that touched
            if any(any(sp.type!='BEZIER' for sp in o.data.splines) for o in [target]+others):
                self.report({'WARNING'},'Join Guides joins Bezier guides: a selected guide has a poly or NURBS spline '
                            '(Curve Edit Mode: Set Spline Type to Bezier)');return {'CANCELLED'}
            self.report({'WARNING'},f'No end of the other guides is within {self.gap:g} tiles of an end of '
                        f'{target.name}. Move an end closer, or raise Bridge Gaps Up To');return {'CANCELLED'}
        target.data.update_tag();context.view_layer.update()
        note=(f'; {_plural(len(bridged),"gap")} bridged ('
              +', '.join(_plural(float(f'{g:.2g}'),'tile') for g in bridged)+')') if bridged else ''
        note+=(f'; {_plural(len(met),"gap")} under {MEET_UNDER:g} tile closed, the ends meeting at the end of {target.name} ('
               +', '.join(_plural(float(f'{g:.2g}'),'tile') for g in met)+')') if met else ''
        self.report({'WARNING'} if others else {'INFO'},
                    f"Joined {', '.join(joined)} into {target.name}"+(', closing it into a ring' if ring else '')+note
                    +(f"; {', '.join(o.name for o in others)} left: "
                      +('it runs back over the joined guide' if set(o.name for o in others)<=overlaps
                        else 'no end near enough') if others else ''))
        return {'FINISHED'}


def _plural(n,word):
    if isinstance(n,float) and n.is_integer():n=int(n)
    return f'{n:g} {word}' if n==1 else f'{n:g} {word}s'


class PS1_OT_edges_to_spline(bpy.types.Operator):
    """Trace the selected edges as a live wall, cliff, mountain or ridge guide.
A connected run can extend a visible guide of the same shape traced from this mesh. A cliff or mountain traced from
one mesh keeps a ring at each traced vertex for Bake and Join"""
    bl_idname='ps1.edges_to_spline';bl_label='Selected Edges to Spline';bl_options={'REGISTER','UNDO'}
    kind: EnumProperty(name='Shape',items=KINDS,default='WALL')
    carry_on: BoolProperty(name='Carry On a Traced Guide',default=True,
                           description='Extend a visible guide of the same shape traced from this mesh when the new '
                                       'run meets an open end. A run that meets both ends closes the guide. Turn this '
                                       'off to make a separate guide')

    @classmethod
    def poll(cls,context):
        if context.mode=='EDIT_MESH':return True
        cls.poll_message_set('Works in Edit Mode on a mesh: select it, press Tab, then select edges (Edge Select, 2)')
        return False

    def execute(self,context):
        # edges standing upright (a wall's or an opening's side) leave a guide climbing straight up, and the
        # wall, cliff, mountain or ridge built on it lay flat on the ground: they are left out, as a fence leaves them
        standing,owners=[],[]
        try:chains=selected_edge_chains(context,leave_upright=True,left_out=standing,owners=owners)
        except ValueError as exc:
            self.report({'WARNING'},str(exc));return {'CANCELLED'}
        # each run with the mesh its edges are on: every mesh in Edit Mode was taken as a source, so with two in
        # Edit Mode a cliff traced on one was not attached to it (no Bake and Join), and Carry On took up guides
        # traced from the other
        chains=[(points,cyclic,owner.name) for (points,cyclic),owner in zip(chains,owners)]
        core()._to_object_mode(context)
        # a run that carries on a guide already traced from this mesh extends it: one wall round the corner
        carried,overlapped,fitted_notes=[],[],[]
        if self.carry_on:
            left=[]
            for points,cyclic,source in chains:
                done=False
                if not cyclic:
                    for guide in _traced_guides(context,self.kind,[source]):
                        tol=1e-3*guide.ps1_spline_shape.tile
                        for main in _open_splines(guide):
                            got=_joined(_points_of(guide,main),_plain_points(points),tol,tol)
                            if got==OVERLAP:
                                if guide.name not in overlapped:overlapped.append(guide.name)
                                continue
                            if got is None:continue
                            joined,ring,_gap=got
                            _write_spline(guide,main,joined,ring)
                            guide.data.update_tag();carried.append((guide,len(points)-1,ring));done=True
                            fitted_notes.append(_fit_ridge_taper(guide));break
                        if done:break
                if not done:left.append((points,cyclic,source))
            chains=left
        said='; '.join(f"{g.name} carried on along {n} more edge{'s' if n!=1 else ''}"
                       +(', closing it into a ring' if ring else '') for g,n,ring in carried)
        if not chains:
            guide=carried[-1][0]
            for o in list(context.selected_objects):o.select_set(False)
            core()._activate(context,guide)
            bpy.ops.object.mode_set(mode='EDIT')
            self.report({'WARNING'} if standing else {'INFO'},
                        said+': one piece runs round the corner (Carry On a Traced Guide; F9 to trace a separate one)'
                        +''.join(f'; {n}' for n in fitted_notes if n)+_upright_note(standing))
            return {'FINISHED'}
        with BuildSession(context) as session:
            data=bpy.data.curves.new('Traced Edge Guides','CURVE');data.dimensions='3D'
            for points,cyclic,_source in chains:
                spline=data.splines.new('BEZIER');spline.bezier_points.add(len(points)-1);spline.use_cyclic_u=cyclic
                for i,(point,co) in enumerate(zip(spline.bezier_points,points)):
                    point.co=co;point.radius=1
                    point.handle_left_type=point.handle_right_type='VECTOR'
                    point.select_control_point=point.select_left_handle=point.select_right_handle=i==1
            ob=bpy.data.objects.new('Traced '+self.kind.title(),data);core()._link(context,ob)
            core()._activate(context,ob);enable(context,ob,self.kind)
            ob.ps1_spline_shape.guide_points=True     # a ring on every traced vertex: Bake and Join welds onto them
            taper=0
            if self.kind=='RIDGE':
                # a traced guide turns sharp corners: with the full dip in a tight bend the crest lay on the floor
                # for five slope reaches either side of each one. It keeps its height instead (Dip in Tight Bends 0)
                s=ob.ps1_spline_shape
                s.saddle=0
                if s.end_taper<LOOKS[s.ridge_look]['end_taper']-1e-6:taper=s.end_taper      # enable fitted it
                if taper:
                    # remembered so that Carry On refits it as the run grows (unless End Taper is set by hand since)
                    ob['ps1_taper_look']=LOOKS[s.ridge_look]['end_taper'];ob['ps1_taper_fitted']=taper
            names=list(dict.fromkeys(source for _points,_cyclic,source in chains))
            ob['ps1_trace_sources']=json.dumps(names)
            sources=[bpy.data.objects.get(n) for n in names]
            # a cliff's or mountain's foot is the traced line itself; a wall stands centred on it with a bottom face,
            # which would lie on the floor (Wall Up from Edges builds a wall into the mesh instead)
            if self.kind not in ('WALL','RIDGE') and len(sources)==1 and sources[0] is not None and sources[0].type=='MESH':
                ob['ps1_attach_to']=sources[0]        # Bake and Join (live_from_edges) welds it into that mesh
            session.commit()
        bpy.ops.object.mode_set(mode='EDIT')
        # say what was made: a live shape, not a bare curve
        label=dict((k,l) for k,l,_d in KINDS).get(self.kind,self.kind.title())
        self.report({'WARNING'} if standing else {'INFO'},
                    f'{ob.name}: a live {label.lower()} guide along the selected edges (the source mesh is '
                    'unchanged); shape it in the sidebar or with its arrows'
                    +('; Bake and Join welds it into '+names[0] if ob.get('ps1_attach_to') is not None else '')
                    +(f'; its ends come down over {taper:.3g} tiles to suit this run (End Taper)' if taper else '')
                    +(f'; {said}' if said else '')
                    +(f"; traced as a new guide where it runs back over {', '.join(overlapped)}" if overlapped else '')
                    +''.join(f'; {n}' for n in fitted_notes if n)+_upright_note(standing))
        return {'FINISHED'}


def _fit_ridge_taper(ob):
    """A traced Mountain Ridge carried on round a corner refits the End Taper fit_ridge_ends gave it when it was
    traced: END_SHARE of its shortest open run while the ends would still meet, back to the look's own value once the
    run is long enough. Left alone when End Taper was never fitted, or was changed by hand since. Returns the note for
    the report, or ''."""
    s=ob.ps1_spline_shape
    if s.kind!='RIDGE':return ''
    fitted,look=ob.get('ps1_taper_fitted'),ob.get('ps1_taper_look')
    if fitted is None or look is None or abs(s.end_taper-fitted)>1e-4:return ''
    run=shortest_open_run(ob)
    if run is None:return ''
    tiles=run/max(s.tile,1e-6)
    want=float(look) if tiles>=2*look-1e-6 else min(max(round(tiles*END_SHARE,2),.5),float(look))
    ob['ps1_taper_fitted']=want
    if abs(want-s.end_taper)<1e-4:return ''
    s.end_taper=want
    if want>=look-1e-4:return f'End Taper back to {want:g} tiles'
    return (f'End Taper {want:g} tiles, a quarter of the {tiles:.3g}-tile run, so the ridge rises to its Height '
            f'(at {look:g} it would barely leave the ground)')


def _upright_note(standing):
    n=sum(standing)
    return (f"; {n} upright edge{'s' if n!=1 else ''} left out (the side of a wall or of an opening): a guide runs "
            f"along level or sloping edges" if n else '')


CORNER_TURN=math.radians(30)   # a sharp guide point turning this much is a corner (as the path group's)


def corners_into_slopes(ob):
    """The sharp points of a cliff's, mountain's or ridge's guide where the live surface is narrowed into the
    corner and Check Level Mesh can find a T-junction (or, climbing, crossing faces): [(spline, point index)].

    A cliff or mountain narrows the half of its cross-section inside a bend to fit (version 6), and round a sharp
    corner whose inside is the side its terrain extends to, the rows of its front and back slopes are squeezed within
    a hair of each other there (46 of 120 mountains and 38 of 120 cliffs tried, Ring Spacing 0.5 and 1, turns of 45 to
    135 degrees). A Mountain Ridge does the same where a sharp corner climbs (26 of 108 dipping into their saddles, a
    few at Dip in Tight Bends 0 and Ring Spacing 0.5). With smooth handles on that point every case tried builds clean
    (360 of 360), and the terrain extending to the outside of the turn, or a flat ridge corner, is clean as it is.
    (version 17) A corner the group mitres (terrain_mitres: a guide whose points are all sharp, a turn of 30 to 120
    degrees, and runs beside it long enough for its mitres) is clean as well, and is not named."""
    s=ob.ps1_spline_shape
    if ob.type!='CURVE' or s.kind not in ('CLIFF','MOUNTAIN','RIDGE'):return []
    found=[]
    sharp=all_sharp(ob.data)
    for k,sp in enumerate(ob.data.splines):
        if sp.type=='BEZIER':
            pts=list(sp.bezier_points)
            cos=[p.co for p in pts]
        elif sp.type=='POLY':
            pts=None
            cos=[p.co.to_3d() for p in sp.points]
        else:continue                       # a NURBS guide has no sharp points
        n=len(cos)
        if n<3:continue
        mitred=set()
        if sharp:
            from .live_handles import _guide_point_rings
            rings,_radii=_guide_point_rings(sp,max(s.segment_length*s.tile,1e-4))
            at={tuple(r):m for r,m in zip(rings,terrain_mitres(s,rings,sp.use_cyclic_u))}
            mitred={i for i,co in enumerate(cos) if at.get(tuple(co))}
        for i,co in enumerate(cos):
            if not sp.use_cyclic_u and i in (0,n-1):continue
            if i in mitred:continue                 # (version 17) mitred: clean
            a,c=cos[i-1],cos[(i+1)%n]
            # the curve's own direction into and out of the point: its handles (Vector handles point along
            # the spans, Free ones may too; Aligned and Automatic ones are in line, a smooth point), or the spans
            # themselves on a poly spline or where a handle has no length
            u,v=(co-a).xy,(c-co).xy
            if pts is not None:
                hin,hout=(co-pts[i].handle_left).xy,(pts[i].handle_right-co).xy
                if hin.length>1e-9*s.tile:u=hin
                if hout.length>1e-9*s.tile:v=hout
            if u.length<1e-9 or v.length<1e-9:continue
            turn=math.atan2(u.x*v.y-u.y*v.x,u.dot(v))
            if abs(turn)<CORNER_TURN:continue
            if s.kind=='RIDGE':
                tol=1e-3*s.tile
                if abs(co.z-a.z)<=tol and abs(c.z-co.z)<=tol:continue      # a flat corner: clean
            elif (turn>0)!=(s.side=='LEFT'):continue                      # the terrain is outside the turn
            found.append((k,i))
    return found


def _smoothable(ob,found):
    """The corners of `found` on Bezier splines (a poly spline's points have no handles to smooth)."""
    return [(k,i) for k,i in found if ob.data.splines[k].type=='BEZIER']


class PS1_OT_spline_smooth_corners(bpy.types.Operator):
    """Give the sharp guide points where this cliff, mountain or ridge is narrowed into the corner smooth (Automatic)
handles, so the surface rounds the corner and Check Level Mesh finds no T-junction there; the surface is checked again
and anything still found is named. Other points are kept"""
    bl_idname='ps1.spline_smooth_corners';bl_label='Smooth Those Corners';bl_options={'REGISTER','UNDO'}

    @classmethod
    def poll(cls,context):
        ob=context.active_object
        if not (ob is not None and is_shape(ob) and editable_guide(ob)):return False
        found=corners_into_slopes(ob)
        if not found:
            cls.poll_message_set('No sharp corner of this guide turns into its slopes')
            return False
        if not _smoothable(ob,found):
            cls.poll_message_set('Its sharp corners are on a poly spline, which has no handles: Set Spline Type to '
                                 'Bezier first')
            return False
        return True

    def execute(self,context):
        ob=context.active_object
        found=corners_into_slopes(ob)
        smooth=_smoothable(ob,found)
        if not smooth:
            # nothing is changed before saying so: a cancelled operator pushes no undo step
            self.report({'WARNING'},f'{ob.name}: its sharp corners are on a poly spline, which has no handles to '
                                    'smooth: Set Spline Type to Bezier first')
            return {'CANCELLED'}
        for k,i in smooth:
            p=ob.data.splines[k].bezier_points[i];p.handle_left_type=p.handle_right_type='AUTO'
        ob.data.update_tag();ob.update_tag()
        traced=ob.get('ps1_attach_to') is not None
        left=len(found)-len(smooth)
        # checked again as the bake checks it: round a corner turning back hard (135 degrees, the terrain
        # inside) the rounded surface still passes through itself, and this said only that the corner was smoothed
        still=surface_faults(context,ob)
        self.report({'WARNING'} if traced or left or still else {'INFO'},
                    f"{ob.name}: {len(smooth)} sharp corner{'s' if len(smooth)!=1 else ''} smoothed"
                    +(f"; {left} on a poly spline left as {'it is' if left==1 else 'they are'} (Set Spline Type to "
                      "Bezier to smooth them)" if left else '')
                    +('; its foot now rounds those corners, off the traced edges, so Bake and Join leaves a gap there'
                      if traced else '')
                    +(f'; Check Level Mesh still finds {still} in its surface, usually where a corner turns back hard '
                      'with the slopes inside it: open that corner out (or shorten Back and Ledge) and check again, or '
                      'repair them in the baked mesh (Check Level Mesh in Edit Mode selects them)' if still else ''))
        return {'FINISHED'}


def surface_faults(context,ob):
    """What Check Level Mesh finds in a guide's live surface as it evaluates now, in words ('2 T-junctions and 4 faces
    through others'; '' when clean): turned outward first, as Bake and Edit Mesh turns its copy."""
    from . import mesh_workshop
    from .edit_common import GEOMETRY_CHECKS,fault_counts
    context.view_layer.update()
    built=ob.evaluated_get(context.evaluated_depsgraph_get())
    mesh=built.to_mesh()
    try:
        if mesh is None or not len(mesh.polygons):return ''
        bm=bmesh.new()
        try:
            bm.from_mesh(mesh);core()._recalc_outside(bm,ob.matrix_world)
            return fault_counts(mesh_workshop.level_audit(context,ob,bm,hidden=True),GEOMETRY_CHECKS)
        finally:bm.free()
    finally:built.to_mesh_clear()


def draw_controls(layout,context,ob):
    s=ob.ps1_spline_shape
    name=('Backdrop hills' if ob.get('ps1_curve_kind')=='BACKDROP' and s.kind=='MOUNTAIN' else
          'Mountain ridge' if s.kind=='RIDGE' else s.kind.title())
    state=generator_state(ob,drawing=True)
    labels={'LIVE':'live','OFF':'Live Surface off','EDIT_OFF':'hidden in Edit Mode',
            'MISSING':'missing generator','INVALID':'incompatible generator','AMBIGUOUS':'multiple generators'}
    layout.label(text=name+' spline: '+labels[state],icon='CURVE_BEZCURVE' if state=='LIVE' else 'ERROR')
    if not editable_guide(ob):
        layout.label(text='Linked/overridden guide: make local to edit.',icon='INFO')
        return
    if state!='LIVE':
        if state=='AMBIGUOUS':
            layout.label(text='Inspect the PS1 modifiers before repairing.',icon='INFO')
        else:
            label=('Enable Live Surface' if state=='OFF' else 'Show in Edit Mode' if state=='EDIT_OFF' else 'Repair Live Generator')
            layout.operator('ps1.spline_repair',text=label,icon='FILE_REFRESH')
        layout.label(text='Curve points and saved dimensions are kept.')
        return
    if scaled(ob):
        warn=layout.column(align=True);warn.alert=True
        warn.label(text='Scaled guide: world sizes differ from tiles',icon='ERROR')
        if inherited_scaled(ob):
            warn.label(text='Inspect parent, delta scale or constraints.')
            warn.label(text='Local Apply Scale alone will not fix this.')
        else:
            warn.operator('ps1.spline_apply_scale',icon='CHECKMARK')
    layout.prop(s,'height')
    if s.kind=='RIDGE':
        _draw_ridge(layout,s,ob)
    elif s.kind=='WALL':layout.prop(s,'width')
    else:
        if s.kind=='MOUNTAIN':layout.prop(s,'style')
        for key in ('side','lean','ledge','ledge_height','ridge','back','back_height','variation'):layout.prop(s,key)
        if s.variation or s.irregularity:
            layout.prop(s,'peak_spacing');layout.prop(s,'irregularity')
            col=layout.column(align=True);col.active=s.irregularity>0   # greyed: they need Irregular Peaks
            for key in ('seed','sharpness','spire_chance'):col.prop(s,key)
    layout.prop(s,'segment_length');layout.prop(s,'guide_points');layout.prop(s,'profile_courses')
    if s.profile_courses:layout.prop(s,'profile_spacing')
    corners=corners_into_slopes(ob)
    if corners:
        # said where the surface is squeezed into a sharp corner, with the way out that builds it clean
        col=layout.column(align=True);col.alert=True
        n=len(corners)
        col.label(text=f"{n} sharp corner{'s' if n!=1 else ''} turn{'' if n!=1 else 's'} into its slopes:",icon='ERROR')
        col.label(text='Check Level Mesh may find a T-junction there.')
        if len(_smoothable(ob,corners))<n:
            col.label(text='Poly points: Set Spline Type to Bezier to smooth.')
        col.operator('ps1.spline_smooth_corners',icon='HANDLE_AUTO')
    if s.kind!='WALL':
        layout.prop(s,'level_rows')
        col=layout.column();col.active=s.level_rows;col.prop(s,'level_below')
    layout.prop(s,'preview')
    from .live_node_assets import draw_handle_toggle
    draw_handle_toggle(layout,ob,context)
    from .live_from_edges import attach_target,draw_join
    if attach_target(ob) is not None:draw_join(layout,ob)     # a guide traced from a mesh's edges welds back into it
    if context.mode=='EDIT_CURVE':
        box=layout.box();box.label(text='Selected control points')
        box.label(text='Set Height uses absolute tile height.',icon='INFO')
        box.operator('ps1.spline_point_height',text='Set Selected Height...',icon='ARROW_LEFTRIGHT')
        box.operator('ps1.spline_point_height',text='Reset Point Heights').reset=True
        box.label(text='Alt+S: relative height. G / E: shape.')
        box.label(text='G, Z: raise the base of the surface.')
        box.operator('curve.handle_type_set',text='Smooth Handles').type='AUTOMATIC'
        box.operator('curve.handle_type_set',text='Sharp Handles').type='VECTOR'
        box.operator('curve.subdivide',text='Add Point Between Selected')
        from . import edit_points
        edit_points.draw_curve_point_tools(box)
        box.label(text='Right-click > PS1 Guide has these too.')
    else:layout.operator('object.editmode_toggle',text='Edit Spline Points',icon='EDITMODE_HLT')
    if s.kind=='MOUNTAIN' and context.mode=='OBJECT':
        layout.operator('ps1.mountain_range_fit',icon='WORLD')   # needs the floor selected too (it says so)
    if context.mode=='OBJECT' and len([o for o in context.selected_objects if is_shape(o)])>=2:
        layout.operator('ps1.join_guides',icon='AUTOMERGE_ON')   # one piece round the corner
    layout.operator('ps1.spline_shape_bake',icon='MESH_DATA')


def _draw_ridge(layout,s,ob=None):
    """A Mountain Ridge's own controls: its look, the crest and slopes, the ends, the peaks, and how steep it is."""
    layout.prop(s,'ridge_look')
    layout.prop(s,'ridge',text='Crest Width (tiles)')
    layout.prop(s,'back',text='Slope Reach (tiles)')
    layout.prop(s,'ledge',text='Bench Depth (tiles)')
    layout.prop(s,'ledge_height',text='Bench Height')
    layout.prop(s,'end_taper');layout.prop(s,'end_width')
    run=shortest_open_run(ob) if ob is not None else None
    if run is not None and run<2*s.end_taper*s.tile-1e-6:
        # the two tapers meet: the crest tops out at this share of Height in the middle (end_factor)
        share=end_factor(s,run/2,run,False)
        col=layout.column(align=True);col.alert=True
        col.label(text=f'The ends meet: the crest reaches {share*100:.0f}% of Height.',icon='ERROR')
        col.label(text=f'End Taper under {run/s.tile/2:.3g} tiles lets it stand up.')
    layout.prop(s,'saddle')
    layout.prop(s,'variation')
    if s.variation or s.irregularity:
        layout.prop(s,'peak_spacing');layout.prop(s,'irregularity')
        col=layout.column(align=True);col.active=s.irregularity>0
        for key in ('seed','sharpness','spire_chance'):col.prop(s,key)
    # how steep: Spyro 1's walkable banks are about 37 degrees at the median; the builders call over 45 steep
    base,top=ridge_slope(s),ridge_slope(s,highest_factor(s))
    col=layout.column(align=True)
    steep=top>45.0
    col.alert=steep
    col.label(text=f'Slopes {base:.0f}\u00b0 (up to {top:.0f}\u00b0 at the tallest peak)',
              icon='ERROR' if steep else 'INFO')
    if steep:
        col.label(text='Steeper than 45\u00b0: too steep to climb.')
        col.label(text='Lower Height or widen Slope Reach.')


class PS1_PT_edit_shapes(bpy.types.Panel):
    bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='PS1 Tools';bl_parent_id='PS1_PT_main'
    bl_label='Edit Mode Workshop';bl_order=-1

    @classmethod
    def poll(cls,context):
        return is_shape(context.active_object) or context.mode in {'EDIT_MESH','EDIT_CURVE'} or contract.is_output_of(context.active_object,'ps1.spline_shape_bake')

    def draw(self,context):
        layout=self.layout;ob=context.active_object
        if is_shape(ob):draw_controls(layout,context,ob)
        elif context.mode=='EDIT_CURVE':
            from . import edit_points
            box=layout.box();box.label(text='Selected curve points',icon='CURVE_BEZCURVE')
            edit_points.draw_curve_point_tools(box)
            row=box.row(align=True)
            row.operator('curve.handle_type_set',text='Smooth Handles').type='AUTOMATIC'
            row.operator('curve.handle_type_set',text='Sharp Handles').type='VECTOR'
            box.operator('curve.subdivide',text='Add Point Between Selected')
            box.label(text='Right-click > PS1 Points has these too.')
        elif contract.is_output_of(ob,'ps1.spline_shape_bake'):
            layout.label(text='Baked mesh: editing this version.',icon='MESH_DATA')
            layout.operator('ps1.spline_return',icon='CURVE_BEZCURVE')
            if context.mode=='OBJECT':layout.operator('object.editmode_toggle',text='Edit Mesh',icon='EDITMODE_HLT')
        if context.mode=='EDIT_MESH':
            from . import mesh_workshop
            if len(context.objects_in_mode)!=1:
                layout.label(text='Edit one mesh at a time for these tools.',icon='INFO')
            else:
                mesh_workshop.draw_edit_tools(layout.box(),context)
            if contract.is_output_of(ob,'ps1.spline_shape_bake'):
                layout.label(text='Rebaking keeps this mesh as a copy.')


CLASSES=(PS1_SplineShapeSettings,PS1_OT_spline_shape_add,PS1_OT_spline_point_height,PS1_OT_spline_shape_bake,
         PS1_OT_spline_apply_scale,PS1_OT_spline_repair,
         PS1_OT_spline_return,PS1_OT_selected_surface,PS1_OT_edges_to_spline,PS1_OT_join_guides,PS1_PT_edit_shapes,
         PS1_OT_spline_smooth_corners)


def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.Object.ps1_spline_shape=PointerProperty(type=PS1_SplineShapeSettings)


def unregister():
    del bpy.types.Object.ps1_spline_shape
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
