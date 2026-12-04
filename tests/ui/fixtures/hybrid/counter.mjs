// Plain JS custom component (no framework): mount/update/command/dispose.
window.__jsCounter = { mounted: 0, disposed: 0, updates: 0 };
window.NeutralinoUI.registerComponent('js-counter', () => {
  let count = 0;
  let btn, label;
  return {
    mount(el, props, emit) {
      window.__jsCounter.mounted++;
      label = document.createElement('span');
      label.className = 'js-counter-label';
      label.textContent = props.label ?? 'count';
      btn = document.createElement('button');
      btn.className = 'js-counter-btn';
      btn.textContent = '0';
      btn.addEventListener('click', () => { count++; btn.textContent = String(count); emit('clicked', { count }); });
      el.append(label, btn);
    },
    update(props) { window.__jsCounter.updates++; label.textContent = props.label ?? 'count'; },
    command(name, data) { if (name === 'set') { count = data; btn.textContent = String(count); return count; } throw new Error('unknown command'); },
    dispose() { window.__jsCounter.disposed++; },
  };
});
