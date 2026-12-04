import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);

async function loadUsers() {
  const users = await backend.invoke('get_users', { department: document.getElementById('dept').value });
  const list = document.getElementById('users');
  list.replaceChildren(...users.map((u) => Object.assign(document.createElement('li'), { textContent: `${u.name} (${u.department})` })));
}

async function count() {
  const out = document.getElementById('counted');
  out.textContent = '';
  for await (const n of backend.stream('count', { n: 10 })) out.textContent += `${n} `;
}

document.getElementById('load').addEventListener('click', loadUsers);
document.getElementById('count').addEventListener('click', count);
backend.ready().then(loadUsers);
