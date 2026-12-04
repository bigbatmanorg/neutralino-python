// A custom component in plain JavaScript (no framework, no build step).
// Python creates it with ui.CustomComponent("plain-counter", props=..., on_event=...).
window.NeutralinoUI.registerComponent('plain-counter', () => {
  let count = 0;
  let label;
  let button;
  return {
    mount(el, props, emit) {
      label = document.createElement('span');
      label.className = 'plain-counter-label';
      label.textContent = props.label ?? 'Count';
      button = document.createElement('button');
      button.type = 'button';
      button.className = 'plain-counter-button';
      button.textContent = '0';
      button.addEventListener('click', () => {
        count += 1;
        button.textContent = String(count);
        emit('clicked', { count });
      });
      el.classList.add('plain-counter');
      el.append(label, button);
    },
    update(props) {
      label.textContent = props.label ?? 'Count';
    },
    command(name, data) {
      if (name === 'reset') {
        count = Number(data ?? 0);
        button.textContent = String(count);
        return count;
      }
      throw new Error(`unknown command ${name}`);
    },
    dispose() {},
  };
});
