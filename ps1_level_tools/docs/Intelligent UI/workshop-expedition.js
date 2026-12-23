"use strict";
(() => {
 const path=(p,color='var(--purple)',width=2,dash='')=>`<polyline points="${p.map(q=>q.join(',')).join(' ')}" fill="none" stroke="${color}" stroke-width="${width}" stroke-linejoin="round" ${dash?`stroke-dasharray="${dash}"`:''}/>`;
 const photo=(file,alt,caption)=>`<figure class="lesson-render"><img src="practice/expedition/renders/${file}.webp" alt="${alt}" width="1100" height="760"><figcaption>${caption}</figcaption></figure>`;
 Object.assign(window.PS1_MORE_LABS,{
  expedition:{
   defaults:{stage:'finished'},
   controls(s,h){return h.select('stage','Project stage',[['start','1 · Floors & wall selection'],['walls','2 · Walls & bridge selection'],['bridge','3 · Bridge & entrance'],['finished','4 · Complete cave'],['cutaway','5 · Cutaway inspection']],s.stage)+'<p class="control-help">These are renders of actual checkpoint meshes. The cutaway is an illustration only; the finished file keeps the full shell.</p>';},
   draw(s,h){
    const content={start:['Two floor patches with the courtyard wall boundary selected.','92 starting faces · two separate components. The courtyard exit stays unselected.'],walls:['Courtyard walls with two facing floor runs selected.','120 faces · the two-tile-wide bridge landings are selected.'],bridge:['A bridge joins the courtyard and far floor; its entrance edges are selected.','136 faces · one connected component. Mark the shared entrance before adding walls.'],finished:['Complete courtyard, bridge and vaulted cave, built as one mesh.','257 faces · 258 vertices · one connected component for the supplied settings.'],cutaway:['The cave ceiling and upper wall band are removed from the illustration to reveal the connected floor.','Illustrative cutaway: the saved finished mesh contains its entire shell.']}[s.stage];
    return{graphic:photo('project-'+s.stage,content[0],content[1]),status:({start:'Build the wall from the selected courtyard boundary. Leave the exit clear.',walls:'Choose Bridge between Edges with Arch, Thickness and Kerb Height all zero.',bridge:'The bridge-to-floor seam already has two faces. Mark it as an entrance so a third wall face is not added there.',finished:'The full route is connected. Inspect the interior, textures and game collision before treating it as a finished level.',cutaway:'This view reveals the floor connection. The roof and upper wall band were hidden on a render copy; the checkpoint is complete.'})[s.stage]};
   }
  },
  'edge-path':{
   defaults:{kind:'loose',start:2,end:2,flip:false},
   controls(s,h){return h.select('kind','Selected chain',[['loose','Loose edges'],['boundary','Existing floor boundary']],s.kind)+h.range('start','Start Width',1,4,s.start,.5,' tiles')+h.range('end','End Width',1,4,s.end,.5,' tiles')+h.check('flip','Flip Direction',s.flip);},
   draw(s,h){
    const pts=[[82,211],[160,187],[260,202],[365,151],[480,145]],lengths=[0];
    for(let i=1;i<pts.length;i++)lengths.push(lengths.at(-1)+Math.hypot(pts[i][0]-pts[i-1][0],pts[i][1]-pts[i-1][1]));
    const normals=pts.map((p,i)=>{const a=pts[Math.max(0,i-1)],b=pts[Math.min(pts.length-1,i+1)],d=Math.hypot(b[0]-a[0],b[1]-a[1]);return[-(b[1]-a[1])/d,(b[0]-a[0])/d];});
    const a=s.flip?s.end:s.start,b=s.flip?s.start:s.end,widths=lengths.map(d=>21*(a+(b-a)*d/lengths.at(-1)));
    const offset=(i,d)=>[pts[i][0]+normals[i][0]*d,pts[i][1]+normals[i][1]*d];
    const top=pts.map((_,i)=>offset(i,s.kind==='loose'?-widths[i]/2:0)),bottom=pts.map((_,i)=>offset(i,s.kind==='loose'?widths[i]/2:widths[i]));
    let g=h.text(35,43,s.kind==='loose'?'Loose route: half the width on each side':'Boundary route: full width on the free side')+h.text(35,65,'Purple = original mesh edges · same route, different placement','minor');
    if(s.kind==='boundary')g+=h.poly([...pts,...pts.map((_,i)=>offset(i,-63)).toReversed()],'var(--grass)');
    g+=h.poly([...top,...bottom.toReversed()],'var(--purple-soft)');
    for(let i=0;i<pts.length;i++)g+=h.line(...top[i],...bottom[i]);
    g+=path(pts);for(const p of pts)g+=h.circle(...p,4);
    g+=h.text(85,297,`left end ${h.fmt(a)} tiles`,'minor')+h.text(495,297,`right end ${h.fmt(b)} tiles`,'minor','end');
    return{graphic:h.svg(g,`${s.kind} route with ${a}-tile width at the left and ${b}-tile width at the right.`),status:`${s.kind==='loose'?'The original chain remains the centre row.':'The original floor boundary is one side of the path; green is the existing floor.'} Flip Direction exchanges the width values at the two ends. The drawing simplifies corner mitres; inspect the actual output for overlap.`};
   }
  },
  'grade-path':{
   defaults:{profile:'linear',start:0,end:0},
   controls(s,h){return h.select('profile','Profile',[['original','Before grading'],['linear','Even Climb'],['ease','Ease at Ends']],s.profile)+h.range('start','Start Landing',0,6,s.start,1,' tiles')+h.range('end','End Landing',0,6,s.end,1,' tiles')+'<p class="control-help">Twelve-tile route, three-tile rise, one row per tile. Crosswise banking is not shown in this centre-height graph.</p>';},
   draw(s,h){
    const original=[.5,.6,1.6,.9,2.2,1.5,2.8,2,2.5,3.7,2.7,3.1,3.5],available=12-s.start-s.end,p=(x,z)=>[55+x*39,264-z*43];
    const refused=available<=0&&s.profile!=='original';
    const heights=s.profile==='original'||refused?original:original.map((v,i)=>{let t=Math.min(1,Math.max(0,(i-s.start)/available));if(s.profile==='ease')t=t*t*(3-2*t);return .5+3*t;});
    let g=h.text(35,43,refused?'No route length remains for the climb':'Height along the route’s cross-sections')+h.text(35,65,'Outlined endpoints stay fixed · dashed line is the original profile','minor');
    for(let z=0;z<=4;z++)g+=h.line(...p(0,z),...p(12,z))+h.text(38,p(0,z)[1]+4,String(z),'minor');
    g+=path(original.map((z,i)=>p(i,z)),'var(--muted)',1.5,'5 4')+path(heights.map((z,i)=>p(i,z)));
    heights.forEach((z,i)=>{g+=h.circle(...p(i,z),i===0||i===12?6:3);});
    if(s.start>0)g+=`<rect x="55" y="278" width="${s.start*39}" height="5" fill="var(--accent)"/>`;
    if(s.end>0)g+=`<rect x="${55+(12-s.end)*39}" y="278" width="${s.end*39}" height="5" fill="var(--accent)"/>`;
    g+=h.text(290,306,'Green bars = requested landing lengths · distance in plan, in tiles','minor','middle');
    return{graphic:h.svg(g,refused?'Both six-tile landings consume the entire twelve-tile route; grading is refused.':`${s.profile} profile with ${s.start} and ${s.end} tile landings.`),status:refused?'The real tool refuses this setup and leaves the mesh unchanged. Shorten one or both landings.':s.profile==='original'?'Original uneven centre heights. Choose a grading profile to compare them.':`${available} tiles remain for the three-tile climb. ${s.profile==='ease'?'Ease at Ends softens the endpoints and steepens the middle.':'Even Climb changes height at a constant rate through the climb section.'} Each actual row moves as a unit, so sideways banking is preserved.`};
   }
  },
  'cave-floor':{
   defaults:{rise:1,wall:3,vault:1},
   controls(s,h){return h.range('rise','Floor rise',0,2,s.rise,.5,' tiles')+h.range('wall','Wall Height',1,4,s.wall,.5,' tiles')+h.range('vault','Vault Rise',0,2,s.vault,.5,' tiles')+'<p class="control-help">A section through the walls, away from the entrance. Floor low point = 0. The arch is a simplified vault profile.</p>';},
   draw(s,h){
    const top=s.rise+s.wall,p=(x,z)=>[100+x*61,280-z*24],roof=Array.from({length:13},(_,i)=>[i/2,top+s.vault*Math.sin(Math.PI*i/12)]);
    let g=h.text(35,43,`Wall top: ${h.fmt(s.rise)} + ${h.fmt(s.wall)} = ${h.fmt(top)} tiles`)+h.text(35,65,'Wall top uses the highest floor vertex · vault rises toward the interior','minor');
    g+=h.poly([p(0,0),p(6,s.rise),...roof.toReversed().map(([x,z])=>p(x,z))],'var(--paper)');
    g+=path([p(0,0),p(0,top)],'var(--rock)',7)+path([p(6,s.rise),p(6,top)],'var(--rock)',7)+path(roof.map(([x,z])=>p(x,z)),'var(--rock)',7);
    g+=h.text(...p(3,(s.rise/2+top)/2),'interior space','minor','middle');
    g+=path([p(0,0),p(6,s.rise)],'var(--accent)',5)+path(roof.map(([x,z])=>p(x,z)),'var(--purple)',2.5);
    g+=path([p(0,top),p(6,top)],'var(--muted)',1.5,'5 4');
    g+=h.circle(...p(6,s.rise),6)+h.text(290,307,'The low-side wall is taller · the original floor stays put','minor','middle');
    return{graphic:h.svg(g,`Floor from zero to ${s.rise} tiles, common wall top ${top}, illustrative vault apex ${top+s.vault}.`),status:`The high floor point is ${h.fmt(s.rise)} tile${s.rise===1?'':'s'}. Wall top is ${h.fmt(top)} before the ${h.fmt(s.vault)}-tile interior vault. Changing Wall Height does not level or raise the selected floor. Entrance marks control which boundary runs have no wall.`};
   }
  },
  'selection-clinic':{
   defaults:{view:'wrong'},
   controls(s,h){return h.select('view','Compare the selection',[['wrong','Wrong · one closed perimeter'],['correct','Correct · two open runs']],s.view)+'<p class="control-help">The scene geometry is identical. Orange lines show the input the bridge operator receives.</p>';},
   draw(s,h){const bad=s.view==='wrong';return{graphic:photo('selection-'+s.view,bad?'A closed perimeter is selected around the entire far floor.':'Only the two facing open landing runs are selected.',bad?'24 selected edges · one closed chain.':'4 selected edges · two open runs, two edges each.'),status:bad?'Bridge between Edges refuses this selection. Changing Arch or Thickness cannot fix the input type.':'This selection builds the project bridge. Do not include the wall tops, side edges or a connecting cross-edge.'};}
  },
  'seam-clinic':{
   defaults:{view:'before'},
   controls(s,h){return h.select('view','Connectivity',[['before','Before · touching'],['after','After · welded']],s.view)+'<p class="control-help">Orange faces show the region linked to the left quad. The outside silhouette stays the same.</p>';},
   draw(s,h){const before=s.view==='before';return{graphic:photo('seam-'+s.view,before?'Only the left face is highlighted as linked; the touching right face is separate.':'Both faces are highlighted as linked after welding the common seam.',before?'8 vertices · 2 faces · 2 connected components.':'6 vertices · 2 faces · 1 connected component.'),status:before?'The two coincident vertex pairs do not share topology. Find Unjoined Contacts with Weld off reports them without changing geometry.':'The two duplicate pairs were welded. Linked selection now reaches both faces. The outside border stays open; a joined seam is not a closed solid.'};}
  }
 });
})();
(() => {
 // Dress a ledge (2.11 pieces): renders of the checkpoint meshes made by practice/ledge/build_ledge.py.
 const photo=(file,alt,caption)=>`<figure class="lesson-render"><img src="practice/ledge/renders/${file}.webp" alt="${alt}" width="1100" height="760"><figcaption>${caption}</figcaption></figure>`;
 const stages={
  start:['A grass ledge on a rock cliff above a grass courtyard, nine edges of the ledge front selected in orange.',
         '352 quads, one mesh. Nine edges of the ledge’s front edge are selected (orange): an odd number of tiles.',
         'Run Battlement from Edges with Style Parapet. The selection is where the wall will stand.'],
  battlement:['The live battlement along the ledge front with blue drag arrows on it.',
              'The live battlement: five merlons and four crenels fill the nine tiles exactly. Blue: its drag arrows.',
              'Drag an arrow to change Wall Height, Merlon Height or Thickness, or the far end. Esc while dragging puts it back. Then Bake and Join.'],
  joined:['The battlement welded into the ledge; the courtyard’s right-hand floor edges are selected.',
          '397 faces after Bake and Join. Every merlon edge met a tile line, so the cliff below needed no cut.',
          'Five floor edges on the courtyard’s right side are selected. Next: Wall from Edges, Up, Height 1, Height at End 3.'],
  stepped:['A stepped wall rising in half-tile steps beside the courtyard; the courtyard’s front edges are selected.',
           'Five panels rise 1, 1.5, 2, 2.5 and 3 tiles. Each meets the lower one with a triangle, so no vertex sits on another panel’s edge.',
           'Eleven front edges are selected; the corner tile by the wall stays clear. Next: Fence from Edges, then Bake and Join.'],
  fence:['A post-and-rail fence along the courtyard front; four cliff faces are selected for the cave.',
         '507 faces. Six posts stand on the floor, which is cut round each foot; the rails are separate bars between the posts.',
         'Four cliff faces (2 × 2) at the cliff foot are selected. Next: Live Cave from Opening.'],
  cave:['The cliff with its opening and the live cave behind it, a blue arrow at the cave’s far end.',
        'The live cave: the four faces are opened and a guide leads 7 tiles into the rock. Its Height and Width arrows sit inside it; Guide End is shown.',
        'Bake and Join welds the cave to the opening’s edges. Then run Check Level Mesh on the ledge.'],
  finished:['The finished ledge: battlement, stepped wall, fence and cave in one mesh.',
            '671 faces (616 quads, 55 triangles), one mesh. Check Level Mesh finds nothing to fix.',
            'The three live guides are kept, hidden. The last piece baked can be changed and baked again; an earlier one refuses once later steps changed the mesh.']};
 window.PS1_MORE_LABS['ledge-pieces']={
  defaults:{stage:'finished'},
  controls(s,h){return h.select('stage','Lesson stage',[['start','1 · Start: nine ledge edges'],['battlement','2 · Live battlement & arrows'],['joined','3 · Joined, side edges selected'],['stepped','4 · Stepped wall'],['fence','5 · Fence joined, cliff faces selected'],['cave','6 · Live cave'],['finished','7 · Finished mesh']],s.stage)+'<p class="control-help">Renders of the actual checkpoint meshes. Orange: the selection for the next step. Blue: drag arrows on the live piece.</p>';},
  draw(s){const [alt,caption,status]=stages[s.stage];return{graphic:photo('ledge-'+s.stage,alt,caption),status};}
 };
})();
(() => {
 // The 2.12 lessons: renders of the checkpoint meshes made by practice/<folder>/build_*.py.
 const photo=(folder,file,alt,caption)=>`<figure class="lesson-render"><img src="practice/${folder}/renders/${file}.webp" alt="${alt}" width="1100" height="760"><figcaption>${caption}</figcaption></figure>`;
 const lab=(folder,prefix,stages,options,help)=>({
  defaults:{stage:options[options.length-1][0]},
  controls(s,h){return h.select('stage','Lesson stage',options,s.stage)+`<p class="control-help">${help}</p>`;},
  draw(s){const [alt,caption,status]=stages[s.stage];return{graphic:photo(folder,prefix+'-'+s.stage,alt,caption),status};}
 });
 window.PS1_MORE_LABS['mountain-range']=lab('mountains','mountains',{
  start:['An L-shaped grass floor alone in an empty scene.',
         'Valley floor: 144 grass quads, an L 16 × 12 tiles with an 8 × 6 bay. Nothing is selected; the 3D cursor is in the middle.',
         'Start Here → Add Mountain Range. It needs no selection: the range is centred on the 3D cursor.'],
  ring:['A ring of mixed mountain peaks round the floor, well clear of it.',
        'Add Mountain Range at its defaults: Ring, Radius 16, Facing Inward, Mixed Range. 26 guide points, a whole number of peaks.',
        'The steep front faces the centre; the slopes run away from it. F9 changes the shape, the style and the seed straight after.'],
  rock:['The ring as Rock Peaks with blue drag arrows, one on the tallest peak.',
        'Mountain Style Rock Peaks (Spyro 1), Seed 4: steep faceted rock with a ledge, the tallest peak about 10 tiles up.',
        'Blue: Base Height, Ledge Depth, Back Slope Depth and Peak Height. Dragging Peak Height scales the whole range’s Height.'],
  fitted:['The rock range fitted closely round the L-shaped floor.',
          'Fit Range to Selection, Distance Out 2: the ring re-traced round the floor’s hull, 22 guide points, Rock Peaks and Seed 4 kept.',
          'Select the floor, then the range last, and click Fit Range to Selection in Edit Mode Workshop.'],
  around:['Rounded hills rising straight from the floor’s rim, the bay of the L left open.',
          'Mountains around Selection on the floor: Rolling Hills (Spyro 3), Smooth Hull, 19 guide points from the rim.',
          'Smooth Hull bridges the bay; Follow the Shape reaches into bays wider than the hills are deep. Every value stays live.']
 },[['start','1 · Valley floor, cursor in the middle'],['ring','2 · Add Mountain Range'],['rock','3 · Rock Peaks, Seed 4, arrows'],['fitted','4 · Fit Range to Selection'],['around','5 · Mountains around Selection']],
 'Renders of the actual checkpoint geometry. Green: the floor. Brown: the live range. Blue: drag arrows.');
 window.PS1_MORE_LABS['grow-area']=lab('grow-area','grow',{
  start:['A small grass floor with its front edge selected and a triangulated landing in front of it.',
         '126 faces: a 6 × 4 floor (a stray half-tile loop across it) and a landing of 96 triangles. Six front edges are selected (orange).',
         'Run Add Area off Edge: Depth 2, Height Change 2, Edge Treatment Wall.'],
  wall:['A wall terrace one tile up off the floor, its far edge selected.',
        '18 new quads: a 1-tile wall and a 6 × 2 area on top, sharing the edge’s vertices. The far edge is selected.',
        'Shift+Q offers Add Area off Edge first now: Smart Build carries on from the edge it left. Choose Steps in F9.'],
  areas:['Three terraces stepping out towards the landing; the landing’s triangles are selected.',
         'Wall up, two steps up, then a 37° bank down to the landing’s height: 200 faces. The landing’s 96 triangles are selected.',
         'Repair → Triangles to Quads, then Tidy Quads with Keep Tile Lines on.'],
  tidied:['The landing as twelve one-tile quads; two facing edge runs are selected.',
          'Triangles to Quads made 48 half-tile quads; Tidy Quads merged them into 12 whole tiles. The two runs to stitch are selected.',
          'Six edges on the terrace, four on the landing: Build from Edges → Stitch Edges.'],
  stitched:['A strip joins the terrace to the landing; a loop across the first floor is selected.',
            'Stitch Edges: 4 quads and 2 triangles where six edges meet four, facing up like their neighbours. The stray loop is selected.',
            'Repair → Dissolve Loop Safely removes it only if every face left is a quad or a triangle.'],
  finished:['The finished terrace: three steps out from the floor and the landing joined on.',
            '116 faces: 114 quads and the stitch’s 2 triangles, one connected mesh.',
            'Check Level Mesh finds nothing to fix: no T-junction, no edge with three faces, no hidden face.']
 },[['start','1 · Front edge selected'],['wall','2 · Wall terrace, far edge'],['areas','3 · Steps and bank, landing selected'],['tidied','4 · Landing tidied, runs selected'],['stitched','5 · Stitched, loop selected'],['finished','6 · Finished mesh']],
 'Renders of the actual checkpoint meshes. Orange: the selection for the next step.');
 window.PS1_MORE_LABS['draw-level']=lab('draw-level','draw',{
  start:['A grass ground, a rock cliff and a grass ledge on top, all one mesh.',
         'Cliff-top level: 168 quads. It is selected in Object Mode, ready for Draw on the Level.',
         'Click Draw on the Level, then click points on the mesh: they land on tile corners at the height of the surface clicked.'],
  battlement:['A live castle wall round a yard in front of the cliff, with blue drag arrows.',
              'Four clicks, C to close the loop, Enter: a live Castle Wall round a 5 × 3 yard, 16 tiles of wall.',
              'Drag its arrows if you like, then Bake and Join into Cliff-top level.'],
  fence:['The wall welded in and a post-and-rail fence along the ledge.',
         'F, two clicks along the ledge, Enter, Bake and Join: six posts with two rails, the ledge cut round each post.',
         'Next: S, then click the ground in front of the cliff and the top of the cliff at its rim.'],
  stairs:['A live stair flight climbing the cliff beside the yard, with blue arrows.',
          'The second click makes the flight: from the ground to the rim, with its Width and Guide End arrows.',
          'Bake and Join welds its foot to the ground and its top to the rim.'],
  finished:['The finished level: walled yard, fence and stair flight in one mesh.',
            '429 faces. Check Level Mesh finds nothing to fix.',
            'The three live guides are kept, hidden: edit one and Bake and Join again to replace its bake while the mesh is as it left it.']
 },[['start','1 · The level, selected'],['battlement','2 · Live castle wall'],['fence','3 · Wall and fence welded'],['stairs','4 · Live stair flight'],['finished','5 · Finished']],
 'Renders of the actual checkpoint meshes. Blue: drag arrows on the live piece.');
})();
