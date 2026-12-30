// Apply the theme before paint so the page doesn't flash the wrong mode
// (theme.js keeps the same rule): a saved Light or Dark choice, else the
// system setting. A file, not an inline script, so the page's
// Content-Security-Policy can allow only Bindarr's own scripts.
(function () {
  try {
    var mode = localStorage.getItem('bindarr.theme-mode');
    var dark = mode === 'dark' ||
      (mode !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.classList.toggle('dark', dark);
    document.documentElement.style.colorScheme = dark ? 'dark' : 'light';
  } catch (e) {}
})();
