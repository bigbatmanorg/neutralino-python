// Globals provided at runtime by neutralino.js and the Python SDK.

/** Extension id of the Python backend (injected by the SDK via globalVariables). */
declare const NL_PYTHON_EXTENSION_ID: string;
/** Set only by the example's automated test (tests/e2e/test_example_react.py). */
declare const NL_REACT_SELFTEST: boolean | undefined;

/** The parts of the official client this example uses directly. */
declare const Neutralino: {
  init(): void;
  events: {
    broadcast(event: string, data?: unknown): Promise<unknown>;
  };
};
