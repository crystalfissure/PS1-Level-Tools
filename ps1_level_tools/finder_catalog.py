# SPDX-License-Identifier: GPL-3.0-or-later
"""Searchable descriptions of existing tools. Constructors remain the source of geometry."""
import json
import hashlib
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# 'ALL' browses everything that adds 3D geometry; footprint outlines have their own collection (a search still finds them).
KINDS = [('ALL', '3D pieces', 'Everything that adds geometry. Footprint outlines have their own collection; a search still finds them'),
         ('EVERYTHING', 'Everything', '3D pieces and footprint outlines'),
         ('LIVE', 'Live geometry', ''),
         ('ROOM', 'Rooms', ''), ('SETPIECE', 'Props', ''),
         ('FOOTPRINT', 'Footprints (outlines)', 'Flat outlines to fill into ground'), ('SAVED', 'My pieces', ''),
         ('REFERENCE', 'Local reference geometry', ''),
         ('STATIC', 'Setpieces', 'Ready-made pieces cut from the original levels: a setpieces download you added, or your own level files')]
# Static level pieces: a manifest the corpus tools write next to the split component libraries.
STATIC_MANIFEST = 'kit/component-library/finder.json'
PURPOSES = [('ALL', 'Any purpose', ''), ('ground', 'Ground & courts', ''),
            ('route', 'Paths & connections', ''), ('entrance', 'Entrances & caves', ''),
            ('landmark', 'Landmarks & props', ''), ('boundary', 'Walls & boundaries', '')]
LIVE = [
    ('cliff_walk', 'Cliff Walk', 'route', 'curved path ledge cliff wall', 'A wide walk with a cliff edge.'),
    ('terraced_island', 'Terraced Island', 'ground', 'island terraces plateau ground platform dais plinth ledge', 'Nested levels with editable terrace proportions.'),
    ('arch_arcade', 'Arch Arcade', 'entrance', 'arches archway gate colonnade curved compact deck rows viaduct', 'Repeat arches along a guide and adjust deck rows separately.'),
    ('stepping_stones', 'Stepping Stones', 'route', 'jump platforms stones curved crossing', 'A sequence of stones along a guide.'),
    ('waterfall', 'Channel + Waterfall + Pool', 'ground', 'river water basin waterfall channel curved', 'A water route, fall and pool with animated UVs.'),
    ('cave_mouth', 'Cave Mouth', 'entrance', 'cave tunnel opening arch portal', 'An adjustable faceted cave entrance.'),
    ('boundary_court', 'Boundary Court', 'boundary', 'courtyard walls enclosure ground', 'A court with configurable boundary walls.'),
    ('colossus_court', 'Colossus Court Study', 'ground', 'colossus courtyard round starting court walls', 'An original Colossus-inspired starting court.'),
    ('octagonal_court', 'Octagonal Court Variant', 'ground', 'octagon courtyard starting court walls panel columns', 'An eight-sided court with adjustable wall columns and an open entrance.'),
    ('stepped_walk', 'Stepped Walk', 'route', 'steps stairs landings curved path', 'Broad flat landings between chunky rises.'),
]
# Native setpieces measured from the original levels (live_assets/PS1_Setpiece_Nodes.blend, built by
# tools/build_setpiece_node_assets.py from prototypes/haunted_towers and prototypes/crystal_cluster).
SETPIECE_NODES = [
    ('room_islands', 'Room Islands', 'ground',
     'rooms islands floating paths bridges dome arch arches doorway windows branching haunted towers castle',
     'Walled floating rooms joined by arched paths: every vertex is a room, every edge a path.',
     'PS1 Room Islands', 'Spyro 1 · Haunted Towers',
     'Tab edits the plan: E grows a path and a room; the "Dome" vertex group domes a room. Controls in Start Here.'),
    ('floating_island', 'Floating Island', 'ground', 'floating island grass rock keel lobes outline sky',
     'A flat grass top on a jagged rock keel, lobed or following your own outline.',
     'PS1 Floating Island', 'Spyro 1 · Haunted Towers',
     'Draw a closed edge loop in Edit Mode for your own outline. Controls in Start Here.'),
    ('crystal_cluster', 'Crystal Cluster', 'landmark', 'crystal crystals cluster gem shard spire glow',
     'Faceted crystals leaning out from a centre crystal, glowing at the tip.',
     'PS1 Crystal Cluster', 'Spyro 1 · Night Flight',
     'Tab: every vertex grows a cluster. Controls in Start Here.'),
]
MOLTEN_NODES = [
    ('pavilion', 'Molten Pavilion', 'entrance', 'pavilion radial arches archway crown piers centrepiece centerpiece',
     'A radial pavilion with genuine arch openings, tapered piers and a raised crown.', 'PS1 Molten Pavilion',
     'Change Opening Count and arch/crown proportions in Start Here.'),
    ('variable_cave', 'Variable Lava Cave', 'entrance', 'variable cave chamber tunnel wider middle thick shell lava floor crossings',
     'A curve-led cave with independent chamber width, ceiling height, shell thickness and lava crossings.', 'PS1 Variable Lava Cave',
     'Tab edits the dry-floor guide; chamber, shell, mouths and lava controls are in Start Here.'),
    ('volcano', 'Crater Volcano', 'landmark', 'volcano crater lava rim spillway pool flow',
     'A faceted volcano with a cut rim, separate lava surface and an aligned spillway.', 'PS1 Crater Volcano',
     'Shape the crater and spillway in Start Here; Rock and Lava output separately.'),
    ('coarse_crater', 'Coarse Crater', 'landmark', 'volcano broad crater coarse simple lava pool few cuts spillway',
     'A broad crater preset with four lava-pool quads and one section on each outflow slope.', 'PS1 Coarse Crater',
     'Starts with Auto Density off and Flow Segments 1; edit the normal volcano controls in Start Here.'),
]
TOOLS = [
    ('stone_cluster', 'Stone Cluster', 'landmark', 'rocks columns pillars cluster', 'ps1.stone_cluster_add', {}),
    ('ruined_pillar', 'Ruined Pillar', 'landmark',
     'ruin ruins ruined broken column pillar fallen drums capital fluted courtyard ancient old temple',
     'ps1.ruined_pillar_add', {}),
    ('grove', 'Grove', 'landmark',
     'grove forest trees tree pine wood copse clump orchard scatter copies plant row hedge',
     'ps1.grove_add', {}),
    ('live_bridge', 'Live Bridge', 'route', 'bridge curved deck arch sag crossing', 'ps1.live_bridge_add', {'use_selected': False, 'edit': False}),
    ('jetty', 'Jetty', 'route', 'dock pier jetty boardwalk water piles', 'ps1.jetty_add', {}),
    ('peak', 'Peak', 'landmark', 'mountain peak skyline rock crater volcano mesa', 'ps1.peak_add', {'along_curve': False}),
    ('fountain', 'Fountain', 'landmark', 'fountain water basin bowl pool sunny villa', 'ps1.fountain_add', {}),
]

# Add Mountain Range in each Mountain Style (spline_shapes.STYLE_ITEMS, kept here so the catalog reads without bpy).
MOUNTAIN_STYLES = [
    ('MIXED', 'Mixed', 'Irregular peaks of every size, some pointed, a few spires.'),
    ('S1_ROCK', 'Rock Peaks (Spyro 1)', 'Steep faceted rock with a ledge and pointed, uneven peaks.'),
    ('S2_SPIRES', 'Spires (Spyro 2)', 'Tall, narrow, sharp peaks with frequent rock pinnacles.'),
    ('S3_HILLS', 'Rolling Hills (Spyro 3)', 'Rounded, broad hills with a gentle front and a long back slope.'),
    ('BACKDROP', 'Backdrop Hills', 'Low, broad, varied hills, like the ring round Town Square.'),
]


def builtin_entries():
    from . import kits
    entries = []
    for key, label, purpose, tags, description in LIVE:
        entries.append(dict(id='live:'+key, label=label, kind='LIVE', purpose=purpose,
                            tags=tags, description=description, asset='PS1 '+label,
                            blend='live_assets/PS1_Live_Nodes.blend', lesson='live-nodes',
                            workflow='Live controls in Start Here; duplicate before converting to mesh.'))
    for key, label, purpose, tags, description, asset, level, workflow in SETPIECE_NODES:
        entries.append(dict(id='setpiece:'+key, label=label, kind='LIVE', purpose=purpose, tags=tags,
                            description=description, asset=asset, blend='live_assets/PS1_Setpiece_Nodes.blend',
                            level=level, lesson='live-nodes', workflow=workflow))
    for key, label, purpose, tags, description, asset, workflow in MOLTEN_NODES:
        entries.append(dict(id='molten:'+key, label=label, kind='LIVE', purpose=purpose, tags=tags+' molten crater spyro 3',
                            description=description, asset=asset, blend='live_assets/PS1_Molten_Crater_Nodes.blend',
                            level='Spyro 3 · Molten Crater', lesson='live-nodes', workflow=workflow))
    for key, label in [('live_tower', 'Live Tower'), ('live_pedestal', 'Live Pedestal')]:
        entries.append(dict(id='prop:'+key, label=label, kind='LIVE', purpose='landmark',
                            tags='tower pedestal column plinth roof prop scenery shell',
                            description='Native node controls for the body, '+('roof.' if key=='live_tower' else 'base and cap.'),
                            op='ps1.live_prop_add', kwargs={'kind':key}, lesson='live-nodes',
                            workflow='Live scenery shell; use Room for an interior.'))
    entries.append(dict(id='tool:spiral_walkway', label='Spiral Walkway', kind='LIVE', purpose='route',
                        tags='spiral walkway helix ledge path climb winding round tower pillar ramp rail corkscrew',
                        description='A Live Tower with a ledge walkway winding up round it, closed underneath.',
                        op='ps1.spiral_walkway', kwargs={'add_tower': True, 'radius': 1.5, 'turns': 2.0},
                        lesson='setpieces',
                        workflow='Tab edits the helix guide and the walkway follows. Select any tower or pillar and '
                                 'use Setpieces › Spiral Walkway to wind one round it.'))
    from .live_revolve import PRESETS as REVOLVE, LANDMARKS, TAGS as REVOLVE_TAGS
    for key, (label, description, *_rest) in REVOLVE.items():
        entries.append(dict(id='revolve:'+key.lower(), label=label, kind='LIVE', purpose='landmark' if key in
                            LANDMARKS else 'ground',
                            tags='revolve profile round tower spire plinth pedestal court ring wall basin pool pillar column mound '
                                 'post bollard shoulder platform octagon artisans glimmer '+REVOLVE_TAGS.get(key, ''),
                            description=description+'.', op='ps1.live_revolve_add', kwargs={'preset': key},
                            lesson='live-revolve-profile',
                            workflow='Tab edits the profile (X radius, Z height); Sides and roles in Start Here.'))
    from .live_room import PRESETS as ROOMS, LAYOUT_FIELDS, LOOP_ROOMS
    for key, (label, description, _plan, values) in ROOMS.items():
        if key == 'BOX_ROOM':
            continue                            # the Finder's Room (tool:room)
        cave = not values.get('Outer Skin')
        entries.append(dict(id='room:'+key.lower(), label=label, kind='LIVE', purpose='entrance' if cave else 'landmark',
                            tags=({'COURTYARD':'open centre court loop walkway covered corner bays courtyard ',
                                   'SPLIT_ROUTE':'loop fork rejoin two paths split route island shift ',
                                   'WINDING_CHAMBERS':'zigzag turns passage bend winding chambers chamber offset ',
                                   'HIDDEN_GROTTO':'secret hidden grotto niche side chamber mirror plan ',
                                   'SUNKEN_HALL':'lowered basin sunken hall ramps basin depth raised rim '}.get(key, '')) +
                                 ('interconnected rooms passage flared doorway link ' if key in {'LINKED_HALLS', 'ROOM_NETWORK'} else '') +
                                 'room hall interior inside house building shed temple dome round chamber cave doorway '
                                 'outer skin roof walls floor ceiling plan spyro',
                            level='Spyro 1 · Terrace Village' if key == 'ROUND_HUT' else 'Original PS1 Tools',
                            description=description+'.', op='ps1.live_room_add', kwargs={'preset': key},
                            lesson=('loop-rooms' if key in LOOP_ROOMS else 'room-layouts' if key in LAYOUT_FIELDS else 'room-network' if key in {'ROOM_NETWORK', 'EAVES_HOUSE', 'PORCH_HOUSE'}
                                    else 'interior-route' if key in {'GABLED_LODGE', 'HIP_LODGE', 'VAULT_LODGE',
                                                                     'LINKED_HALLS'} else 'live-room'),
                            workflow=('Add at Cursor, then F9 for the walkway. Routes needs a level grid, its own floor, '
                                      'a Flat ceiling and Outer Skin off.' if key in LOOP_ROOMS else
                                      'At Cursor, press F9 for layout controls. Tab edits the '
                                      'outline. Fit the Selection keeps the floor you select.' if key in LAYOUT_FIELDS else
                                      'Tab edits the plan. Walls, doorways, ceiling and outer skin in Start Here.')))
    # Add Arch Arcade's single gate (it replaced Add Arch's Doorway preset in the Planner's dressing) and the Live
    # Bridge presets that are not a Finder piece already (Live Bridge is Default; the Jetty has its own button).
    entries.append(dict(id='arch:doorway', label='Arch Doorway', kind='LIVE', purpose='entrance',
                        tags='arch archway doorway gate entrance portal terrace village arcade single',
                        description='One live arch gate: a 5-tile opening, 4 tiles tall inside, 1 deep, no deck.',
                        level='Spyro 1 · Terrace Village', op='ps1.arch_arcade_add', kwargs={'preset': 'DOORWAY'},
                        lesson='live-nodes',
                        workflow='An Arch Arcade with Arch Count 1 and Deck off: Tab edits its guide (the top); '
                                 'raise Arch Count or turn Deck on for an arcade.'))
    entries.append(dict(id='arch:viaduct',label='Simple Viaduct',kind='LIVE',purpose='route',
                        tags='flared pier bridge compact stone deck sparse arches low poly',
                        description='Three straight piers with flared shoulders and a broad walking deck.',
                        level='Original PS1 Tools',op='ps1.arch_arcade_add',kwargs={'preset':'VIADUCT'},
                        lesson='panel-density',
                        workflow='Tab edits the guide. Adjust Pier Count and Pier Fraction in Start Here.'))
    from .live_bridge import PRESETS as BRIDGES
    for key, level in (('ARTISANS', 'Spyro 1 · Artisans'), ('PLANK', 'Original PS1 Tools')):
        label, description, *_rest = BRIDGES[key]
        entries.append(dict(id='bridge:'+key.lower(), label=label.split(' (')[0]+(' Bridge' if key == 'PLANK' else ''),
                            kind='LIVE', purpose='route',
                            tags='bridge deck crossing kerb flare landing pad plank walkway span',
                            description=description+'.', level=level, op='ps1.live_bridge_add',
                            kwargs={'preset': key, 'use_selected': False, 'edit': False}, lesson='live-nodes',
                            workflow='Tab edits its path; every setting stays live in the Live Bridge sidebar.'))
    entries.append(dict(id='stairs:flight', label='Stair Flight', kind='LIVE', purpose='route',
                        tags='stairs steps flight treads risers cheek walls terrace village climb',
                        description='A short flight of real treads, risers and cheek walls at the Spyro rise (0.375 tiles).',
                        op='ps1.live_stairs_add', kwargs={}, lesson='live-nodes',
                        workflow='Tab edits the guide; G on its far end sets the climb and the steps refit.'))
    entries.append(dict(id='battlement:wall', label='Battlement', kind='LIVE', purpose='boundary',
                        tags='battlement crenellated wall merlon crenel parapet castle rampart lofty haunted towers',
                        description='A crenellated castle wall along a guide: merlons and crenels in whole tiles, one open shell.',
                        op='ps1.live_battlement_add', kwargs={}, lesson='live-nodes',
                        workflow='Tab edits the guide; E extends it. Battlement from Edges stands it on a ledge.'))
    entries.append(dict(id='fence:post_rail', label='Fence', kind='LIVE', purpose='boundary',
                        tags='fence post rail railing rustic wooden stakes picket kerb barrier paddock farm',
                        description='A small low-poly fence along a guide: square posts and plain rails, straight '
                                    'or crooked, between the posts or nailed on.',
                        op='ps1.live_fence_add', kwargs={}, lesson='live-nodes',
                        workflow='Tab edits the guide; every corner gets a post. Fence from Edges and Fence around '
                                 'Faces start one on the mesh.'))
    entries.append(dict(id='fence:rustic', label='Fence: Rustic', kind='LIVE', purpose='boundary',
                        tags='fence rustic crooked wobbly nailed rails split rail tapered posts farm paddock wooden',
                        description='Tapered posts with slanted tops and three crooked rails nailed on, running '
                                    'past the ends.',
                        op='ps1.live_fence_add', kwargs={'style': 'RUSTIC'}, lesson='live-nodes',
                        workflow='Wobble and Seed bend the rails; Nailed On off puts them between the posts.'))
    entries.append(dict(id='fence:grate', label='Fence: Grate', kind='LIVE', purpose='boundary',
                        tags='grate fence bars picket pointed uprights rail wobble messiness handmade barrier',
                        description='Close pointed uprights with two rails; bar lean and rail bends vary by Seed.',
                        op='ps1.live_fence_add', kwargs={'style': 'GRATE'}, lesson='fence-on-faces',
                        workflow='Grate Bars toggles the close uprights on any live fence. Change Bar Spacing, '
                                 'Bar Width and Bar Messiness; Wobble shapes the rails.'))
    from .live_stairs import PRESETS as STAIRS
    for key, (label, description, _values) in STAIRS.items():
        if key == 'COMMON':
            continue
        entries.append(dict(id='stairs:'+key.lower(), label='Stair Flight: '+label.split(' (')[0], kind='LIVE',
                            purpose='route', tags='stairs steps flight treads risers measured preset '
                                                  + label.split(' (')[0].lower(),
                            description=description+'.', op='ps1.live_stairs_add', kwargs={'preset': key},
                            lesson='live-nodes',
                            workflow='Measured in the original level. Tab edits the guide; G on its far end sets '
                                     'the climb and the steps refit at this rise.'))
    entries.append(dict(id='cave:crag_hollow',label='Crag Hollow',kind='LIVE',purpose='entrance',
                        tags='cliff rock shoulders natural cave arch uneven stones cavern',
                        description='An uneven rock arch with a level sill and a sheltered chamber.',
                        level='Original PS1 Tools',op='ps1.live_cave_add',kwargs={'preset':'CRAG_HOLLOW','use_curve':False},
                        lesson='room-network',workflow='For a cliff select wall faces and run Live Cave from Opening. '
                        'Choose Crag Hollow and turn on Rock Shoulders.'))
    entries.append(dict(id='cave:fork_cave',label='Fork Cave',kind='LIVE',purpose='entrance',
                        tags='junction split branch tee tunnel passage side exit',
                        description='A straight cave with an open side branch on the left.',
                        level='Original PS1 Tools',op='ps1.live_cave_add',kwargs={'preset':'FORK_CAVE','use_curve':False},
                        lesson='interior-route',workflow='Tab, select the side tip and press G to aim the exit. '
                        'Branch Closed End makes it a chamber.'))
    entries.append(dict(id='cave:rock_link',label='Rock Link',kind='LIVE',purpose='entrance',
                        tags='stone passage tunnel cave chamber square doorway house through',
                        description='A level route between two square mouths with a faceted chamber inside.',
                        level='Original PS1 Tools',op='ps1.live_cave_add',kwargs={'preset':'ROCK_LINK','use_curve':False},
                        lesson='interior-route',workflow='Tab edits the route. Use Throat and Ring Spacing to '
                        'shape the transition from the opening to the wider chamber.'))
    entries.append(dict(id='tool:cave',label='Cave',kind='LIVE',purpose='entrance',
                        tags='cave tunnel passage straight curved chamber branch floor shell',
                        description='A live cave on a curve: move its guide points, size it at each point, '
                                    'branch it; an outer rock skin for a cave seen from outside.',
                        op='ps1.live_cave_add',kwargs={},lesson='cave',
                        workflow='Tab edits the guide (Alt+S sizes it at a point). Convert to Mesh Copies bakes it.'))
    entries.append(dict(id='tool:simple-cave', label='Simple Cave', kind='LIVE', purpose='route',
                        tags='simple cave tunnel passage spline cave even bend fork chamber',
                        description='A plain cave passage of one even section along a curve: '
                                    'no chamber, no arrows.',
                        op='ps1.simple_cave_add', kwargs={}, lesson='cave',
                        workflow='Tab, then G and E bend and extend it; Alt+S on a point swells or pinches it. '
                                 'Convert to Mesh Copies bakes it.'))
    entries.append(dict(id='tool:castle-corridor', label='Castle Corridor', kind='LIVE', purpose='route',
                        tags='castle corridor hallway box square flat ceiling curved bend passage',
                        description='A bendable, box-shaped passage with upright walls and a flat ceiling.',
                        op='ps1.castle_corridor_add', kwargs={}, lesson='cave',
                        workflow='Move the curve points to bend the route. Start Here adjusts the live section; '
                                 'Convert to Mesh Copies bakes it.'))
    entries.append(dict(id='room:high_pass', label='High Pass', kind='ROOM', purpose='route',
                        tags='high pass practice vertical level cave gallery exterior balcony tower route play test',
                        description='Walk from a cave up three ramps and across a cliff balcony. One editable level mesh.',
                        level='Original PS1 Tools', asset='High Pass', lesson='high-pass',
                        blend='docs/Intelligent UI/practice/high-pass/01-high-pass.blend', source_units=2.048,
                        workflow='Start Play Test at the cursor inside the cave. Head forward, then turn left up the ramp.'))
    entries.append(dict(id='room:upper_gallery', label='Upper Gallery', kind='ROOM', purpose='route',
                        tags='gallery balcony climb ramp tall upper room hall landing',
                        description='A tiled ramp climbs to a U-shaped upper walk with space underneath.',
                        level='Original PS1 Tools', op='ps1.upper_room', kwargs={'form': 'GALLERY'}, lesson='upper-levels',
                        workflow='Tab edits the mesh. Use Upper Gallery directly and F9 to size the starting room.'))
    entries.append(dict(id='room:tower_interior', label='Tower Interior', kind='ROOM', purpose='route',
                        tags='tower upper levels gallery climb balcony ramp recess window stairs landing',
                        description='Two tiled ramps turn around an open shaft to a balcony over the entrance.',
                        level='Original PS1 Tools', op='ps1.upper_room', kwargs={'form': 'TOWER'}, lesson='tower-interior',
                        workflow='Tab edits the mesh. Start Here → Upper Levels → Tower Interior offers F9 settings.'))
    entries.append(dict(id='tool:room',label='Room',kind='ROOM',purpose='entrance',
                        tags='room hall chamber courtyard floor walls ceiling vault open box',
                        description='A live box room, Width by Length: walls, a vaulted ceiling and a doorway at each '
                                    'end; Convert to Mesh Copies makes it a mesh to edit.',
                        op='ps1.live_room_add',kwargs={'preset':'BOX_ROOM'},lesson='live-room',
                        workflow='For Width and Length use Add Live Room / Hall and F9. Tab edits the plan. More controls in Start '
                                 'Here. Convert to Mesh Copies bakes it.'))
    for key,label,description in [('WALL','Wall','A wall following an editable curve'),('CLIFF','Cliff','A cliff with a ledge and shoulder'),('MOUNTAIN','Mountain Face','A mountain front with a broad back slope behind it')]:
        entries.append(dict(id='shape:'+key,label=label,kind='LIVE',purpose='boundary' if key=='WALL' else 'ground',
                            tags='curve wall cliff mountain ridge terrain ledge',description=description,
                            op='ps1.spline_shape_add',kwargs={'kind':key,'edit':False},lesson='mountain' if key=='MOUNTAIN' else 'wall',
                            workflow='Move guide points; adjust height and width in the sidebar.'))
    for look,label,description in [('RIDGE_WALK','Walkable','A mountain ridge Spyro can climb: the curve is the crest, '
                                                               'slopes about 32 degrees down both sides to the ground, '
                                                               'benches part-way and a crest two tiles wide to walk.'),
                                   ('RIDGE_BACKDROP','Backdrop','A tall, steep mountain chain to look at from the level: '
                                                                'the curve is the crest, pointed peaks along it.')]:
        entries.append(dict(id='shape:ridge_'+look[6:].lower(),label='Mountain Ridge: '+label,kind='LIVE',
                            purpose='ground' if look=='RIDGE_WALK' else 'boundary',
                            tags='mountain ridge crest spine chain range peaks hills climb walkable backdrop curve '
                                 + label.lower(),
                            description=description,op='ps1.spline_shape_add',
                            kwargs={'kind':'RIDGE','ridge_look':look,'edit':False},lesson='mountain',
                            workflow='Tab edits the crest line; Ridge Look, Crest Width, Slope Reach and the ends in '
                                     'the sidebar; the arrows drag Height, Crest Width and Slope Reach.'))
    for key, label, description in MOUNTAIN_STYLES:
        entries.append(dict(id='mountains:'+key.lower(), label='Mountain Range: '+label, kind='LIVE', purpose='boundary',
                            tags='mountain mountains range ring peaks hills surround backdrop skyline island '+label.lower(),
                            description=description+' A live ring round the cursor.',
                            op='ps1.mountain_range_add', kwargs={'style': key}, lesson='mountain',
                            workflow='F9: Ring, Oval, Open Arc or Line; Inward round a level, Outward for an island. '
                                     'G/S/R move it, Tab edits the points.'))
    revolved = {'fountain': ('A live revolved fountain: basin, rim, water, pillar and bowl. Tab edits its profile.',
                             'Tab edits the profile (X radius, Z height); Sides, Rotation and roles on its Revolve '
                             'Profile modifier.'),
                'peak': ('A live revolved peak: skirt, cone and top, uneven and leaning (Rock). Tab edits its profile.',
                         'Tab edits the profile; Sides, Irregular, Lean and Stretch on its Revolve Profile modifier.')}
    for key, label, purpose, tags, op, kwargs in TOOLS:
        # the Jetty is a Live Bridge with piles and an entry ramp; the Fountain and Peak are Live Revolve Profiles
        bridge = key in ('live_bridge', 'jetty')
        live = bridge or key in revolved
        if key in revolved:
            description, workflow = revolved[key]
        elif key == 'jetty':
            description, workflow = ('A live bridge on piles with an entry ramp, on its own curve.',
                                     'Use the Live Bridge controls and edit its curve.')
        elif bridge:
            description, workflow = 'Editable bridge on its own curve.', 'Use the Live Bridge controls and edit its curve.'
        elif key == 'grove':
            description, workflow = ('Seven Pine Trees round the cursor, each its own size and turn; any Revolved '
                                     'Shape or a selected piece, along a curve or over selected faces.',
                                     'Change Piece, Count, Spacing and Seed by running Setpieces > Plant Grove (F9 '
                                     'straight after it). They share one shape: Tab on any edits them all.')
        elif key == 'ruined_pillar':
            description, workflow = ('A column with a chipped, broken top and drums lying nearby; Seed gives '
                                     'another break.',
                                     'F9 or Adjust Settings: Break, Jaggedness, Seed, Fluting, Base, Capital and '
                                     'Fallen Drums. Join Into Ground welds it in.')
        else:
            description, workflow = ('A separate '+label.lower()+' with adjustable construction settings.',
                                     'Select it, then Adjust Settings → Rebuild.')
        entries.append(dict(id='tool:'+key, label=label, kind='LIVE' if live else 'SETPIECE', purpose=purpose,
                            tags=tags, description=description, op=op, kwargs=kwargs,
                            lesson='bridge' if bridge else 'setpieces', workflow=workflow))
    for key, fp in kits.footprints().items():
        xy=fp['points'];r=fp.get('radius',5)
        entries.append(dict(id='footprint:'+key, label=fp['label'], kind='FOOTPRINT', purpose='ground',
                            tags='outline floor terrace court ground '+key.replace('_',' ')+' '+fp.get('group',''),
                            level=fp.get('level','Basic shapes'),
                            description='Editable closed outline. Add it, then Fill Selected Footprint(s).',
                            op='ps1.footprint_add',kwargs={'shape':key},lesson='footprints',
                            workflow='An outline, not a floor mesh. Fill it to build ground.',
                            dimensions=[(max(p[0] for p in xy)-min(p[0] for p in xy))*r,
                                        (max(p[1] for p in xy)-min(p[1] for p in xy))*r,0],
                            preview=str(ROOT/'footprints'/f'{key}.png')))
    metadata={}
    try:
        metadata=json.loads((ROOT/'finder_assets/catalog.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        pass
    for entry in entries:
        entry.setdefault('level','Original PS1 Tools')
        entry.setdefault('lesson','finder')
        entry.setdefault('preview',str(ROOT/'finder_assets'/(entry['id'].replace(':','-')+'.png')))
        if entry['id'] in metadata:
            entry['dimensions']=metadata[entry['id']]['dimensions']
    return entries


def words(text):
    return re.findall(r'[^\W_]+', str(text).casefold(), flags=re.UNICODE)


ALIASES = ({'stair','stairs','step','steps','stepped'}, {'round','circle','circular'},
           {'curve','curved','curving'}, {'octagon','octagonal'}, {'hexagon','hexagonal'})


@lru_cache(maxsize=128)
def _query_words(query):
    return tuple(words(query))


@lru_cache(maxsize=4096)
def _search_tokens(text):
    """Share immutable search data across redraws; changed metadata has a new key."""
    tokens = set(words(text))
    for group in ALIASES:
        if tokens & group:
            tokens.update(group)
    return frozenset(tokens)


def matches(entry, query='', kind='ALL', purpose='ALL', size='ALL', level='', tags=''):
    terms = _query_words(str(query))
    tag_terms = _query_words(str(tags))
    if kind=='ALL':
        # The default collection browses 3D pieces; outlines join it only for a search.
        if entry['kind']=='FOOTPRINT' and not (terms or tag_terms):return False
    elif kind!='EVERYTHING' and entry['kind']!=kind:
        if kind!='ROOM' or entry.get('op')!='ps1.live_room_add':return False
    if purpose!='ALL' and entry.get('purpose')!=purpose:return False
    if level and level.casefold() not in entry.get('level','').casefold():return False
    dims=entry.get('dimensions',[])
    if size!='ALL':
        if not dims:return False
        span=max(dims[:2]);tier='SMALL' if span<=4 else 'MEDIUM' if span<=12 else 'LARGE'
        if tier!=size:return False
    if tag_terms:
        tag_tokens = _search_tokens(str(entry.get('tags') or ''))
        if not all(any(token.startswith(term) for token in tag_tokens) for term in tag_terms):
            return False
    if not terms:
        return True
    text=' '.join(str(entry.get(k,'')) for k in ('label','kind','purpose','tags','description','level','workflow'))
    tokens = _search_tokens(text)
    return all(any(t.startswith(term) for t in tokens) for term in terms)


def inside(root, relative):
    path=(Path(root)/relative).resolve()
    path.relative_to(Path(root).resolve())
    return path


# Completeness classes written by the corpus audit (kit/component-library/completeness.json).
SHAPES = {'closed': 'Closed shell', 'open base': 'Open only underneath: stand it on the ground',
          'fitted': 'Open where it met the level: set it against a wall or slope',
          'openings': 'Has openings, such as a doorway into a hollow inside',
          'one-sided or partial': 'One-sided or partial: some faces only show from one side', 'flat': 'Flat piece'}


def static_entries(root):
    """Static pieces split from the user's own level files (kit/component-library). Local only: the files are
    read where they are, appended as independent copies, and never packaged or rewritten."""
    return manifest_entries(Path(root).resolve()/Path(STATIC_MANIFEST).parent)


def manifest_entries(folder,pack=None):
    """The pieces a finder.json lists, from a setpieces pack (finder_packs) or the user's own component library."""
    folder=Path(folder).resolve()
    data=json.loads((folder/'finder.json').read_text(encoding='utf-8'))
    if data.get('schema')!=1 or not isinstance(data.get('pieces'),list):
        raise ValueError('Unsupported finder.json; rebuild it with the corpus tools')
    import bpy
    entries=[]
    for item in data['pieces']:
        source=inside(folder,item['blend'])
        preview=inside(folder,item['preview']) if item.get('preview') else folder/'missing-preview.png'
        shape=SHAPES.get(item.get('shape',''),'')
        # Blender cannot read a file saved by a newer version; each entry records the version its file needs.
        need=tuple(item.get('requires_blender',(0,0)))[:2]
        readable=tuple(bpy.app.version[:2])>=need
        extra=dict(pack=pack['id'],atlas=str(inside(folder,pack['atlas'])) if pack['atlas'] else '') if pack else {}
        entries.append(dict(extra,id=('pack:'+pack['id'] if pack else 'static')+':'+item['object'],label=item.get('label',item['object']),kind='STATIC',
                            purpose=item.get('purpose','landmark'),level=item.get('level',''),
                            tags='static level piece spyro '+item.get('tags','')+' '+item['object'],
                            description=(item.get('description','Static piece from your level files')+(' '+shape+'.' if shape else '')
                                         +('' if readable else f' Needs Blender {need[0]}.{need[1]} or newer to add.')),
                            blend=str(source),asset=item['object'],source_units=float(item.get('source_units',2.048)),
                            dimensions=item.get('dimensions',[]),measurement='measured',lesson='finder',
                            workflow=('Adds an independent copy. Scene Atlas uses this scene\'s Atlas Material, or '
                                      'the atlas the set came with; Greybox is plain grey.') if pack else (
                                     'Appends an independent copy of the level geometry with its UVs. Scene Atlas '
                                     'uses the one material selected for this scene; Greybox uses the shared neutral material.'),
                            giga=bool(item.get('giga')),giga_material=item.get('giga_material','Spyro Giga Atlas'),
                            giga_uv=item.get('giga_uv','GigaUV'),
                            preview=str(preview),available=source.is_file() and readable))
    return entries


def corpus_entries(root, previews):
    """Read optional local evidence; never package or rewrite source meshes."""
    root=Path(root).resolve()
    data=json.loads((root/'kit/geometry_roster.json').read_text(encoding='utf-8'))
    scales={};aliases={}
    for path in (root/'kit/catalogs').glob('*.blend.catalog.json'):
        catalog=json.loads(path.read_text(encoding='utf-8'))
        scale=catalog['summary']['units']['source_units_per_spyro_tile']
        for ob in catalog['objects']:scales[(ob['source_level'],ob['name'])]=scale
    # Some rosters name exported OBJ IDs while their Blender files retain friendly
    # object names and the Near parent's source-unit transform. Read that mapping.
    for path in (root/'kit').glob('*.profile.json'):
        profile=json.loads(path.read_text(encoding='utf-8'))
        if profile.get('export',{}).get('transform_policy')=='apply the full object matrix, including the inherited S1 Near parent scale':
            units=profile['quantum']*128  # 128 visual quanta per S1 source tile.
            for ob in profile.get('objects',[]):
                aliases[(profile['source_blend_basename'],ob['id'])]=(ob['source_name'],units)
    measurements={}
    try:measurements=json.loads((Path(previews)/'dimensions.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):pass
    entries=[]
    for item in data.get('exact_pieces',[]):
        source=inside(root,item['source_blend'])
        if source.suffix.lower()!='.blend':continue
        asset=item['source_object']
        scale=scales.get((item.get('source_level'),asset))
        if (source.name,asset) in aliases:asset,scale=aliases[(source.name,asset)]
        if not scale:continue
        family=item.get('semantic_family','')
        role=item.get('role','')
        purpose=('ground' if any(t in family for t in ('courtyard','terrain','ground','garden','island'))
                 else 'boundary' if role=='boundary'
                 else 'entrance' if any(t in family for t in ('cave','tunnel','gate'))
                 else 'route' if role in {'traversal','connection','connector'} else 'landmark')
        key='reference:'+item['id']
        measured=measurements.get(key,{})
        entries.append(dict(id=key,label=re.sub(r'(?<=[a-z])(?=[A-Z])',' ',asset).replace('_',' '),kind='REFERENCE',purpose=purpose,
                            level=item.get('source_level',''),tags='reference geometry '+family+' '+role+' '+item.get('category',''),
                            description='Local source geometry · '+item.get('readiness','review needed'),
                            blend=str(source),asset=asset,source_units=scale,
                            dimensions=measured.get('dimensions',item.get('dimensions_tiles',[])),
                            catalog_dimensions=item.get('dimensions_tiles',[]),measurement='measured' if measured else 'catalog',lesson='finder',
                            workflow='Append a separate local copy. Inspect topology, materials and joins.',
                            preview=str(Path(previews)/('ref-'+hashlib.sha256(item['id'].encode()).hexdigest()[:20]+'.png')),available=source.is_file()))
    return entries
