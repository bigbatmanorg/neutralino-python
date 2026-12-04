# Open items carried forward from P01

| Item | Found | Owner phase | Notes |
|---|---|---|---|
| Wheel ships the compiled renderer (React, Mantine, DOMPurify, recharts, dayjs, …) but `THIRD_PARTY_NOTICES.md` lists React only as build-time and no licence texts are installed for bundled JS | P01.03 wheel listing (`uv build`; 100 files, `neutralino/_data/renderer` 15) | P05.05 | `tools/build_assets.py` must emit a licence manifest of every package present in the bundle and install the texts under `_data/renderer/LICENSES/`; notices updated. |
| sdist contains `pyproject.toml.orig` written by the build backend | P01.03 | P11.03 | Harmless, inspect before release. |
