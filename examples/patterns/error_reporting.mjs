// Page side of the error_reporting example: forwards uncaught page errors to Python and
// registers two buttons that cause them (a real user would meet them by accident).
const backend = window.NeutralinoUI.session.backend;
const report = (kind, message) =>
  backend.invoke('report_page_error', { kind, message: String(message).slice(0, 300) }).catch(() => {});
window.addEventListener('error', (e) => report('error', e.message));
window.addEventListener('unhandledrejection', (e) => report('rejection', e.reason?.message ?? e.reason));

window.NeutralinoUI.registerComponent('error-trigger', () => ({
  mount(el) {
    for (const [label, run] of [
      ['Throw in page', () => setTimeout(() => { throw new Error('page failure token=abc123'); }, 0)],
      ['Reject in page', () => Promise.reject(new Error('page rejection'))],
    ]) {
      const b = document.createElement('button');
      b.textContent = label;
      b.setAttribute('data-error-trigger', label);
      b.onclick = run;
      el.append(b);
    }
  },
  update() {},
  dispose() {},
}));
