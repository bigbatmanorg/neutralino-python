# System monitor: live CPU and memory charts, progress rings, cancellable jobs and the Python log

A `neutralino.ui` app; everything shown comes from Python. Live: one sample per second (CPU
from `/proc/stat` deltas on Linux, physical memory from the native `computer.getMemoryInfo`)
in two `RingProgress` rings and an `AreaChart` of the last 60 samples; "Pause"/"Resume"
stops and restarts the sampler. Runtime: Python version and pid, platform, the runtime's
process id and application id. Jobs: N asyncio jobs with a progress table; "Cancel" stops
all of them; a finished run is saved to `last-run.json`. Log: the last 300 records of the
app's logger with a level filter and a validated "Write". The native allow list is exactly
`ROUTES`. Pure Python, no Node.js.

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

A window titled `System` with the cards `Live`, `Runtime`, `Jobs` and `Python log`. The
text under the rings counts the samples (`sample 1`, `sample 2`, ...) and the chart grows.
"Start" fills the jobs table; "Cancel" stops every job (`cancelled` in the State column).

## Test

From the installed wheel: `tests/integration/test_examples_installed.py` (window, cards and
live samples). Behaviour: `tests/ui/test_workspace_b_native.py`,
`tests/unit/test_workspace_b.py`. CPU usage needs `/proc` (Linux); elsewhere only memory
is sampled.
