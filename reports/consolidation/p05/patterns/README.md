# P05 communication patterns (8 rows)

Worktree branch p05-patterns. Environment: Linux, WebKitGTK under private Xvfb, pinned runtime.

Commands and results:
- `nice -n 10 uv run pytest -q -p no:cacheprovider tests/ui/test_patterns_native.py` x3: 11 passed each (27 s), see pytest-runs.txt
- `uv run python tools/close_coverage.py --phases P05`: closable 5 of the 8 rows; remaining
  GAP lines are target forms the resolver cannot resolve (not missing behaviour):
  - errors-timeouts: `neutralino.RpcError: unresolvable target form`
  - long-tasks: `RpcContext.progress: unresolvable target form`
  - streaming: `RpcContext.progress: unresolvable target form`
- `uv run ruff check . && uv run ruff format --check . && uv run pyright`: clean (0 errors)

Row -> example -> tests (all in tests/ui/test_patterns_native.py):
- streaming -> examples/patterns/streaming.py -> test_streaming_first_item_before_completion_cancel_and_bounded, test_streaming_into_ui_text_and_stop
- long-tasks -> long_tasks.py -> test_long_task_progress_cancel_and_no_leak, test_long_task_ui_progress_cancel_and_notify
- errors-timeouts -> errors_timeouts.py -> test_errors_and_timeouts_typed_and_sanitised, test_error_mapping_and_retry_rules
- multi-window-sync -> multi_window_sync.py -> test_two_windows_converge_and_closing_one_disposes_it
- optimistic-updates -> optimistic_updates.py -> test_optimistic_update_shows_first_and_server_row_replaces_it
- persistence -> persistence.py -> test_persistence_restart_round_trip_in_isolated_profile
- python-calls-page -> python_calls_page.py -> test_python_calls_page_call_response_timeout_absent_and_cancel
- python-push -> python_push.py -> test_push_tree_updates_and_native_events_in_order_and_stop_on_dispose

Found, not fixed (outside this task's blast radius): the JS bridge (src/neutralino/frontend/python-bridge.mjs,
`_terminal`) does not set `p.error` for a terminal `error` message of a *stream* call, so a Python stream
that raises before/while streaming ends the page's `for await` loop cleanly instead of throwing.
Repro: expose a stream=True generator that raises RpcError at its first step; `backend.stream(...)`
yields nothing and finishes with no error. The fix is one line (set p.error for p.stream) but the bridge is
copied/bundled into examples, explorer and the renderer assets, so it is left for the coordinator.
