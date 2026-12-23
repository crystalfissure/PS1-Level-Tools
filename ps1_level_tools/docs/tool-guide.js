"use strict";
// Tool Guide pages: filter the button tables, and open a collapsed section a link points at.
(function () {
  function openTarget() {
    var id = decodeURIComponent(location.hash.slice(1));
    var el = id && document.getElementById(id);
    if (!el) return;
    for (var node = el; node; node = node.parentElement) {
      if (node.tagName === 'DETAILS') node.open = true;
    }
  }
  window.addEventListener('hashchange', openTarget);
  document.addEventListener('DOMContentLoaded', function () {
    openTarget();
    var input = document.getElementById('tool-filter');
    if (!input) return;
    var rows = Array.prototype.slice.call(document.querySelectorAll('table.tools tr[id], table.tools tr:not(:first-child)'));
    rows = rows.filter(function (r, i) { return rows.indexOf(r) === i; });
    const searchRows = rows.map(row => {
      const tags = JSON.parse(row.dataset.tags || '[]');
      const text = [row.textContent, row.dataset.operator || '', ...tags].join(' ').toLowerCase();
      return {row, text, tags: tags.map(tag => tag.toLowerCase().match(/[\p{L}\p{N}]+/gu).join('-'))};
    });
    var count = document.querySelector('.filter-count');
    input.addEventListener('input', function () {
      var words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      var shown = 0;
      searchRows.forEach(function ({row, text, tags}) {
        var hit = words.every(w => w.startsWith('#') ? tags.includes(w.slice(1).replace(/_/g, '-'))
          : text.includes(w.replace(/^bpy\.ops\./, '')));
        row.hidden = !hit;
        if (hit) shown++;
        if (hit && words.length) row.querySelectorAll('details').forEach(function (d) { d.open = false; });
      });
      document.querySelectorAll('.tool-group').forEach(function (g) {
        g.hidden = !g.querySelector('table.tools tr:not(:first-child):not([hidden])');
      });
      count.textContent = words.length ? shown + ' of ' + rows.length + ' buttons' : '';
    });
  });
})();
