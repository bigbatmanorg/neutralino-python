import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
const $ = (id) => document.getElementById(id);
let cwd = '.';
let editing = null;
const join = (a, b) => (a === '.' ? b : `${a}/${b}`);
const status = (t) => { $('status').textContent = t; };

async function show(path) {
  const listing = await backend.invoke('list_dir', { path });
  cwd = path;
  $('root').textContent = listing.root;
  $('cwd').textContent = path;
  $('rows').replaceChildren(...listing.entries.map((e) => {
    const tr = document.createElement('tr');
    const open = Object.assign(document.createElement('button'), { type: 'button', textContent: e.name });
    open.addEventListener('click', () => (e.type === 'DIRECTORY' ? show(join(cwd, e.name)) : edit(join(cwd, e.name))));
    const del = Object.assign(document.createElement('button'), { type: 'button', textContent: 'Delete' });
    del.addEventListener('click', async () => {
      if (!confirm(`Delete ${e.name}?`)) return;
      await backend.invoke('delete', { path: join(cwd, e.name) }); show(cwd);
    });
    const cells = [open, document.createTextNode(e.type), document.createTextNode(String(e.size)), del];
    tr.append(...cells.map((c) => { const td = document.createElement('td'); td.append(c); return td; }));
    return tr;
  }));
}

async function edit(path) {
  try {
    $('editor').value = await backend.invoke('read_text', { path });
    editing = path; $('editing').textContent = path; $('save').disabled = false; status('');
  } catch (e) { status(`${e.code}: ${e.message}`); }
}

$('save').addEventListener('click', async () => {
  await backend.invoke('write_text', { path: editing, text: $('editor').value });
  status(`saved ${editing}`); show(cwd);
});
$('up').addEventListener('click', () => show(cwd.includes('/') ? cwd.slice(0, cwd.lastIndexOf('/')) : '.'));
$('newdir').addEventListener('click', async () => {
  const name = prompt('Folder name'); if (!name) return;
  await backend.invoke('make_dir', { path: join(cwd, name) });
  // Keyboard users: once the list is re-rendered, focus is back on this button
  // (the dialog's focus return is not reliable while the list re-renders).
  await show(cwd); $('newdir').focus();
});
$('newwin').addEventListener('click', async () => {
  try { await backend.invoke('open_window', { path: cwd }); status(`opened ${cwd} in a new window`); }
  catch (e) { status(`${e.code}: ${e.message}`); }
});
// A window opened by "Open folder in new window" starts in its ?path= folder.
backend.ready().then(() => show(new URLSearchParams(location.search).get('path') || '.'));
