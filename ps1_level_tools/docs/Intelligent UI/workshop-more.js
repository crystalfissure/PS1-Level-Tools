"use strict";
// Teaching models only: these modules never execute Blender operators.
window.PS1_MORE_LABS = {
  footprints:{
    defaults:{stage:'outline',spacing:1,triangles:false},
    controls(s,h){return h.select('stage','Workflow stage',[['outline','Add Footprint · curve'],['filled','Fill · editable mesh']],s.stage)+h.range('spacing','Illustrative spacing',.5,2,s.spacing,.5,' tiles')+h.check('triangles','Show triangle divisions',s.triangles);},
    draw(s,h){
      const{svg,text,poly,circle,fmt}=h;
      const pts=Array.from({length:10},(_,i)=>{const a=-Math.PI/2+i*Math.PI/5,r=i%2?68:125;return[290+Math.cos(a)*r,177+Math.sin(a)*r];});
      let g=text(40,43,s.stage==='outline'?'A curve describes the boundary':'A mesh fills the boundary');
      g+=poly(pts,s.stage==='filled'?'var(--grass)':'none','mesh');
      if(s.stage==='filled'){
        const size=25*s.spacing;let grid='';
        for(let x=145;x<435;x+=size)for(let y=51;y<304;y+=size){grid+=`<path d="M ${x} ${y} h ${size} v ${size} h ${-size} Z${s.triangles?` M ${x} ${y} l ${size} ${size}`:''}" class="wire"/>`;}
        g+=`<defs><clipPath id="footprint-clip"><polygon points="${pts.map(p=>p.join(',')).join(' ')}"/></clipPath></defs><g clip-path="url(#footprint-clip)">${grid}</g>`;
      }else pts.forEach(p=>g+=circle(...p,4));
      g+=poly(pts,'none','selected');
      g+=text(290,310,'Generic star · clipped grid is not generated boundary topology','minor','middle');
      return{graphic:svg(g,`${s.stage} generic star footprint, spacing ${s.spacing}, triangulation illustration ${s.triangles?'on':'off'}.`),status:s.stage==='outline'?`This is still a curve: no faces exist inside it. A future ${fmt(s.spacing)}-tile spacing or triangulation choice cannot turn the guide into ground until you run Fill Selected Footprint(s).`:`The filled mesh is editable. Smaller spacing gives a denser interior; Blender builds its own transition faces around irregular borders. ${s.triangles?'Generate Triangle Faces splits actual mesh faces, not just the display.':'With Generate Triangle Faces off, difficult boundary corners can still contain triangles.'}`};
    }
  },
  ground:{
    defaults:{course:'1',nested:true},
    controls(s,h){return h.select('course','Wall Course',[['0.5','0.5 tile · four rows'],['1','1 tile · two rows'],['2','2 tiles · one row']],s.course)+h.check('nested','Include raised inner Land region',s.nested)+'<p class="control-help">This isolates an exact 2-tile rise with Rolling 0 and Level Step 0. It excludes stair joins and waterlines that can add divisions.</p>';},
    draw(s,h){
      const{svg,text,poly,line}=h;let g=text(40,43,'Terrace cross-section · floor height stays fixed');
      g+=poly([[62,260],[62,278],[518,278],[518,260]],'var(--rock)');
      if(s.nested){
        g+=poly([[210,260],[210,116],[435,116],[435,260]],'var(--rock)');
        const rows=2/Number(s.course);
        for(let i=1;i<rows;i++)g+=line(210,116+i*144/rows,435,116+i*144/rows);
        g+=line(210,116,435,116,'selected')+text(319,99,'upper floor · +2 tiles','','middle')+text(322,192,`${rows} wall row${rows===1?'':'s'}`,'on-rock','middle');
        g+=text(462,181,'2 tiles','minor')+line(450,116,450,260);
      }else g+=text(290,154,'One flat region: no terrace wall','','middle');
      g+=text(70,247,'lower floor','minor')+text(290,307,'Wall Course subdivides the rise; it does not create the rise','minor','middle');
      return{graphic:svg(g,s.nested?`Two-tile terrace with ${2/Number(s.course)} wall rows at course ${s.course}.`:'Single flat region with no wall to subdivide.'),status:s.nested?`The rise remains 2 tiles. At Wall Course ${s.course}, it has ${2/Number(s.course)} equal rows in this exact example. Spacing affects horizontal face size; Wall Course affects vertical rows.`:`Changing Wall Course to ${s.course} cannot add a wall here. Build a higher region inside a lower one to create a height transition. A lone footprint’s outside edge does not automatically gain a skirt.`};
    }
  },
  materials:{
    defaults:{repeats:'1',tint:true},
    controls(s,h){return h.select('repeats','Illustrated UV repeats / tile',[['0.5','0.5 · larger details'],['1','1 · reference size'],['2','2 · smaller details'],['4','4 · finer details']],s.repeats)+h.check('tint','Illustrated shader reads Tint',s.tint)+'<p class="control-help">Tint is held as a dark-to-light example across the surface. The checkbox illustrates shader use, not an add-on control.</p>';},
    draw(s,h){
      const{svg,text}=h;const size=48/Number(s.repeats);
      let g=text(40,43,'One face · same geometry at every repeat setting');
      g+=`<defs><pattern id="material-checker" width="${size}" height="${size}" patternUnits="userSpaceOnUse"><rect width="${size}" height="${size}" fill="#adb989"/><path d="M 0 0 h ${size/2} v ${size/2} h ${-size/2} Z M ${size/2} ${size/2} h ${size/2} v ${size/2} h ${-size/2} Z" fill="#778955"/></pattern><linearGradient id="material-tint"><stop offset="0" stop-color="#101c12" stop-opacity=".66"/><stop offset="1" stop-color="#101c12" stop-opacity="0"/></linearGradient></defs>`;
      g+='<rect x="94" y="85" width="392" height="170" fill="url(#material-checker)" stroke="var(--ink)" stroke-opacity=".4"/>';
      if(s.tint)g+='<rect x="94" y="85" width="392" height="170" fill="url(#material-tint)"/>';
      g+=text(290,281,s.tint?'Tint affects the displayed material':'Tint exists, but this material ignores it','','middle')+text(290,306,'Teaching checker · illustration of UV density','minor','middle');
      return{graphic:svg(g,`Same-sized face at ${s.repeats} repeats per tile, Tint ${s.tint?'used':'ignored'} by the illustrated material.`),status:`At ${s.repeats} repeats per tile, ${Number(s.repeats)>1?'more texture detail fits in the same area, so each feature appears smaller':Number(s.repeats)<1?'each repeat spans a larger area, so details appear bigger':'the example uses its reference texture scale'}. ${s.tint?'The illustrated shader uses stored Tint to darken part of the face.':'Ignoring Tint removes its visible influence without deleting the attribute.'} In Blender, author UV tile placement or shader mapping deliberately; Apply Atlas to Selection does not change UV density.`};
    }
  },
  corrections:{
    defaults:{kind:'vertex',amount:.25},
    controls(s,h){return h.select('kind','Type of change',[['vertex','One vertex · Edit Mode'],['placement','Whole object · Object Mode'],['appearance','Material / colour only']],s.kind)+(s.kind==='appearance'?'<p class="control-help">This case changes the visible material only. No vertex offset is applied.</p>':h.range('amount','Illustrated offset',0,.5,s.amount,.05,' tiles'));},
    draw(s,h){
      const{svg,text,poly,line,circle,fmt}=h;
      const original=[[120,230],[400,230],[400,112],[120,112]],shift=s.amount*100;
      let edited=original.map(p=>[...p]);
      if(s.kind==='placement')edited=edited.map(([x,y])=>[x+shift,y-shift*.6]);
      if(s.kind==='vertex')edited[3][1]-=shift;
      let g=text(40,43,{vertex:'Edit Mode: change local geometry',placement:'Object Mode: change placement',appearance:'Appearance: same vertices, new look'}[s.kind]);
      g+=poly(edited,s.kind==='appearance'?'var(--grass)':'var(--rock)');
      g+=`<g stroke-dasharray="5 4">${poly(original,'none','selected')}</g>`;
      edited.forEach((p,i)=>g+=circle(...p,i===3?6:4));
      g+=text(290,276,'Dashed outline: saved starting shape','minor','middle');
      const changed=s.amount>0;
      const notes={vertex:changed?`One upper vertex is raised by ${fmt(s.amount)} tile in this illustration. That changes local mesh geometry; explain the intended silhouette improvement and inspect the adjacent face.`:'At zero displacement, no vertex geometry has changed. Make a deliberate edit before describing it as a mesh correction.',placement:changed?'The whole object moved as a unit. Its local mesh geometry is unchanged; the placement matrix is recorded separately from a geometry correction.':'At zero offset, the object has not moved. Increasing the offset changes placement while keeping its local mesh geometry unchanged.',appearance:'Only the illustrated material appearance changed. Save the Blend and a precise critique: the current geometry adapter does not accept UV, material or vertex-colour-only changes as a geometry correction.'};
      return{graphic:svg(g,`${s.kind} change compared with an unchanged dashed baseline, illustrated amount ${s.amount}.`),status:notes[s.kind]};
    }
  }
};
