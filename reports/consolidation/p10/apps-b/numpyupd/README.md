# Numpy Updates

A `neutralino.ui` app with a compiled dependency (NumPy 2.2.6, CPython 3.12 manylinux wheel,
pinned by hash in `requirements.txt`), shipped as managed releases
(`neutralino release --mode managed --python-version 3.12 --wheelhouse DIR`) and updated by
`neutralino.updates` from a loopback release server. The user's `journal.jsonl` lives in the
install root beside `versions/`.

`app.py --auto` confirms a healthy start, checks, stages, writes the outcome to the journal and
quits; `--auto --restart` relaunches into the staged version (`UpdateManager.relaunch`).

Tests need `python3.12` with `ensurepip` and the NumPy wheel in `$NUMPYUPD_WHEELHOUSE`
(default `../wheelhouse`; downloaded with `python3.12 -m pip download` when missing).
