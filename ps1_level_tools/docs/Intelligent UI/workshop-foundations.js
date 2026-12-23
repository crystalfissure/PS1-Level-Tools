"use strict";
(() => {
 Object.assign(window.PS1_MORE_LABS,{
  'getting-started':{
   defaults:{target:'object',selection:'face',match:false},
   controls(s,h){return h.select('target','Editing target',[['object','Object Mode'],['curve','Curve Edit Mode'],['mesh','Mesh Edit Mode']],s.target)+(s.target==='mesh'?h.select('selection','Mesh selection',[['vertex','Vertices · 1'],['edge','Edges · 2'],['face','Faces · 3']],s.selection)+h.check('match','Match Tools to Select Mode',s.match):'');},
   draw(s,h){
    const data={object:['Place or rebuild a whole piece','Select its main/root object','Room, ground and curve creation'],curve:['Shape a guide','Select centre points and handles','Height, handles and Bake and Edit Mesh'],mesh:['Edit the actual mesh',`Select ${s.selection==='vertex'?'vertices':s.selection==='edge'?'edges':'faces'}`,'Builders consume the selected elements']}[s.target];
    let g=h.text(40,52,data[0]);
    g+=h.poly([[90,120],[300,100],[485,190],[245,220]],'var(--accent-soft)');
    if(s.target==='curve')for(const p of [[90,120],[245,155],[485,190]])g+=h.circle(...p,7)+h.line(p[0]-28,p[1]+20,p[0]+28,p[1]-20);
    else if(s.target==='mesh'){g+=h.line(190,110,355,206)+h.line(300,100,390,205);for(const p of [[90,120],[300,100],[485,190],[245,220]])g+=h.circle(...p,s.selection==='vertex'?8:3);}
    g+=h.text(290,265,data[1],'','middle')+h.text(290,294,data[2],'minor','middle');
    return{graphic:h.svg(g,data.join('. ')),status:s.target==='mesh'?(s.match?'Matching filters the visible builder groups to your select mode.':'With matching off, all builder groups remain available.')+' Whole-piece panels step aside in mesh Edit Mode; showing them does not change the selection a tool needs.':'Check the active object and mode before using Tab. F9 belongs to the last operation in this session; reopening a file does not restore it.'};
   }
  },
  'nested-regions':{
   defaults:{kind:'land',height:1,course:1},
   controls(s,h){return h.select('kind','Inner region',[['land','Land terrace'],['hole','Hole'],['water','Water basin']],s.kind)+(s.kind==='land'?h.range('height','Inner level',.5,3,s.height,.5,' tiles')+h.range('course','Wall Course',.5,2,s.course,.5,' tiles'):'<p class="control-help">Hole leaves no inner land/water floor. Water uses a separate surface; the teaching basin is one tile below the outer Land.</p>');},
   draw(s,h){
    const base=190,y=s.kind==='land'?base-s.height*28:s.kind==='water'?218:246,rows=s.kind==='land'?Math.max(1,Math.ceil(s.height/s.course)):1;
    let g=h.text(35,43,'Cross-section through two nested curves')+h.text(35,65,'Outer Land remains at level 0','minor');
    g+=h.line(55,base,185,base)+h.line(395,base,525,base)+h.line(185,base,185,y)+h.line(395,base,395,y);
    if(s.kind!=='hole')g+=`<line x1="185" y1="${y}" x2="395" y2="${y}" stroke="${s.kind==='water'?'var(--water)':'var(--grass)'}" stroke-width="7"/>`;
    for(let i=1;i<rows;i++)for(const x of [185,395])g+=h.line(x-8,base+(y-base)*i/rows,x+8,base+(y-base)*i/rows);
    if(s.kind==='water')g+=h.line(185,y,185,274)+h.line(395,y,395,274)+h.line(185,274,395,274)+h.text(290,298,'Water surface and ground bed are separate','minor','middle');
    else g+=h.text(290,283,s.kind==='hole'?'No inner floor; boundary walls can remain':'Curve height sets elevation; course changes rows','minor','middle');
    return{graphic:h.svg(g,`${s.kind} region inside Land at zero. ${s.kind==='land'?'Inner height '+s.height+' tiles.':''}`),status:s.kind==='land'?`Illustrative ${rows} transition band${rows===1?'':'s'}. A different Wall Course does not move the floor. Blender fits its own boundary rows to the real curves.`:s.kind==='hole'?'Hole removes the inner ground surface. It is not a promise to delete all boundary walls or unrelated objects.':'Water produces a companion surface and ground basin. Select only intended guides; selected meshes can also act as cutters.'};
   }
  }
 });
})();
