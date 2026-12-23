"use strict";
(() => {
 const polyline=(p,color='var(--purple)',width=2,dash='')=>`<polyline points="${p.map(v=>v.join(',')).join(' ')}" fill="none" stroke="${color}" stroke-width="${width}" ${dash?`stroke-dasharray="${dash}"`:''} stroke-linejoin="round"/>`;
 const ring=(n,r,z)=>Array.from({length:n},(_,i)=>{const a=i*2*Math.PI/n+Math.PI/8;return[Math.cos(a)*r,Math.sin(a)*r,z];});
 const mapRing=(r,p)=>r.map(q=>p(...q));
 function connect(a,b,project,fill,h){
  const faces=a.map((v,i)=>{const j=(i+1)%a.length;const points=[v,a[j],b[j],b[i]];return{points,depth:points.reduce((s,p)=>s+p[0]+p[1],0)};});
  return faces.sort((a,b)=>a.depth-b.depth).map(f=>h.poly(f.points.map(v=>project(...v)),fill)).join('');
 }
 function sampleAlong(points,n){
  const cum=[0];for(let i=1;i<points.length;i++)cum.push(cum.at(-1)+Math.hypot(points[i][0]-points[i-1][0],points[i][1]-points[i-1][1]));
  const out=[];for(let k=0;k<n;k++){const d=cum.at(-1)*k/(n-1);let j=0;while(j<points.length-2&&cum[j+1]<d)j++;const t=(d-cum[j])/(cum[j+1]-cum[j]||1);out.push([points[j][0]+(points[j+1][0]-points[j][0])*t,points[j][1]+(points[j+1][1]-points[j][1])*t]);}return out;
 }
 Object.assign(window.PS1_MORE_LABS,{
  roof:{
   defaults:{shape:'cone',height:2.5,overhang:.4,rings:3},
   controls(s,h){return h.select('shape','Roof shape',[['cone','Cone'],['dome','Dome']],s.shape)+h.range('height','Roof height',1,4,s.height,.5,' tiles')+h.range('overhang','Eave overhang',0,1,s.overhang,.1,' tiles')+h.range('rings','Intermediate rings',0,6,s.rings,1);},
   draw(s,h){
    const p=(x,y,z)=>[285+(x-y)*47,277+(x+y)*15-z*26];
    const n=8,base=ring(n,1.3,0),wall=ring(n,1.3,3),eave=ring(n,1.3+s.overhang,3);
    let g=h.text(35,43,'A roof connected to its supporting outline');
    g+=connect(base,wall,p,'var(--rock)',h);
    if(s.overhang>0)g+=connect(wall,eave,p,'var(--rock-dark)',h);
    let prior=eave;
    for(let k=1;k<=s.rings+1;k++){
     const f=k/(s.rings+1),a=s.shape==='dome'?Math.cos(f*Math.PI/2):1-f,b=s.shape==='dome'?Math.sin(f*Math.PI/2):f;
     const next=ring(n,(1.3+s.overhang)*a,3+s.height*b);
     g+=connect(prior,next,p,'var(--purple-soft)',h);prior=next;
    }
    g+=h.poly(mapRing(wall,p),'none','selected');
    g+=h.text(43,82,'purple: attachment outline','minor')+h.text(290,309,'Simplified octagonal tower · the practice footprint has its own outline','minor','middle');
    return{graphic:h.svg(g,`${s.shape} roof ${s.height} tiles above the eave, ${s.overhang} tile overhang, ${s.rings} intermediate rings.`),status:`The tower’s attachment outline stays fixed. ${s.overhang===0?'With no overhang, the roof begins directly on it.':`The eave reaches ${h.fmt(s.overhang)} tile beyond the simplified wall footprint.`} Height ${h.fmt(s.height)} rises from the eave; Eave Drop is held at zero here. ${s.rings===0?'Zero rings leaves a fan directly to the apex.':'The final ring still ends in a triangle fan at the apex.'}`};
   }
  },
  hill:{
   defaults:{shape:'hill',height:2,rings:3},
   controls(s,h){return h.select('shape','Shape and role',[['hill','Hill · grass'],['peak','Peak · rock']],s.shape)+h.range('height','Height',.5,4,s.height,.5,' tiles')+h.range('rings','Intermediate rings',1,6,s.rings);},
   draw(s,h){
    const p=(x,y,z)=>[285+(x-y)*39,247+(x+y)*12-z*38],n=10;
    let g=h.text(35,43,'The selected footprint stays joined to the ground');
    g+=h.poly([[-3,-2,0],[3,-2,0],[3,2,0],[-3,2,0]].map(v=>p(...v)),'var(--accent-soft)');
    const base=ring(n,2,0);let prior=base;
    for(let k=1;k<=s.rings+1;k++){
     const f=k/(s.rings+1),z=s.shape==='hill'?f*f*(3-2*f):Math.pow(f,1.3);
     const next=ring(n,2*(1-f),s.height*z);
     g+=connect(prior,next,p,s.shape==='hill'?'var(--grass)':'var(--rock)',h);prior=next;
    }
    g+=h.poly(mapRing(base,p),'none','selected')+h.text(290,308,'Circular teaching footprint · boundary fixed at its original elevation','minor','middle');
    return{graphic:h.svg(g,`${s.shape} of height ${s.height}, using ${s.rings} rings inside a fixed boundary.`),status:`${s.shape==='hill'?'Hill gives a rounded rise and grass roles.':'Peak gives a sharper rise and rock roles.'} The ${h.fmt(s.height)}-tile rise changes the interior, while the purple foot stays put. ${s.rings} ring${s.rings===1?'':'s'} refine the profile; the top still ends in a fan. This does not certify a playable slope.`};
   }
  },
  heights:{
   defaults:{mode:'ramp',target:'average',step:.5,rise:1.5,pivot:'centre',bumps:false},
   controls(s,h){return h.select('mode','Height operation',[['original','Original heights'],['level','Level'],['ramp','Ramp'],['slope','Slope'],['steps','Steps']],s.mode)+(s.mode==='level'?h.select('target','Level To',[['active','Active first vertex'],['average','Average'],['lowest','Lowest'],['highest','Highest']],s.target):s.mode==='steps'?h.range('step','Custom step size',.25,1,s.step,.25,' tiles'):s.mode==='slope'?h.range('rise','Total Rise',0,3,s.rise,.25,' tiles')+h.select('pivot','Keeps Its Height',[['centre','Middle'],['low','Downhill Edge'],['high','Uphill Edge']],s.pivot)+h.check('bumps','Keep Bumps',s.bumps):'')+'<p class="control-help">Only Z changes in this row. Dashed = starting shape; purple = result.</p>';},
   draw(s,h){
    const original=[.35,1.15,.8,2.3,1.7,2.8],target={active:original[0],average:original.reduce((a,b)=>a+b)/original.length,lowest:Math.min(...original),highest:Math.max(...original)}[s.target];
    let values=[...original];if(s.mode==='level')values.fill(target);if(s.mode==='ramp')values=values.map((_,i)=>original[0]+(original.at(-1)-original[0])*i/(values.length-1));if(s.mode==='steps')values=values.map(x=>Math.round(x/s.step)*s.step);
    if(s.mode==='slope'){const grade=s.rise/5,mean=original.reduce((a,b)=>a+b)/original.length,[dRef,zRef]={centre:[2.5,mean],low:[0,Math.min(...original)],high:[5,Math.max(...original)]}[s.pivot];values=original.map((z,i)=>(s.bumps?z:zRef)+grade*(i-dRef));}
    const p=(x,z)=>[80+x*83,266-z*57];let g=h.text(35,43,'A selected row viewed from the side');
    for(let z=0;z<=3;z++){g+=h.line(65,266-z*57,530,266-z*57)+h.text(45,271-z*57,String(z),'minor');}
    g+=polyline(original.map((z,i)=>p(i,z)),'var(--muted)',1.5,'5 5');
    g+=polyline(values.map((z,i)=>p(i,z)));
    values.forEach((z,i)=>{g+=h.circle(...p(i,z),5)+h.text(p(i,z)[0],p(i,z)[1]-13,h.fmt(z),'','middle');});
    g+=h.text(290,305,'Height in tiles · plan positions are unchanged','minor','middle');
    const statuses={original:'The original heights are uneven. Choose Level, Ramp or Steps to compare how the same selected vertices move.',level:`All selected vertices move to ${h.fmt(target)} tiles. ${s.target==='active'?'The first vertex is the active reference in this illustration.':'No new vertices or faces are added.'}`,ramp:'Intermediate Z values interpolate between the two endpoint heights. The direction is established in plan; an active vertex can determine which end the real tool starts from.',slope:`Every vertex moves onto one ${s.bumps?'tilted line that keeps its own bumps':'even slope'} rising ${h.fmt(s.rise)} tile${s.rise===1?'':'s'} toward the right (about ${h.fmt(Math.atan(s.rise/5)*180/Math.PI)}°). ${{centre:'Middle keeps the average height: the left end goes down and the right end goes up.',low:'Downhill Edge keeps the lowest height at the left end, so nothing is dug below it.',high:'Uphill Edge keeps the highest height at the right end, so nothing rises above it.'}[s.pivot]} ${s.bumps?'Keep Bumps adds the slope on top of each vertex’s own height.':'Without Keep Bumps the starting variation is flattened away.'}`,steps:`Each height rounds to a multiple of ${h.fmt(s.step)} tile. Existing connecting edges can still slope: this is height snapping, not a generated stair flight.`};
    return{graphic:h.svg(g,`${s.mode} operation; resulting heights ${values.map(h.fmt).join(', ')} tiles.`),status:statuses[s.mode]};
   }
  },
  'curve-points':{
   defaults:{mode:'even'},
   controls(s,h){return h.select('mode','Compare the point layout',[['original','Original run'],['even','Even Out'],['straight','Straighten'],['snap','Snap to illustrated grid']],s.mode)+'<p class="control-help">This is a control polygon in plan view, not an evaluated Bézier curve. All five points are selected.</p>';},
   draw(s,h){
    const original=[[.3,.4],[.8,2.8],[1.5,3.2],[5.4,2.1],[7.2,.7]],p=([x,y])=>[74+x*56,272-y*49];
    let points=original.map(v=>[...v]);if(s.mode==='even')points=sampleAlong(original,5);if(s.mode==='straight')points=points.map((_,i)=>[original[0][0]+(original[4][0]-original[0][0])*i/4,original[0][1]+(original[4][1]-original[0][1])*i/4]);if(s.mode==='snap')points=points.map(([x,y])=>[Math.round(x*2)/2,Math.round(y*2)/2]);
    let g=h.text(35,43,'Same point count · a different distribution');
    if(s.mode==='snap'){for(let x=0;x<=8;x+=.5)g+=h.line(...p([x,0]),...p([x,3.5]));for(let y=0;y<=3.5;y+=.5)g+=h.line(...p([0,y]),...p([8,y]));}
    g+=polyline(original.map(p),'var(--muted)',1.5,'5 5')+polyline(points.map(p),'var(--purple)',2.5);
    points.forEach((v,i)=>{const q=p(v);g+=`<circle cx="${q[0]}" cy="${q[1]}" r="${i===0||i===4?7:5}" fill="${i===0||i===4?'var(--paper)':'var(--purple)'}" stroke="var(--purple)" stroke-width="2"/>`;});
    g+=h.text(290,307,s.mode==='snap'?'Snap affects endpoints too':'Outlined ends stay fixed for Even Out and Straighten','minor','middle');
    const messages={original:'The interior points are unevenly distributed. There are five selected control points; no surface sampling or added points are shown.',even:'Interior points are resampled at equal distances along the original control polygon. The endpoints remain fixed, but the resulting Bézier curve can change.',straight:'Interior points move onto the line between the selected run’s endpoints. This intentionally straightens that part of the route.',snap:'All selected points round to this half-unit teaching grid, including the endpoints. Blender uses the actual scene lattice; Plan Only keeps heights unchanged.'};
    return{graphic:h.svg(g,`Open five-point control polygon after ${s.mode}.`),status:messages[s.mode]};
   }
  },
  'mountain-edges':{
   defaults:{tiers:3,taper:.8,ledge:1},
   controls(s,h){return h.range('tiers','Tiers',1,5,s.tiers)+h.range('taper','Tier Taper',.5,1.2,s.taper,.1,'×')+h.range('ledge','Ledge depth',0,2,s.ledge,.25,' tiles')+'<p class="control-help">Total Height = 6 tiles. Direction Up, Lean 10°, Top Open. Each tier may contain several actual wall rows.</p>';},
   draw(s,h){
    const weights=Array.from({length:s.tiers},(_,i)=>s.taper**i),sum=weights.reduce((a,b)=>a+b),heights=weights.map(w=>6*w/sum),p=(x,z)=>[96+x*42,274-z*31];
    const outline=[[0,0]],ledges=[];let x=0,z=0;
    heights.forEach((v,i)=>{x+=v*Math.tan(Math.PI/18);z+=v;outline.push([x,z]);if(i<heights.length-1){const a=[x,z];x+=s.ledge;const b=[x,z];outline.push(b);ledges.push([a,b]);}});
    let g=h.text(35,43,'Six tiles shared between the tiers');
    g+=h.poly([...outline,[x,0]].map(v=>p(...v)),'var(--rock)');
    for(const[a,b]of ledges)g+=polyline([p(...a),p(...b)],'var(--grass)',5);
    g+=h.line(...p(-1,0),...p(0,0),'selected')+h.circle(...p(0,0),6);
    g+=h.text(42,292,'selected starting edge','minor')+h.text(490,100,'6 tiles','','middle')+h.line(490,115,490,273);
    g+=h.text(290,312,'Cross-section schematic · green shelves sit between rock tiers','minor','middle');
    return{graphic:h.svg(g,`${s.tiers} mountain tiers with heights ${heights.map(h.fmt).join(', ')}, total 6 tiles, ledge depth ${s.ledge}.`),status:`Tier heights from the selected edge: ${heights.map(v=>h.fmt(v)).join(' + ')} ≈ 6 tiles (rounded labels). ${s.taper===1?'The tiers are equal.':`Each tier is ${h.fmt(s.taper*100)}% of the preceding tier.`} ${s.ledge===0?'There are no horizontal ledges at zero depth.':'Ledge Depth adds horizontal space; it does not increase the total rise.'}`};
   }
  },
  'path-profiles':{
   defaults:{profile:'ledge',width:4,segments:3},
   controls(s,h){return h.select('profile','Profile',[['flat','Flat'],['ledge','Ledge'],['trough','Trough'],['tube','Tube']],s.profile)+h.range('width','Illustrated width',2,6,s.width,.5,' tiles')+h.range('segments',s.profile==='tube'?'Illustrated tube sides':'Width segments',s.profile==='tube'?4:1,s.profile==='tube'?12:6,s.segments,1);},
   changed(s,key){if(key==='profile')s.segments=s.profile==='tube'?8:3;},
   draw(s,h){
    const cx=168,cy=180,w=s.width*27,hh=53,bank=Math.min(27,w*.4);let pts=[];
    if(s.profile==='flat')pts=[[cx-w/2,cy],[cx+w/2,cy]];
    if(s.profile==='ledge')pts=[[cx-w/2,cy+hh],[cx-w/2,cy],[cx+w/2,cy],[cx+w/2,cy+hh]];
    if(s.profile==='trough')pts=[[cx-w/2,cy-hh],[cx-w/2+bank,cy],[cx+w/2-bank,cy],[cx+w/2,cy-hh]];
    if(s.profile==='tube')pts=Array.from({length:s.segments+1},(_,i)=>[cx+Math.cos(i*2*Math.PI/s.segments)*w/2,cy+Math.sin(i*2*Math.PI/s.segments)*w/2]);
    let g=h.text(168,54,'Cross-section','','middle')+h.text(435,54,'Same route','','middle');
    g+=polyline(pts,'var(--purple)',4);
    if(s.profile!=='tube'){const bed=s.profile==='trough'?w-2*bank:w;for(let i=0;i<=s.segments;i++)g+=h.circle(cx-bed/2+bed*i/s.segments,cy,4);}
    const route=Array.from({length:24},(_,i)=>{const t=i/23;return[353+t*156,230-Math.sin(t*Math.PI)*105];});
    g+=polyline(route,'var(--grass)',s.width*6)+polyline(route,'var(--ink)',1.2);
    g+=h.text(168,289,`${h.fmt(s.width)}-tile illustrative span`,'minor','middle')+h.text(435,289,'guide controls the route','minor','middle');
    const messages={flat:'Flat sweeps a strip along the guide.',ledge:'Ledge adds sides dropping below the top strip.',trough:'Trough has banks around a lower bed.',tube:'Tube is a closed cross-section; it is not the spline-cave floor workflow.'};
    return{graphic:h.svg(g,`${s.profile} cross-section ${s.width} tiles wide with ${s.segments} ${s.profile==='tube'?'sides':'width segments'}, following a fixed route.`),status:`${messages[s.profile]} ${s.profile==='tube'?'Tube Sides changes the polygon around its perimeter.':'Width Segments adds divisions across the span; Segment Length separately controls divisions along the route.'} The path view is a schematic band, not the generated topology.`};
   }
  },
  'curve-array':{
   defaults:{length:12,bend:1,cuts:2},
   controls(s,h){return h.range('length','Illustrated guide length',6,16,s.length,2,' tiles')+h.range('bend','Route bend',0,2,s.bend,.25)+h.range('cuts','Length divisions / module',1,4,s.cuts,1)+'<p class="control-help">A two-tile module is repeated in this schematic. Actual Fit Curve counts depend on the source and curve dimensions.</p>';},
   draw(s,h){
    const n=Math.floor(s.length/2),centre=Array.from({length:100},(_,i)=>{const t=i/99;return[65+t*s.length*27,223-Math.sin(t*Math.PI)*s.bend*57];}),sample=sampleAlong(centre,n*s.cuts+1);
    let g=h.text(35,43,'Repeat the module, then deform the repeated strip');
    for(let i=0;i<sample.length-1;i++){
     const a=sample[i],b=sample[i+1],module=Math.floor(i/s.cuts);
     g+=h.poly([[a[0],a[1]-18],[b[0],b[1]-18],[b[0],b[1]+18],[a[0],a[1]+18]],module%2?'var(--rock)':'var(--accent-soft)');
    }
    for(let i=0;i<=n;i++){const p=sample[Math.min(i*s.cuts,sample.length-1)];g+=h.line(p[0],p[1]-19,p[0],p[1]+19,'selected');}
    g+=h.text(65,279,'local +X module →','minor')+h.text(290,307,'Purple divisions: module boundaries · thin lines: bend resolution','minor','middle');
    return{graphic:h.svg(g,`${n} illustrative repeated modules with ${s.cuts} subdivisions each, route length setting ${s.length}, bend ${s.bend}.`),status:`This diagram shows ${n} repeated two-tile modules with ${s.cuts} lengthwise division${s.cuts===1?'':'s'} each. More cuts let each module turn in smaller increments. In Blender, inspect the actual seam alignment and far end; Merge Seams does not fix incompatible boundary shapes.`};
   }
  },
  'shape-modifiers':{
   defaults:{strength:.2,visible:true,frozen:null},
   controls(s,h){return h.range('strength','Illustrated source strength',0,.5,s.strength,.05)+h.check('visible','Show live modifier',s.visible)+`<div class="button-stack">${h.button('freeze-example','Freeze current result','wide')}</div><p class="control-help">After freezing, change the source strength. The frozen shape keeps the value it captured. This is a teaching comparison, not a Blender modifier calculation.</p>`;},
   action(s,a){if(a==='freeze-example')s.frozen=s.visible?s.strength:0;},
   draw(s,h){
    const cols=[{x:37,name:'Base mesh',value:0},{x:223,name:'Live result',value:s.visible?s.strength:0},{x:410,name:'Frozen copy',value:s.frozen}];let g='';
    for(const c of cols){g+=h.text(c.x+64,54,c.name,'','middle');if(c.value===null){g+=h.text(c.x+65,163,'Freeze to compare','minor','middle');continue;}
     const p=(x,y)=>[c.x+x*30+y*4,105+y*37-(y>1?Math.sin(x*1.6+y)*c.value*51:0)];
     for(let y=0;y<3;y++)for(let x=0;x<4;x++)g+=h.poly([p(x,y),p(x+1,y),p(x+1,y+1),p(x,y+1)],y===0?'var(--grass)':'var(--rock)');
     g+=h.text(c.x+66,272,c===cols[0]?'editable source':`${h.fmt(c.value)} strength`,'minor','middle');
    }
    g+=h.text(290,309,'Grass boundary held · free rock vertices displaced illustratively','minor','middle');
    return{graphic:h.svg(g,`Base mesh, ${s.visible?'visible':'hidden'} live modifier at strength ${s.strength}, frozen copy ${s.frozen===null?'not yet made':`at strength ${s.frozen}`}.`),status:s.frozen===null?'Change the live strength, then freeze a copy to compare. Modifier visibility changes the evaluated result without deleting the base mesh.':`The frozen copy captured strength ${h.fmt(s.frozen)}. The source is now ${h.fmt(s.strength)}${s.visible?' with its modifier visible':' with its modifier hidden'}. Changing the live source does not change that existing frozen copy.`};
   }
  }
 });
})();
