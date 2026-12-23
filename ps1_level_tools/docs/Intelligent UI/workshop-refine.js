"use strict";
(() => {
 const line=(pts,color='var(--purple)',width=2,dash='')=>`<polyline points="${pts.map(p=>p.join(',')).join(' ')}" fill="none" stroke="${color}" stroke-width="${width}" ${dash?`stroke-dasharray="${dash}"`:''} stroke-linejoin="round"/>`;
 const widths=[2,2,2,1,1,1,2,2,2];
 const smooth=t=>{t=Math.max(0,Math.min(1,t));return t*t*(3-2*t);};
 Object.assign(window.PS1_MORE_LABS,{
  'path-width':{
   defaults:{mode:'value',width:3,factor:1.25,blend:2,anchor:'centre'},
   controls(s,h){return h.select('mode','Width mode',[['value','Set Width'],['factor','Scale Width']],s.mode)+(s.mode==='value'?h.range('width','Target width',1,4,s.width,.25,' tiles'):h.range('factor','Width Factor',.5,1.5,s.factor,.05,'×'))+h.range('blend','Blend at Ends',0,6,s.blend,1,' tiles')+h.select('anchor','Illustrated attachment',[['centre','Neither side attached'],['left','Left rail attached'],['both','Both rails attached']],s.anchor);},
   draw(s,h){
    const output=widths.map((w,i)=>{if(i===0||i===8||s.anchor==='both')return w;const target=s.mode==='value'?s.width:w*s.factor,weight=s.blend?smooth(Math.min(i,8-i)/s.blend):1;return w+(target-w)*weight;});
    const p=(i,x)=>[78+i*53,194+x*21],rail=(w,i,side,original=false)=>p(i,s.anchor==='left'?(side===-1?-widths[i]/2:-widths[i]/2+w):side*w/2);
    let g=h.text(35,43,'Width changes between fixed end rows')+h.text(35,65,'Plan view · dashed rails show the original shape','minor');
    const a=output.map((w,i)=>rail(w,i,-1)),b=output.map((w,i)=>rail(w,i,1));g+=h.poly([...a,...b.toReversed()],'var(--purple-soft)');
    for(const side of [-1,1])g+=line(widths.map((w,i)=>rail(w,i,side,true)),'var(--muted)',1.5,'5 4');
    for(let i=0;i<9;i++){g+=h.line(...a[i],...b[i],i===0||i===8?'selected':'wire');g+=h.text(78+i*53,281,h.fmt(output[i]),'minor','middle');}
    if(s.anchor==='left'||s.anchor==='both')g+=line(a,'var(--accent)',4);
    if(s.anchor==='both')g+=line(b,'var(--accent)',4);
    g+=h.text(290,308,'Numbers = resulting row widths in tiles · green = anchored rail','minor','middle');
    return{graphic:h.svg(g,`Resulting width rows ${output.map(h.fmt).join(', ')} tiles; ${s.anchor} attachment.`),status:s.anchor==='both'?'Both rails are attached in this model, so all rows stay pinned. The real tool refuses when no width change is possible.':`The two ends remain 2 tiles wide. ${s.anchor==='left'?'The attached left rail stays put while the free rail moves.':'Both rails move around their row centre.'} ${s.mode==='value'?'Set Width aims for one target.':'Scale Width multiplies each original width.'} A ${s.blend}-tile blend can limit the achieved change. Blender also protects ports and shared interior vertices.`};
   }
  },
  'cave-surfaces':{
   defaults:{part:'floor',scope:'visible',limit:45},
   controls(s,h){return h.select('part','Surface',[['floor','Floor'],['wall','Walls'],['ceiling','Ceiling']],s.part)+h.select('scope','Look At',[['visible','Visible Faces'],['selected','Selected cave region']],s.scope)+h.range('limit','Floor / Ceiling Limit',15,75,s.limit,5,'°')+'<p class="control-help">Six teaching faces. The selected-region example includes the cave samples but excludes the outside floor.</p>';},
   draw(s,h){
    const faces=[['Cave floor',0,'up',true],['Banked floor',40,'up',true],['Side wall',90,'up',true],['Vault face',20,'down',true],['Steep roof',60,'down',true],['Outside floor',0,'up',false]];
    let g=h.text(35,43,'Classify direction, then apply the scope')+h.text(35,65,'Faces behind the roof can still be unhidden candidates','minor');let found=[];
    faces.forEach(([name,angle,facing,inCave],i)=>{const type=angle>s.limit?'wall':facing==='up'?'floor':'ceiling',candidate=s.scope==='visible'||inCave,match=candidate&&type===s.part,x=40+(i%3)*172,y=91+Math.floor(i/3)*104;if(match)found.push(name);g+=`<rect x="${x}" y="${y}" width="155" height="88" rx="6" fill="${match?'var(--purple-soft)':'var(--paper)'}" stroke="${match?'var(--purple)':'var(--line)'}" stroke-width="${match?2:1}"/>`;g+=h.text(x+12,y+23,name)+h.text(x+12,y+45,`${angle}° · ${angle===90?'side-facing':facing==='up'?'up-facing':'down-facing'}`,'minor')+h.text(x+12,y+67,candidate?(match?'selected':`classed as ${type}`):'outside scope','minor');});
    g+=h.text(290,306,'The slope limit is measured away from horizontal','minor','middle');
    return{graphic:h.svg(g,`${s.part} with ${s.limit}-degree limit: ${found.join(', ')||'no matching faces'}.`),status:`${found.length} teaching faces selected: ${found.join(', ')||'none'}. ${s.scope==='visible'?'Visible Faces includes the outside floor because it is unhidden in the same mesh.':'Selected Faces only filters the input region. Reselect that whole region before testing another category.'} In Blender, correct normals are essential to the classification.`};
   }
  },
  'route-clearance':{
   defaults:{width:2,slope:35,headroom:2,obstacle:true,select:true},
   controls(s,h){return h.range('width','Minimum Width',0,3,s.width,.5,' tiles')+h.range('slope','Maximum Slope',5,40,s.slope,5,'°')+h.range('headroom','Required headroom',0,3,s.headroom,.5,' tiles')+h.check('obstacle','Overhang visible in this mesh',s.obstacle)+h.check('select','Select Problem Faces',s.select)+'<p class="control-help">Teaching values: 8° on each face, middle clearance 1.5 tiles. Red = findings; purple outline = current selection.</p>';},
   draw(s,h){
    const w=[2,2.5,3,3,3,3,3,2.5,2],p=(i,x)=>[78+i*53,176+x*19],findings=new Set(),narrow=new Set(),steep=new Set(),low=new Set();
    for(let i=0;i<8;i++)for(let side=0;side<2;side++){const id=i*2+side;if(s.width>0&&Math.min(w[i],w[i+1])<s.width)narrow.add(id);if(8>s.slope)steep.add(id);if(s.headroom>0&&s.obstacle&&s.headroom>1.5&&(i===3||i===4))low.add(id);}
    for(const set of [narrow,steep,low])for(const id of set)findings.add(id);
    let g=h.text(35,43,'A complete strip becomes a findings selection')+h.text(35,65,'Plan view · sixteen quads, with a low middle overhang','minor');
    for(let i=0;i<8;i++)for(let side=0;side<2;side++){const id=i*2+side,a=side===0?-1:0,b=side===0?0:1,points=[p(i,a*w[i]/2),p(i+1,a*w[i+1]/2),p(i+1,b*w[i+1]/2),p(i,b*w[i]/2)];g+=h.poly(points,findings.has(id)?'var(--warning-soft, #efb8ac)':'var(--paper)');if(!s.select||findings.size===0||findings.has(id))g+=h.poly(points,'none','selected');}
    if(s.obstacle)g+=`<rect x="${78+3*53}" y="122" width="106" height="108" fill="none" stroke="var(--rock-dark)" stroke-width="2" stroke-dasharray="6 4"/>`;
    const selected=s.select&&findings.size?findings.size:16;g+=h.text(290,266,`${narrow.size} narrow · ${steep.size} steep · ${low.size} low-headroom`,'','middle')+h.text(290,297,`${selected} faces remain selected after this illustrated check`,'minor','middle');
    return{graphic:h.svg(g,`${findings.size} findings; ${selected} selected faces after checking.`),status:`${narrow.size} narrow, ${steep.size} steep and ${low.size} low-headroom teaching faces. ${selected===16?'The complete input selection remains available.':'The selection now contains findings only: restore all 16 faces before another fresh full-route check.'} ${s.headroom===0?'Headroom checking is disabled.':!s.obstacle?'There is no visible overhead candidate in this active-mesh model.':'The overhang is an unselected candidate; separate objects and hidden faces would be outside this check.'}`};
   }
  }
 });
})();
