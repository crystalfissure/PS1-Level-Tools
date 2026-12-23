"use strict";
(() => {
 // What Smart Build reads from a selection and what it offers, best first (mirrors edit_smart.py).
 const cases={
  ledges:{seen:'Two edge runs · 3 tiles apart · 2 tile drop',offers:['Stairs','Ramp between Edges','Bridge between Edges','Loft / Bridge Profiles','Stitch Edges'],why:'A steep drop between two runs: Stairs, as Block Steps. A gentle drop puts Ramp first and offers Stairs as a Stepped Walk; level runs put Bridge first.'},
  floor:{seen:'Four faces of floor',offers:['Raise Terrace','Sink Pool','Grow Tower / Pedestal','Grow Hill / Peak','Add Roof','Paved Path (kerbed)','Slope in a Direction','Cave Chamber (Live Room)','Live Drop Cave','Mountains around Selection'],why:'Faces pointing up get floor builders. A long, narrow strip puts Paved Path (kerbed) first; separate patches put Fill Gaps first.'},
  wall:{seen:'Faces of upright wall',offers:['Cut Doorway','Cut Arch','Cut Cave Mouth','Live Cave from Opening'],why:'Upright faces get openings. Floor builders are not offered.'},
  hole:{seen:'One closed loop round a hole in the ground',offers:['Quad Fill','Live Drop Cave','Wall Down from Edges','Regular Polygon Loop'],why:'A loop with faces outside it is a hole: fill it first. A loop round the outer edge of a piece puts Wall Down first.'},
  edge:{seen:'One edge run on the open edge of the ground',offers:['Wall Up from Edges','Wall Down from Edges','Mountain Face from Edges','Path from Edge Chain','Bend Edge Arc','Space Edges Evenly'],why:'An open ground edge: a wall or cliff rising from it. The top edge of a wall puts Rim Cap first.'}
 };
 Object.assign(window.PS1_MORE_LABS,{
  'smart-build':{
   defaults:{sel:'ledges'},controls(s,h){return h.select('sel','Selection',[['ledges','Two facing ledge edges'],['floor','Floor faces'],['wall','Wall faces'],['hole','Loop round a hole'],['edge','Open ground edge']],s.sel);},
   draw(s,h){const c=cases[s.sel]||cases.ledges;
    // This example is a menu, so use real text and a list rather than an image whose
    // accessible name would hide the individual suggestions from screen readers.
    const graphic=`<div class="smart-build-options"><h4>Smart Build: ${c.seen}</h4><ol aria-label="Suggested builders, best first">${c.offers.map((o,i)=>`<li${i===0?' class="recommended"':''}>${i===0?'<strong>Recommended: </strong>':''}${o}</li>`).join('')}</ol><p>Only builders that fit are listed · best first</p></div>`;
    return{graphic,status:`${c.offers.length} builders fit. Recommended: ${c.offers[0]}. ${c.why} The chosen builder runs as if clicked in Edit Mode Workshop, so F9 and Undo apply to it.`};}
  }
 });
})();

