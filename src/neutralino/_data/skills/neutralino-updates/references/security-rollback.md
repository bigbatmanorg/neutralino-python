# Security, trial and rollback

## Policy

- **Integrity, not authenticity (accepted risk).** Assets are checked against the SHA-256 and size in a
  manifest fetched over HTTPS from the configured repository or URL. There is no signature verification; whoever
  can publish releases there can ship code. Owners who need more must sign out of band.
- HTTPS only; `http` for loopback hosts only (tests, same-machine manifests), checked on every redirect hop;
  https to http redirects refused; at most 5 redirects; 15 s timeouts; bounded responses (API 4 MiB, manifest
  256 KiB, asset size from the manifest, at most 1 GiB).
- Archives: relative names only, no `..`, absolute paths, backslashes or control characters; regular files
  and directories only (links, devices, FIFOs refused); no duplicates (also case-insensitive); at most 50,000
  members, 2 GiB expanded, ratio 200:1; byte counts enforced while streaming.
- GitHub `auth`: `public` anonymous only; `auto` (default) anonymous first, then the user's own credentials
  if refused (404/401/403 without a rate limit); `private` credentials directly. Credentials come from
  `GH_TOKEN`/`GITHUB_TOKEN`, else `gh auth token --hostname github.com` (10 s timeout, prompts disabled). The token
  goes only to the configured API origin (`https://api.github.com` by default) as `Authorization: Bearer`; for
  another API address `gh` is asked for that host, never `github.com`; never to the storage host GitHub redirects
  downloads to, never in a URL, argv or log, never written to disk. No other token sources are searched.
- Rate limits: a 403/429 with `X-RateLimit-Remaining: 0` (or `Retry-After`) pauses checks until the reset time,
  persisted in the cache file; ETags make repeated checks conditional.

## Trial and rollback

1. Stage: new version alongside the current one in `versions/<v>/`, pointer `pending` (or `staged`).
2. Next launch: `previous = current`, `current = trial = <v>`.
3. The new version calls `confirm_healthy()` when backend and page are ready: the trial ends, old versions
   are pruned (current, previous if `keep_versions >= 2`, pending/staged, newer extras up to `keep_versions`).
4. A crash, exit or close before confirming: the next launch switches back to `previous`, moves the failed
   version to `quarantine/` and never activates or stages it again. With no usable previous version it keeps
   the current one.

Rollback restores application files only. Application data is never rolled back: migrations must stay
compatible with the previous version or back up their data.

## Failure kinds to handle

`NoReleaseError` (no release yet), `NotFoundError`, `GhMissingError` (private repo, no token, no `gh`),
`UnauthorizedError`, `RateLimitedError`, `NetworkError`, `InvalidManifestError`, `WrongApplicationError`,
`WrongPlatformError`, `IntegrityError` (checksum or size), `UnsafeArchiveError`, `LockedError` (another
download or install holds the lock). Each has a message and a `hint`; show them for manual checks only.

## Tests that exist (framework source repository, not the wheel)

Unit tests of every module, and end-to-end tests (real Neutralino launch, local release server: first install, stage, restart, confirmed version, broken version rolled back, process
lock, data unchanged, managed venv with a compiled wheel). A private-repository smoke against github.com is not
automated (needs owner-authorized credentials); the private flow is tested against a fake API and a fake `gh`.
Windows: stage, trial, confirm, rollback and quarantine run with the real runtime (first install through the
release's launcher, not `install.sh`). macOS: implemented, untested.
