import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
const show = (theme) => {
  document.getElementById('theme').textContent = theme;
  document.documentElement.style.colorScheme = theme;
  for (const r of document.querySelectorAll('input[name=theme]')) r.checked = r.value === theme;
};
backend.register('theme_changed', ({ theme }) => show(theme));
for (const r of document.querySelectorAll('input[name=theme]')) {
  r.addEventListener('change', () => backend.invoke('set_theme', { theme: r.value }));
}
backend.ready().then(async () => {
  const s = await backend.invoke('get_settings');
  document.getElementById('who').textContent = s.window;
  show(s.theme);
});
