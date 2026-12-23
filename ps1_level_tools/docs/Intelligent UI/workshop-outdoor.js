"use strict";
window.PS1_MORE_LABS['outdoor-area']={
 defaults:{stage:'01-outlines'},
 controls(s,h){return h.select('stage','Project checkpoint',[['01-outlines','1 · Ground outlines'],['02-ground','2 · Built ground'],['03-cave-guide','3 · Live cave guide'],['04-finished','4 · Finished blockout']],s.stage);},
 draw(s,h){return{graphic:h.svg(`<image href="../images/outdoor-${s.stage}.webp" x="15" y="0" width="550" height="330"/>`,'Actual Blender geometry from the selected outdoor-area checkpoint.'),status:'Actual Blender render. Open the matching checkpoint to edit it; this preview does not change your Blender scene.'};}
};
window.PS1_MORE_LABS.setpieces={
 defaults:{piece:'tower'},
 controls(s,h){return h.select('piece','Live piece',[['tower','Tower'],['pedestal','Pedestal'],['bridge','Bridge']],s.piece);},
 draw(s,h){const p={tower:['prop-live_tower','Body taper, foot and roof controls'],pedestal:['prop-live_pedestal','Base, body and tiered cap'],bridge:['tool-live_bridge','Curve, flare, arch and landing pad']}[s.piece];return{graphic:h.svg(`<image href="../../finder_assets/${p[0]}.png" x="160" y="15" width="260" height="260"/>`+h.text(290,305,p[1],'minor','middle'),p[1]),status:'Native geometry updates when its controls or guide change. Duplicate before converting to Mesh for hand edits.'};}
};
