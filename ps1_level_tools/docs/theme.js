"use strict";
// One saved light/dark choice across the offline Workshop and Tool Guide.
window.PS1_DOC_THEME = (() => {
  const key = 'ps1-docs-theme';
  let saved = null;
  try {
    saved = localStorage.getItem(key);
    if (!saved) saved = JSON.parse(localStorage.getItem('ps1-interactive-297') || '{}').theme;
  } catch { /* file browsers may block storage */ }
  const button = document.getElementById('theme');
  const root = document.documentElement;
  const set = value => {
    // Switch every colour at once: a hover fade would leave link boxes half-way between themes.
    root.classList.add('theme-changing');
    root.dataset.theme = value;
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('theme-changing')));
    if (button) {
      button.textContent = value === 'dark' ? 'Light theme' : 'Dark theme';
      button.setAttribute('aria-label', `Switch to ${value === 'dark' ? 'light' : 'dark'} theme`);
    }
    try { localStorage.setItem(key, value); } catch { /* keep this session's choice */ }
  };
  set(saved === 'dark' ? 'dark' : 'light');
  if (button) button.addEventListener('click', () => set(root.dataset.theme === 'dark' ? 'light' : 'dark'));
  return {set};
})();
