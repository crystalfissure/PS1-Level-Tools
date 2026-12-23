"use strict";
(() => {
 const path=(pts,color='var(--purple)',width=2,dash='')=>`<polyline points="${pts.map(p=>p.join(',')).join(' ')}" fill="none" stroke="${color}" stroke-width="${width}" stroke-linejoin="round" ${dash?`stroke-dasharray="${dash}"`:''}/>`;
 const pyRound=x=>{const n=Math.floor(x),f=x-n;return Math.abs(f-.5)<1e-8?(n%2?n+1:n):Math.round(x);};
 const title=(h,a,b)=>h.text(35,43,a)+h.text(35,65,b,'minor');
 Object.assign(window.PS1_MORE_LABS,{
  'fill-gaps':{
   defaults:{look:'mesa',clear:true,reach:2},
   controls(s,h){return h.select('look','Surroundings',[['mesa','Low Mesa'],['lawn','Courtyards on a Lawn'],['floating','Floating Islands']],s.look)+h.range('reach','Illustrated reach',1,3,s.reach,.5,' tiles')+h.check('clear','Keep Clear of Unselected',s.clear)+'<p class="control-help">Plan schematic. Both purple floors are selected; the thin path is unselected. Outside extent is simplified.</p>';},
   draw(s,h){
    const colors={mesa:'var(--rock)',lawn:'var(--grass)',floating:'var(--rock-dark)'},r=s.reach*15;
    let g=title(h,'Build around the kept floor patches','Plan view · the floors are at different elevations');
    if(s.look!=='floating')g+=h.poly([[85-r,120-r],[492+r,120-r],[500+r,246+r],[85-r,246+r]],colors[s.look]);
    else for(const[a,b]of[[92,235],[350,493]])g+=h.poly([[a-11,111],[b+11,111],[b+11,261],[a-11,261]],colors.floating);
    if(s.look!=='floating'&&s.clear)g+=`<rect x="224" y="164" width="138" height="49" fill="var(--diagram)"/>`;
    g+=h.poly([[220,179],[365,179],[365,198],[220,198]],'var(--grass)');
    if(s.look!=='floating'&&!s.clear)g+=h.poly([[235,163],[350,163],[350,213],[235,213]],colors[s.look]);
    for(const[a,b,z]of[[92,235,0],[350,493,1]]){g+=h.poly([[a,125],[b,125],[b,248],[a,248]],'var(--paper)')+h.poly([[a,125],[b,125],[b,248],[a,248]],'none','selected')+h.text((a+b)/2,170,'kept floor','','middle')+h.text((a+b)/2,192,`height ${z}`,'minor','middle');}
    g+=h.text(290,293,s.look==='floating'?'No fill between islands · cliffs at floor borders':s.clear?'The unselected route has room to continue':'Unselected path is no longer protected','minor','middle');
    const message={mesa:'Low rock surrounds the floor outlines.',lawn:'A lawn sits below the lowest floor, with walls up to the raised floors.',floating:'Cliffs descend from the floors, leaving the space between them empty. Reach does not add connecting ground in this mode.'}[s.look];
    return{graphic:h.svg(g,`${s.look} around two kept floors; unselected-path protection ${s.clear?'on':'off'}.`),status:message+' '+(s.look==='floating'?'The existing path remains separate from the surrounding drop.':s.clear?'Keep Clear avoids unselected faces in this mesh.':'Without Keep Clear, fill can cover an unselected route. The drawing illustrates that risk; exact borders depend on the mesh.')};
   }
  },
  'cave-opening':{
   defaults:{width:6,throat:1,end:'closed'},
   controls(s,h){return h.range('width','Chamber width',3,8,s.width,.5,' tiles')+h.range('throat','Throat length',0,2,s.throat,.5,' tiles')+h.select('end','Closed End',[['closed','On (a chamber)'],['open','Off (an open exit)']],s.end)+'<p class="control-help">Plan view. Entrance width 3, a straight guide with the chamber 6 tiles along it. Height, rock roughness and branches are omitted.</p>';},
   draw(s,h){
    const scale=47,start=85,neck=start+s.throat*scale,end=neck+6*scale,cy=191,hw=s.width*11.5,mouth=34.5;
    const half=t=>{const swell=Math.sin(Math.PI*t);return s.end==='open'?mouth+(hw-mouth)*swell:(mouth+(hw-mouth)*Math.sin(Math.min(1,t/.65)*Math.PI/2))*(t>.7?Math.sqrt(Math.max(0,1-((t-.7)/.3)**2)):1);};
    const upper=[[start,cy-mouth],[neck,cy-mouth]],lower=[[start,cy+mouth],[neck,cy+mouth]];
    for(let i=1;i<=20;i++){const f=i/20;upper.push([neck+6*scale*f,cy-half(f)]);lower.push([neck+6*scale*f,cy+half(f)]);}
    let g=title(h,'An entrance, a throat, then the chamber','Purple marks the original mouth · geometric proportions are illustrative');
    g+=h.poly([...upper,...lower.toReversed()],'var(--rock)');
    for(let i=1;i<=6;i++){const t=i/6;g+=h.line(neck+i*scale,cy-half(t),neck+i*scale,cy+half(t));}
    g+=h.line(start,cy-mouth,start,cy+mouth,'selected');
    if(s.end==='open')g+=h.line(end,cy-mouth,end,cy+mouth,'selected');
    g+=h.text(start,290,'mouth','minor','middle')+h.text(neck+3*scale,290,'chamber: 6 tiles','minor','middle');
    if(s.throat>0)g+=h.text(start+(neck-start)/2,131,`${h.fmt(s.throat)} tile throat`,'minor','middle');
    return{graphic:h.svg(g,`${s.width}-tile chamber beyond ${s.throat}-tile throat, with ${s.end} end.`),status:`The entrance stays 3 tiles wide. The chamber widens to ${h.fmt(s.width)} tiles. Throat + chamber = ${h.fmt(s.throat+6)} tiles along this straight guide. ${s.end==='open'?'Closed End off leaves a second loop, a port after Bake and Join, for Live Tunnel between Openings.':'Closed End narrows into a rounded end.'} Actual ring shapes and spacing depend on the input boundary.`};
   }
  },
  stairs:{
   defaults:{rise:3,target:.75,count:0,risers:'rock',join:false},
   controls(s,h){return h.range('rise','Landing height difference',1,4,s.rise,.25,' tiles')+h.range('target','Target Step Height',.25,1,s.target,.05,' tiles')+h.range('count','Number of Steps (0 = from Step Height)',0,6,s.count,1)+h.select('risers','Risers',[['paving','Paving'],['rock','Rock']],s.risers)+h.check('join','Join to Ground',s.join)+'<p class="control-help">Run = 8 tiles. Side view of the flight, with the ground beside it dipping below the bottom landing. Side-wall triangulation is omitted.</p>';},
   draw(s,h){
    const n=s.count>0?s.count:Math.max(1,pyRound(s.rise/s.target)),r=s.rise/n,p=(x,z)=>[85+x*49,270-z*43],pts=[[0,0]];
    for(let i=0;i<n;i++)pts.push([i*8/n,(i+1)*r],[(i+1)*8/n,(i+1)*r]);
    const gp=[[-.7,0],[2,0],[3,-.25],[6,s.rise*.8],[7,s.rise],[8.8,s.rise]],ground=x=>{for(let k=1;k<gp.length;k++)if(x<=gp[k][0]){const[a,b]=[gp[k-1],gp[k]];return a[1]+(b[1]-a[1])*(x-a[0])/(b[0]-a[0]);}return gp.at(-1)[1];};
    const foot=pts.map(([x,z])=>[x,s.join?Math.min(ground(x),z):0]),wall=[...pts,...foot.toReversed()].map(([x,z])=>p(x,z));
    let g=title(h,`${n} equal risers between fixed landings`,s.count>0?`Number of Steps ${n} · ${h.fmt(r)} tile${r===1?'':'s'} per riser`:`Requested ${h.fmt(s.target)} · fitted ${h.fmt(r)} tiles per riser`);
    g+=h.poly(wall,'var(--rock)');
    g+=`<polygon points="${[...gp.map(([x,z])=>p(x,z)),p(8.8,-.55),p(-.7,-.55)].map(q=>q.join(',')).join(' ')}" fill="var(--grass)" fill-opacity=".38" stroke="none"/>`+path(gp.map(([x,z])=>p(x,z)),'var(--grass)',2,'6 3');
    for(let i=0;i<n;i++){g+=path([p(i*8/n,i*r),p(i*8/n,(i+1)*r)],s.risers==='rock'?'var(--rock-dark)':'var(--purple)',s.risers==='rock'?6:2.5)+path([p(i*8/n,(i+1)*r),p((i+1)*8/n,(i+1)*r)],'var(--purple)',2.5);}
    g+=h.line(...p(-.7,0),...p(0,0),'selected')+h.line(...p(8,s.rise),...p(8.8,s.rise),'selected')+h.circle(...p(0,0))+h.circle(...p(8,s.rise));
    g+=h.text(290,306,s.join?'Walls end on the ground that is there · none where the hill is higher':'Walls drop to the bottom landing height · buried or floating beside uneven ground','minor','middle');
    const fit=s.count>0?`Number of Steps ${n}: ${h.fmt(s.rise)} ÷ ${n} = ${h.fmt(r)} tile${r===1?'':'s'} per riser and ${h.fmt(8/n)} tiles per tread.`:`${h.fmt(s.rise)} ÷ ${h.fmt(s.target)} → ${n} steps after rounding. Actual riser = ${h.fmt(s.rise)} ÷ ${n} = ${h.fmt(r)} tile${r===1?'':'s'}. ${Math.abs(r-s.target)<.0001?'This target divides the rise exactly.':'The fitted height differs from the target so both landings still connect.'}`;
    return{graphic:h.svg(g,`${s.rise}-tile rise divided into ${n} steps of ${h.fmt(r)} tiles, ${s.risers==='rock'?'rock':'paving'} risers, join to ground ${s.join?'on':'off'}.`),status:`${fit} ${s.risers==='rock'?'Rock risers give each upright face the rock role, so the flight reads as blocks of stone.':'Paving risers share the treads’ surface.'} ${s.join?'Join to Ground ends the side walls on the real ground and makes no wall where the hill already stands higher than the step.':'Without Join to Ground the side walls always reach down to the bottom landing’s height.'} Values shown are rounded for readability.`};
   }
  },
  ramp:{
   defaults:{run:8,rise:3,surface:'grass',sides:true,shape:'straight',start:0,end:0},
   controls(s,h){return h.range('run','Horizontal run',4,12,s.run,1,' tiles')+h.range('rise','Rise',1,4,s.rise,.5,' tiles')+h.select('surface','Surface',[['grass','Grass Bank'],['paving','Paved Ramp']],s.surface)+h.select('shape','Slope Shape',[['straight','Straight'],['concave','Gentle Start'],['convex','Gentle Finish'],['s','S-Curve']],s.shape)+h.range('start','Flat Start',0,3,s.start,.5,' tiles')+h.range('end','Flat End',0,3,s.end,.5,' tiles')+h.check('sides','Side Walls',s.sides)+'<p class="control-help">Cross-section, lower run on the left. About one row per tile of slope; the real count follows Length Spacing.</p>';},
   draw(s,h){
    const ease={straight:u=>u,concave:u=>u*u,convex:u=>1-(1-u)**2,s:u=>u*u*(3-2*u)}[s.shape];
    let fa=s.start/s.run,fb=s.end/s.run;const over=fa+fb,capped=over>.8;if(capped){fa*=.8/over;fb*=.8/over;}
    const n=Math.max(4,Math.round(s.run*(1-fa-fb))),raw=[[0,0]];
    if(fa>0)raw.push([fa*s.run,0]);
    for(let k=1;k<=n;k++){const u=k/n;raw.push([(k===n?1-fb:fa+(1-fa-fb)*u)*s.run,s.rise*ease(u)]);}
    if(fb>0)raw.push([s.run,s.rise]);
    const p=(x,z)=>[80+x*34,266-z*41],pts=raw.map(([x,z])=>p(x,z)),end=p(s.run,s.rise);
    let steep=0;for(let k=1;k<raw.length;k++){const dx=raw[k][0]-raw[k-1][0],dz=raw[k][1]-raw[k-1][1];if(dx>1e-9)steep=Math.max(steep,Math.atan2(dz,dx)*180/Math.PI);}
    const even=Math.round(Math.atan2(s.rise,s.run)*180/Math.PI);steep=Math.round(steep);
    let g=title(h,'Same rise, more room to climb',`Steepest ${steep}° (1 in ${h.fmt(1/Math.tan(steep*Math.PI/180))}) · even slope ${even}°`);
    if(s.sides)g+=h.poly([...pts,p(s.run,0)],'var(--rock)');
    g+=path(pts,s.surface==='grass'?'var(--grass)':'var(--purple)',7);
    g+=path([p(0,0),p(s.run,0),end],'var(--muted)',1,'5 4');
    for(const q of pts.slice(1,-1))g+=h.line(q[0],q[1]-4,q[0],q[1]+4);
    g+=h.circle(...p(0,0))+h.circle(...end)+h.text(290,306,'Cross-section · grade is geometry, not a playability rating','minor','middle');
    const shapeNote={straight:'Straight spreads the rise evenly.',concave:'Gentle Start is gentle at the lower run and steepens toward the top.',convex:'Gentle Finish is steep at the bottom and flattens onto the upper run.',s:'S-Curve is gentle at both ends and steepest in the middle.'}[s.shape];
    const flat=s.start>0||s.end>0?` ${capped?'The landings are capped at 80% of the run together. ':''}Flat landings leave the slope less room, so it climbs more steeply.`:'';
    return{graphic:h.svg(g,`${s.surface} ramp, ${s.rise} rise over ${s.run} run, ${s.shape} shape, steepest ${steep} degrees.`),status:`Rise ÷ run = ${h.fmt(s.rise)} ÷ ${s.run}: an even slope would be ${even}°. ${shapeNote}${flat} ${steep>45?'Steeper than 45°: the tool warns here, since Spyro 1 walkable banks are 37° at the median. ':steep>even+.5?'Shaping only moves the climb around, so its steepest part is steeper than the even slope. ':''}${s.surface==='grass'?'Grass Bank':'Paved Ramp'} changes the surface role, not the angle. ${s.sides?'The shaded wedge represents an optional side wall.':'With Side Walls off, only the top slope is illustrated.'} Test actual movement in your game.`};
   }
  },
  bridge:{
   defaults:{arch:1,thickness:.5,kerb:.5,shape:'parabola',flat:0},
   controls(s,h){return h.range('arch','Arch',-.5,2,s.arch,.25,' tiles')+h.select('shape','Arch Shape',[['parabola','Parabola'],['circle','Round'],['peak','Pitched'],['plateau','Hump-back']],s.shape)+h.range('flat','Flat Ends',0,3,s.flat,.5,' tiles')+h.range('thickness','Thickness',0,1,s.thickness,.25,' tiles')+h.range('kerb','Kerb Height',0,1,s.kerb,.25,' tiles')+'<p class="control-help">Side elevation: eight-tile span, equal bank heights, one row per tile. Kerb Width is omitted from this view.</p>';},
   draw(s,h){
    const span=8-2*s.flat,fa=s.flat/8;
    const arch=(u)=>{if(s.shape==='circle'){const m=Math.abs(s.arch);if(m<1e-9||span<1e-9)return 0;if(m>=span/2)return Math.sqrt(Math.max(0,1-(2*u-1)**2));const R=(span*span/4+m*m)/(2*m),x=(u-.5)*span;return Math.max(0,Math.sqrt(Math.max(R*R-x*x,0))-(R-m))/m;}if(s.shape==='peak')return 1-Math.abs(2*u-1);if(s.shape==='plateau'){const w=Math.min(1,Math.min(u,1-u)/.3);return w*w*(3-2*w);}return 4*u*(1-u);};
    const lift=i=>{const f=i/8,u=Math.min(1,Math.max(0,(f-fa)/(1-2*fa)));return s.arch*arch(u);};
    const p=(x,z)=>[85+x*50,277-z*39],top=Array.from({length:9},(_,i)=>[i,1.5+lift(i)]),bottom=top.map(([x,z])=>[x,z-s.thickness]);
    let steep=0;for(let i=1;i<top.length;i++)steep=Math.max(steep,Math.atan2(Math.abs(top[i][1]-top[i-1][1]),1)*180/Math.PI);
    let g=title(h,'Shape the span while its attachments stay put','Deck = purple · underside = rock · kerb top = green');
    g+=h.poly([p(-.8,-.3),p(0,-.3),p(0,1.5),p(-.8,1.5)],'var(--rock-dark)')+h.poly([p(8,-.3),p(8.8,-.3),p(8.8,1.5),p(8,1.5)],'var(--rock-dark)');
    if(s.thickness)g+=h.poly([...top,...bottom.toReversed()].map(([x,z])=>p(x,z)),'var(--rock)');
    if(s.kerb){const edge=top.map(([x,z])=>[x,z+s.kerb]);g+=h.poly([...edge,...top.toReversed()].map(([x,z])=>p(x,z)),'var(--accent-soft)')+path(edge.map(([x,z])=>p(x,z)),'var(--accent)',2);}
    g+=path(top.map(([x,z])=>p(x,z)),'var(--purple)',3);
    for(let i=1;i<8;i++)g+=h.line(...p(...bottom[i]),...p(top[i][0],top[i][1]+s.kerb));
    const profile={parabola:'Arch varies as 4f(1 − f) along the span',circle:'A circular arc through both ends and the crown',peak:'Two straight slopes meeting at a ridge',plateau:'A flat crown with rounded shoulders'}[s.shape];
    g+=h.circle(...p(0,1.5),6)+h.circle(...p(8,1.5),6)+h.text(290,304,`${profile} · ends stay fixed`,'minor','middle');
    const shapeNote={parabola:'Parabola is the classic even arch.',circle:s.arch&&Math.abs(s.arch)>=span/2?'A round arch taller than half its span cannot be a circle, so it becomes the half-ellipse with the same crown.':'Round is a true circular arc.',peak:'Pitched climbs in a straight line to a ridge, the gentlest shape for the same Arch.',plateau:'Hump-back climbs quickly on its shoulders to a flat crown.'}[s.shape];
    return{graphic:h.svg(g,`Bridge with ${s.arch}-tile ${s.shape} arch, ${s.flat}-tile flat ends, ${s.thickness}-tile thickness and ${s.kerb}-tile kerbs.`),status:`The deck centre ${s.arch>=0?'rises':'sags'} ${h.fmt(Math.abs(s.arch))} tile${Math.abs(s.arch)===1?'':'s'} relative to the bank-to-bank line. ${shapeNote} ${s.flat>0?`Flat Ends keep ${h.fmt(s.flat)} tile${s.flat===1?'':'s'} level at each bank, so the arch has only ${h.fmt(span)} tiles and climbs more steeply. `:''}Steepest part about ${Math.round(steep)}°${steep>45?': the tool warns above 45°, since Spyro 1 walkable banks are 37° at the median':''}. Thickness extends ${h.fmt(s.thickness)} below the deck. Kerbs rise ${h.fmt(s.kerb)} above it. The real bridge also has width; inspect its ends and underside in 3D.`};
   }
  },
  tunnel:{
   defaults:{spacing:1.5,count:'equal'},
   controls(s,h){return h.range('spacing','Illustrated ring spacing',.5,3,s.spacing,.25,' tiles')+h.select('count','Opening vertex counts',[['equal','4 → 4'],['different','4 → 6']],s.count)+'<p class="control-help">Sampling model on a fixed bent route. The second view compares mouth outlines, not exact generated faces.</p>';},
   draw(s,h){
    const route=t=>[75+425*t,147-49*Math.sin(Math.PI*t)];
    const samples=Array.from({length:161},(_,i)=>route(i/160)),cum=[0];
    for(let i=1;i<samples.length;i++)cum.push(cum.at(-1)+Math.hypot(samples[i][0]-samples[i-1][0],samples[i][1]-samples[i-1][1]));
    const n=Math.max(1,pyRound(cum.at(-1)/43/s.spacing)),top=[],bottom=[];
    for(let i=0;i<=n;i++){const t=i/n,q=route(t),dx=425,dy=-49*Math.PI*Math.cos(Math.PI*t),l=Math.hypot(dx,dy),off=[-dy/l*22,dx/l*22];top.push([q[0]+off[0],q[1]+off[1]]);bottom.push([q[0]-off[0],q[1]-off[1]]);}
    let g=title(h,'More sections along the route',`${n} longitudinal intervals in this sampling model`);
    g+=h.poly([...top,...bottom.toReversed()],'var(--rock)');
    for(let i=0;i<=n;i++)g+=h.line(...top[i],...bottom[i],i===0||i===n?'selected':'wire');
    const ring=(cx,sides)=>Array.from({length:sides},(_,i)=>[cx+31*Math.cos(2*Math.PI*i/sides+Math.PI/4),239+31*Math.sin(2*Math.PI*i/sides+Math.PI/4)]);
    g+=h.poly(ring(150,4),'var(--paper)')+h.poly(ring(430,s.count==='equal'?4:6),'var(--paper)')+h.text(290,242,'original mouths stay put','minor','middle')+h.text(150,293,'4 vertices','minor','middle')+h.text(430,293,s.count==='equal'?'4 vertices':'6 vertices','minor','middle');
    return{graphic:h.svg(g,`Tunnel teaching route with ${n} intervals and ${s.count==='equal'?'equal':'different'} mouth counts.`),status:`Smaller spacing adds longitudinal sections. With explicit Ring Detail 1, ${s.count==='equal'?'equal opening counts can join with quads.':'4 and 6 use a common count of 12, with triangles at the mouths.'} The default Ring Detail 0 adds points around wider sections and reduces them around narrower ones. This fixed-route diagram does not predict that topology, bends or seam matching.`};
   }
  },
  lattice:{
   defaults:{shift:.5,frozen:null},
   controls(s,h){return h.range('shift','Upper row sideways',-1.5,1.5,s.shift,.25,' tiles')+h.button('freeze','Freeze a teaching copy')+(s.frozen!==null?h.button('clear-copy','Remove teaching copy'):'')+'<p class="control-help">Linear two-layer cage, side view. Dashed = undeformed source. Purple = cage. The copy is drawn separately.</p>';},
   action(s,a){if(a==='freeze')s.frozen=s.shift;if(a==='clear-copy')s.frozen=null;},
   draw(s,h){
    let g=title(h,'Move cage points, keep the source available',s.frozen===null?'Freeze a copy, then continue changing the live shape.':'The saved silhouette stays fixed while the live cage moves.');
    const draw=(cx,shift,cage)=>{
     const p=(x,z)=>[cx+x*37,280-z*30],points=[p(-1,0),p(1,0),p(1+shift,6),p(-1+shift,6)];
     let a=path([p(-1,0),p(1,0),p(1,6),p(-1,6),p(-1,0)],'var(--muted)',1,'4 4')+h.poly(points,cage?'var(--rock)':'var(--accent-soft)');
     for(let i=1;i<6;i++)a+=h.line(...p(-1+shift*i/6,i),...p(1+shift*i/6,i));
     if(cage){a+=path([...points,points[0]],'var(--purple)',2);for(const z of [0,6])for(const x of [-1,0,1])a+=h.circle(...p(x+shift*z/6,z),4);}
     return a;
    };
    g+=draw(170,s.shift,true)+h.text(170,305,'live mesh + cage','minor','middle');
    if(s.frozen!==null)g+=draw(410,s.frozen,false)+h.text(410,305,`copy at ${h.fmt(s.frozen)} tile shift`,'minor','middle');
    else g+=h.text(410,189,'No copy yet','minor','middle');
    return{graphic:h.svg(g,`Live cage shift ${s.shift} tiles. ${s.frozen===null?'No copy.':`Frozen copy remains at ${s.frozen} tiles.`}`),status:`Live upper row: ${h.fmt(s.shift)} tile shift. ${s.frozen===null?'Freeze a teaching copy to compare later edits.':`Copy captured at ${h.fmt(s.frozen)} tile shift and no longer follows this cage.`} In Blender, select the deformed mesh before Convert to Mesh Copies. This two-layer Linear model omits the cage’s depth.`};
   }
  }
 });
})();
