# Vanilla frontend: a plain HTML/JS page running a blocking Python job with progress and cancel

An independent frontend without a framework or build step: `frontend/index.html` and
`frontend/main.js` use the official client (`neutralino.js`) and the SDK companion
(`python-bridge.mjs`, copied from the package with
`neutralino frontend export frontend --with-client`). "Start 10 s job" calls a blocking
Python function that runs on the SDK's worker threads and reports progress (rate-limited
to 10/s) into a `<progress>` bar; "Cancel" aborts the call and Python stops at its next
`ctx.cancelled` check. The page pings Python every second to show that other calls stay
responsive meanwhile. No Node.js.

## Run

```sh
neutralino runtime install        # once: the pinned Neutralino runtime
python app.py
```

## Build

```sh
neutralino build                  # portable app in dist/<folder name>/, start it with run.sh
```

## Expected output

A window titled `Long task` with `Start 10 s job`, a disabled `Cancel`, a progress bar,
`idle` and `Responsiveness: … ms` updated every second. A full run ends with
`done: <rounds> rounds, <digest>`; Cancel ends with `CANCELLED: stopped after <n> rounds`.

## Test

From the installed wheel: `tests/integration/test_examples_installed.py` (window and the
page's calls answered by Python). Progress and cancellation through the page:
`tests/e2e/test_examples.py::test_long_task_crunch_progress_cancel`.
