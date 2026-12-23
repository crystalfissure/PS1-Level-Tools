"use strict";
(() => {
 // A workflow chooser, not a scan of the user's Blender scene.
 const finishStages=[
  ['shape','1 · Shape and connections','Settle the live route, dimensions and intended contacts. Save the live stage before baking.'],
  ['bake','2 · Bake an editable copy','Use the piece’s bake route. Keep its source hidden; the finishing mesh should show the geometry you intend to edit.'],
  ['inspect','3 · Inspect the base mesh and joins','Run Check Level Mesh and read Check Active Mesh counts. Inspect intended contacts before welding, then rerun the checks after changes. Stored reports are not a readiness verdict.'],
  ['uv','4 · Roles, material and UVs','Set needed roles, assign the intended material, then choose atlas tiles and inspect their scale and orientation.'],
  ['tint','5 · Bake and inspect Tint','Hide duplicate sources, select final meshes and choose the intended occluders. Compare the stored lighting in Material Preview and save.']
 ];
 const photo=(file,alt,caption)=>`<figure class="lesson-render"><img src="practice/finish/renders/${file}.webp" alt="${alt}" width="1100" height="760"><figcaption>${caption}</figcaption></figure>`;
 Object.assign(window.PS1_MORE_LABS,{
  'finish-workflow':{
   defaults:{stage:'shape'},
   controls(s,h){return h.select('stage','Finishing stage',finishStages.map(([id,label])=>[id,label]),s.stage)+'<p class="control-help">These stages explain the order. They do not mark your scene as ready or run Blender tools.</p>';},
   draw(s,h){const stage=finishStages.find(([id])=>id===s.stage)||finishStages[0];
    return{graphic:`<div class="smart-build-options"><h4>Finish in this order</h4><ol aria-label="Finishing order">${finishStages.map(([id,label])=>`<li${id===stage[0]?' class="recommended" aria-current="step"':''}>${label.replace(/^\d+ · /,'')}</li>`).join('')}</ol><p>Keep the live version. Work on the baked mesh through inspection, UVs and Tint.</p></div>`,status:stage[2]};}
  },
  'project-surfaces':{
   defaults:{part:'courtyard'},
   controls(s,h){return h.select('part','Inspect the face region',[['courtyard','Courtyard · 56 faces'],['bridge','Bridge · 16 faces'],['floor','Cave floor · 36 faces'],['rock','Stone shell · 149 faces']],s.part)+'<p class="control-help">Plan schematic. The Rock region includes courtyard walls, cave walls and the vaulted ceiling.</p>';},
   draw(s,h){
    const regions={courtyard:{role:'Grass',count:56,color:'var(--grass)',pts:[[60,183],[228,183],[228,282],[60,282]]},bridge:{role:'Paving',count:16,color:'var(--purple-soft)',pts:[[228,214],[374,214],[374,251],[228,251]]},floor:{role:'Floor',count:36,color:'var(--rock)',pts:[[374,145],[510,145],[510,282],[374,282]]}};
    let g=h.text(35,43,'One mesh, four semantic regions')+h.text(35,65,'Role labels describe use · textured materials come next','minor');
    for(const[id,r]of Object.entries(regions)){g+=h.poly(r.pts,r.color);if(s.part===id)g+=h.poly(r.pts,'none','selected');}
    g+=`<rect x="363" y="134" width="158" height="159" rx="6" fill="none" stroke="${s.part==='rock'?'var(--purple)':'var(--rock-dark)'}" stroke-width="${s.part==='rock'?5:7}"/>`;
    g+=h.text(143,235,'Grass','','middle')+h.text(301,239,'Paving','minor','middle')+h.text(442,218,'Floor','','middle');
    if(s.part==='rock')g+=h.poly([[52,175],[236,175],[236,290],[52,290]],'none','selected');
    g+=h.text(290,310,'56 + 16 + 36 + 149 = 257 faces','minor','middle');
    const r=regions[s.part]||{role:'Rock',count:149};
    return{graphic:h.svg(g,`${r.count} faces in the ${s.part} region use role ${r.role}.`),status:`${r.role}: ${r.count} faces. In Blender, deselect all before using the appropriate Select: material slot’s Select button. Set Selected Surface writes the role and leaves the materials as they are. The colour in this diagram is a teaching label, not a texture assignment.`};
   }
  },
  'project-lighting':{
   defaults:{pass:'gentle',view:'exterior'},
   controls(s,h){return h.select('pass','Stored lighting pass',[['neutral','Neutral · no occlusion'],['gentle','Gentle · AO 0.45'],['strong','Stronger · AO 0.85']],s.pass)+h.select('view','Matching camera view',[['exterior','Courtyard and cave exterior'],['interior','Through the cave entrance']],s.view)+'<p class="control-help">Actual renders. The texture mapping stays at one repeat. Both baked comparisons use Rays 32, Distance 2 and Multiply Existing off.</p>';},
   draw(s,h){
    const values={neutral:{name:'Neutral',range:'0.5 throughout',settings:'No AO or sky shading stored.'},gentle:{name:'Gentle',range:'0.364–0.55',settings:'AO 0.45 · Sky 0.2 · Exposure 1.1'},strong:{name:'Stronger',range:'0.214–0.5',settings:'AO 0.85 · Sky 0.35 · Exposure 1.0'}}[s.pass];
    const file=s.view==='interior'?'interior-'+s.pass:s.pass==='neutral'?'textures-neutral':'tint-'+s.pass;
    return{graphic:photo(file,`${values.name} stored Tint pass from the ${s.view} camera.`,`${values.settings} · stored Tint ${values.range}`),status:`${values.name} pass. The shaders multiply PS1 Tint by 2: stored 0.5 is neutral texture brightness. ${s.pass==='neutral'?'Use this start to make the occlusion changes visible.':'These ranges were measured in the saved checkpoint. The bake replaces the previous data because Multiply Existing is off.'} Check both the cave interior and open courtyard before keeping a result.`};
   }
  }
 });
})();
