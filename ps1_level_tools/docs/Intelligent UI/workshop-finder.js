"use strict";
window.PS1_MORE_LABS.finder={
 defaults:{kind:'live'},
 controls(s,h){return h.select('kind','Choose a workflow',[['live','Live geometry'],['outline','Footprint outline'],['saved','Saved variant']],s.kind);},
 draw(s,h){
  const choice={live:['Live Cliff Walk','../../finder_assets/live-cliff_walk.png','Guide + native controls → independent duplicate'],outline:['Glimmer outline','../../footprints/glimmer_lozenge.png','Outline curve → Fill Selected Footprint(s)'],saved:['Your saved variant','../../finder_assets/prop-live_pedestal.png','Save to My pieces → append an independent copy']}[s.kind];
  const g=h.text(28,35,choice[0])+`<image href="${choice[1]}" x="165" y="58" width="240" height="210"/>`+h.text(285,300,choice[2],'minor','middle');
  return{graphic:h.svg(g,choice.join('. ')),status:'Teaching preview using actual Blender thumbnails. Search and filters choose a piece; Add changes the scene. Read the workflow label before editing.'};
 }
};
