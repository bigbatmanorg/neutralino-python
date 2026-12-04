# Bundle fixtures

Genuine `resources.neu` archives packed by the pinned official build tool
`@neutralinojs/neu@11.8.0` (contracts/upstream-lock.json), strictly offline from
the local npm cache, with `tests.support.apps.build_bundle`. Each `<name>.neu`
was packed from `<name>.config.json` plus a one-line page and `data/a.txt`.
They contain no credentials or personal data. The SDK never writes this
format; the unit tests only read it (independent audit A03).

| Fixture | Packed config |
|---|---|
| `sdk.neu` | `config.bundle_config(...)` (what `neutralino build --bundle` packs) |
| `foreign.neu` | a plain config listing another extension id |
| `unsafe-token.neu` | `sdk` with `modes.window.tokenSecurity = "none"` |
| `remote-url.neu` | `sdk` with a remote `url` |
