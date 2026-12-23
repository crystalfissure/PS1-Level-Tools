"use strict";
(() => {
  const labs = window.PS1_MORE_LABS;
  comparison('wide-turns','Compare shapes','peak',{
  "floor": {
    "label": "Fitted patch",
    "alt": "A central square is highlighted with the extra wing left unselected.",
    "status": "Fit Rectangle uses a 12 by 12 area. With a one-row margin, 100 faces remain selected."
  },
  "stack": {
    "label": "Stacked wall",
    "alt": "A single balcony projects from the top of three selected courses.",
    "status": "All three rows have the same ends. The upper row sets the walking height at four tiles."
  },
  "band": {
    "label": "Two facets with trim",
    "alt": "A band follows both pointed openings across the stone arcade.",
    "status": "Two segments per half and a decorative course add 254 triangles to the six-tile deck."
  },
  "plain": {
    "label": "Two facets without trim",
    "alt": "The same two arch outlines have one unbroken face course above them.",
    "status": "Plain Header keeps the arch shape and removes the band. The wall adds 186 triangles."
  },
  "peak": {
    "label": "One facet per half",
    "alt": "A pair of broad arches meet at simple peaks above the path.",
    "status": "One segment per half with Plain Header adds 142 triangles. Existing floor cuts still meet the wall."
  },
  "before": {
    "label": "Original ramp",
    "alt": "The inner corner of a gallery ramp aligns with square floor cells.",
    "status": "At zero, the entrance follows the original grid. The 1.5-tile test corridor reaches the side of the ramp."
  },
  "after": {
    "label": "Turn Space 0.25",
    "alt": "The gallery entrance shifts back and widens, using the same number of rows.",
    "status": "The new entrance leaves a quarter cell more space in each direction. The outside boundary stays fixed."
  }
},'wide-turns');
  comparison('low-gate','Inspect the gate','low',{
  "low": {
    "label": "Low gate",
    "alt": "The two highlighted centre edges pass beneath the low gate.",
    "status": "The opening is 1.4 tiles high. With two tiles of headroom required, the checker selects the two edges under the gate."
  },
  "raised": {
    "label": "Taller gate",
    "alt": "Ten highlighted centre edges cross the sloped floor and pass under the taller gate.",
    "status": "The opening is now 2.4 tiles high. The same check keeps all ten edges selected because it finds no problems."
  }
},'low-gate');
  comparison('room-margin','Inspect the join','margin',{
  "margin": {
    "label": "Leave a margin",
    "alt": "An eight by eight room selection surrounded by two rows of ground.",
    "status": "The outer row meets the hillside. The next row is level and supports the wall skin."
  },
  "house": {
    "label": "Fitted house",
    "alt": "A low hipped roof over a through-house on a level area of the hillside.",
    "status": "The walls meet the flat margin. The outer edge of the original hillside keeps its height."
  }
},'room-margin');
  comparison('ridge-landing','Inspect the build','court',{
  "seam": {
    "label": "Shared landing",
    "alt": "The tan landing has wide panels. Each meets two teal floor cells along the join.",
    "status": "Eight edges meet sixteen along one line. A short diagonal on each wide face keeps the extra corner out of the next row."
  },
  "floor": {
    "label": "Room selection",
    "alt": "The highlighted floor has a notch at the back right. A separate landing lies along its front edge.",
    "status": "The full selection has 208 faces. With a three-cell walk, the 12 by 12 room fits. The 20 by 8 strip is too narrow."
  },
  "bank": {
    "label": "Bank heights",
    "alt": "A three-panel bridge rises from a sloping lip into the landing. The edge across the near end is tilted.",
    "status": "The near end follows all four vertices across the tilted bank. Its three edges meet a landing with two edges on the far side."
  },
  "court": {
    "label": "Finished route",
    "alt": "A narrow bridge reaches a gate into the upper gallery. A second path leads right to a lookout with pointed arches.",
    "status": "The bridge, gallery and lookout form one mesh with 2,484 triangles. Start at the cursor and try both routes in both directions."
  }
},'ridge-landing');

  comparison('join-trials','Inspect the build','court',{
  "court": {
    "label": "Arcade Approach",
    "alt": "A sand path crosses a teal court and leads through a doorway to a gallery.",
    "status": "Turn left inside the hall. The ramp reaches the upper walk. Return the same way."
  },
  "seam": {
    "label": "Diagonal fence",
    "alt": "Seven posts meet a grid floor along a diagonal line.",
    "status": "Check the floor around each post. A small offset can move the feet clear of a difficult cut."
  },
  "turn": {
    "label": "Tall gallery",
    "alt": "A gallery runs its ramp along the longer side of a rectangular floor.",
    "status": "A rise of four needs fourteen cells along the climb with a three-cell walk. The floor stays in place."
  },
  "bridge": {
    "label": "Bridge landing",
    "alt": "A bridge joins a flat grid at an open edge.",
    "status": "At the landing, each kerb shares the edge above the floor cut. Inspect both ends of the join."
  }
},'join-trials');

  labs['large-levels'] = {
    defaults:{side:'64',stage:'check'},
    controls(s,h){
      return h.select('side','Grid size',['32','64','128','200'].map(x=>[x,x+' × '+x]),s.side) +
        h.select('stage','Stage',[['check','Check Before Baking'],['feet','Fit closed feet'],['join','Bake and Join']],s.stage);
    },
    draw(s,h){
      const n=Number(s.side), scale=228/n;
      const X=x=>45+x*scale, Y=y=>275-y*scale;
      const {text,fmt,svg}=h;
      const partial=s.stage==='feet';
      const faceCount=n*n+(s.stage==='join'?510:0);
      const colour=partial?'var(--yellow-soft)':'var(--accent-soft)';
      let grid='<rect x="45" y="47" width="228" height="228" fill="'+(partial?'var(--soft)':colour)+'"/>';
      for(let i=0;i<=n;i+=Math.max(1,Math.ceil(n/32))){
        grid+=h.line(X(i),47,X(i),275)+h.line(45,Y(i),273,Y(i));
      }
      if(partial)grid+='<rect x="'+X(9)+'" y="'+Y(21)+'" width="'+(scale*22)+'" height="'+(scale*12)+'" fill="'+colour+'"/>';
      grid+=h.line(X(10),Y(10),X(30),Y(10),'selected')+h.line(X(30),Y(10),X(30),Y(20),'selected');
      for(const [x,y] of [[10,10],[30,10],[30,20]])grid+=h.circle(X(x),Y(y),4);
      grid+=text(304,73,'TARGET','minor')+text(304,99,fmt(faceCount)+' faces')+
        text(304,147,'FENCE','minor')+text(304,173,'30 tiles')+
        text(304,218,'STAGE','minor')+text(304,244,partial?'Local cut search':s.stage==='join'?'Joined mesh':'Full level check')+
        text(290,297,'Top view · grid lines simplified','minor','middle');
      const status=partial?'Each closed foot searches nearby faces. An open chain can need a longer route along the floor boundary.':
        s.stage==='join'?'This example adds 510 faces. The editable guide and the mesh from before the bake are retained.':
        'Check the whole target on a temporary copy. No face is added to your original level.';
      return {graphic:svg(grid,status),status};
    }
  };

  labs['uv-precision'] = {
    defaults: {side:'1024', u:'32.031246', full:false},
    controls(s,h) {
      const sizes=['256','512','1024','2048','4096'].map(x=>[x,x+' px']);
      const samples=['0.500000','0.333333','4.001953','16.010000','32.031246'].map(x=>[x,'U = '+x]);
      return h.select('side','Texture Side',sizes,s.side) + h.select('u','Example corner',samples,s.u) +
        h.check('full','Use Full Precision UVs');
    },
    draw(s,h) {
      const {text,line,svg}=h;
      const u=Math.fround(Number(s.u)), side=Number(s.side);
      const step=2**(Math.floor(Math.log2(u))-10);
      const stored=s.full?u:Math.floor(u/step)*step;
      const px=Math.abs(u-stored)*side, flagged=px>=1;
      const label=px.toFixed(2)+' px';
      const span=Math.max(4,2**Math.ceil(Math.log2(Math.max(1,px))));
      const x=d=>54+466*d/span;
      let chart=text(46,47,'BLENDER','minor')+text(309,47,'UE 4.27','minor')+
        text(46,79,u.toFixed(6))+text(309,79,stored.toFixed(6))+
        text(46,129,'Texture shift')+text(531,129,label,'','end');
      for(let i=0;i<5;i++){
        const n=i*span/4;
        chart+=line(x(n),151,x(n),206)+text(x(n),225,String(n),'minor','middle');
      }
      chart+='<rect x="54" y="165" width="'+(x(px)-54)+'" height="26" rx="3" fill="var(--purple)"/>';
      chart+=line(x(1),145,x(1),207,'selected')+text(46,270,'Highlight at 1 px','minor')+
             text(530,270,flagged?'Inspect face':'Below threshold','','end');
      const status=s.full?'Full precision retains this coordinate. Blender UVs have not moved.':
       (flagged?'This corner can shift by '+label+'. Try full precision in the mesh build settings.':
        'This corner moves less than one pixel at the selected texture size.');
      return {graphic:svg(chart,status),status};
    }
  };

  labs['camera-clearance'] = {
    defaults: {zoom: 2.5, gap: 1.25, avoid: true},
    controls(s,h) {
      return h.range('zoom','Requested view distance',1,3.5,s.zoom,.25,' tiles')+
             h.range('gap','Wall behind the player',.75,4,s.gap,.25,' tiles')+
             h.check('avoid','Wall clearance (V)',s.avoid);
    },
    draw(s,h) {
      const {text,line,circle,svg,fmt}=h;
      const x=d=>492-102*d;
      const stop=s.avoid ? Math.min(s.zoom,s.gap-.055) : s.zoom;
      const px=x(stop), wanted=x(s.zoom), wall=x(s.gap);
      const blocked=stop>=s.gap;
      const message=blocked ? 'Wall between camera and player' :
        stop<s.zoom ? 'Closer view · wall avoided' : 'Clear view · chosen zoom';
      const wallBar='<rect x="'+(wall-9)+'" y="102" width="9" height="138" fill="var(--purple)"/>';
      const player='<rect x="474" y="136" width="36" height="78" rx="18" fill="var(--accent-soft)" stroke="currentColor"/>';
      const goal='<path d="M'+wanted+',82 V220" stroke="currentColor" stroke-dasharray="4 5" opacity=".45"/>';
      const chart=text(36,45,'TOP VIEW','minor') + text(543,45,fmt(stop)+' tiles to player','','end')+
        goal+text(wanted,75,'Zoom','minor','middle')+wallBar+text(wall,260,'Wall','minor','middle')+
        player+text(492,126,'Player','minor','middle')+line(px,175,492,175,'selected')+
        circle(492,175,5)+circle(px,175,10)+text(px+(px>=wall?17:-17),204,'View','minor',px>=wall?'start':'end')+
        text(290,294,message,'','middle');
      const status=message+'. '+(blocked?'Press V during Play Test to turn clearance back on.':
        stop<s.zoom?'Move the wall away to see where the camera will return.':'Try bringing the wall closer.');
      return {graphic:svg(chart,status),status};
    }
  };

  comparison('high-pass','Inspect the build','pass',{
  "exterior": {
    "label": "Exterior",
    "alt": "A cave leads into a blue gallery. A narrow stone balcony leads to a purple tower.",
    "status": "The cursor starts inside the cave. Low, faceted rings widen in the middle before they narrow to the doorway."
  },
  "pass": {
    "label": "Cutaway",
    "alt": "The walls are cut away to expose the route. The two court floors are green and the ramps are gold.",
    "status": "The first climb gains three tiles. Check both the overhead clearance at the doorway and the space behind the camera as you turn."
  },
  "bridge": {
    "label": "Outdoor balcony",
    "alt": "The banded balcony and its two short approaches meet the walls on both sides.",
    "status": "The walk and the room floors share their threshold vertices. The lower band returns into the wall below the walking surface."
  },
  "tower": {
    "label": "Tower interior",
    "alt": "The upper walkway doubles back above the tower entrance after two further climbs.",
    "status": "The tower adds six tiles of height. At the top you are nine tiles above the cave. Run Check Level Mesh before exporting any edits."
  }
},'high-pass');
  comparison('floor-fit','Inspect the build','inside',{
  "walls": {
    "label": "Existing walls",
    "alt": "Only the floor is selected inside four existing walls.",
    "status": "Walls rising from the floor are detected automatically. The tool adds the climb and deck and leaves the existing wall panels and doorways in place."
  },
  "inside": {
    "label": "Gallery inside",
    "alt": "The ramp rises on the left and the deck follows the inside of the walls.",
    "status": "Wall Gap sets how far the elevated edge sits from the perimeter. The default is one eighth of a cell. A wider strip at the ramp foot keeps its join clear. A tower may climb above a short wall."
  },
  "slab": {
    "label": "Solid slab",
    "alt": "The top faces of a closed slab are selected. The sides descend from the perimeter.",
    "status": "The sides drop below this selection. They provide the base for the walls. Leave the sides and bottom unselected."
  },
  "slabwalk": {
    "label": "Tower on slab",
    "alt": "A tower rises from the original slab and its existing base remains closed.",
    "status": "Use Ramp and Deck Only to keep the perimeter open, including when nearby walls are separate objects. The builder still connects the ramp to the floor."
  },
  "terrace": {
    "label": "Raised top",
    "alt": "Only the twelve by twelve top is gold. The four vertical sides of the step are blue.",
    "status": "The dialog measures the 144 top faces. This floor has two-unit cells in a scene with a 2.048-unit tile. You can keep both sizes."
  },
  "raised": {
    "label": "Tower on step",
    "alt": "A square outer wall rises from the original step. The tower has clipped inside corners.",
    "status": "The outer wall uses the old perimeter edge. The inside wall sits half a cell in. This keeps a third face off the edge and leaves the original step intact."
  },
  "patch": {
    "label": "Side connection",
    "alt": "The left seven columns are gold. The rest of the flat floor continues to the right.",
    "status": "The selection is seven cells across and twelve along the shared side. The builder can fit a two-cell walk. A tower needs more room for its second climb."
  },
  "open": {
    "label": "Open gallery",
    "alt": "A gold gallery opens onto the original green floor beneath the upper landing.",
    "status": "When one complete side meets level ground, the room opens along it. A two-cell walk gives the camera less room on turns."
  },
  "bend": {
    "label": "Bent rows",
    "alt": "The selected faces form an L with bowed sides. A small wing extends beyond the main floor.",
    "status": "The tool follows connected rows of quads in plan view. It finds a continuous area inside a notch. Extra faces stay in place."
  },
  "fitted": {
    "label": "Fitted room",
    "alt": "The gallery follows curved rows. The spare faces of the short wing continue out to the right.",
    "status": "Planar panels stay as quads. Moving corners can twist a ramp panel, so the builder splits those panels where needed."
  }
},'floor-fit');
  comparison('tower-interior','Inspect the build','tower',{
  "tower": {
    "label": "Tower Interior",
    "alt": "The gold route climbs two ramps and finishes over the doorway. Two walls are cut away for this view.",
    "status": "Each ramp rises three tiles. The upper walk finishes six tiles above the entrance. Retrace the walk and cross the lower floor to see what fits beneath it."
  },
  "cliff": {
    "label": "Selected row",
    "alt": "One row of six upright wall faces is highlighted.",
    "status": "The top edge of the row sets the tread height. A higher row moves the whole landing up. Pick one continuous row with level top and bottom edges."
  },
  "shelf": {
    "label": "Cliff Shelf",
    "alt": "A green, level rock shelf with a broken outline projects from the same straight wall.",
    "status": "Each column can extend a different distance from the wall. Front Thickness controls the underside. At 1 it stays flat. The tool splits twisted underside faces where needed."
  },
  "trim": {
    "label": "Banded Balcony",
    "alt": "Two stone courses sit below the gold tread. The lower course slopes back towards the wall.",
    "status": "This profile fixes the lip and adds a sloped lower course. It shares the top and bottom of the original wall row. Keep the ends clear of other walls."
  }
},'tower-interior');
  comparison('upper-levels','Inspect the build','gallery',{
  "grid": {
    "label": "Selected floor",
    "alt": "A twelve-by-twelve grid of level floor faces.",
    "status": "The ramp replaces the cells under the climb. The rest of the floor stays connected beneath the gallery. The original grid sets the footprint."
  },
  "gallery": {
    "label": "Upper Gallery",
    "alt": "The gold ramp climbs to a U-shaped walk. The front and right walls are cut away in this illustration.",
    "status": "The ceiling is optional. Three tiles of width give the camera more room at corners. On a narrow walk try a shorter camera distance."
  },
  "band": {
    "label": "Wall selection",
    "alt": "A single horizontal row of six wall quads is marked in gold.",
    "status": "Select one row of upright quads with a level top and bottom. The top edge sets the walking height. The projection follows the wall normals."
  },
  "balcony": {
    "label": "Joined balcony",
    "alt": "The gold deck projects from the wall with a blue front and sloping underside.",
    "status": "The section of wall behind the new ledge is removed. Its top and bottom edges are reused. A smaller depth can fit a tight inside corner."
  }
},'upper-levels');
  comparison('loop-rooms','Compare routes','court',{
  "court-before": {
    "label": "Sky opening",
    "alt": "The orange ceiling surrounds an opening above the central floor.",
    "status": "The ceiling covers the perimeter. Look up from the middle of the court to see sky, then move to the outside walk and look up again."
  },
  "court": {
    "label": "Walk the perimeter",
    "alt": "Four blue L-shaped walls separate the covered walk from a gold court.",
    "status": "Four gates connect the inner court and outer walk. Walkway Width is counted in grid cells. A wider walk leaves a smaller court."
  },
  "split": {
    "label": "Balanced paths",
    "alt": "A rectangular central island leaves two passages. Gold marks the left passage.",
    "status": "The island blocks the middle. Each path reaches the same exit. The white area in the cutaway is the inside of the island."
  },
  "split-before": {
    "label": "Shifted island",
    "alt": "One path widens and the other narrows when the island moves.",
    "status": "The right path narrows by one cell. At width 2 there is no spare cell, so the island stays centred. On a new piece press F9 immediately for the starting settings."
  }
},'loop-rooms');
  comparison('room-layouts','Compare layouts','winding',{
  "edit-before": {
    "label": "Long diagonals",
    "alt": "Long diagonals cross the floor.",
    "status": "After moving the wall 0.43 tiles across and 0.03 tiles up the simpler fill loses every floor quad."
  },
  "edit": {
    "label": "Grid after the edit",
    "alt": "The floor grid meets the moved wall.",
    "status": "The same edit keeps 94 quads. The longest floor edge is about 1.63 tiles. The floor follows the wall heights."
  },
  "winding-before": {
    "label": "Offset 2",
    "alt": "Two short gold passages connect three green rooms.",
    "status": "Both end rooms stay aligned. The middle room sits two tiles to one side. The gold strips show the walking route."
  },
  "winding": {
    "label": "Offset 3",
    "alt": "A wider bend puts the middle room farther from the entry line.",
    "status": "Offset changes how sharply you turn. Mirror Plan puts the bend on the other side. Walk through from both ends before narrowing it."
  },
  "grotto": {
    "label": "Right pocket",
    "alt": "A rock wall screens a gold side room on the right.",
    "status": "The end of the pocket is hidden from the entrance. The return route uses the same passage."
  },
  "grotto-before": {
    "label": "Left pocket",
    "alt": "The same pocket sits on the other side of the main hall.",
    "status": "The pocket changes sides while both outside doors stay on the main route. Check the turn with Play Test."
  },
  "basin-before": {
    "label": "Level floor",
    "alt": "The floor runs flat from wall to wall.",
    "status": "Zero gives a continuous flat grid. The green edge marks the course that will stay level."
  },
  "basin": {
    "label": "Lowered centre",
    "alt": "Gold ramps descend from the green rim to a blue central floor.",
    "status": "The outside row stays level. Two rows form the slope. Only the eight slope corners need diagonals, so this uses the same triangle count as the flat version."
  }
},'room-layouts');
  comparison('room-network','Inspect the shape','hub',{
  "hub": {
    "label": "Room Network",
    "alt": "Four vaulted wings share a green floor around a central hall. The ceiling is hidden here.",
    "status": "Three wings close the west side. Four open all four directions. Passage Width changes the narrow links and Wing Depth changes the rooms beyond them."
  },
  "crag": {
    "label": "Crag Hollow",
    "alt": "A low stone arch has one shoulder higher than the other and a flat floor.",
    "status": "Crag keeps the sill level under a short ridge. The closed spline defines the opening. The open spline guides the interior."
  },
  "cliff": {
    "label": "Select a cliff patch",
    "alt": "Twelve yellow quads touch the ground and leave stone above and beside them.",
    "status": "One triangle stays on the wall at each top corner. Start with at least three quads across and two high, a level top and spare wall above and beside the patch."
  },
  "opening": {
    "label": "Check the weld",
    "alt": "Gold triangles clip the upper corners. The entrance shares the ground edge.",
    "status": "The example welds twelve rim vertices, including the sill. The outer border stays open. A displaced rim should be realigned before joining."
  },
  "eaves": {
    "label": "Eaves House",
    "alt": "A gold strip marks the outer edge of a projecting hip roof.",
    "status": "The roof projects beyond the walls with an underside and a short vertical edge. Zero removes both strips. Use a closed grid roof with four straight convex sides."
  },
  "porch": {
    "label": "Porch House",
    "alt": "Two angled walls shelter the recessed doorway beneath a shallow roof.",
    "status": "The doorway moves between the angled walls while the back entrance stays in place. Check the walk through both openings before baking."
  },
  "eaves-before": {
    "label": "Flush roof",
    "alt": "The hip roof meets the outside wall directly.",
    "status": "At zero overhang the outside wall ends at the roof."
  }
},'room-network');
  comparison('interior-route','Compare the rooms','crossing',{
    'halls':{"label": "Linked Halls", "alt": "Two vaulted rooms share a narrow green passage with angled corners.", "status": "Passage Width changes the central link from two to three tiles. Flared Passage clips the four inside corners. The outside doors stay centred. Fit the Selection uses your own outline."},
    'fork':{"label": "Fork Cave", "alt": "A side passage leads left from the main cave.", "status": "The side passage shares an opening with the main cave. Branch Closed End caps that side exit. For an existing guide select the cave in Object Mode and use Add Cave Branch. Changing templates keeps existing splines."},
    'hip':{"label": "Hipped Lodge", "alt": "Four sloping roof sections meet above level eaves.", "status": "Hip slopes in from all four walls. Gable raises both end walls to the ridge. Keep a rectangular plan for these roof shapes."},
    'barrel':{"label": "Barrel Lodge", "alt": "A faceted arch spans the lodge above its entrance.", "status": "Vault makes a barrel roof along the longer sides. The two doorways stay aligned while the roof rises."},
    'lodge':{"label":"Gabled Lodge","alt":"A tiled gable spans the entrance to a purple lodge.","status":"The six-by-eight-tile lodge starts with a pitched roof and a two-tile doorway in each end. To resize a new standalone rectangular house use Building Width and Building Length. Zero keeps the preset size."},
    'vault-before':{"label":"Original floor","alt":"The earlier surface converges towards the centre of an irregular cave.","status":"The original fill has 502 triangles across the whole chamber. Two of the floor triangles are long and narrow."},
    'vault':{"label":"Vault Floor","alt":"A field of green quads meets the curved perimeter with gold triangles.","status":"The floor grid meets the wall at its own height. This example has 472 triangles and no long-face warnings. The grid follows changes in height. A room on selected floor faces uses those faces."},
    'lintel-before':{"label":"Full course","alt":"A narrow band continues around the inside wall at doorway height.","status":"The full course runs around the room. With the default ratio of four the review highlights 92 long faces."},
    'lintel':{"label":"Local Lintels","alt":"The short gold lintel blends into the wall on both sides.","status":"The cut ends beside the opening. The courses below stay level. The Arena keeps its eight doors and goes from 4,321 to 4,209 triangles. Twelve faces still flag for review."},
    'link':{"label":"Rock Link","alt":"A low chamber opens out between two square mouths in this cutaway.","status":"Each square opening starts two tiles wide and two high. The nine-tile guide widens into a chamber and narrows again. The stock mesh uses 96 triangles."},
    'panels-before':{"label":"One column","alt":"Three flat panels run along a straight floor edge.","status":"Each bay spans its full width. This deliberately sparse example starts on a single long deck edge."},
    'panels':{"label":"Two columns","alt":"Each bay has a matching vertical division.","status":"The midpoint continues through the wall to the deck. In this example long-face flags drop from 30 to 18. Existing deck vertices stay in place. Compact Wall skips the extra cuts."},
    'crossing':{"label":"Joined ramp","alt":"A gold ramp spans the gap between the lodge and the cave.","status":"The ramp starts outside the lodge, rises one tile and reaches the cave. Its eight faces join two floor patches into one mesh with 1,138 triangles."},
    'inside':{"label":"Inside the cave","alt":"The view from inside the cave looks down through the house.","status":"Check the sides of the door frame and the overhead clearance as well as the middle of the floor."},
    'colour':{"label":"Atlas and Tint","alt":"Warm exterior stone and a gold roof frame the open door.","status":"The atlas and corner Tint belong to the finished mesh. Keep 08 as a separate stage before painting."}
  },'interior-route');
  comparison('level-review','Inspect the example','low',{
    low:{label:'Low ceiling',alt:'A roof sits close to the corner.',status:'The default player needs more headroom at the turn.'},
    high:{label:'Raised ceiling',alt:'The roof clears the corner.',status:'Raising Ceiling by half a tile opens the route.'},
    wall:{label:'House wall',alt:'A long face beside five square faces.',status:'The long panel and the UV outlier are at opposite ends.'}
  },'level-review');
  comparison('stair-collision','Compare surfaces','steps',{
    steps:{label:'Visible stairs',alt:'Steps on two sides of a landing.',status:'The artwork keeps the risers and side walls.'},
    ramp:{label:'Collision ramp',alt:'Two smooth runs with a flat turn.',status:'Only the walking surface remains. The turn stays level.'}
  },'stair-collision');

  // Each view is a Blender render of the named checkpoint or the documented setting change.
  function comparison(id, label, initial, views, prefix = 'lookout') {
    labs[id] = {
      defaults: {view: initial},
      controls(state, h) {
        return h.select('view', label, Object.entries(views).map(([key, item]) => [key, item.label]), state.view);
      },
      draw(state) {
        const view = views[state.view];
        const graphic = '<img class="course-render" src="../images/' + prefix + '-' + state.view + '.webp" alt="' + view.alt + '">';
        return {graphic, status: view.status};
      }
    };
  }

  comparison('panel-density', 'Compare shapes', '03-viaduct', {
    '01-court-before': {label: 'One column', alt: 'Long stone courses span each side of the octagonal platform.',
      status: 'Each horizontal course runs the whole width of a side. The live court uses 132 triangles.'},
    '01-court': {label: 'Two columns', alt: 'A centre cut passes through the cap and the wall below it.',
      status: 'Automatic sizing chooses two columns here. The midpoint cuts line up at the cap and the foot. The court uses 188 triangles. Wall Panels changes how much of the perimeter is enclosed.'},
    '02-arcade-before': {label: 'Full grid', alt: 'Dense cuts cross the deck above the round arches.',
      status: 'The grid follows the arch facets and pier edges. The example has 128 top quads and 656 triangles in total.'},
    '02-arcade': {label: 'Compact deck', alt: 'Eight broad deck panels sit above the four rounded openings.',
      status: 'At six segments there are eight top quads and 332 triangles overall. At ten segments the total goes to 460. The top keeps eight quads. Thin decks with fine arches can need more rows.'},
    '03-viaduct': {label: 'Three piers', alt: 'Three flared supports hold a shallow beam with a short overhang at each end.',
      status: 'Three supports leave two complete openings and a short overhang at either end. The mesh has 88 faces and 158 triangles. The eight panels on top share their edges with the beam.'},
    '03-viaduct-four': {label: 'Four piers', alt: 'Four piers and three full openings fit on the same guide.',
      status: 'Four piers at the saved width give ten top panels and 204 triangles. To return to round arches, turn off Simple Viaduct.'},
    '04-harbour': {label: 'Joined example', alt: 'Flared piers stand beside the canal. The deck meets four edges on the upper terrace.',
      status: 'The deck matches the four ledge edges across its width. The three supports land on the lower floor. This separate harbour variation has 1,906 land triangles before shortening the rear wall.'}
  }, 'panel-density');
  comparison('harbour-court', 'Route stage', 'route', {
    walk: {label: 'Collision ramp', alt: 'A smooth ramp lies along the course of the stair flight.',
      status: 'Checkpoint 04 keeps the walk surface separate. Try it with Play Test starting at the saved cursor.'},
    route: {label: 'Full route · edges', alt: 'The canal runs between the stairs and the arcade.',
      status: 'Follow the path from the lower bank up to the court, turn right and cross the arcade.'},
    full: {label: 'Wall · earlier bake', alt: 'The long wall runs towards the cliff.',
      status: '1,956 land triangles. Look at the gap between the wall end and the cliff.'},
    short: {label: 'Wall · replacement', alt: 'Two extra tiles of space at the end of the wall.',
      status: '1,936 land triangles. The outside boundary still has 106 open edges.'},
    bank: {label: 'Bank and arcade', alt: 'Arcade piers stand beside the sloping canal bank.',
      status: 'The piers stand on land. The canal is an independent surface and contributes four triangles.'},
    finish: {label: 'Full route · surfaces', alt: 'Paving leads from the lower stairs up to the court and out to the arches.',
      status: 'Select Harbour and Canal for a 1,940-triangle export. Leave the live guides hidden.'}
  }, 'harbour-court');
  comparison('join-clearance', 'Compare stages', '01-lane-before', {
    '01-lane-before': {label: 'Lane · touching', alt: 'A thick wall fills the rectangular loop between the battlements.',
      status: 'Each side reaches halfway across the lane. The inside faces meet, leaving edges shared by more than two faces.'},
    '01-lane': {label: 'Lane · fitted', alt: 'A narrow open strip separates the two rows of battlements.',
      status: 'The guide stays the same size. A half-tile strip opens inside it. A new one-tile rectangular Castle Wall already starts with this thickness.'},
    '02-walk-before': {label: 'Walk · closed', alt: 'A Cliff Walk reaches the floor with its underside still closed.',
      status: 'Both distances are four tiles. The underside lies on top of the floor. Keeping both surfaces would make them overlap.'},
    '02-walk': {label: 'Walk · joined', alt: 'The rock meets the tiled floor along its full length.',
      status: 'The rock keeps all four tiles of depth. The join cuts the floor around its foot. Diagonal edges connect corners at the seam.'},
    '03-stones-before': {label: 'Stones · touching', alt: 'Eight deep stones extend down to the floor.',
      status: 'The stone bases also reach the floor. These pieces should stay closed and separate from the ground.'},
    '03-stones': {label: 'Stones · raised bases', alt: 'Eight closed bases stop just above the tiled floor.',
      status: 'A gap of 1/8 tile separates the closed stones from the floor. Their tops stay in place. Test the jump distances in your game.'}
  }, 'join-clearance');
  comparison('outline-clearance', 'Compare stages', '01-water-before', {
    '01-water-before': {label: 'Water · before', alt: 'A gold point on the water outline nearly touches the dark outer line.',
      status: 'Two T-junctions sit near Water 1 point 18, only about 0.009 tile from Outer. Cancelling keeps both the mesh and the guide.'},
    '01-water': {label: 'Water · fitted', alt: 'The water corner has moved away from the outer outline.',
      status: 'The point moves 1/32 tile away from Outer. The two warnings clear. The shoreline follows the revised guide.'},
    '02-land-before': {label: 'Land · before', alt: 'A corner of Land 1 sits very close to a sloping edge of Land 2.',
      status: 'Land 1 point 3 is about 0.017 tile from Land 2. Three reported corners line up at this position at different heights.'},
    '02-land': {label: 'Land · fitted', alt: 'An arrow follows the moved corner of Land 1 away from Land 2.',
      status: 'The point moves sideways and keeps its height. The three warnings clear together. Running the fit again leaves the clean mesh alone.'}
  }, 'outline-clearance');
  comparison('landing-seams', 'Joined example', '01-angle', {
    '01-angle': {label: 'Angled flight', alt: 'A diagonal flight meets a straight cliff along the top step.',
      status: 'The check reports the fitted top tread. The gold edge follows the purple cliff across the width of the flight. The lower steps keep their direction.'},
    '02-open': {label: 'Open sides', alt: 'Blue backing sits inside the two edges of the flight.',
      status: 'Both edges project slightly beyond the recessed support. It closes the underside against the floor.'},
    '03-left': {label: 'Left cheek', alt: 'A full cheek on the left and an inset support on the right.',
      status: 'The left wall stays in place. Only the open side gains recessed backing.'},
    '04-drop': {label: 'Long drop', alt: 'The bottoms of both cheeks follow the flat green floor.',
      status: 'The cheeks end on the lower floor. The live guide retains the original drop setting.'},
    '05-narrow': {label: 'Narrow arcade', alt: 'A slender arcade running out from a four-tile ledge.',
      status: 'Look for floor between the piers and shared corners along the narrow feet. The stair switch does not apply to arcades.'},
    '06-dense': {label: 'Sixteen arches', alt: 'Sixteen arches form a dense row between the deck and the ground.',
      status: 'Sixteen openings fit along eight tiles. The short end faces survive the weld. Follow the horizontal cuts on the cliff into the first pier.'}
  }, 'landing-seams');
  comparison('rings-banks', 'Bank detail', '01-corner', {
    '01-corner-before': {label: 'Corner · before', alt: 'The earlier corner with an orange face against a thin triangle.',
      status: 'One corner almost lands on the long edge. This was the single T-junction report in the first layout.'},
    '01-corner': {label: 'Corner · rebuilt', alt: 'Gold triangles meet at the same points around the corner.',
      status: 'The new diagonals connect to the crowded corner. Ground has 515 faces and still draws as 981 triangles.'},
    '02-bank-before': {label: 'Bank · before', alt: 'Three orange faces surround a small patch of ground between the slopes.',
      status: 'Three places on the same bank needed attention. Follow the edges at the ends of each orange face.'},
    '02-bank': {label: 'Bank · rebuilt', alt: 'Three gold groups show how the bank connects to its neighbouring points.',
      status: 'The three local repairs take this mesh from 290 to 293 faces. Its 549 triangles and the water outline stay the same.'}
  }, 'rings-banks');
  comparison('wall-footings', 'Joined example', '01-yard', {
    '01-yard': {label: 'Diagonal parapet', alt: 'A triangular parapet encloses a patch of the original floor.',
      status: 'Follow the diagonal foot through the tile grid. The floor inside the yard stays in place.'},
    '02-fence': {label: 'Close posts', alt: 'A tightly spaced fence runs along two sides of a tiled floor.',
      status: 'The small gaps between posts still need floor. Inspect the narrow spaces on either side of the corner.'},
    '03-posts': {label: 'Sloping palisade', alt: 'Individual posts follow a rising floor around a right-angle bend.',
      status: 'Each grounded post follows the bank at its own foot. The row keeps its height as the floor rises.'}
  }, 'wall-footings');
  comparison('live-landmarks', 'Landmark and setting', 'court', {
    court: {label: 'Court · new inlay', alt: 'Four six-sided towers around a court with a teal octagonal inlay.',
      status: '224 triangles. The paving ring keeps the tower cuts near the rim. Four quads share the centre.'},
    'court-before': {label: 'Court · triangle fan', alt: 'Long thin triangles run from the tower bases to one central point.',
      status: 'Plain fan, 296 triangles. Compare the 24 spokes at the centre with the new paving ring.'},
    'court-detailed': {label: 'Court · ten-sided towers', alt: 'Rounder shoulders flank the same inlaid floor.',
      status: '328 triangles. Turn off Simple Towers to keep extra facets while retaining the new floor layout.'},
    'court-plain': {label: 'Court · plain floor', alt: 'The same lower-detail towers and a floor without the inner accent.',
      status: '208 triangles. Turn off Centre Inlay to remove the inner band. The outside paving ring stays.'},
    'court-changed': {label: 'Court · towers off', alt: 'An uninterrupted polygonal wall follows the same court.',
      status: '96 triangles. The remaining wall and platform keep the same opening.'},
    volcano: {label: 'Volcano · 1 subdivision', alt: 'A faceted rock cone surrounds a lava channel.',
      status: '248 triangles. Each band has one row along its profile.'},
    'volcano-changed': {label: 'Volcano · 2 subdivisions', alt: 'Extra edges cross the rock bands beside the channel.',
      status: '368 triangles. More cuts follow the same rock outline.'},
    coarse: {label: 'Coarse Crater · lava on', alt: 'Orange lava flows out of a low-detail crater.',
      status: '100 triangles. Compare the pool and its outflow with the exposed rock.'},
    'coarse-changed': {label: 'Coarse Crater · lava off', alt: 'The empty rock channel and basin remain.',
      status: '84 triangles. Hiding the separate lava surface keeps the rock in place.'},
    arcade: {label: 'Arcade · 6 segments', alt: 'A long arcade stands on evenly spaced piers.',
      status: '332 triangles. Follow the first facet up from a pier.'},
    'arcade-changed': {label: 'Arcade · 10 segments', alt: 'Finer arch cuts under the same broad walking panels.',
      status: '460 triangles. The compact deck keeps eight top quads while the arches gain facets.'},
    pavilion: {label: 'Pavilion · 4 openings', alt: 'Four bays around the original pavilion.',
      status: '496 triangles. Four bays share the perimeter.'},
    'pavilion-changed': {label: 'Pavilion · 5 openings', alt: 'Five narrower bays around the same centre.',
      status: '660 triangles. The footprint gains two sides.'}
  }, 'live-landmarks');
  comparison('cliff-landings', 'Route from the rim', '03-joined', {
    '01-bank': {label: 'Selected rim', alt: 'Four selected rim edges above a tilted bank.',
      status: 'The centre of the rim is two tiles above the floor. One side of the flight has less space than the other.'},
    '02-flight': {label: 'Live flight', alt: 'Gold steps run down from the ledge towards the inclined ground.',
      status: 'The lower guide point rises a quarter tile to keep the high side clear. The sides meet the bank when you join.'},
    '03-joined': {label: 'Joined flight', alt: 'The stair side faces share edges with the lower ground.',
      status: 'The treads stay level. Bake and Join moves the bottom of the side walls to follow the bank.'},
    '04-walk': {label: 'Joined walk', alt: 'Three broad landings and two parapets descend the slope.',
      status: 'The preview shows checkpoint 04 after joining. The bank forms the final landing below the rock body.'},
    '05-stones': {label: 'Stepping stones', alt: 'Five separate stones lead out from the same cliff.',
      status: 'The first centre is half a tile from the cliff. A reach of 0.45 tiles leaves a gap of at least 0.05 tiles.'}
  }, 'cliff-landings');
  comparison('piece-clearance', 'Live preview', '01-clusters', {
    '01-clusters': {label: 'Crowded crystals', alt: 'Orange-red crystal faces intersect between two clusters.',
      status: 'The two centres are three tiles apart. The red faces cross between the clusters, even with Auto Spacing on.'},
    '02-slim': {label: 'Slimmer crystals', alt: 'Narrower crystals lean away from the same two centres.',
      status: 'Radius drops from 1 to 0.5 tiles. The centres and crystal count stay the same.'},
    '03-waist': {label: 'Pinched island', alt: 'Marked faces gather at both ends of a narrow floating island.',
      status: 'At 1.5 tiles wide with Pinch at 0.75, the mesh check flags five vertices near unrelated edges.'},
    '04-open': {label: 'Wider waist', alt: 'The grassy surface widens through the middle of the island.',
      status: 'Pinch 0.675 opens up the tips as well as the waist. Width stays at 1.5 tiles.'},
    '03-waist-tip': {label: 'Tip before', alt: 'Orange-red triangles converge at the narrow end of the island.',
      status: 'At the tip, the vertices of the first row sit very close to other edges in the fan.'},
    '04-open-tip': {label: 'Tip after', alt: 'The same triangles have more space to spread out at the tip.',
      status: 'The fan now clears the T-junction check. Its vertex count is unchanged.'}
  }, 'piece-clearance');
  comparison('fit-bends', 'Stair guide', 'turn', {
    turn: {label: 'Folded turn', alt: 'A stair doubles back, crowding several treads together.',
      status: 'Check Before Baking finds faults. With both limits at zero the stair stays unchanged.'},
    fit: {label: 'Eased turn', alt: 'An eased stair with the same four-tile width.',
      status: 'The fitted stair checks clean at 40% easing. The endpoints and all four point heights stay fixed.'}
  }, 'fit-bends');
  comparison('wall-layout', 'Gatehouse layout', 'round', {
    gate: {label: 'Gatehouse', alt: 'Three pointed arches with a central doorway and raised window sills.',
      status: 'The three bays follow W D W. All three openings use the same pointed profile.'},
    round: {label: 'Round door', alt: 'The doorway has a rounded crown between two pointed windows.',
      status: 'Bay 2 has its own shape. The windows still take their shape from the layout.'},
    corner: {label: 'Around a corner', alt: 'A short side with one window joins a front with a rounded door and two windows.',
      status: 'Side Counts 1 3 gives four bays. The left window takes position 1, so the first gap across the front is now Bay 2.'}
  }, 'wall-layout');
  comparison('wall-variations', 'Mesh version', 'compact', {
    original: {label: 'Original', alt: 'The flat panels under the windows have many narrow faces.',
      status: '736 triangles including the deck. The original cuts carry the floor grid up the wall.'},
    compact: {label: 'Compact', alt: 'The same three openings with wider faces in the flat sections.',
      status: '538 triangles including the deck. The arch outlines and threshold stay in place.'}
  }, 'wall-variations');
  comparison('wall-details', 'Wall variation', 'broken', {
    round: {label: 'Round arcade', alt: 'Three wide round arches with floor-level thresholds.',
      status: 'The openings start curving at 2.25 tiles and peak at 3.5 tiles. All three bays are doors.'},
    pointed: {label: 'Pointed windows', alt: 'Two pointed windows flank a pointed doorway.',
      status: 'The start of the arch drops to 1.9 tiles. The centre stays at 3.5 tiles and both sills stay level.'},
    plinth: {label: 'Plinth and capital', alt: 'A wider foot and crown on each pillar.',
      status: 'Projection adds 0.58 tiles to the foot and capital. The centre of the shaft projects half as far.'},
    bands: {label: 'Double bands', alt: 'Two raised collars on each post in a windowed wall.',
      status: 'Double Bands places one collar near each end of a pillar. The shaft between them stays narrower.'},
    braced: {label: 'Buttresses', alt: 'Supports lean outwards at the foot of a three-bay wall.',
      status: 'The buttress adds 1.55 tiles outside a half-tile wall. Its foot reaches 2.05 tiles beyond the deck.'},
    broken: {label: 'Ruined gate', alt: 'Two broken teal panels rise towards a surviving pointed arch.',
      status: 'B D B breaks the side panels. Damage Seed 7 reproduces this outline on the same deck.'}
  }, 'wall-details');
  comparison('wall-bays', 'Bay layout', 'door', {
    flat: {label: 'Flat', alt: 'Three flush teal panels meet the posts at the front of the wall.',
      status: 'Flat panels close all three gaps. The posts rise a quarter tile above the wall.'},
    recess: {label: 'Recessed', alt: 'Short horizontal ledges show the setback below each solid panel.',
      status: 'The middle of each panel sits 0.225 tiles behind the posts. The back stays solid.'},
    door: {label: 'Doorway', alt: 'An open doorway between recessed panels.',
      status: 'The central opening measures 4 tiles across and 3.5 tiles high. A threshold spans the 0.5-tile depth.'},
    windows: {label: 'Windows', alt: 'An opening down to the floor between two raised window sills.',
      status: 'W D W leaves a 1.25-tile sill under each window. Only the middle opening meets the floor.'},
    arcade: {label: 'Arcade', alt: 'Three openings reach down to the deck.',
      status: 'All three panels open down to the floor. Each opening gets a threshold and a beam overhead.'},
    corner: {label: 'Corner', alt: 'A recessed panel wraps around the right corner of the windowed wall.',
      status: 'The pattern R W D W starts on the short side and continues around one joined corner post.'}
  }, 'wall-bays');
  comparison('section-loft', 'Section Loft stage', 'sections', {
    border: {label: 'Deck edges', alt: 'Eight selected edges turn an outside corner.',
      status: 'Four edges on each side share one corner. Their nine vertices become the inner points of the new sections.'},
    sections: {label: 'Live shelf', alt: 'A tan walkway with a thin blue lip above a purple support.',
      status: 'The tread, trim, return and support form four continuous bands. The foot is two tiles below the tread.'},
    foot: {label: 'Lowered foot', alt: 'The bottom edge dips at the corner, with a level tread and blue trim above.',
      status: 'Moving one point changes the two adjoining support faces. The corner is now 2.5 tiles deep.'}
  }, 'section-loft');
  comparison('lookout-project', 'Build stage', '04-lookout', {
    '01-grid': {
      label: 'Starting court',
      alt: 'Four by four tile grid with the far edge highlighted.',
      status: 'Start with 16 faces. In top view the selected edge runs along the north side of the court.'
    },
    '02-approach': {
      label: 'Extend the path',
      alt: 'Six rows of paving and an orange line at the new far edge.',
      status: 'Four edges × six rows add 24 quads. Continue from the highlighted edge for three more rows.'
    },
    '03-climb': {
      label: 'Select the climb',
      alt: 'Nine highlighted rows beyond the green starting court.',
      status: 'The orange paving has 36 faces. The original 16 remain outside the selection.'
    },
    '04-lookout': {
      label: 'Finished lookout',
      alt: 'Paved treads rise twice from the starting court. Purple vertical faces join the levels.',
      status: 'Two half-tile rises give the platform a one-tile lift. The whole route is four tiles wide and thirteen long.'
    }
  });
  comparison('cliff-mitres', 'Corner treatment', 'corner-sharp', {
    'corner-sharp': {
      label: 'Sharp · back 2 tiles',
      alt: 'Straight rows turn at a diagonal seam inside the right angle.',
      status: 'At 90°, a four-tile reach uses four tiles of each arm. Both ten-tile runs have room for the mitre.'
    },
    'corner-tight': {
      label: 'Sharp · back 9 tiles',
      alt: 'The inside rows pinch together close to the turn.',
      status: 'The profile now reaches eleven tiles. The mitre would extend past the ends, so the surface narrows.'
    },
    'corner-smooth': {
      label: 'Smooth · back 2 tiles',
      alt: 'The corner curves through a fan of rings between the two runs.',
      status: 'Only the middle handle pair changed. The curved route now distributes the rings along the bend.'
    }
  });

  labs['export-unreal-fbx'] = {
    defaults: {file: 'Float', mesh: 'Float'},
    controls(s, h) {
      const kinds = [['Float', 'Float'], ['Byte', 'Byte']];
      return h.select('file', 'File Tint kind', kinds, s.file) + h.select('mesh', 'Mesh attribute', kinds, s.mesh);
    },
    draw(s, h) {
      const {text, line, svg} = h;
      const encoding = s.file === 'Float' ? 'Linear' : 'sRGB';
      const mixed = s.file !== s.mesh;
      function box(x, y, title, value, fill) {
        return '<rect x="' + x + '" y="' + y + '" width="214" height="77" rx="8" fill="' + fill + '"/>' +
          text(x + 16, y + 26, title, 'minor') + text(x + 16, y + 53, value);
      }
      const drawing = text(46, 44, 'BLENDER') + text(321, 44, 'FBX') +
        box(46, 60, 'Texture coordinates', 'UVMap', 'var(--purple-soft)') +
        box(321, 60, 'Texture placement', 'UV channel', 'var(--purple-soft)') +
        line(260, 98, 321, 98, 'selected') +
        box(46, 160, 'Tint on this mesh', s.mesh + (s.mesh === 'Float' ? ' · neutral 0.5' : ' · neutral 128'), 'var(--soft)') +
        box(321, 160, 'Vertex Colors', encoding + ' · from file', mixed ? 'var(--yellow-soft)' : 'var(--accent-soft)') +
        line(260, 198, 321, 198, 'selected') +
        text(46, 277, mixed ? 'Mixed Tint kind · check the named mesh' : 'File and mesh agree');
      const status = mixed ? 'The file still exports as ' + encoding + '. Inspect the mismatch before importing the asset.'
        : 'This mesh matches the file. The exporter uses ' + encoding + ' for its vertex colours.';
      return {graphic: svg(drawing, status), status};
    }
  };

  labs['mesh-report-repair'] = {
    defaults: {stage: 'detect'},
    controls(s, h) {
      return h.select('stage', 'Inspection stage', [['detect', 'Check Level Mesh'],
        ['contacts', 'Find Unjoined Contacts'], ['weld', 'After Weld']], s.stage);
    },
    draw(s, h) {
      const {text, line, svg, circle, poly} = h;
      const joined = s.stage === 'weld';
      let g = poly([[84,56],[286,56],[286,258],[84,258]], 'var(--accent-soft)') +
        poly([[286,157],[488,157],[488,258],[286,258]], 'var(--purple-soft)');
      g += line(286, 157, 286, 258, 'selected') + circle(286,157,7);
      g += line(293, 151, 326, 119) + text(330, 115, joined ? 'Shared vertex' : 'T-junction');
      if (s.stage === 'contacts') {
        g += circle(286,258,8) + text(304,282,'Duplicate pair');
      }
      if (joined) {
        g += line(84, 56, 286, 157) + text(104, 285, 'One connected mesh');
      }
      const status = {detect: 'One vertex touches a long edge halfway along it. The mesh has two faces.',
        contacts: 'The second check also finds two vertices at the same lower corner. Weld is still off.',
        weld: 'The join is shared. A new split divides the larger face into a triangle and a quad. Seven outside edges remain open.'}[s.stage];
      return {graphic: svg(g, status), status};
    }
  };
})();
