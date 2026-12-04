# P11.01 independent audit (2026-12-04)

## Reviewer

- **Who:** a delegated Claude Opus agent with a fresh context. It was not a separate person; the coordinator is the same model family.
- **What it reviewed:** `main` at 92fe067, read-only.
- **Scope:** specs 13–22, the updater, packaging, the page↔Python trust boundary, the threading model and the renderer.

The harness blocked its file writes, so the coordinator copied its report here from the hand-back. The probes it wrote are in this folder; run each from the repository root with `uv run python reports/consolidation/p11/audit/<probe>.py`.

Each finding's disposition, commit and regression test is recorded in the table at the end. The coordinator re-ran every probe before fixing it.

## Findings (0 blocker, 4 important, 2 minor)

| ID | Severity | Status | Finding |
| --- | --- | --- | --- |
| P11-A01 | important | confirmed (`probe_managed_release_checksum.py`) | A managed release whose `app.toml` version line is not exactly `version = "X"` fails to install: `_set_version` rewrites `app/app.toml` after `checksums.txt` was written, so `install.py` exits 3 ("corrupted package"). The fallback copy adds an unlisted `app/app.toml` too. |
| P11-A02 | important | confirmed (`probe_batch_deadlock.py`) | `with app.batch():` holds `TREE_LOCK` for its whole body. A component change schedules `_flush` on the loop, which then blocks on the lock, so a blocking call in the same body (`app.storage`, dialogs, `get_value()`) waits forever on a frozen loop. |
| P11-A03 | important | confirmed (`probe_sync_callbacks_on_loop.py`) | Sync table providers, sync validators and a sync form `validate=` run on the event-loop thread, contrary to `docs/ui.md` ("sync callbacks run on worker threads"). A slow query freezes every window; a blocking native call inside one raises. |
| P11-A04 | important | plausible (code argument) | Untrusted `ui.Html` keeps `<a href="https://…">` and `<form action="https://…">` (DOMPurify defaults) and intercepts no clicks; the CSP has no `form-action`. A click navigates the app window itself to a remote page. Markdown, RichTextEditor and Anchor already avoid this. |
| P11-A05 | minor | confirmed (`probe_resume_416.py`) | A full-size leftover `staging/<sha>.tar.gz.part` (exit between fsync and rename) makes every later download send `Range: bytes=<size>-`. Real hosts answer 416, so updates fail until `staging/` is deleted by hand. |
| P11-A06 | minor | confirmed (`probe_double_submit.py`) | A form's `_submitting` flag is set only after async validators have been awaited, so two overlapping submissions both run `on_submit`, contrary to the docstring. |

## Observations below the reporting bar (not fixed)

- `WindowSession._flush` retries at once and without limit after `ok:false`. No trigger was found.
- A hostile page navigating to many unknown routes keeps one `NotFoundPage` each, bounded by `max_nodes`.
- `install.sh.in`:
  - ignores `--no-desktop`;
  - its managed branch tests for `install.py` but runs `install.sh`.

  Both are harmless today.

## Reviewed and found sound

- **`updates/archive.py`:** member-name checks; links, devices and duplicates refused; size and ratio limits; `O_EXCL|O_NOFOLLOW` writes.
- **`_http.py`:** https only (http only for loopback); the token is attached only for the API origin.
- **`sources.py`:** token handling and `gh`; asset-origin and tag checks.
- **`manifest.py`:** validation of names, checksums and sizes.
- **`_layout.py`:**
  - pointer validation, atomic writes;
  - rollback and quarantine;
  - locks.
- **`manager.py`:**
  - integrity before extraction, `release.json` checks;
  - offline venv install;
  - what prune keeps.
- **Managed install and uninstall scripts:** checksum coverage, symlink refusals, purge guards.
- **`devtools.build`:** overlap refusal, link policy, `dist/` and secrets excluded, atomic swap.
- **Page→Python boundary:**
  - event validation, `_hello` token binding;
  - type checks in `_submit` and `_query`;
  - Dropzone chunks, table events and routes.
- **Renderer:**
  - Markdown and RichText sanitizer;
  - Anchor link policy;
  - custom-asset URL allowlist;
  - the custom-event size limit.
- **`ui/_assets.py`:** path containment.
- **`Settings`:** atomic writes.

## Not checked by the reviewer

- P11-A04 was not run in a webview.
- `rpc.py` and `python-bridge.mjs` were only skimmed.
- Windows and macOS paths.
- `_catalog.py`, and `config.py` outside updates.
- The charts, dates, blocks and schedule adapters.
- The full suite was not run, only the probes.

## Coordinator release check (same phase)

The P11.03 release check of the dry-run wheel, outside the repository and offline, found that `wait_for_window()` still returned before the page was on screen. The screenshots showed the loading spinner. Disposition is in the table below.

## Dispositions

| ID | Disposition | Commit | Regression test |
| --- | --- | --- | --- |
| release check | fixed: first environment report after the committed tree's painted frame | a8242fa | `tests/ui/test_engine_native.py::test_wait_for_window_returns_when_the_page_is_on_screen` |
| P11-A01 | fixed: a managed release keeps `app/app.toml` untouched (the version must already equal it), so `checksums.txt` stays valid; probe now `install.py exit 0` | 7ce1a8a | `tests/unit/updates/test_release.py::test_managed_release_installs_with_any_valid_version_line` |
| P11-A02 | fixed: `batch()` defers patches (sent when the outermost batch ends) instead of holding `TREE_LOCK`; probe now completes with no freeze | bc89a14 | `tests/unit/ui/test_ui_session.py::test_batch_does_not_block_the_loop_and_sends_one_patch` |
| P11-A03 | fixed: sync providers, field validators and `validate=` run on the engine's worker pool, async ones on the loop; probe shows ~30 loop ticks during a 0.3 s provider | 32f574a | `tests/unit/ui/test_ui_forms_p04.py::test_sync_validators_and_providers_run_off_the_loop` |
| P11-A04 | fixed: untrusted `Html` uses the Markdown/editor sanitizer (no forms, inputs, media, styles) and opens links via `os.open`; CSP `form-action 'none'`; `examples/native/sound.py` marks its own audio markup `trusted=True` | 6d0cf4a, dc63ea6 | `tests/ui/test_security_native.py::test_untrusted_html_links_open_outside_the_app_window` (real runtime, loopback server + `xdg-open` stub), `tests/unit/ui/test_ui_security.py` (CSP) |
| P11-A05 | fixed: a full-size part is hash-checked and promoted without a request; HTTP 416 restarts once from zero; probe now STAGED | 1610456 | `tests/unit/updates/test_manager.py::test_complete_part_is_promoted_without_a_request`, `::test_complete_part_with_wrong_hash_restarts`, `::test_416_on_a_partial_part_restarts_from_zero` |
| P11-A06 | fixed: the busy flag is set before validation and cleared after the whole submission | da1c5eb | `tests/unit/ui/test_ui_forms_p04.py::test_overlapping_submissions_run_on_submit_once` |

A01 and A05 were fixed by a delegated Sonnet agent; the coordinator reviewed both diffs and re-ran both probes. The observations below the reporting bar stay open (no trigger found, or harmless today).

### Behaviour changes for users

- **Untrusted `ui.Html`** now drops:
  - `style` attributes;
  - media elements;
  - forms and inputs;
  - `data:` and remote images.

  Developer markup must use `trusted=True`.
- **`app.batch()`** sends nothing to any window until the outermost batch ends.
