// One shared connection to the Python backend.
import { PythonBackend, type JSONObject } from './bridge/python-bridge.mjs';
import { CallLog, createCalls } from './calls';

export const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);

/** Shape returned by the Python function `memory` (bytes). */
export interface Memory {
  total: number;
  available: number;
}

/** Bounded, redacted log of every call below (shown in the page). */
export const callLog = new CallLog(20);
export const calls = createCalls(
  {
    invoke: (method, params, opts) => backend.invoke(method, params as JSONObject | undefined, opts),
    stream: (method, params, opts) => backend.stream(method, params as JSONObject | undefined, opts),
  },
  callLog,
);
