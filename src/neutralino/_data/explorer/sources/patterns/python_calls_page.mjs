window.NeutralinoUI.registerComponent('page-functions', () => ({
  mount(el) { el.textContent = 'page functions'; },
  update() {},
  command(name, data) {
    if (name === 'confirm') return { ok: (window.__confirm ?? window.confirm)(data.message) };
    if (name === 'read_state') return { draft: document.querySelector('textarea')?.value ?? '' };
    throw new Error('unknown page function ' + name);
  },
  dispose() {},
}));
