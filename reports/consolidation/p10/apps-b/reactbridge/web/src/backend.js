import { PythonBackend } from './bridge/python-bridge.mjs';

// one backend for the page; NL_PYTHON_EXTENSION_ID is injected by the SDK
export const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
