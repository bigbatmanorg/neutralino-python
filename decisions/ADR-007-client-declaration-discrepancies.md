# ADR-007 Native shapes win over client type declarations

Status: accepted (2026-12-03)

## Evidence (core controller vs client `.d.ts`)
| Route | Client declaration | Native behaviour (authoritative) |
|---|---|---|
| `computer.getGPUs` | `{id,vendor,name,memorySize,cacheSize,maxFrequency}` | `{id,deviceId,vendorId,vendor,dedicatedMemory,sharedMemory}` |
| `computer.getDisks` | returns `Disk` | returns an array; each item adds `mountPoint` |
| `computer.getNetworkInterfaces` | `{[name]: Address}` | `{[name]: Address[]}` |
| `clipboard.getFormat` | `unknown|text|image` | also `html` |
| `clipboard.writeImage` | no alpha fields | `alphaMask`, `alphaShift` required |
| `filesystem.setPermissions` | `Promise<void>` | returns the requested permission bits as an integer |
| `os.execCommand` | no `envs` | reads `envs` |
| `net.request` | `params`/`headers` arrays | read as objects; also reads `body`, `allowRedirects`, `contentType` |
| `window.setBadge` | not exported | native route exists; silent no-op on Linux/FreeBSD (`window.cpp:1023-1024`, `(void)count`); inventory os = windows, darwin |
| `ErrorCode` union | includes `NE_FS_RMDIRER`, `NE_FS_FILRMER`, `NE_FS_COPYFER`, `NE_FS_MOVEFER` | never emitted |

## Decision
Python types follow the native controller. Each difference is recorded in the inventory entry `notes`; per-route native tests assert the returned keys.
