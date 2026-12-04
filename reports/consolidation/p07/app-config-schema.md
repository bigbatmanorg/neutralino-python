# P07 shared contract: per-application `app.toml`

Written by `neutralino init` templates (P07.01) and read by `neutralino.updates` (P07.04) and the managed packager (P07.03). Parsed with stdlib `tomllib` (Python 3.11+). Unknown keys are errors.

```toml
[app]
id = "org.example.inventory"      # [A-Za-z0-9][A-Za-z0-9_.]{0,127}; same rule as ui.Application(app_id=)
name = "Inventory"
version = "1.2.0"                  # SemVer 2.0.0
entry = "app.py"                   # relative to the project root

[updates]                          # optional; absent or enabled=false -> no update code runs
enabled = true
provider = "github"                # only "github" (and "url" for loopback tests / self-hosted manifests)
repository = "owner/name"          # github only
url = "http://127.0.0.1:8765/manifest.json"  # provider = "url" only; http allowed for loopback hosts only
auth = "auto"                      # auto | public | private
channel = "stable"                 # stable | prerelease
check_on_startup = true
check_interval_hours = 24          # 0 disables background checks
silent_on_failure = true           # background checks never show errors
activation = "next-start"          # next-start | prompt
keep_versions = 2                  # current + previous kept when pruning

[package]                          # managed packaging (P07.03); optional
requirements = "requirements.txt"  # pinned with hashes, or a uv/pip lock
python = ">=3.11"
```

Update policy (documented, accepted risk): release integrity is SHA-256 of each asset listed in a manifest fetched over HTTPS from the configured GitHub repository; no signature verification (no crypto dependency in the package, no custom crypto). Owners who need authenticity beyond GitHub account security must sign out-of-band; recorded in the maintenance risk register.
