// Application-owned plain JS custom components for the P05.02 native test
// (loaded with app.add_js_module from the test's own directory).
const UI = window.NeutralinoUI;
const KEY = 'p05-lifecycle-log';
const log = (entry) => {
  const cur = JSON.parse(localStorage.getItem(KEY) ?? '[]');
  cur.push(entry);
  localStorage.setItem(KEY, JSON.stringify(cur));
};

// Records mount/update/dispose in localStorage, which survives a reload of
// the window, so dispose on unload can be observed by the next page.
UI.registerComponent('lifecycle-probe', () => {
  let label = '?';
  return {
    mount(el, props) {
      label = props.label;
      log(`mount:${label}`);
      el.textContent = `probe ${label}`;
      el.className = 'lifecycle-probe';
    },
    update(props) {
      log(`update:${label}->${props.label}`);
      label = props.label;
    },
    command(name) {
      if (name === 'log') return JSON.parse(localStorage.getItem(KEY) ?? '[]');
      if (name === 'clear') return localStorage.removeItem(KEY) ?? null;
      throw new Error(`unknown command ${name}`);
    },
    dispose() {
      log(`dispose:${label}`);
    },
  };
});

UI.registerComponent('throws-on-mount', () => ({
  mount() {
    throw new Error('mount boom');
  },
}));

UI.registerComponent('throws-on-update', () => ({
  mount(el) {
    el.textContent = 'fine until updated';
  },
  update() {
    throw new RangeError('update boom');
  },
}));

UI.registerComponent('throws-on-command', () => ({
  mount(el) {
    el.textContent = 'commands fail';
  },
  command() {
    throw new Error('command boom');
  },
}));

// emit() bounds: the caller gets the exception, nothing reaches Python.
UI.registerComponent('emitter', () => {
  let emit;
  return {
    mount(el, props, e) {
      emit = e;
      el.textContent = 'emitter';
    },
    command(name, data) {
      try {
        if (name === 'bytes') emit('blob', 'x'.repeat(data));
        else if (name === 'bigint') emit('blob', { n: 10n });
        else if (name === 'function') emit('blob', () => 1);
        else if (name === 'badname') emit('Not-Valid', null);
        else if (name === 'json') emit('blob', data);
        return 'sent';
      } catch (err) {
        return `${err.name}`;
      }
    },
  };
});

UI.registerComponent('bad-factory', () => null);
