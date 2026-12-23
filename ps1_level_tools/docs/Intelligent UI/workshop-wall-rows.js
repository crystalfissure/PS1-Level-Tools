"use strict";

window.PS1_MORE_LABS['merge-wall-rows'] = {
  defaults: {stage: 'before'},
  controls(s, h) {
    return h.select('stage', 'Wall Panel Target', [
      ['before', 'Original · quarter-tile rows'],
      ['0', '0 · Spyro 1 course'],
      ['2', '2 tiles'],
      ['4', '4 tiles'],
      ['seam', '4 tiles · marked middle seam']
    ], s.stage) + '<p class="control-help">This front view illustrates the two supplied walls. The ledge is foreshortened below the wall.</p>';
  },
  draw(s, h) {
    const {svg, text, poly, line} = h;
    const rows = {before: 16, '0': 4, '2': 2, '4': 1, seam: 2}[s.stage];
    const left = 94, right = 486, top = 74, foot = 250;
    let g = text(290, 42, `${rows} ${rows === 1 ? 'row' : 'rows'} × 4 columns · ${4 * rows} wall quads`, '', 'middle');
    g += poly([[left, foot], [right, foot], [right + 18, 277], [left - 18, 277]], 'var(--rock-dark)');
    g += poly([[left, top], [right, top], [right, foot], [left, foot]], 'var(--rock)');
    for (let k = 1; k < rows; k++) {
      const y = top + (foot - top) * k / rows;
      g += line(left, y, right, y, s.stage === 'seam' ? 'selected' : 'wire');
    }
    for (let k = 1; k < 4; k++) {
      const x = left + (right - left) * k / 4;
      g += line(x, top, x, foot, 'wire');
    }
    g += line(left, foot, right, foot, 'wire');
    g += text(290, 270, 'Attached ledge', 'minor', 'middle');
    if (s.stage === 'seam') g += text(right - 10, 151, 'Protected seam', 'minor', 'end');
    const status = {
      before: 'The 16 thin rows start within the selected wall. All four ledge faces are outside the selection.',
      '0': 'The Spyro 1 wall course is one tile. The existing lines at heights 1, 2 and 3 stay in place.',
      '2': 'The existing line at height 2 stays. Both resulting rows are two tiles high.',
      '4': 'Only the bottom and top outlines stay. The four columns now contain one wall quad each.',
      seam: 'The four edges marked as seams at height 2 stay. This keeps two rows even at a four-tile target.'
    }[s.stage];
    return {graphic: svg(g, `Wall elevation with ${rows} rows and four columns above a welded ledge. ${status}`), status};
  }
};
