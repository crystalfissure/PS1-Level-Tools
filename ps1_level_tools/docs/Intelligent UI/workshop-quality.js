"use strict";
(() => {
 const photo=(file,alt,caption)=>`<figure class="lesson-render"><img src="practice/review/renders/${file}.webp" alt="${alt}" width="1100" height="760"><figcaption>${caption}</figcaption></figure>`;
 Object.assign(window.PS1_MORE_LABS,{
  'ceiling-normals':{
   defaults:{facing:'correct'},
   controls(s,h){return h.select('facing','Ceiling direction',[['wrong','Reversed · back seen inside'],['correct','Correct · front seen inside']],s.facing)+'<p class="control-help">Diagnostic colours are computed from actual geometry facing. Edge lines reveal the unchanged mesh. The .blend files keep their normal textured materials.</p>';},
   draw(s,h){const wrong=s.facing==='wrong';return{graphic:photo('normals-'+s.facing,wrong?'The cave ceiling is red because the camera sees its back side; floor and walls are blue.':'The camera sees the front side of the inward ceiling, floor and walls; all are blue.',wrong?'Visible-face direction test at 45°: Floor 185 · Walls 72 · Ceiling 0':'Visible-face direction test at 45°: Floor 108 · Walls 72 · Ceiling 77'),status:wrong?'The 77 reversed roof faces now point upward and enter the Floor direction category. Their Rock role and texture are still present. Recover only the inspection slot’s 77 faces before flipping.':'The ceiling points into the cave. The same vertices, materials and roles are retained. These counts include the courtyard and bridge because Visible Faces scans the whole unhidden mesh.'};}
  },
  'path-shoulders':{
   defaults:{width:.75,rise:0,divisions:1,sides:'both',surface:'grass'},
   controls(s,h){return h.range('width','Width per Side',.25,2,s.width,.25,' tiles')+h.range('rise','Outer Rise',-1,1,s.rise,.25,' tiles')+h.range('divisions','Width Divisions',1,4,s.divisions)+h.select('sides','Chosen rails',[['both','Both Sides'],['first','First Side'],['other','Other Side']],s.sides)+h.select('surface','New surface role',[['grass','Grass'],['rock','Rock'],['paving','Paving']],s.surface)+'<p class="control-help">Straight cross-section, selected width 2 tiles, four longitudinal spans. First rail is drawn on the left here; Blender uses grid order rather than screen direction.</p>';},
   draw(s,h){
    const p=(x,z)=>[290+x*62,225-z*63],color={grass:'var(--grass)',rock:'var(--rock)',paving:'var(--purple)'}[s.surface],chosen=s.sides==='both'?[-1,1]:s.sides==='first'?[-1]:[1];
    let g=h.text(35,43,'Add a band beside the existing strip')+h.text(35,65,'The purple attachment vertices stay fixed','minor');
    g+=h.line(50,225,530,225)+`<polyline points="${[p(-1,0),p(1,0)].map(q=>q.join(',')).join(' ')}" fill="none" stroke="var(--purple)" stroke-width="7"/>`;
    for(const side of chosen){const a=p(side,0),b=p(side*(1+s.width),s.rise);g+=`<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="${color}" stroke-width="7"/>`;for(let i=1;i<=s.divisions;i++){const q=p(side*(1+s.width*i/s.divisions),s.rise*i/s.divisions);g+=h.line(q[0],q[1]-6,q[0],q[1]+6);}}
    g+=h.circle(...p(-1,0),6)+h.circle(...p(1,0),6)+h.text(290,267,'existing selected strip','minor','middle')+h.text(290,305,`${4*chosen.length*s.divisions} new faces on this four-span teaching route`,'minor','middle');
    return{graphic:h.svg(g,`${chosen.length} side bands, width ${s.width}, rise ${s.rise}, ${s.divisions} divisions.`),status:`${s.rise===0?'Flat shoulder':s.rise<0?'Downward bank':'Upward bank'} with ${h.fmt(s.width)} tile width per chosen side. Rise ${h.fmt(s.rise)} is relative to each original rail. ${s.divisions} division${s.divisions===1?'':'s'} add bands across the same straight slope. In Blender, only new faces stay selected; restore the connected full strip before adding another outside band.`};
   }
  }
 });
})();
