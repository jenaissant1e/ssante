# Handoff — SSANTE INF (formerly IVY INF)

## Canonical source

- GitHub: https://github.com/jenaissant1e/ssante
- Branch: `main`
- Commit with macOS support: `2f8c151`
- Local checkout: `C:\Users\Administrator\Downloads\iv-build\ssante-macos`
- Parent repo: `C:\Users\Administrator\Downloads\iv-build\IV-main` (this local checkout is a linked git worktree; do not delete the parent while using it)

If you need a standalone folder, clone the GitHub repo instead of copying the worktree.

## What this project is

An Electron desktop app forked from OpenCode 2.4.1, rebranded as SSANTE INF. It adds a controllable outbound path (Tor, Psiphon, rotating gateway, SOCKS/HTTP proxy, IPv6), a local usage meter, and a limit shield.

Key directories:

| Path | Role |
|---|---|
| `packages/desktop` | Electron shell, electron-builder config, icons, packaging |
| `packages/server` | Egress service: Tor, SSANTE INF gateway, Psiphon, IPv6, custom proxies |
| `packages/cli` | Bundled CLI (server + core + retry loop) |
| `packages/app` | Renderer UI, egress panel, composer |
| `ssante-inf/program` | Python gateway (`ssanteinf`), PyInstaller spec, tests |
| `ssante-inf/residential` | Residential exit coordinator/node scripts |
| `.github/workflows` | Windows/macOS release builds and gateway CI |

## macOS support added

- `.github/workflows/build-macos.yml` — builds arm64 and x64 DMG/ZIP on tags or manual dispatch.
- `ssante-inf/build-desktop.sh` — local macOS build: gateway, CLI, Electron app, DMG/ZIP.
- `ssante-inf/program/build.sh` — PyInstaller build on macOS/Linux.
- `packages/desktop/script/network-dependencies.ts` — cross-platform: downloads the macOS Tor Expert Bundle (arm64/x64, checksum-verified), bundles `ssanteinf`, preserves Psiphon on Windows, chmods the gateway.
- `packages/server/src/egress-service.ts` — macOS app-data dir (`~/Library/Application Support/Ivy/network`), macOS resource paths, `ssanteinf` / legacy `ivyinf` binary lookup.
- `packages/desktop/electron-builder.config.ts` — bundles the host network folder on macOS with a Mac-specific filter.
- `ssante-inf/program/ssanteinf.spec` — uses the Windows icon only on Windows.
- `.github/workflows/ssante-inf.yml` — gateway selftest/build matrix on Windows, macOS arm64, macOS x64.

## Build

macOS (run on a Mac):

```bash
cd ssante-inf
./build-desktop.sh
```

Output: `~/Downloads/SSANTE-INF-Setup-<version>-arm64.dmg` and `-x64.dmg` (plus ZIPs).

CI: GitHub Actions → **Build macOS** → Run workflow, or push a `v*` tag.

Windows:

```powershell
cd ssante-inf
.\build-desktop.ps1
```

Output: `%USERPROFILE%\Downloads\SSANTE-INF-Setup-<version>-x64.exe`.

## Status

- Desktop packaging tests: 22/22 pass (`bun test electron-builder.config.test.ts`).
- Egress service tests: 4/4 pass (`bun test test/egress-service.test.ts`).
- Gateway selftest passes on Windows; CI matrix builds/tests it on macOS.
- An actual macOS DMG was not built on this machine (Windows); the Mac runner or a local Mac produces it.
- The macOS build is unsigned. If Gatekeeper blocks it: `xattr -cr "/Applications/SSANTE INF.app"`.
- Tor and the SSANTE INF gateway are bundled on macOS. Psiphon remains Windows-only in this build.

## Useful next reads

- `README.md` — product and build overview.
- `AGENTS.md` — repository conventions.
- `packages/desktop/AGENTS.md` — desktop-specific rules.
- `ssante-inf/program/README.md` — gateway commands and config.
