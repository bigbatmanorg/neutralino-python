# Final cycle, run 2: implement F01 to F11 autonomously

Mode: implementation. You are the coordinator for the last major development cycle of
`neutralino-python`. The owner approved F00 and every proposed decision on 2026-12-05.
Implement the whole remaining roadmap, F01 to F11 including F02A to F02C, in one unattended
run. The owner will not supervise. Keep going until F11 is done or a stop condition below is
reached.

## Read first, in this order

1. `AGENTS.md` (project rules) and your global rules.
2. `final-cycle/README.md` and `final-cycle/IMPLEMENTATION_PROMPT.md` ("Run 2" is your
   instruction).
3. Every file in `final-cycle/specs/`, then `final-cycle/tasks.json`,
   `final-cycle/acceptance.json` and `final-cycle/contracts/`.
4. `reports/final-cycle/F00/DECISION.md`: the approved decisions, exact pins, findings and
   risks. Its findings are requirements for the phases named there.
5. `reports/final-cycle/PROGRESS.md` and `reports/final-cycle/tasks.json`: the current
   state. If they show work past F00, you are resuming. Continue from the first unfinished
   task; do not redo verified work.

Reread this file whenever your context was compacted.

## Approved decisions (do not reopen without new evidence)

- One distribution, flat uv layout for generated apps, package-local `_app_metadata.json`
  and `assets/` read with `importlib.resources` (fixes the 0.3.0 `init --uv` wheel defect;
  write the failing regression test first).
- Desktop builds: keep the existing portable and managed builders. Add the per-ABI compiled
  payload (`vendor-abi/<tag>`, picked at boot, clear refusal for a missing ABI).
- One renderer. Designer uses a scoped same-document RenderHost per canvas plus a design
  overlay policy. No iframe, no second renderer.
- Terminal: stdlib PTY on Linux (`os.login_tty` helper, kill by session id); pywinpty 3.1.2
  (ConPTY) on Windows inside a Job object, one outstanding read, item size capped; existing
  RPC credits with acknowledgement after the xterm write callback. xterm pins as in
  DECISION.md section 4.
- HTTP: **httpx2 2.18.0 is the single HTTP stack** (owner Q1). No httpx, no httpx-sse. Our
  own bounded WHATWG SSE/NDJSON decoder (prototype in `F00/prototypes/streaming/`).
- MCP: `mcp>=2.3,<3` as extra `[mcp]`, lazy import, STDIO. The fallback (resources plus
  `list_skills`/`get_skill`) is the supported path. The beta Skills extension is opt-in on
  protocol 2026-07-28 only.
- Project files: one tracked design document, one commit-point file written last, a journal
  per transaction, OS advisory lock (`flock` / `msvcrt.locking`). Split `state.json` into
  tracked state and local state (owner Q2).
- Optional dependencies as extras plus lazy imports.
- The SDK keeps `requires-python = ">=3.11"`. Generated projects must not silently resolve
  to an untested Python: uv picked CPython 3.14 in F00. Either test 3.14 or pin the
  generated project's Python to the tested matrix.

Prototypes in `reports/final-cycle/F00/prototypes/` are evidence, not product code. Port
what you need into `src/` with tests; do not import from `reports/`.

## How to work

- Follow the phase order and dependencies in `final-cycle/tasks.json`. For each task: test
  first, smallest coherent shared change, focused tests, generators with `--check`, docs and
  skills kept in step. Reuse existing code; delete superseded code only after its consumers
  are migrated and the replacement tests pass.
- After each phase: run the full gate once (`nice -n 10 sh tools/check_all.sh`), with no
  agents running. Update `reports/final-cycle/PROGRESS.md`, the working
  `reports/final-cycle/tasks.json` and `reports/final-cycle/<phase>/` evidence. Ticking
  acceptance IDs needs evidence that ran.
- Commits: one per verified step, on `main`, imperative message, `git add <paths>` only,
  staged diff read for secrets, private paths and lab names. The repository is public.
- **Push**: you may push `main` (fast-forward only) after a phase's full gate has passed
  locally. Then check the GitHub CI run for that commit with `gh run watch` (deadline).
  Linux and Windows CI jobs must be green before you start the next phase's gate. A red CI
  is a bug to root-cause and fix, never to skip.
- **Never** tag, publish to PyPI, change release workflows' publishing behaviour or
  force-push. The release itself needs the owner.
- Agents: at most 2 workers in parallel, on disjoint files, none during a gate. You alone
  edit shared status files and wiring. Check each worker's real output.
- Independent review: at the end of F03, F06 and F09, and before FINAL, run a reviewer with
  fresh context against the specs and the real diff. Record each finding as fixed, rejected
  (with reason) or deferred (only with the owner).
- Write a status line at every stop: done of total, what is running, what is next, pushed or
  not.

## Platforms and the lab

- Linux GUI checks: private Xvfb display, `GDK_BACKEND=x11`, no `WAYLAND_DISPLAY`, test
  profile. Follow the `gui-check` skill.
- Windows: use the lab through the `proxmox-lab` skill. Work in an LF clone
  (`git -c core.autocrlf=false clone`). Lab addresses and passwords never go into the repo,
  logs or memory.
- **Windows GUI input must never reach the owner's session.** Do not drive GUI tests in a
  session the owner may be using (the owner often has an RDP session open on the usual
  Windows VM). Clone a dedicated Windows 11 VM from the template for GUI and desktop-script
  runs (owner Q4). If it needs an interactive logon that only the owner can set up, ask once,
  early, in a single batched question, and keep working on everything else.
- Real input on Windows uses the guarded approach in `F00/prototypes/osinput.py`: the test
  window is topmost, and every click or key checks that only that window can receive it.
- Known test-harness defect: `tests/support/native.py` and `tests/conftest.py` pick the
  Linux runtime binary even on Windows. Fix it test-first early (F01 or F02A).
- Never stop processes you did not start; stop yours by PID. Never use `pkill -f`. On
  Windows, launchers mean `Popen.pid` is not the app: own process trees with Job objects.
- Do not symlink `node_modules` into worktrees (it emptied the main checkout once in F00).

## Stop conditions

Stop and ask the owner only when:
- a mandatory gate fails and cannot be fixed without changing scope or design;
- the scope, a public API or a file format would have to change beyond the approved specs;
- you need access or data only the owner has (for example the Windows 11 VM logon);
- the release itself.

When something is blocked, record the blocker with evidence in PROGRESS.md, keep working on
independent tasks, and batch questions. A failed gate is never permission to narrow the
scope. Do not stop just because a phase is finished.

## End state

As `IMPLEMENTATION_PROMPT.md` "Final output" describes: a release-candidate checkout on
`main` (pushed, CI green), full test evidence on Linux and Windows, updated docs and skills,
component support ledger, migration notes, risk register (`maintenance/issues.json`),
clean independent consumer demos, built artifacts with hashes, and
`reports/final-cycle/FINAL.md` with pass or fail for every acceptance ID. Propose the
version number. Then stop and ask the owner to approve the release (tag and PyPI). Final
report: Result, Evidence, Decisions, Remaining, Delivery.
