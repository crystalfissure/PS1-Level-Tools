"use strict";
// Small teaching diagrams; the linked .blend checkpoints contain the real geometry.
window.PS1_MORE_LABS['seat-on-wall'] = {
  defaults:{stage:'before'},
  controls(s,h){return h.select('stage','Contact',[['before','Open underside edge'],['after','Seated on the wall']],s.stage)
    +'<p class="control-help">This is a front-view teaching sketch. The prepared mesh shows the actual cuts and welded vertices.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    let g=text(40,45,s.stage==='before'?'Before: the edge ends on a wall face':'After: the edge is shared by the wall and piece');
    g+=poly([[90,265],[90,88],[490,88],[490,265]],'var(--rock)');
    if(s.stage==='after')g+=poly([[215,89],[365,89],[365,150],[215,150]],'var(--diagram)');
    g+=poly([[215,88],[365,88],[365,150],[215,150]],'none','selected');
    g+=line(215,150,365,150,'selected');
    g+=circle(215,150,5)+circle(365,150,5);
    g+=text(290,181,s.stage==='before'?'Open underside edge · one face beside it':'Shared edge · wall cut along it','','middle');
    g+=text(290,292,s.stage==='before'?'Wall panel behind the deck is still there':'Panel behind the deck is removed','minor','middle');
    return {graphic:svg(g,`Front-view sketch of a deck meeting a wall, ${s.stage==='before'?'with an open underside edge on a wall face':'after the edge is seated and the wall panel behind it is removed'}.`),
      status:s.stage==='before'?'The selected underside edge belongs to the deck but ends on the wall face. Seat on Wall needs both shapes in one editable mesh and only the open contact edge selected.':'Seat on Wall cuts the wall along the contact edge, welds it in and removes the enclosed wall panel. Inspect the real result in checkpoint 02.'};
  }
};

window.PS1_MORE_LABS['live-drop-cave'] = {
  defaults:{source:'faces',depth:4,transition:true},
  controls(s,h){return h.select('source','Opening starts from',[['faces','Selected ground faces'],['loop','Loop round an existing hole'],['cursor','Nothing selected · 3D cursor']],s.source)
    +h.range('depth','Illustrated depth',3,5,s.depth,1,' tiles')
    +h.check('transition','Transition strip',s.transition)
    +'<p class="control-help">The supplied start uses four selected ground faces. These controls illustrate the choice; they do not edit your Blender scene.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    const bottom=149+Number(s.depth)*24;
    let g=text(40,44,'Ground → rim → shaft → chamber');
    g+=poly([[45,102],[229,102],[229,122],[45,122]],'var(--grass)');
    g+=poly([[351,102],[535,102],[535,122],[351,122]],'var(--grass)');
    g+=poly([[215,102],[229,102],[245,132],[245,bottom],[215,bottom-4]],'var(--rock)');
    g+=poly([[351,102],[365,102],[365,bottom-4],[335,bottom],[335,132]],'var(--rock)');
    g+=poly([[215,bottom-4],[245,bottom],[245,bottom+18],[335,bottom+18],[335,bottom],[365,bottom-4]],'var(--rock-dark)');
    g+=line(229,101,351,101,'selected');
    if(s.transition){g+=line(229,101,245,132,'selected')+line(351,101,335,132,'selected');}
    else {g+=circle(229,101,5)+circle(351,101,5);}
    g+=text(290,91,s.source==='faces'?'Four ground faces opened':s.source==='loop'?'Existing hole outline kept':'Square opened at the cursor','','middle');
    g+=text(377,181,`${s.depth} tiles`,'minor');
    g+=text(290,307,'Schematic section · live settings stay editable','minor','middle');
    return {graphic:svg(g,`Schematic drop cave from ${s.source}, illustrated depth ${s.depth} tiles, transition ${s.transition?'on':'off'}.`),
      status:`${{faces:'The selected ground faces are removed first.',loop:'The selected boundary loop already surrounds a hole; it becomes the opening.',cursor:'With no mesh elements selected, Ground Opened cuts a square at the 3D cursor.'}[s.source]} ${s.transition?'Transition makes a strip from that outline to the regular hole.':'Transition off keeps the selected outline as the hole.'} Depth moves the chamber down while the ground opening stays in place.`};
  }
};

window.PS1_MORE_LABS['tidy-curve'] = {
  defaults:{stage:'before',heights:'auto'},
  controls(s,h){return h.select('stage','Route',[['before','Drawn · nine points'],['after','Tidied · five points']],s.stage)
    +h.select('heights','Illustrated Heights',[['auto','Auto · snap open route'],['keep','Keep · retain drawn heights']],s.heights)
    +'<p class="control-help">The prepared Blender file has the real polyline. Tidy Curve creates new Bézier points and keeps the original hidden.</p>';},
  draw(s,h){
    const {svg,text,line,circle}=h;
    const before=[[65,248],[117,238],[166,210],[221,222],[248,104],[276,214],[350,193],[436,166],[515,136]];
    const after=s.heights==='keep'?[[65,248],[176,213],[289,226],[400,168],[515,136]]
      :[[65,252],[176,220],[289,220],[400,168],[515,140]];
    const pts=s.stage==='before'?before:after;
    let g=text(40,45,s.stage==='before'?'Uneven spacing · one sharp sideways spike':'Even guide spacing · broad turn');
    for(let y=140;y<=260;y+=28)g+=line(40,y,540,y,'wire');
    for(let i=1;i<pts.length;i++)g+=line(...pts[i-1],...pts[i],'selected');
    pts.forEach(([x,y],i)=>g+=circle(x,y,i===4&&s.stage==='before'?7:5));
    g+=text(290,309,s.stage==='before'?'Nine drawn points · uneven heights':`Five Bézier points · Heights ${s.heights==='auto'?'Auto':'Keep'}`,'minor','middle');
    return {graphic:svg(g,`Schematic ${s.stage==='before'?'nine-point rough route with one spike':'five-point tidied route'}; Heights ${s.heights}.`),
      status:s.stage==='before'?'The route has more control points than it needs, uneven gaps and one abrupt sideways spike. The saved .blend starts with this real nine-point curve selected.':`Tidy Curve resamples the route at Point Spacing and removes the spike. ${s.heights==='auto'?'On an open route, Heights Auto snaps the new heights to Level Step.':'Heights Keep retains the drawn elevation instead of snapping it.'} Keep Original leaves an untidied copy hidden.`};
  }
};

window.PS1_MORE_LABS['live-stair-flight'] = {
  defaults:{steps:5,cheeks:true},
  controls(s,h){return h.range('steps','Illustrated steps',3,7,s.steps,1,' steps')+h.check('cheeks','Cheek walls',s.cheeks)
    +'<p class="control-help">The supplied Blender flight has five steps. This is a side-view teaching sketch, not a live edit of your scene.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h, n=Number(s.steps), rise=20, tread=46;
    let g=text(38,45,'A face places a separate live flight');
    g+=poly([[35,264],[110,264],[110,247],[35,247]],'var(--grass)');
    let pts=[[110,247]];
    for(let i=0;i<n;i++)pts.push([110+i*tread,247-i*rise],[110+(i+1)*tread,247-i*rise],[110+(i+1)*tread,247-(i+1)*rise]);
    for(let i=1;i<pts.length;i++)g+=line(...pts[i-1],...pts[i],'selected');
    if(s.cheeks)g+=poly([[110,247],...pts.slice(1),[110+n*tread,268],[110,268]],'var(--rock)');
    g+=text(45,295,'Selected face','','start')+text(375,295,`${n} steps · guide still editable`,'minor','middle');
    return {graphic:svg(g,`Side-view sketch of a live stair flight with ${n} steps and cheek walls ${s.cheeks?'on':'off'}.`),
      status:`At the chosen 0.375-tile rise and 0.5-tile tread, ${n} steps climb ${(n*.375).toFixed(3)} tiles over ${(n*.5).toFixed(1)} tiles. ${s.cheeks?'Cheek walls fill the sides.':'The sides remain open.'} The landing is a separate mesh.`};
  }
};

window.PS1_MORE_LABS['live-battlement'] = {
  defaults:{height:2,merlon:1},
  controls(s,h){return h.range('height','Wall height',1,3,s.height,.5,' tiles')
    +h.select('merlon','Merlon length',[['1','1 tile'],['2','2 tiles']],String(s.merlon))
    +'<p class="control-help">The real checkpoint has a six-tile wall and a half-tile merlon height.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h, y=260-Number(s.height)*40, width=Number(s.merlon)*55;
    let g=text(38,45,'Raised merlons · lower crenels');
    g+=poly([[58,260],[510,260],[510,275],[58,275]],'var(--grass)');
    g+=poly([[110,y],[440,y],[440,260],[110,260]],'var(--rock)');
    let x=110;while(x<440){const end=Math.min(x+width,440);g+=poly([[x,y-25],[end,y-25],[end,y],[x,y]],'var(--rock-dark)');x=end+55;}
    g+=line(110,260,440,260,'selected');
    g+=text(275,305,`${s.height} tiles high · ${s.merlon}-tile merlons`,'minor','middle');
    return {graphic:svg(g,`Elevation of a ${s.height}-tile battlement with ${s.merlon}-tile merlons.`),
      status:`Wall Height is ${s.height} tiles. The raised merlons are ${s.merlon} ${Number(s.merlon)===1?'tile':'tiles'} long; crenels are the lower gaps. Tab moves or extends the live guide.`};
  }
};

window.PS1_MORE_LABS['arch-arcade'] = {
  defaults:{piece:'doorway'},
  controls(s,h){return h.select('piece','Piece',[['doorway','Doorway · its defaults'],['horseshoe','Doorway · Horseshoe 30'],
      ['arcade','Arcade (4 arches)'],['five','Arcade · 5 arches, Width 3']],s.piece)
    +'<p class="control-help">A teaching model measured from the checkpoints: the Doorway seen from the front, the arcade unrolled along its guide. It does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    const arc=(cx,z0,half,rise,from,to,n=24)=>Array.from({length:n+1},(_,i)=>{const t=from+(to-from)*i/n;return [cx+half*Math.cos(t),z0+rise*Math.sin(t)];});
    let g='';
    if(s.piece==='doorway'||s.piece==='horseshoe'){
      // front elevation: world X -3.25..3.25 tiles -> 160..420, Z 0..4.75 -> 262..72 (40 px a tile)
      const X=x=>290+x*40, Z=z=>262-z*40, P=([x,z])=>[X(x),Z(z)];
      const curl=s.piece==='horseshoe'?Math.asin(1.2/2.5):0, foot=2.5*Math.cos(curl);
      const inner=[[foot,0],...(curl?[[foot,0.3]]:[]),...arc(0,1.5,2.5,2.5,-curl,Math.PI+curl),...(curl?[[-foot,0.3]]:[]),[-foot,0]];
      g+=text(38,40,'Front · world X → · Z ↑');
      g+=poly([[60,262],[520,262],[520,274],[60,274]],'var(--grass)');
      g+=poly([[-3.25,0],[-3.25,4.75],[3.25,4.75],[3.25,0],...inner].map(P),'var(--rock)');
      g+=line(X(-3.25),Z(4.75),X(3.25),Z(4.75),'selected')+circle(X(-3.25),Z(4.75))+circle(X(3.25),Z(4.75));
      g+=text(X(0),Z(4.75)-12,'guide · the top of the gate, 4.75 up','minor','middle');
      g+=text(X(0),Z(0.45),curl?'about 4.4 tiles at the floor':'5-tile opening','minor','middle');
      g+=text(X(0),Z(3.2),curl?'arch carried on below 1.5':'4 tiles tall inside','minor','middle');
      g+=text(X(-3.25)-8,Z(0.75),'leg 0.75','minor','end')+text(X(-3.25)-8,Z(4.4),'crown 0.75','minor','end');
      if(curl)g+=circle(X(foot),Z(0.3),4)+circle(X(-foot),Z(0.3),4)
        +text(290,296,'feet 0.3 up: a fifth of the 1.5-tile Pier Height','minor','middle');
      const status=curl?'Horseshoe (degrees) 30 carries the arch on below its springing line, 1.5 tiles up, curling in to feet 0.3 tiles up: a fifth of the Pier Height, so it stops at about 29 degrees. The legs widen below the curl; 76 faces.'
        :'The Doorway: Arch Count 1, Deck off, legs 1.5 tall and 0.75 wide (Pier Fraction 0.23 of the 6.5-tile guide), a round arch rising 2.5 and a 0.75 crown. Its guide is the top of the gate, 4.75 tiles up; 60 faces.';
      return {graphic:svg(g,`Front elevation of the Arch Doorway${curl?' with a horseshoe arch curling in to feet 0.3 tiles up':' with a round arch over a 5-tile opening'}; its guide runs along the top.`),status};
    }
    // the arcade unrolled along its guide: 30 px a tile, Z 0..4.95 -> 262..113.5
    const five=s.piece==='five', n=five?5:4, L=five?15.1:15.5, span=L/n, half=(1-0.18)/2*span;
    const X=x=>290+(x-L/2)*30, Z=z=>262-z*30, P=([x,z])=>[X(x),Z(z)];
    const pts=[[0,0],[0,4.7],[L,4.7],[L,0]];
    for(let i=n-1;i>=0;i--){const c=(i+0.5)*span;pts.push([c+half,0],...arc(c,2.5,half,1.8,0,Math.PI,12),[c-half,0]);}
    g+=text(38,40,'Unrolled along the guide · its length →');
    g+=poly([[40,262],[540,262],[540,274],[40,274]],'var(--grass)');
    g+=poly(pts.map(P),'var(--rock)');
    g+=poly([[0,4.7],[L,4.7],[L,4.95],[0,4.95]].map(P),'var(--yellow-soft)');
    g+=line(X(0),Z(4.95),X(L),Z(4.95),'selected')+circle(X(0),Z(4.95))+circle(X(L),Z(4.95));
    g+=text(X(0),Z(4.95)-12,'guide · the deck’s top, 4.95 up','minor');
    g+=text(X(span/2),Z(1.2),'piers 2.5','minor','middle')+text(X(span*1.5),Z(1.2),'arch 1.8','minor','middle');
    g+=text(290,298,`${n} arches in equal spans of ${h.fmt(span)} tiles · deck ${five?3:2} wide · ${five?562:344} faces`,'minor','middle');
    const status=five?'Arch Count 5 and Width (tiles) 3, with the last guide point moved two tiles toward −Y: five shorter arches share the guide equally and the deck is 3 wide, with more quads across. The top stays on the guide; 562 faces, and it bakes clean.'
      :'Arcade (4 arches): piers 2.5, arches rising 1.8, a 0.4 crown and a 0.25 deck 2 tiles wide, along a guide of four points curving gently for about 15 tiles. The guide is the deck’s top; 344 faces.';
    return {graphic:svg(g,`An arcade of ${n} arches unrolled along its guide, the deck on top and the guide along the deck’s top.`),status};
  }
};

window.PS1_MORE_LABS['inset-by-tiles'] = {
  defaults:{depth:'sink',individual:false},
  controls(s,h){return h.select('depth','Depth',[['sink','−0.5 tile · basin'],['raise','+0.5 tile · plinth']],s.depth)
    +h.check('individual','Each Face',s.individual)
    +'<p class="control-help">The supplied checkpoint has one shared inset with Depth −0.5 tile and Each Face off.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h, lower=s.depth==='sink', innerY=lower?230:130;
    let g=text(38,45,'Half-tile rim around four selected faces');
    g+=poly([[42,180],[170,180],[205,innerY],[375,innerY],[410,180],[538,180],[538,200],[410,200],[375,innerY+20],[205,innerY+20],[170,200],[42,200]],'var(--grass)');
    g+=line(170,180,205,innerY,'selected')+line(375,innerY,410,180,'selected');
    if(s.individual){for(const x of [245,290,335])g+=line(x,innerY,x,innerY+20,'selected');}
    g+=text(290,305,`${lower?'Recessed basin':'Raised plinth'} · ${s.individual?'four separate insets':'one shared rim'}`,'minor','middle');
    return {graphic:svg(g,`Section sketch of a ${lower?'lowered basin':'raised plinth'} with ${s.individual?'individual face insets':'one region inset'}.`),
      status:`Depth ${lower?'−0.5 sinks':'+0.5 raises'} the inner faces. ${s.individual?'Each Face on gives every selected face its own rim.':'Each Face off gives the four adjacent faces one perimeter rim.'} The mesh remains editable.`};
  }
};

window.PS1_MORE_LABS['live-revolve-profile'] = {
  defaults:{radius:.265,sides:4},
  controls(s,h){return h.range('radius','Illustrated shaft radius',.265,.5,s.radius,.025,' tiles')
    +h.select('sides','Sides',[['4','Four · square pillar'],['8','Eight · rounder pillar']],String(s.sides))
    +'<p class="control-help">The real profile has eight X/Z points. Move its two shaft points in Blender to change this radius.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h, r=Number(s.radius), x=150+r*95, mirror=430-r*95;
    let g=text(38,45,'X = ring radius · Z = height');
    g+=line(290,74,290,260,'wire');
    g+=poly([[115,258],[465,258],[465,275],[115,275]],'var(--grass)');
    g+=poly([[150,256],[430,256],[430,219],[mirror,210],[mirror,110],[416,88],[445,76],
             [135,76],[164,88],[x,110],[x,210],[150,219]],'var(--rock)');
    g+=line(x,110,x,210,'selected')+line(mirror,110,mirror,210,'selected');
    g+=circle(x,110,5)+circle(x,210,5)+circle(mirror,110,5)+circle(mirror,210,5);
    g+=text(290,309,`${s.sides} sides · shaft radius ${Number(s.radius).toFixed(3)} tiles`,'minor','middle');
    return {graphic:svg(g,`Profile sketch of a ${s.sides}-sided pillar with a ${s.radius}-tile shaft radius.`),
      status:`Moving the two shaft profile points in X changes their ring radius to ${Number(s.radius).toFixed(3)} tiles. Sides ${s.sides} changes the facets around the axis; the profile still has eight points.`};
  }
};

window.PS1_MORE_LABS['bend-cuts'] = {
  defaults:{cuts:5,bent:false},
  controls(s,h){return h.range('cuts','Interior cuts',1,8,s.cuts,1,' cuts')+h.check('bent','Show the later Bend',s.bent)
    +'<p class="control-help">Add Bend Cuts itself leaves the beam straight. The supplied third checkpoint adds a separate Simple Deform.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h, n=Number(s.cuts);
    let g=text(38,45,'More rings give the deform points to move');
    if(s.bent){
      const p=[[70,163],[135,191],[200,214],[265,226],[330,223],[395,207],[460,180],[520,146]];
      g+=poly([...p,p[p.length-1].map((v,i)=>i?v+53:v),...p.slice(0,-1).reverse().map(([x,y])=>[x,y+53])],'var(--rock)');
      for(let i=0;i<=n+1;i++){const k=Math.round(i*7/(n+1));g+=line(p[k][0],p[k][1],p[k][0],p[k][1]+53,'selected');}
    }else{
      g+=poly([[70,154],[520,154],[520,236],[70,236]],'var(--rock)');
      for(let i=0;i<=n+1;i++){const x=70+450*i/(n+1);g+=line(x,154,x,236,'selected');}
    }
    g+=text(290,307,`${n} interior cuts · ${n+2} stations · ${s.bent?'deformed':'same outer shape'}`,'minor','middle');
    return {graphic:svg(g,`Beam with ${n} interior cuts, ${s.bent?'with a later bend':'still straight'}.`),
      status:`${n} interior cuts make ${n+2} stations and ${n+1} spans along the beam. ${s.bent?'A later Simple Deform uses those rings to curve the beam.':'Add Bend Cuts alone changes only the topology; the outer beam remains straight.'}`};
  }
};

window.PS1_MORE_LABS['subdivide-edges-by-tiles'] = {
  defaults:{part:1},
  controls(s,h){return h.select('part','Part Length',[['1','1 tile'],['2','2 tiles'],['3','3 tiles']],String(s.part))
    +'<p class="control-help">The Blender checkpoint selects a six-tile boundary edge of one broad face.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h, count=6/Number(s.part);
    let g=text(38,45,'One selected edge becomes several parts');
    g+=poly([[60,140],[520,140],[520,250],[60,250]],'var(--rock)');
    g+=line(60,250,520,250,'selected');
    for(let i=0;i<=count;i++){const x=60+460*i/count;g+=circle(x,250,6);if(i>0&&i<count)g+=line(x,250,i<count/2?60:520,140,'wire');}
    g+=text(290,309,`${count} selected ${s.part}-tile parts · adjoining face re-split`,'minor','middle');
    return {graphic:svg(g,`Six-tile edge split into ${count} parts of ${s.part} tiles, with the adjoining face re-split.`),
      status:`A six-tile edge at Part Length ${s.part} ${Number(s.part)===1?'tile':'tiles'} becomes ${count} selected parts. The adjoining face is re-split into triangles or quads, with no n-gon left behind.`};
  }
};

window.PS1_MORE_LABS['set-faces-default-tile'] = {
  defaults:{choice:'whole'},
  controls(s,h){return h.select('choice','Show UV choice',[['whole','Whole atlas on each face'],['default','Default Tile on selected faces'],['roles','Role Tiles on selected faces']],s.choice)
    +'<p class="control-help">The middle two faces are selected in the supplied Blender file; the outer faces stay untouched in Edit Mode.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h, fills=['var(--purple)','var(--orange)','var(--yellow)','var(--grass)'];
    let g=text(38,45,'Four faces · two middle faces selected');
    for(let face=0;face<4;face++){
      const x0=50+face*120;
      if(s.choice==='whole'||face===0||face===3){
        for(let row=0;row<4;row++)for(let col=0;col<4;col++){
          const x=x0+col*29,y=118+row*29;
          g+=poly([[x,y],[x+28,y],[x+28,y+28],[x,y+28]],fills[(row+col)%4]);
        }
      }else{
        const fill=s.choice==='roles'&&face===2?'var(--purple)':'var(--yellow)';
        g+=poly([[x0,118],[x0+115,118],[x0+115,233],[x0,233]],fill);
      }
      g+=poly([[x0,118],[x0+115,118],[x0+115,233],[x0,233]],'none',face===1||face===2?'selected':'wire');
    }
    g+=text(290,307,s.choice==='whole'?'Each face shows all 16 cells':s.choice==='default'?'Both selected faces use row 2, column 3':'Paving and Rock use different Role Tiles','minor','middle');
    return {graphic:svg(g,`Four-face atlas sketch: ${s.choice} mapping on the two selected middle faces.`),
      status:s.choice==='whole'?'Before: every face shows the whole 4 × 4 teaching atlas.':s.choice==='default'?'Default Tile fits the selected two faces to the same row 2, column 3 cell; the outer faces stay unchanged.':'Role Tiles use the selected faces’ own Paving and Rock cells; the outer faces stay unchanged.'};
  }
};

window.PS1_MORE_LABS['raw-obj-round-trip'] = {
  defaults:{stage:'units'},
  controls(s,h){return h.select('stage','Stage',[['units','Ledge plot · Level Units'],['zup','Export Raw OBJ · Axes Z-up'],['yup','Export Raw OBJ · Axes Y-up'],
      ['steps','Import Generator OBJ · generator-steps.obj'],['back','Import Generator OBJ · your export, Z-up']],s.stage)
    +'<p class="control-help">A side section of the supplied level beside the lines of each file, taken from the practice files. It does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    // side section: world Y 0..5 tiles -> x 48..288 (48 px a tile), Z 0..1 tile -> y 215..145
    const X=y=>48+y*48, Z=z=>215-z*70;
    let g=text(38,40,'Side section · World Y → · Z ↑');
    const surface=[[X(1),Z(0)],[X(3),Z(0)],[X(3),Z(1)],[X(4),Z(1)]];
    g+=poly([...surface,[X(4),Z(-0.4)],[X(1),Z(-0.4)]],'var(--rock)');
    g+=poly([[X(1),Z(0)],[X(3),Z(0)],[X(3),Z(0)+5],[X(1),Z(0)+5]],'var(--grass)')+poly([[X(3),Z(1)],[X(4),Z(1)],[X(4),Z(1)+5],[X(3),Z(1)+5]],'var(--grass)');
    const steps=[[X(2),Z(0)],[X(2),Z(0.5)],[X(2.5),Z(0.5)],[X(2.5),Z(1)],[X(3),Z(1)],[X(3),Z(0)]];
    if(s.stage==='steps'||s.stage==='back')g+=poly(steps,'var(--yellow-soft)')+(s.stage==='steps'?poly(steps,'none','selected'):'');
    if(s.stage==='back')for(let i=1;i<surface.length;i++)g+=line(...surface[i-1],...surface[i],'selected');
    g+=circle(X(1),Z(0),4)+text(X(1)+4,Z(0)+37,'Ledge plot’s origin: Y 1 tile','minor');
    g+=circle(X(0),Z(0),4)+line(X(0),Z(0),X(0),Z(0)+46,'wire')
      +text(X(0)+4,Z(0)+57,s.stage==='back'?'world origin: Ledge plot.001’s origin':'world origin','minor');
    g+=line(X(1),296,X(2),296,'selected')+text(X(2)+8,300,'1 tile = 2.048 scene units = 2048 raw','minor');
    if(s.stage==='zup'||s.stage==='yup'){
      g+=circle(X(1),Z(0),5)+circle(X(4),Z(1),5);
      g+=text(X(1)-6,Z(0)-10,'first v','minor','end')+text(X(4),Z(1)-12,'ledge back corner','minor','middle');
    }
    const lines={
      units:['Level Units · Spyro 1 Source','Tile 2.048 · Lattice 0.016','Raw per Unit 1000','','scene units × 1000 = raw units','a lattice step is 16 raw'],
      zup:['# tile=2048  quantum=16  axes=Z-up','o Ledge plot','v 4096 2048 0','…','v 4096 8192 2048','f 1 2 6 5 …','no vt, usemtl or colours'],
      yup:['# …  axes=Y-up (x z -y)','o Ledge plot','v 4096 0 -2048','…','v 4096 2048 -8192','f 1 2 6 5 …','the height is the 2nd number'],
      steps:['generator-steps.obj · File Axes Y-up','v 6144 0 -4096 0.3 0.3 0.3','…','v 8192 2048 -6144 0.5 0.5 0.5','→ Generator steps, Scale 0.001','Tint 0.3 at the foot to 0.5','preview material · no UV map'],
      back:['ledge-plot.obj · File Axes Z-up','→ Ledge plot.001, Scale 0.001','exactly on Ledge plot','no surface roles','no UV map, no Tint','“0 with Tint”']}[s.stage];
    g+=text(318,64,s.stage==='units'?'In Blender':s.stage==='zup'?'In ledge-plot.obj':s.stage==='yup'?'In ledge-plot-yup.obj':'Into Blender');
    // the file's own lines in the main type, what they mean in the small one
    lines.forEach((t,i)=>{if(t)g+=text(318,92+i*24,t,/^[vof] /.test(t)?'':'minor');});
    const status={units:'At Spyro 1 Source a tile is 2.048 scene units. Export Raw OBJ multiplies world positions by Raw per Unit (1000), so the same tile is 2048 raw units in the file.',
      zup:'Axes Z-up writes x y z as in Blender, in world positions: the floor’s first corner, 2 tiles along X and 1 along Y, is v 4096 2048 0. Only positions and faces are written.',
      yup:'Axes Y-up (generate_level.py) writes each position as x z −y: the same corner is v 4096 0 -2048, and the ledge’s back corner v 4096 2048 -8192.',
      steps:'Import Generator OBJ, File Axes Y-up: the steps stand upright against the wall, the top tread level with the ledge. The object’s Scale 0.001 brings 2048 raw units to one tile; the colours become Tint.',
      back:'Your Z-up export comes back with File Axes Z-up exactly on the level, its origin at the world origin: the shape and its place, without roles, UVs or Tint.'}[s.stage];
    return {graphic:svg(g,`Side section of the Ledge plot level and the lines of ${s.stage==='units'?'its Level Units':s.stage==='back'?'its own export, imported back':s.stage==='steps'?'the generator OBJ':'the exported OBJ'}.`),status};
  }
};

window.PS1_MORE_LABS['bake-live-curve'] = {
  defaults:{stage:'live'},
  controls(s,h){return h.select('stage','Editing stage',[['live','Live curve guide'],['mesh','Editable mesh + hidden source']],s.stage)
    +'<p class="control-help">The saved Blender files contain the real generated wall and its baked mesh. The browser choice only illustrates the change in editing target.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    const top=[[65,151],[155,138],[245,156],[335,157],[425,178],[515,211]];
    const bottom=top.map(([x,y])=>[x,y+72]);
    let g=text(38,45,s.stage==='live'?'One guide shapes a wall':'The same outline becomes mesh faces');
    g+=poly([...top,...bottom.reverse()],'var(--rock)');
    if(s.stage==='live'){
      for(let i=0;i<top.length-1;i++)g+=line(...top[i],...top[i+1],'selected');
      for(const [x,y] of [top[0],top[2],top[4],top[5]])g+=circle(x,y,6);
    }else{
      for(let i=1;i<top.length-1;i++)g+=line(top[i][0],top[i][1],top[i][0],top[i][1]+72,'wire');
      g+=line(65,185,515,247,'wire');
    }
    g+=text(290,309,s.stage==='live'?'Four source control points · live preview':'Editable faces · source guide hidden','minor','middle');
    return {graphic:svg(g,`Teaching diagram of the wall as ${s.stage==='live'?'a live curve with control points':'an editable mesh with a hidden source'}.`),
      status:s.stage==='live'?'Moving the guide reshapes the generated wall. There are no base mesh faces to select yet.':'The baked wall has real faces, UVs, surface roles and Tint. Hide Originals keeps the guide hidden; Edit Source Spline returns to it for another version.'};
  }
};

window.PS1_MORE_LABS['cap-openings-quad-grid'] = {
  defaults:{stage:'open'},
  controls(s,h){return h.select('stage','Top opening',[['open','Open top'],['capped','Quad grid cap']],s.stage)
    +'<p class="control-help">The saved result has sixteen top quads. Undersides Too stays off, so the bottom remains open.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h;
    let g=text(38,45,'Object Mode · one flat top loop');
    g+=poly([[105,95],[475,95],[475,270],[105,270]],'var(--rock)');
    g+=poly([[150,122],[430,122],[430,244],[150,244]],s.stage==='open'?'var(--diagram)':'var(--grass)','selected');
    if(s.stage==='capped'){
      for(let i=1;i<4;i++){const x=150+i*70,y=122+i*30.5;g+=line(x,122,x,244,'wire')+line(150,y,430,y,'wire');}
    }
    g+=text(290,310,s.stage==='open'?'Top hole · sixteen boundary edges':'Top cap · sixteen quads · bottom still open','minor','middle');
    return {graphic:svg(g,`Top-view sketch of a block with ${s.stage==='open'?'an open top':'a sixteen-quad top cap'}.`),
      status:s.stage==='open'?'The top and underside are open. Cap Openings finds the flat top loop in Object Mode.':'The top gains a quad grid, with no centre pole. Undersides Too off leaves the lower loop open.'};
  }
};

window.PS1_MORE_LABS['seam-cleanup'] = {
  defaults:{stage:'gap'},
  controls(s,h){return h.select('stage','Repair stage',[['gap','Gap + loose bits'],['weld','Seam welded'],['clean','Loose bits removed']],s.stage)
    +'<p class="control-help">Weld as You Edit acts on a later vertex move; PS1 Cleanup is a separate operation on the selected mesh.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h, gap=s.stage==='gap'?17:0;
    let g=text(38,45,s.stage==='gap'?'Move the selected right edge onto the left':'The two faces share one seam');
    g+=poly([[65,106],[290,106],[290,244],[65,244]],'var(--grass)');
    g+=poly([[290+gap,106],[515+gap,106],[515+gap,244],[290+gap,244]],'var(--rock)');
    g+=line(290+gap,106,290+gap,244,'selected');
    g+=circle(290+gap,106,6)+circle(290+gap,244,6);
    if(s.stage!=='clean')g+=line(450,276,535,276,'wire');
    g+=text(290,310,s.stage==='gap'?'0.1-tile gap · loose edge at right':s.stage==='weld'?'Shared seam · loose edge remains':'Shared seam · debris removed','minor','middle');
    return {graphic:svg(g,`Top-view sketch of a floor ${s.stage==='gap'?'with a gap and loose edge':s.stage==='weld'?'with a welded seam and loose edge':'after the seam is welded and loose edge removed'}.`),
      status:s.stage==='gap'?'The toggle alone changes settings. Move the selected vertices 0.1 tile left to make one shared edge.':s.stage==='weld'?'The faces now share an edge. Switch Weld as You Edit off to restore your settings; the detached edge still needs cleanup.':'PS1 Cleanup removes loose bits and a coincident isolated vertex. The two faces stay joined.'};
  }
};

window.PS1_MORE_LABS['plan-short-level'] = {
  defaults:{stage:'areas'},
  controls(s,h){return h.select('stage','Plan stage',[['areas','Three area guides'],['shaped','Shaped + fourth area'],['preview','Flat layout preview'],['built','Built courtyards']],s.stage)
    +'<p class="control-help">The pictures above and linked .blend files show the actual Planner output. This is a small route sketch.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    const more=s.stage!=='areas',made=s.stage==='built';
    let g=text(38,45,made?'Build makes meshes from the area guides':'Move and reshape guides before building');
    if(made)g+=poly([[46,140],[142,92],[326,77],[522,138],[534,249],[415,292],[151,290],[47,239]],'var(--diagram)');
    g+=poly([[70,170],[95,133],[163,127],[190,175],[159,238],[93,231]],'var(--grass)');
    g+=poly(more?[[235,105],[289,97],[308,130],[330,145],[306,211],[251,220],[224,181]]:
      [[235,119],[301,119],[329,155],[304,213],[236,213],[211,160]],'var(--rock)');
    if(more)g+=poly([[356,155],[391,147],[409,175],[389,217],[354,211]],'var(--yellow)');
    g+=poly([[426,150],[477,147],[507,181],[488,229],[435,224],[417,187]],'var(--purple)');
    g+=line(129,184,267,163,'selected')+line(267,163,461,184,'selected');
    for(const [x,y] of [[129,184],[267,163],[461,184]])g+=circle(x,y,5);
    g+=text(290,319,s.stage==='areas'?'Three places along Plan_Route':s.stage==='shaped'?'Four active areas; old shape hidden':s.stage==='preview'?'Preview is a flat map, not a build':'Numbered Ground build and water surround','minor','middle');
    return {graphic:svg(g,`Schematic ${s.stage} stage of a short Level Plan.`),
      status:{areas:'Start Level Plan makes three editable area curves and a route at the cursor.',
        shaped:'Choose Area Shape changes the Plateau; Add Area adds a Breather. The hidden old outline is not an active area.',
        preview:'Preview Layout paints a flat map without making a numbered build.',
        built:'Build New Version uses the four active guides to make Ground and a water surround. Read the connection notes.'}[s.stage]};
  }
};

window.PS1_MORE_LABS['trace-plan-from-level'] = {
  defaults:{stage:'source'},
  controls(s,h){return h.select('stage','Trace stage',[['source','Existing floor mesh'],['areas','Traced areas + route'],['built','New plan build']],s.stage)
    +'<p class="control-help">Trace finds broad upward-facing floor patches; the new build is a reconstruction from their outlines.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h;
    const levels=[0,2,1],fills=['var(--grass)','var(--rock)','var(--purple)'];
    let g=text(38,45,s.stage==='source'?'One mesh · three separate floor patches':s.stage==='areas'?'Three area curves · west-to-east route':'A new level built from traced guides');
    if(s.stage==='built')g+=poly([[33,121],[167,75],[396,73],[542,129],[548,269],[409,309],[161,301],[45,251]],'var(--diagram)');
    for(let i=0;i<3;i++){
      const x=60+i*178,y=145-levels[i]*17;
      g+=poly([[x,y],[x+130,y],[x+130,y+100],[x,y+100]],fills[i]);
      g+=text(x+65,y+57,`${levels[i]} ${levels[i]===1?'tile':'tiles'}`,'minor','middle');
    }
    if(s.stage!=='source')g+=line(125,195,303,161,'selected')+line(303,161,481,178,'selected');
    g+=text(290,315,s.stage==='source'?'Floor heights: 0 → 2 → 1 tiles':s.stage==='areas'?'Route order: west → middle → east':'Build from plan ≠ exact source topology','minor','middle');
    return {graphic:svg(g,`Schematic ${s.stage} stage of tracing three floor places at heights zero, two and one tiles.`),
      status:s.stage==='source'?'One selected mesh has three broad floor patches, each 36 square tiles.':s.stage==='areas'?'Trace Plan from Level makes three closed area curves and a west-to-east route. It hides the source only when you choose that option.':'Build New Version creates new ground and joins from the traced plan; it does not reproduce every source face.'};
  }
};

window.PS1_MORE_LABS['live-room'] = {
  defaults:{sides:5,per:1},
  controls(s,h){return h.range('sides','Sides',3,12,s.sides,1,'')
    +h.select('per','Columns Per Side',[['1','1 · fewest faces'],['2','2'],['3','3']],String(s.per))
    +'<p class="control-help">A plan view of the walls and floor. The checkpoints hold the real room: 5 sides, 1 and then 2 columns per side.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h, n=Number(s.sides), per=Number(s.per), cx=290, cy=165, r=110;
    const a0=Math.PI/2-Math.PI/n;   // side 0 flat along the bottom, toward the viewer, like the add-on's plan
    const corner=k=>[cx+r*Math.cos(a0+2*Math.PI*k/n), cy+r*Math.sin(a0+2*Math.PI*k/n)];
    const pts=[];
    for(let k=0;k<n;k++){const a=corner(k),b=corner(k+1);for(let j=0;j<per;j++){const t=j/per;pts.push([a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t]);}}
    const N=pts.length;
    let g=text(38,40,`Plan from above · ${n} sides × ${per} = ${N} wall columns`);
    g+=poly(pts,'var(--grass)');
    // the floor: a ring halfway in when there are two or more columns a side, then a fan to the centre
    const rings=per>1?1:0, inner=pts.map(([x,y])=>[cx+(x-cx)*.5,cy+(y-cy)*.5]);
    if(rings){for(let i=0;i<N;i++){g+=line(...pts[i],...inner[i],'wire');g+=line(...inner[i],...inner[(i+1)%N],'wire');}}
    const fan=rings?inner:pts;
    for(const p of fan)g+=line(...p,cx,cy,'wire');
    // the doorway takes the front side's middle column: no wall drawn there
    const door=Math.floor(per/2);
    for(let i=0;i<N;i++)if(i!==door)g+=line(...pts[i],...pts[(i+1)%N],'selected');
    for(const p of pts)g+=circle(p[0],p[1],3.5);
    const d0=pts[door],d1=pts[(door+1)%N];
    g+=text((d0[0]+d1[0])/2,(d0[1]+d1[1])/2+20,'doorway','minor','middle');
    g+=text(290,312,`${N} wall columns · floor ${rings?N+' quads + '+N+' triangles':N+' triangles'}`,'minor','middle');
    return {graphic:svg(g,`Plan of a ${n}-sided room with ${per} wall column${per>1?'s':''} per side and its floor triangles.`),
      status:`${n} sides at ${per} column${per>1?'s':''} each: ${N} wall columns. The floor is ${rings?'one ring of quads round a fan of '+N+' triangles':'a fan of '+N+' triangles'}; a flat ceiling is the same fill turned over. Columns Per Side 0 fits columns by Column Width instead.`};
  }
};

window.PS1_MORE_LABS['fence-on-faces'] = {
  defaults:{selection:'row'},
  controls(s,h){return h.select('selection','Selected floor faces',[["row","One-face-wide row"],["yard","Four-by-four yard"]],s.selection)
    +'<p class="control-help">Run: Automatic reads the shape of the selected faces. The pictures and .blend files show the real fence output.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    let g=text(38,43,s.selection==='row'?'One open fence down the row':'One closed fence round the outline');
    if(s.selection==='row'){
      g+=poly([[78,131],[502,131],[502,219],[78,219]],'var(--grass)');
      for(let i=1;i<4;i++)g+=line(78+i*106,131,78+i*106,219,'wire');
      g+=line(80,175,500,175,'selected');
      for(const x of [80,290,500])g+=circle(x,175,6);
      g+=text(290,259,'Four faces · one row · open guide','minor','middle');
    }else{
      g+=poly([[130,74],[450,74],[450,285],[130,285]],'var(--grass)');
      for(let i=1;i<4;i++){g+=line(130+i*80,74,130+i*80,285,'wire');g+=line(130,74+i*52.75,450,74+i*52.75,'wire');}
      for(const [a,b,c,d] of [[150,94,430,94],[430,94,430,265],[430,265,150,265],[150,265,150,94]])g+=line(a,b,c,d,'selected');
      for(const p of [[150,94],[430,94],[430,265],[150,265]])g+=circle(...p,6);
      g+=text(290,311,'Sixteen faces · broad patch · closed guide','minor','middle');
    }
    return {graphic:svg(g,`Top-view teaching plan: ${s.selection==='row'?'a one-face-wide row gets an open fence down its middle':'a four-by-four yard gets a closed fence just inside its outline'}.`),
      status:s.selection==='row'?'Automatic makes one open guide with posts along the middle of the four-face row. The floor faces stay in place.':'Automatic makes one closed guide just inside the sixteen-face yard outline. Tab edits the guide; the original floor stays separate until Bake and Join.'};
  }
};

window.PS1_MORE_LABS['live-setpiece-tour'] = {
  defaults:{piece:'jetty'},
  controls(s,h){return h.select('piece','Piece to read',[["jetty","Jetty · path"],["fountain","Fountain · profile"],["peak","Peak · profile + source route"]],s.piece)
    +'<p class="control-help">These are guide diagrams. The lesson figures and downloads contain the actual Blender pieces.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    let g=text(38,43,{jetty:'A path sets the deck route',fountain:'One X/Z profile makes the basin and bowl',peak:'A source route places separate peak profiles'}[s.piece]);
    if(s.piece==='jetty'){
      g+=poly([[40,186],[220,186],[220,278],[40,278]],'var(--grass)');
      g+=poly([[220,186],[540,186],[540,278],[220,278]],'var(--water)');
      g+=poly([[130,204],[218,143],[485,143],[485,177],[218,177]],'var(--rock)');
      for(const x of [250,370,480])g+=line(x,177,x,244,'selected');
      g+=line(130,204,218,159,'selected')+line(218,159,485,159,'selected');
      for(const p of [[130,204],[218,159],[485,159]])g+=circle(...p,5);
      g+=text(290,309,'Tab edits the path · Piles Every changes the supports','minor','middle');
    }else if(s.piece==='fountain'){
      g+=poly([[100,268],[100,182],[185,182],[185,230],[230,230],[230,154],[270,154],[310,154],[310,230],[355,230],[355,182],[440,182],[440,268]],'var(--rock)');
      g+=line(100,182,185,182,'selected')+line(185,230,230,230,'selected')+line(230,154,310,154,'selected')+line(355,182,440,182,'selected');
      g+=text(290,308,'X = ring radius · Z = height · water uses surface roles','minor','middle');
    }else{
      g+=line(55,268,525,268,'selected');
      for(const [x,r,hgt] of [[128,68,150],[290,80,174],[446,57,125]]){
        g+=poly([[x-r,268],[x-r,200],[x-r*.54,268-hgt],[x+r*.54,268-hgt],[x+r,200],[x+r,268]],'var(--rock)');
        g+=circle(x,268,5);
      }
      g+=text(290,310,'Source route places peaks · Tab on one edits its own rings','minor','middle');
    }
    return {graphic:svg(g,`Teaching diagram of ${s.piece==='jetty'?'a jetty path, deck and piles':s.piece==='fountain'?'a fountain profile with basin, pillar and bowl':'three separate peaks placed along one source route'}.`),
      status:{jetty:'Jetty is a Live Bridge. Its three-point path controls the ramp and deck; the Piles controls stay live.',fountain:'Fountain is a Live Revolve Profile. Its X/Z points form rings around the axis; Pool Role and Centre Role identify the water surfaces.',peak:'The selected source curve places peaks. Each Peak is an independent Live Revolve Profile with its own Rock controls.'}[s.piece]};
  }
};

window.PS1_MORE_LABS['stone-cluster'] = {
  defaults:{run:'artisans'},
  controls(s,h){return h.select('run','Settings',[['artisans','Artisans · defaults'],['wide','Artisans · Spread 2'],['tight','Artisans · Spread 0.5'],
      ['row','Row · Stones 4'],['ring','Ring · Stones 6'],['scatter0','Scatter · Seed 0'],['scatter1','Scatter · Seed 1'],
      ['scatter1w','Scatter · Seed 1, Spread 2'],['shape','Artisans · Rhythm 1, 0.5 · Sides 8 · Course 0.5']],s.run)
    +'<p class="control-help">A teaching model of what Stone Cluster builds round the 3D cursor, measured from the replay: the plan on the left, each stone’s height on the right. It does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    // stones are [x, y, height, first corner in degrees], tiles from the cursor
    const A=[[-0.98,0.36],[0.32,1.12],[1.33,0],[0.02,-0.72]], R=[1,0.625,0.375,1.25];
    const near=Math.min(...A.flatMap((a,i)=>A.slice(i+1).map(b=>Math.hypot(a[0]-b[0],a[1]-b[1]))));
    const artisans=spread=>{const k=Math.max(spread,1.3/near);return A.map(([x,y],i)=>[x*k,y*k,R[i],30]);};
    const ring=n=>Array.from({length:n},(_,k)=>{const r=2.2/(2*Math.sin(Math.PI/n)),t=2*Math.PI*k/n;return [r*Math.cos(t),r*Math.sin(t),R[k%4],30];});
    // Scatter uses Python's random numbers: these are the replay's stones
    const scatter={scatter0:[[0.583,-0.867,1,20.4],[-0.536,0.293,0.625,15.2],[0.961,0.707,0.375,55.2],[-0.676,-0.984,1.25,45.5]],
      scatter1:[[0.733,0.826,1,38.1],[0.051,-0.604,0.625,20.6],[-0.961,0.341,0.375,15.6]],
      scatter1w:[[1.223,1.375,1,37.8],[0.087,-1.005,0.625,20.6],[-1.34,0.036,0.375,15.7],[-0.073,0.284,1.25,45.2]]};
    const c={artisans:{st:artisans(1)},wide:{st:artisans(2)},tight:{st:artisans(0.5)},
      row:{st:[0,1,2,3].map(k=>[0,2.2*k,R[k],30])},ring:{st:ring(6)},
      scatter0:{st:scatter.scatter0,area:1.2},scatter1:{st:scatter.scatter1,area:1.2},scatter1w:{st:scatter.scatter1w,area:2},
      shape:{st:A.map(([x,y],i)=>[x,y,i%2?0.625:1.25,22.5]),sides:8,course:0.5}}[s.run];
    const sides=c.sides||6, course=c.course||1.5, k=22, X=150, Y=232;
    const px=x=>X+x*k, py=y=>Y-y*k;
    let g=text(38,38,'Plan · World X → · Y ↑')+text(330,38,'Heights · tiles');
    // the court's tile grid round the cursor (it stands on a tile corner)
    for(let x=-5;x<=5;x++)g+=line(px(x),py(-3),px(x),py(8),'wire');
    for(let y=-3;y<=8;y++)g+=line(px(-5),py(y),px(5),py(y),'wire');
    if(c.area)g+=poly(Array.from({length:36},(_,i)=>[px(c.area*Math.cos(i*Math.PI/18)),py(c.area*Math.sin(i*Math.PI/18))]),'none','selected');
    g+=line(X-8,Y,X+8,Y,'selected')+line(X,Y-8,X,Y+8,'selected')+circle(X,Y,3);      // the 3D cursor, under the stones
    c.st.forEach(([x,y,,a],i)=>{
      g+=poly(Array.from({length:sides},(_,j)=>{const t=(a+j*360/sides)*Math.PI/180;return [px(x+0.6*Math.cos(t)),py(y+0.6*Math.sin(t))];}),'var(--rock)');
      g+=text(px(x),py(y)+4,String(i+1),'minor','middle');
    });
    if(c.area)g+=text(px(0),py(-c.area)+16,`area ${c.area} tiles`,'minor','middle');
    // each stone side on: tapered by 0.17, split into rows no taller than Course Height
    const base=270, scale=120, w=26, gap=34, x0=346;
    c.st.forEach(([,,ht],i)=>{
      const x=x0+i*gap, top=base-ht*scale, inset=w*0.17/2;
      g+=poly([[x,base],[x+w,base],[x+w-inset,top],[x+inset,top]],'var(--rock)');
      const rows=Math.max(1,Math.ceil(ht/course-1e-6));
      for(let r=1;r<rows;r++){const y=base-ht*scale*r/rows, d=inset*r/rows;g+=line(x+d,y,x+w-d,y,'wire');}
      g+=poly([[x+inset,top],[x+w-inset,top],[x+w-inset,top+3],[x+inset,top+3]],'var(--yellow)');
      g+=text(x+w/2,top-6,String(ht),'minor','middle')+text(x+w/2,base+16,String(i+1),'minor','middle');
    });
    g+=line(x0-8,base,x0+6*gap,base,'selected');
    const faces=c.st.reduce((n,[,,ht])=>n+sides*Math.max(1,Math.ceil(ht/course-1e-6))+(sides===6?2:sides/2),0);
    const report=`Stone cluster: ${c.st.length} stones, ${faces} faces.`;
    const status={artisans:'The measured Artisans layout at Spread 1. Height 1.25 × the Height Rhythm 0.8, 0.5, 0.3, 1.0 gives 1, 0.625, 0.375 and 1.25 tiles; each stone is one row of six sides and two quads on top.',
      wide:'Spread 2: the same layout, every stone twice as far from the cursor.',
      tight:'Spread 0.5 is opened up to about 0.88: the closest centres are 1.3 tiles apart (two Stone Radii and a tenth of a tile), so no two stones touch.',
      row:'Row: the stones along +Y, centres 2.2 tiles apart: Spread 1 between neighbours plus two Stone Radii. The heights follow the rhythm.',
      ring:'Ring, Stones 6: each centre 2.2 tiles from the next and 2.2 tiles out. The rhythm repeats after the fourth stone.',
      scatter0:'Scatter, Seed 0: four stones within 1.2 tiles (two Stone Radii, more than Spread 1), none closer than 2.1 Stone Radii to another, each turned at random.',
      scatter1:'Scatter, Seed 1: only three fit in the same area, and the report says so.',
      scatter1w:'Scatter, Seed 1, Spread 2: all four fit within 2 tiles. The same Seed always gives this arrangement (04-scatter.blend).',
      shape:'Height Rhythm 1, 0.5 alternates 1.25 and 0.625 tiles; Course Height 0.5 makes 3 and 2 rows; each octagon has four quads round a centre point on top.'}[s.run];
    return {graphic:svg(g,`Plan of ${c.st.length} stones round the 3D cursor (${s.run.startsWith('scatter')?'Scatter':s.run==='row'?'Row':s.run==='ring'?'Ring':'Artisans'} layout), with each stone’s height beside it.`),
      status:report+' '+status};
  }
};

window.PS1_MORE_LABS['cut-at-tile-line'] = {
  defaults:{kind:'single'},
  controls(s,h){return h.select('kind','Cut',[['single','X = 0 tiles'],['repeat','Y every 0.5 tiles'],['both','X and Y = 0.25 tiles']],s.kind)
    +'<p class="control-help">A teaching model of the supplied two-by-two floor; it does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h, repeat=s.kind==='repeat';
    let g=text(38,45,'World X → · World Y ↑');
    g+=poly([[140,80],[440,80],[440,280],[140,280]],'var(--grass)');
    g+=line(290,80,290,280,'wire')+line(140,180,440,180,'wire');
    if(s.kind==='both'){
      g+=line(252.5,80,252.5,280,'selected')+line(140,255,440,255,'selected');
      g+=text(290,315,'X and Y = 0.25 · nine faces','minor','middle');
      return {graphic:svg(g,'Two perpendicular cuts crossing inside the lower left face.'),status:'The two cuts share a vertex at (0.25, 0.25) tiles. The floor has nine quads.'};
    }
    if(repeat){for(const y of [130,180,230])g+=line(140,y,440,y,'selected');}
    else g+=line(215,80,215,280,'selected');
    g+=text(290,315,repeat?'Y = 0.5, 1, 1.5 · eight faces':'X = 0 · six faces','minor','middle');
    return {graphic:svg(g,repeat?'Two-by-two floor with three horizontal Y lines.':'Two-by-two floor with one vertical X line.'),
      status:repeat?'Three interior world Y lines cross the selection; Y = 1 was already an edge.':'A constant world X line crosses two faces and leaves two selected cut edges.'};
  }
};

window.PS1_MORE_LABS['extend-ledge'] = {
  defaults:{kind:'two'},
  controls(s,h){return h.select('kind','Step',[['one','Extrude · defaults (1 tile)'],['two','Extrude · Distance 2, Rows 2'],
      ['wall','Wall from Edges · Down 2'],['faces','Two middle faces selected']],s.kind)
    +'<p class="control-help">A teaching model of the supplied four-by-three floor seen from the side and above; it does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h;
    // plan view: the floor is 4 tiles wide (x 100..420) and 3 deep (y 60..180); the strip grows down the page (-Y)
    let g=text(38,38,'Plan · World X → · World Y ↑');
    g+=poly([[100,60],[420,60],[420,180],[100,180]],'var(--grass)');
    for(const x of [180,260,340])g+=line(x,60,x,180,'wire');
    for(const y of [100,140])g+=line(100,y,420,y,'wire');
    const faces=s.kind==='faces', depth=s.kind==='one'?40:80, x0=faces?180:100, x1=faces?340:420;
    g+=poly([[x0,180],[x1,180],[x1,180+depth],[x0,180+depth]],'var(--accent-soft)');
    if(s.kind!=='one')g+=line(x0,220,x1,220,'wire');
    for(let x=x0+80;x<x1;x+=80)g+=line(x,180,x,180+depth,'wire');
    g+=line(x0,180+depth,x1,180+depth,'selected');
    if(s.kind==='wall')g+=text(260,300,'Cliff face 2 tiles down from the selected far edge','minor','middle');
    else g+=text(260,300,faces?'Grown off the two faces’ one straight open edge':(s.kind==='one'?'1 tile · one row':'2 tiles · two rows'),'minor','middle');
    const status={one:'The defaults: a strip 1 tile out in one row. Its far edge is selected.',
      two:'Eight new quads in two rows; the far edge at Y = −2 tiles is selected.',
      wall:'Wall from Edges, Down 2 tiles, drops a cliff face from that far edge in the same mesh.',
      faces:'Two middle faces stand in for their open edge; the whole front row would be refused, its open edge turning both side corners.'}[s.kind];
    return {graphic:svg(g,'Plan of a four by three tile floor with a strip grown from its front edge.'),status};
  }
};

window.PS1_MORE_LABS['live-from-edges'] = {
  defaults:{kind:'walk'},
  controls(s,h){return h.select('kind','Piece',[['walk','Cliff Walk · defaults'],['arcade','Arcade · same four edges'],
      ['stones','Stones · same four edges'],['corner','Cliff Walk · corner run']],s.kind)
    +'<p class="control-help">A teaching model of the supplied ledge: a side section (the cliff seen side on) for the three pieces, a plan for the corner run. It does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    let g='';
    if(s.kind==='corner'){
      // plan: X 0..6 tiles -> 200..320, Y 3..-9 tiles -> 40..280 (20 px a tile)
      g+=text(38,38,'Plan · World X → · World Y ↑');
      g+=poly([[200,100],[320,100],[320,280],[200,280]],'var(--yellow-soft)');
      g+=poly([[200,40],[320,40],[320,100],[200,100]],'var(--grass)');
      for(let x=220;x<320;x+=20)g+=line(x,40,x,100,'wire');
      for(const y of [60,80])g+=line(200,y,320,y,'wire');
      g+=poly([[240,100],[320,100],[320,260],[240,260]],'var(--rock)');
      g+=line(240,100,320,100,'selected')+line(320,100,320,60,'selected');
      g+=circle(320,100,5)+circle(320,60,5);
      g+=text(330,74,'2 side edges','minor')+text(196,70,'ledge','minor','end')+text(196,200,'ground','minor','end');
      g+=text(330,180,'walk off the 4 front edges','minor');
      return {graphic:svg(g,'Plan of the ledge with a run of six edges round its right front corner; the Cliff Walk is built off the four front edges.'),
        status:'The walk does not follow the corner: it is built off the run’s longest straight side, 4 of its 6 edges, and the report says so. Its end is straight.'};
    }
    // side section: world Y 3..-10 tiles -> x 60..476, Z 0..2 tiles -> y 250..186 (32 px a tile)
    g+=text(38,38,'Side section · World Y ← · Z ↑');
    g+=poly([[60,192],[156,192],[156,250],[60,250]],'var(--rock)');
    g+=poly([[60,186],[156,186],[156,192],[60,192]],'var(--grass)');
    g+=poly([[156,250],[476,250],[476,258],[156,258]],'var(--grass)');
    if(s.kind==='walk'){
      g+=poly([[172,160],[412,160],[412,186],[172,186]],'var(--rock-dark)');
      g+=poly([[156,192],[412,192],[412,250],[156,250]],'var(--rock)');
      g+=poly([[156,186],[412,186],[412,192],[156,192]],'var(--grass)');
      g+=text(292,150,'back wall, 0.5 tile out from the ledge','minor','middle');
      g+=text(292,226,'rock cut to 2 tiles: it stands on the ground','minor','middle');
    }else if(s.kind==='arcade'){
      // four arches across 8 tiles: crown 0.4, arch 1.1, piers 0.25 under a 0.25 deck
      const pts=[[156,194],[412,194],[412,250]], half=5.75;
      for(let i=3;i>=0;i--){
        const xs=156+i*64, xe=xs+64, a=xe-half, b=xs+half;
        pts.push([a,250],[a,242]);
        for(let k=1;k<12;k++){const t=k/12;pts.push([a-(a-b)*t,242-35*Math.sin(Math.PI*t)]);}
        pts.push([b,242],[b,250]);
      }
      pts.push([156,250]);
      g+=poly(pts,'var(--rock)');
      g+=poly([[156,186],[412,186],[412,194],[156,194]],'var(--grass)');
      g+=text(292,176,'deck · Arch Rise 1.1 (from 1.8) · piers 0.25','minor','middle');
    }else{
      for(let i=0;i<8;i++){
        const cx=172+i*240/7;
        g+=poly([[cx-12,190],[cx+12,190],[cx+10,207],[cx-10,207]],'var(--rock)');
        g+=poly([[cx-12,186],[cx+12,186],[cx+12,190],[cx-12,190]],'var(--grass)');
      }
      g+=text(292,176,'8 stones at the ledge’s height, the first 0.5 tile out','minor','middle');
    }
    g+=circle(156,186,6)+text(150,176,'selected run','minor','end');
    g+=text(108,272,'ledge, 2 tiles up','minor','middle')+text(316,282,'ground','minor','middle');
    const status={walk:'Cliff Walk: a shelf on rock 4 tiles wide, 4 quads across, 8 tiles out. The rock is cut from 2.5 to the 2-tile cliff, so it stands on the ground; no cap against the ledge, so Bake and Join welds the shelf to the ledge’s edges.',
      arcade:'Arch Arcade: a deck on four arches. On a 2-tile cliff the arch is lowered to 1.1 tiles and the piers are 0.25, so they stand on the ground and weld into it.',
      stones:'Stepping Stones: 8 stones at the ledge’s height, the first a gap out. Bake and Join adds them to the mesh with no vertex welded: none touches the ledge.'}[s.kind];
    return {graphic:svg(g,`Side section of the ledge, its cliff and the ground, with ${{walk:'a Cliff Walk',arcade:'an Arch Arcade',stones:'a line of Stepping Stones'}[s.kind]} leading off the selected run.`),status};
  }
};

window.PS1_MORE_LABS['sunken-pit'] = {
  defaults:{run:'round'},
  controls(s,h){return h.select('run','Run',[['round','Broad patch · defaults'],['faces','Broad · Pad Shape: Faces'],['flat','Broad · Dais Shape: Flat'],
      ['narrow','Narrow strip · defaults'],['narrowflat','Narrow strip · Dais 0.1']],s.run)
    +'<p class="control-help">A teaching model of the supplied 8 × 13 patch and 2 × 8 strip, measured from the checkpoints; it does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line}=h;
    // along: tiles from the near end of the patch toward the dais (world +Y); across: tiles from its side (world X).
    // Pads are [along, across, height]; the dome's rings are [across, along] radii.
    const broad={L:13,W:8,lower:5,dais:9,rings:2,pads:[[1.77,4,-0.625],[4.03,4,-0.375],[7.77,4,-0.125]],first:[2.86,1.43],cap:[1.37,0.69],dome:[11,4]};
    const narrow={L:8,W:2,lower:3,dais:6,rings:1,pads:[[2.02,1,-0.625],[5.03,1,-0.375]],first:[0.71,0.71],cap:[0.71,0.71],dome:[7,1]};
    const c={round:broad,faces:{...broad,square:true,pads:[[6.5,4.5,-0.625],[7.5,4.5,-0.375],[8.5,4.5,-0.125]]},flat:{...broad,rings:0},
      narrow,narrowflat:{...narrow,lower:4,dais:7,rings:0,pads:[[2.78,1,-0.625],[6.02,1,-0.375]]}}[s.run];
    const k=19, X=48, Y=c.W>2?66:120;
    const px=a=>X+a*k, py=b=>Y+b*k;
    const ring=(ca,cb,ra,rb)=>Array.from({length:12},(_,i)=>{const t=Math.PI/12+i*Math.PI/6;return [px(ca+ra*Math.cos(t)),py(cb+rb*Math.sin(t))];});
    const box=(a0,a1)=>[[px(a0),py(0)],[px(a1),py(0)],[px(a1),py(c.W)],[px(a0),py(c.W)]];
    let g=text(38,40,'Plan · the climb out goes → (world +Y)')+text(362,40,'Section · heights in tiles');
    g+=poly(box(0,c.lower),'var(--rock)')+poly(box(c.lower,c.dais),'var(--rock-dark)')+poly(box(c.dais,c.L),'var(--grass)');
    for(let a=1;a<c.L;a++)g+=line(px(a),py(0),px(a),py(c.W),'wire');
    for(let b=1;b<c.W;b++)g+=line(px(0),py(b),px(c.L),py(b),'wire');
    const [da,db]=c.dome;
    if(c.rings>1)g+=poly(ring(da,db,c.first[1],c.first[0]),'var(--yellow-soft)');
    if(c.rings)g+=poly(ring(da,db,c.cap[1],c.cap[0]),'var(--yellow)');
    // a pad: filled, then outlined (the outline class draws no fill)
    const pad=p=>poly(p,'var(--purple-soft)')+poly(p,'none','selected');
    for(const [a,b] of c.pads)g+=pad(c.square?[[px(a-.5),py(b-.5)],[px(a+.5),py(b-.5)],[px(a+.5),py(b+.5)],[px(a-.5),py(b+.5)]]:ring(a,b,.75,.75));
    g+=text(px(c.lower/2),py(c.W)+18,'pit −0.875','minor','middle')+text(px((c.lower+c.dais)/2),py(c.W)+33,'lower half −1.125','minor','middle')
      +text(px((c.dais+c.L)/2),py(c.W)+18,c.rings?`dais · dome of ${c.rings} ring${c.rings>1?'s':''}`:'dais · flat','minor','middle');
    // the section along the climb: floor height 0 at y=150, 56 px a tile; along squeezed to fit the right-hand panel
    const q=Math.min(13,180/c.L), sx=a=>372+a*q, sz=z=>150-z*56;
    const top=[[sx(-0.6),sz(0)],[sx(0),sz(0)],[sx(0),sz(-0.875)],[sx(c.lower),sz(-0.875)],[sx(c.lower),sz(-1.125)],[sx(c.dais),sz(-1.125)],[sx(c.dais),sz(0)]];
    if(c.rings>1)top.push([sx(da-c.first[1]),sz(0.234)]);
    if(c.rings)top.push([sx(da-c.cap[1]),sz(0.25)],[sx(da+c.cap[1]),sz(0.25)]);
    if(c.rings>1)top.push([sx(da+c.first[1]),sz(0.234)]);
    top.push([sx(c.L),sz(0)],[sx(c.L+0.6),sz(0)]);
    g+=poly([...top,[sx(c.L+0.6),sz(-1.6)],[sx(-0.6),sz(-1.6)]],'var(--rock)');
    for(const [a,,z] of c.pads){const w=c.square?.5:.75, base=a<c.lower?-0.875:-1.125;
      g+=pad([[sx(a-w),sz(base)],[sx(a+w),sz(base)],[sx(a+w),sz(z)],[sx(a-w),sz(z)]]);
      if(!c.square)g+=text(sx(a),sz(z)-6,String(z).replace('-','−'),'minor','middle');}
    // single-face pads stand edge to edge, too close for a label each
    if(c.square)g+=text(sx(c.pads[1][0]),sz(0.25)-16,c.pads.map(p=>String(p[2]).replace('-','−')).join(' · '),'minor','middle');
    g+=text(sx(-0.6),sz(0)-10,'floor 0','minor');
    g+=text(290,300,c.W>2?'Broad patch · 8 × 13 tiles · 104 faces':'Narrow strip · 2 × 8 tiles · 16 faces','minor','middle');
    const status={round:'Info: 3 round pads stepping up 0.25 tiles each to the dais; the dais a dome of 2 rings rising 0.25 tiles. Two pads stand on the upper level, the third on the lower half.',
      faces:'Info: 3 pads stepping up 0.25 tiles each: single faces of the patch, edge to edge up the lower half to the dais. The dome is the same.',
      flat:'Info: 3 round pads again. Dais Shape: Flat leaves the dais as the floor’s own faces, so the report names no dome.',
      narrow:'Warning: 2 round pads and a dome of 1 ring. “1 ring of 2: the dais is too small for more. 2 pads of 3: …” and “A smaller Pad Width or a longer pit fits more round pads”.',
      narrowflat:'Warning: Dais 0.1 leaves a dais one row deep: “the dais flat: it is too narrow for a dome”. Still 2 pads of 3.'}[s.run];
    return {graphic:svg(g,`Plan and section of a sunken pit: ${c.pads.length} ${c.square?'single-face':'round'} pads stepping up toward the dais, which ${c.rings?`has a dome of ${c.rings} ring${c.rings>1?'s':''}`:'is flat'}.`),status};
  }
};

window.PS1_MORE_LABS['ground-stairs'] = {
  defaults:{view:'section',rise:0.5},
  controls(s,h){return h.select('view','View',[['section','Side section through the flight'],['plan','Plan from above']],s.view)
    +h.range('rise','Max Rise',0.25,0.75,s.rise,0.05,' tiles')
    +'<p class="control-help">A teaching model of the supplied outlines: Terrace 2 tiles above Low Ground, a marker at the foot of its front wall, Tread 0.875. The outlines are smooth in Blender. It does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle,fmt}=h;
    const rise=Number(s.rise), steps=Math.ceil(2/rise-1e-6), each=2/steps, tread=0.875, run=steps*tread;
    let g='';
    if(s.view==='plan'){
      // plan: 9 px a tile round the centre (290,150); world +Y is up the page, the front (-Y) down it
      const blob=[[1.0773,0],[0.7143,0.7143],[0,0.9082],[-0.7917,0.7917],[-0.9227,0],[-0.6999,-0.6999],[0,-1.0918],[0.6226,-0.6226]];
      const k=9, at=(x,y)=>[290+x*k,150-y*k], outline=r=>blob.map(([x,y])=>at(x*r,y*r));
      g+=text(38,40,'Plan · World X → · World Y ↑');
      g+=poly(outline(12),'var(--grass)')+poly(outline(4),'var(--yellow-soft)');
      const front=1.0918*4, half=1.3;
      g+=poly([at(-half,-front),at(half,-front),at(half,-front-run),at(-half,-front-run)],'var(--yellow)');
      g+=poly([at(-half,-front),at(half,-front),at(half,-front-run),at(-half,-front-run)],'none','selected');
      g+=circle(...at(0,-front-0.03),4)+text(at(half,-front)[0]+8,at(0,-front)[1]+4,'marker at the wall’s foot','minor');
      g+=text(290,150,'Terrace · level 2','','middle')+text(290,78,'Low Ground · level 0','minor','middle');
      g+=text(at(half,-front-run/2)[0]+8,at(0,-front-run/2)[1]+4,`${steps} steps · ${fmt(run)} tiles out`,'minor');
    }else{
      // side section through the flight: distance out from Terrace's wall, 36 px a tile; height, 40 px a tile
      const X=180, Z=236, dx=36, dz=40, px=d=>X+d*dx, pz=z=>Z-z*dz;
      const top=[[40,pz(2)],[px(0),pz(2)]];
      for(let i=steps-1;i>=0;i--){const d=(steps-1-i)*tread;top.push([px(d+tread),pz((i+1)*each)],[px(d+tread),pz(i*each)]);}
      top.push([545,pz(0)]);
      g+=text(38,40,'Side section · out from the wall → · height ↑');
      g+=poly([...top,[545,280],[40,280]],'var(--rock)');
      g+=poly([[40,pz(2)-6],[px(0),pz(2)-6],[px(0),pz(2)],[40,pz(2)]],'var(--grass)');
      g+=poly([[px(run),pz(0)-6],[545,pz(0)-6],[545,pz(0)],[px(run),pz(0)]],'var(--grass)');
      for(let i=0;i<steps;i++){const d=(steps-1-i)*tread;
        g+=poly([[px(d),pz((i+1)*each)-6],[px(d+tread),pz((i+1)*each)-6],[px(d+tread),pz((i+1)*each)],[px(d),pz((i+1)*each)]],'var(--yellow)');}
      g+=line(px(0),pz(2),px(0),pz(0),'selected')+circle(px(0)+4,pz(0),4);
      g+=text(110,pz(2)-14,'Terrace · level 2','','middle')+text(538,pz(0)+24,'Low Ground · level 0','','end');
      g+=text(px(0)-6,pz(1),'wall','minor','end')+text(px(0)+10,pz(0)+20,'marker','minor');
      g+=line(px(0),302,px(run),302,'wire')+text(px(run/2),297,`${fmt(run)} tiles out`,'minor','middle');
      g+=text(px(run)+8,pz(each)-6,`rise ${fmt(each)}`,'minor');
    }
    const checkpoint={0.5:' Checkpoint 04 has these 4 steps.',0.25:' Checkpoint 05 has these 8 steps.'}[rise]||'';
    const status=`Max Rise ${fmt(rise)}: ${steps} steps of ${fmt(each)} tile climb the 2-tile wall, each tread 0.875 tile deep, so the flight runs ${fmt(run)} tiles out onto Low Ground. Its top tread is level with Terrace; its footprint is cut out of the low ground, so it is one mesh with both floors.${checkpoint}`;
    return {graphic:svg(g,`${s.view==='plan'?'Plan':'Side section'} of a stair flight of ${steps} steps cut into a 2-tile terrace wall.`),status};
  }
};

window.PS1_MORE_LABS['tower-stairs'] = {
  defaults:{stage:'closed'},
  controls(s,h){return h.select('stage','Selection and climb',[
    ['start','Selected ring'],['closed','Full ring · anticlockwise'],['reverse','Full ring · clockwise'],['open','Arc with a break']
  ],s.stage);},
  draw(s,h){
    const {svg,text,poly,line}=h, cx=186, cy=165;
    const fills=['var(--soft)','var(--yellow-soft)','var(--yellow)','var(--orange)','var(--purple)'];
    const point=(radius,i)=>[cx+radius*Math.cos(i*Math.PI/8),cy-radius*Math.sin(i*Math.PI/8)];
    let g=text(46,42,'Plan view');
    g+=`<circle cx="${cx}" cy="${cy}" r="119" fill="var(--grass)" class="mesh"/>`;
    g+=`<circle cx="${cx}" cy="${cy}" r="62" fill="var(--rock)" class="mesh"/>`;
    for(let i=0;i<16;i++){
      const next=i+1, openGap=s.stage==='open'&&(i===0||i===15);
      const order=s.stage==='reverse'?15-i:i;
      const band=Math.min(4,Math.floor(order*5/16));
      const fill=openGap?'var(--grass)':s.stage==='start'?'var(--purple-soft)':fills[band];
      g+=poly([point(62,i),point(103,i),point(103,next),point(62,next)],fill);
    }
    g+=text(cx,160,'Tower', '', 'middle')+text(cx,179,'footprint','minor','middle');
    if(s.stage==='closed'||s.stage==='reverse'){
      g+=line(cx+62,cy,cx+103,cy,'selected')+line(cx+103,cy,335,cy,'wire');
      g+=text(344,169,'Closing riser');
    }else if(s.stage==='open'){
      g+=line(cx+97,cy,335,cy,'wire')+text(344,169,'Flat break');
    }
    if(s.stage!=='start'){
      g+=text(354,223,'Tread heights (tiles)');
      fills.forEach((fill,i)=>{
        const x=354+i*35;
        g+=`<rect x="${x}" y="235" width="26" height="17" rx="2" fill="${fill}" class="mesh"/>`;
        g+=text(x+13,270,String(i/2),'minor','middle');
      });
    }
    const status={start:'The selected faces form one complete strip around the centre.',
      closed:'Four rises lead to the highest tread. The last and first treads touch at the closing riser.',
      reverse:'The same full ring climbs the other way, with the same total rise.',
      open:'The flat break gives the flight separate ends. The unselected faces remain at ground height.'}[s.stage];
    return {graphic:svg(g,status),status};
  }
};

window.PS1_MORE_LABS['courtyard-island'] = {
  defaults:{method:'start'},
  controls(s,h){return h.select('method','Fill state',[
    ['start','Two open rims'],['rows','Border Rows'],['auto','Auto']
  ],s.method);},
  draw(s,h){
    const {svg,text}=h, x0=68, y0=50, cell=29;
    let g=text(x0,39,'Courtyard plan');
    for(let y=0;y<8;y++)for(let x=0;x<8;x++){
      const island=x>=3&&x<5&&y>=3&&y<5;
      const gap=x>=2&&x<6&&y>=2&&y<6&&!island;
      if(gap&&s.method==='start')continue;
      const fill=island?'var(--grass)':gap?'var(--yellow-soft)':'var(--rock)';
      g+=`<rect x="${x0+x*cell}" y="${y0+y*cell}" width="${cell}" height="${cell}" fill="${fill}" class="mesh"/>`;
    }
    if(s.method==='start') for(const [inset,size] of [[2,4],[3,2]]){
      g+=`<rect x="${x0+inset*cell}" y="${y0+inset*cell}" width="${size*cell}" height="${size*cell}" class="selected"/>`;
    }
    g+=text(329,113,'4 original grass faces');
    g+=text(329,153,s.method==='start'?'24 selected rim edges':'12 new quads in the gap');
    g+=text(329,197,s.method==='rows'?'A border row':s.method==='auto'?'Tile grid with blended border':'One rim inside the other','minor');
    const status={start:'Both rims are selected. The four grass faces inside the small rim already exist.',
      rows:'Border Rows reports 12 new quads around one hole. The new faces share the original rim edges.',
      auto:'Auto also reports 12 quads here, using a tile grid with a blended border.'}[s.method];
    return {graphic:svg(g,status),status};
  }
};

window.PS1_MORE_LABS['return-to-bridge'] = {
  defaults:{stage:'baked'},
  controls(s,h){return h.select('stage','Bridge state',[
    ['baked','Baked mesh'],['guide','Shifted guide'],['broken','Generator missing'],['repaired','Generator restored']
  ],s.stage);},
  draw(s,h){
    const {svg,text,circle}=h;
    const baked=s.stage==='baked', missing=s.stage==='broken';
    const path=baked?'M95 197 C170 197 218 167 290 167 C365 167 412 197 485 197'
      :'M95 197 C170 197 215 123 290 123 C365 123 408 197 485 197';
    let g=text(44,45,'Bridge plan');
    if(!missing){
      g+=`<path d="${path}" fill="none" stroke="var(--rock-dark)" stroke-width="54"/>`;
      g+=`<path d="${path}" fill="none" stroke="var(--rock)" stroke-width="46"/>`;
    }
    if(!baked){
      g+=`<path d="${path}" class="selected"/>`;
      g+=circle(95,197,4)+circle(290,123,6)+circle(485,197,4);
    }
    g+=text(290,275,missing?'Guide points and saved width are present':baked?'The source guide is hidden':'The moved point changes the route','','middle');
    const status={baked:'The separate mesh shows the baked deck. Edit Bridge Curve reveals its saved guide.',
      guide:'Move the interior point along Y. The deck follows while the two end points stay in place.',
      broken:'The curve and settings are present. The generator that produces the deck is missing.',
      repaired:'Repair restores the deck along the same guide at the saved width.'}[s.stage];
    return {graphic:svg(g,status),status};
  }
};

window.PS1_MORE_LABS['ledge-stack'] = {
  defaults:{step:'near'},
  controls(s,h){return h.select('step','Step Across',[['near','2.2 tiles'],['far','4.5 tiles']],s.step);},
  draw(s,h){
    const {svg,text,line}=h, far=s.step==='far';
    const footprint=far?[[54,135],[119,118],[163,66],[229,54],[288,86]]
      :[[66,136],[103,124],[127,93],[163,83],[194,101]];
    let g=text(42,42,'Plan · platform footprints');
    footprint.forEach(([x,y],i)=>{
      g+=`<circle cx="${x}" cy="${y+34}" r="26" fill="${i%2?'var(--grass)':'var(--yellow-soft)'}" class="mesh"/>`;
      g+=text(x,y+38,String(i+1),'','middle');
    });
    g+=text(344,92,'Elevation · top heights');
    for(let i=0;i<5;i++){
      const x=353+i*34,y=256-(i+1)*24;
      g+=line(x,y,x+24,y,'selected')+text(x+12,y-10,String((i+1)*1.25),'minor','middle');
    }
    g+=line(340,256,534,256,'wire')+text(340,279,'Tiles above start','minor');
    const status=far?'A wider step across opens gaps in plan. All five platform heights stay the same.'
      :'Consecutive footprints overlap in plan. Their heights differ by 1.25 tiles.';
    return {graphic:svg(g,status),status};
  }
};

window.PS1_MORE_LABS['grove'] = {
  defaults:{run:'pine'},
  controls(s,h){return h.select('run','Settings',[['pine','Pine Tree · Upper Role grass from 0.6'],['off','Pine Tree · Upper Role -1'],
      ['high','Pine Tree · Upper From 1.8'],['grove','Plant Grove · defaults'],['posts','Plant Grove · Lantern Posts along Tree Line']],s.run)
    +'<p class="control-help">A teaching model measured from the replay: the Pine Tree’s profile with each ring of faces coloured by its role, or the meadow seen from above with what Plant Grove planted. It does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    // the Pine Tree's profile (radius, height in tiles), drawn foot to top; each segment is one ring of 6 faces
    const P=[[0.27,0],[0.23,0.75],[1.33,0.62],[0.93,1.72],[0.77,1.75],[0.83,2.0],[0.6,2.36],[0.44,2.39],[0.59,2.52],[0.4,2.86],[0,3.64]];
    let g='';
    if(s.run==='pine'||s.run==='off'||s.run==='high'){
      const from=s.run==='high'?1.8:0.6, k=62, X=210, Y=280;
      let grass=0;
      g+=text(30,36,'Pine Tree · side view of its profile, both halves')+line(40,Y,380,Y,'wire');
      for(let i=0;i<P.length-1;i++){
        const [r0,z0]=P[i],[r1,z1]=P[i+1], mid=(z0+z1)/2;
        // flatter than 45° and facing up (the profile moving inward): Top Role; moving outward faces down
        const flat=r1<r0&&Math.abs(z1-z0)/Math.max(Math.hypot(r1-r0,z1-z0),1e-6)<0.7071;
        const isGrass=s.run==='off'?flat:(mid>from||flat);
        if(isGrass)grass+=6;
        const fill=isGrass?'var(--grass)':'var(--rock)';
        g+=poly([[X-r0*k,Y-z0*k],[X+r0*k,Y-z0*k],[X+r1*k,Y-z1*k],[X-r1*k,Y-z1*k]],fill);   // the ring seen side on
      }
      if(s.run!=='off')g+=line(60,Y-from*k,360,Y-from*k,'selected')+text(364,Y-from*k+4,`Upper From ${from}`,'minor');
      const status={pine:'Upper Role grass from 0.6 tiles: the 54 faces above the line are grass, the 6 trunk faces keep Side Role (rock).',
        off:'Upper Role -1: only the 12 faces flatter than 45° (the ledges between tiers) take Top Role; the steep tiers keep Side Role. 48 faces rock.',
        high:'Upper From 1.8: the lower skirt falls below the line. 18 faces rock, 42 grass.'}[s.run];
      return {graphic:svg(g,'Side view of the Pine Tree profile, each ring of faces coloured by its surface role'),status:`${grass} of 60 faces grass. ${status}`};
    }
    // plan of the meadow, 16 x 16 tiles, the cursor at (8, 8)
    const k=17, X=40, Y=310, px=x=>X+x*k, py=y=>Y-y*k;
    for(let i=0;i<=16;i+=2){g+=line(px(i),py(0),px(i),py(16),'wire')+line(px(0),py(i),px(16),py(i),'wire');}
    g+=text(px(0),py(16)-8,'Meadow from above · tiles');
    if(s.run==='grove'){
      const T=[[2.21,7.71,1.016],[5.32,9.46,0.991],[5.79,5.97,1.169],[6.96,13.11,1.103],[8.96,10.41,1.082],[10.92,3.67,1.045],[12.22,8.03,1.159]];
      g+=poly(Array.from({length:48},(_,i)=>[px(8+6*Math.cos(i*Math.PI/24)),py(8+6*Math.sin(i*Math.PI/24))]),'none','selected');
      g+=line(px(8)-6,py(8),px(8)+6,py(8),'selected')+line(px(8),py(8)-6,px(8),py(8)+6,'selected');
      T.forEach(([x,y,sz],i)=>{g+=poly(Array.from({length:6},(_,j)=>[px(x+1.33*sz*Math.cos(j*Math.PI/3)),py(y+1.33*sz*Math.sin(j*Math.PI/3))]),'var(--grass)')+text(px(x),py(y)+4,String(i+1),'minor','middle');});
      return {graphic:svg(g,'Plan of seven Pine Trees round the 3D cursor'),status:'Grove: 7 copies of Pine Tree round the 3D cursor, within Radius 6 (the circle), no two closer than Spacing 3, sized 0.8 to 1.2. They share one shape.'};
    }
    const Q=[[4.02,2.39],[6.38,1.64],[9.52,1.86],[12.93,1.7]];
    g+=line(px(2),py(2),px(14),py(2),'selected')+text(px(14)+4,py(2)+4,'Tree Line','minor');
    Q.forEach(([x,y],i)=>{g+=poly([[px(x)-5,py(y)-5],[px(x)+5,py(y)-5],[px(x)+5,py(y)+5],[px(x)-5,py(y)+5]],'var(--rock)')+text(px(x),py(y)-9,String(i+1),'minor','middle');});
    return {graphic:svg(g,'Plan of four Lantern Posts along the Tree Line curve'),status:'Along a curve Count is not used: one post about every Spacing (3 tiles) along the 12-tile line, each up to Wander (0.75 tiles) to one side.'};
  }
};

window.PS1_MORE_LABS['read-reference'] = {
  defaults:{run:'walkway'},
  controls(s,h){return h.select('run','Read',[['walkway','Walkway · Path from Strip'],['simplify','Walkway · Simplify 0.1'],
      ['tower','Watchtower · Revolve from Selection'],['coarse','Watchtower · Simplify 0.5, Select Unmatched'],
      ['ledge','Ledge top · Path from Strip'],['river','River channel · Path from Strip']],s.run)
    +'<p class="control-help">A teaching model measured from the replay: what each tool reads from Courtyard and what it makes. It does not edit Blender.</p>';},
  draw(s,h){
    const {svg,text,poly,line,circle}=h;
    let g='';
    if(s.run==='walkway'||s.run==='simplify'){
      // the walkway's middle, a point a row (tiles), and its sides a tile either side, square to the bisector
      const mid=[];
      for(let k=0;k<7;k++)mid.push([2+k,3]);
      for(let k=1;k<=8;k++)mid.push([8+5*Math.sin(Math.PI/2*k/8),8-5*Math.cos(Math.PI/2*k/8)]);
      for(let k=1;k<=4;k++)mid.push([13,8+k]);
      const side=(i,d)=>{const a=mid[Math.max(i-1,0)],b=mid[Math.min(i+1,mid.length-1)],n=Math.hypot(b[0]-a[0],b[1]-a[1]);
        return [mid[i][0]-d*(b[1]-a[1])/n,mid[i][1]+d*(b[0]-a[0])/n];};
      const k=22, px=([x,y])=>[60+(x-2)*k,290-(y-2)*k];
      for(let i=0;i<mid.length-1;i++){
        g+=poly([side(i,-1),side(i+1,-1),mid[i+1],mid[i]].map(px),'var(--accent-soft)');
        g+=poly([mid[i],mid[i+1],side(i+1,1),side(i,1)].map(px),'var(--accent-soft)');
      }
      const guide=s.run==='walkway'
        ?[[2,3],[8,3],[8.98,3.1],[9.91,3.38],[10.78,3.84],[11.54,4.46],[12.16,5.22],[12.62,6.09],[12.9,7.02],[13,8],[13,12]]
        :[[2,3],[8,3],[9.91,3.38],[10.78,3.84],[12.16,5.22],[12.9,7.02],[13,12]];
      for(let i=0;i<guide.length-1;i++)g+=line(...px(guide[i]),...px(guide[i+1]),'selected');
      guide.forEach(p=>{g+=circle(...px(p),4);});
      g+=text(30,36,'Walkway from above · its 36 faces and the guide read from them');
      g+=text(360,120,`${guide.length} guide points from 19 read`)+text(360,140,`Simplify ${s.run==='walkway'?'0.02':'0.1'} tiles`,'minor');
      g+=text(360,175,`18 rows of ${s.run==='walkway'?'0.991':'0.989'} tiles`)+text(360,195,'2 faces across, 2 tiles wide','minor');
      g+=text(360,230,'Rebuilt: 36 faces, as read','minor');
      const status=s.run==='walkway'
        ?'Path from Strip reads a point a row along the walkway’s middle (19) and keeps 11: the ends, where each straight meets the turn, and seven round it. Segment Length 0.991 keeps all 18 rows, so the rebuild has 36 faces like the reference.'
        :'Simplify 0.1 leaves out a point nearer than a tenth of a tile to the line between its neighbours: 7 guide points from 19. The path still has 18 rows, now of 0.989 tiles, and 36 faces.';
      return {graphic:svg(g,`Plan of the walkway with ${guide.length} guide points along its middle`),status};
    }
    if(s.run==='tower'||s.run==='coarse'){
      // the watchtower's profile (radius, height in tiles), foot to top; a ring of 8 faces between each pair
      const P=[[1.5,0],[1.5,3],[2,3.25],[2,3.75],[1,3.75],[0,5]], names=['wall','corbel','parapet','flat top','roof'];
      const k=48, X=190, Y=290, far=s.run==='coarse'?[0,1]:[];
      g+=text(30,36,'Watchtower · side view of its profile, both halves')+line(40,Y,340,Y,'wire');
      for(let i=0;i<P.length-1;i++){
        const [r0,z0]=P[i],[r1,z1]=P[i+1];
        const fill=far.includes(i)?'var(--orange-soft)':(i===4?'var(--rock-dark)':'var(--rock)');
        g+=poly([[X-r0*k,Y-z0*k],[X+r0*k,Y-z0*k],[X+r1*k,Y-z1*k],[X-r1*k,Y-z1*k]],fill);
        g+=text(X+Math.max(r0,r1)*k+10,Y-(z0+z1)/2*k+4,names[i],'minor');
      }
      if(s.run==='tower'){
        P.forEach(([r,z],i)=>{g+=circle(X+r*k,Y-z*k,4)+(r>0?circle(X-r*k,Y-z*k,4):'');});
        g+=text(380,110,'6 rings read')+text(380,130,'8 sides, 5 tiles tall','minor')+text(380,165,'Rebuilt: 40 faces')+text(380,185,'32 quads, 8 triangles','minor');
        return {graphic:svg(g,'Side view of the watchtower profile with its six rings'),
          status:'Revolve from Selection reads six rings, from “Ring 0: 8 points, radius 1.5, height 0” to the roof’s tip at height 5. The live shell matches the tower face for face: 40 faces, worst 0 both ways.'};
      }
      const C=[[1.5,0],[2,3.75],[1,3.75],[0,5]];
      for(const m of [1,-1])for(let i=0;i<C.length-1;i++)g+=line(X+m*C[i][0]*k,Y-C[i][1]*k,X+m*C[i+1][0]*k,Y-C[i+1][1]*k,'selected');
      g+=text(380,110,'4 profile points (Simplify 0.5)')+text(380,130,'Rebuilt: 24 faces','minor');
      g+=text(380,165,'16 reference faces unmatched')+text(380,185,'the wall and the corbel','minor');
      return {graphic:svg(g,'Side view of the watchtower with the coarser profile drawn over it and the unmatched faces marked'),
        status:'With Simplify 0.5 the profile keeps 4 points: one straight slope from the foot to the top of the parapet. Compare with Reference with Select Unmatched selects the 16 faces it misses by more than 0.0625 tiles: the 8 wall faces and the 8 corbel faces (orange).'};
    }
    const k=40, X=140, Y=s.run==='ledge'?250:150, p=(x,z)=>[X+x*k,Y-z*k];
    if(s.run==='ledge'){
      g+=text(30,36,'Ledge · cross-section, across its rows')+line(...p(-2,0),...p(6,0),'wire');
      g+=poly([p(0,0),p(2,0),p(2,1.5),p(0,1.5)],'none','wire');
      for(const x of [0,2])for(const [z0,z1] of [[0,0.75],[0.75,1.5]])g+=poly([p(x-0.08,z0),p(x+0.08,z0),p(x+0.08,z1),p(x-0.08,z1)],'var(--rock)');
      g+=line(...p(0,1.5),...p(2,1.5),'selected');
      for(const x of [0,1,2])g+=circle(...p(x,1.5),4);
      g+=text(...p(1,1.75),'top: 2 faces across (selected)','minor','middle');
      g+=text(...p(2.3,0.4),'wall: 2 courses','minor')+text(...p(2.3,1.05),'drops 1.5 tiles','minor');
      g+=text(360,110,'10 rows of 1 tile')+text(360,130,'top 20 + walls 40 = 60 faces','minor');
      return {graphic:svg(g,'Cross-section of the ledge: a top two faces across and walls of two courses each side'),
        status:'As Read sees the ground beside the strip 1.5 tiles below and makes a Ledge: 10 rows of 1 tile, the top 2 faces across, each wall 2 courses. The rebuild lies on the level’s own walls (worst 0).'};
    }
    g+=text(30,36,'River channel · cross-section, across its rows');
    const sec=[[0,0],[1,-1],[2,-1],[3,-1],[4,0]];
    g+=line(...p(-2,0),...p(0,0),'wire')+line(...p(4,0),...p(6,0),'wire');
    for(let i=0;i<sec.length-1;i++){
      const [a,za]=sec[i],[b,zb]=sec[i+1];
      g+=poly([p(a,za),p(b,zb),p(b,zb-0.12),p(a,za-0.12)],i===0||i===3?'var(--rock)':'var(--accent-soft)');
    }
    g+=line(...p(0,0.25),...p(4,0.25),'selected')+text(...p(2,0.45),'4 tiles wide, 4 faces across','minor','middle');
    g+=text(...p(0.2,-1.55),'bank','minor','middle')+text(...p(2,-1.55),'bed: 2 faces','minor','middle')+text(...p(3.8,-1.55),'bank','minor','middle');
    g+=text(360,200,'28 rows of 1 tile')+text(360,220,'112 faces, as read','minor');
    return {graphic:svg(g,'Cross-section of the river channel: a bank, a bed two faces across and a bank'),
      status:'The strip’s middle lies 1 tile below its edges, so As Read makes a River Channel: 28 rows of 1 tile, 4 faces across (a bank, the bed in 2, a bank), and its water as Courtyard River_water. All 112 faces lie on the reference’s.'};
  }
};
