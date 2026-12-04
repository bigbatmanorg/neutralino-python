# ADR-010 Repository layout, licence and spec README

Status: accepted (2026-12-03)

- Licence: MIT, matching upstream Neutralinojs (owner's start prompt). `THIRD_PARTY_NOTICES.md` lists websockets (BSD-3-Clause), Neutralinojs core (MIT plus bundled notices, shipped as `LICENSE.neutralinojs` next to any cached or bundled binary), and the official client (MIT) whose pinned `neutralino.js` is vendored unmodified in the scaffold template.
- The specification was copied unchanged in the first commit. The root `README.md` is then replaced by the SDK README; the specification README is preserved verbatim as `specs/README.md` (git history shows the move).
- Upstream checkouts and binaries live in the git-ignored `.upstream/`; `tools/fetch_upstream.py` recreates it from `contracts/upstream-lock.json` and verifies hashes.
- PyPI names `neutralino-python` and `neutralino` were unclaimed on 2026-12-03; nothing is published.
