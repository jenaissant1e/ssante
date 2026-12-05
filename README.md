<div align="center">
<img src="ivy-inf/brand/ivyinf-logo-256.png" width="112" alt="IVY">

<h1>IVY INFINITE</h1>

<p><strong>A privacy-first Windows coding agent.<br>
No telemetry. No usage wall. A different exit every request.</strong></p>

<p>
<img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS-FF6A00?style=flat-square&labelColor=111111" alt="Windows and macOS">
<img src="https://img.shields.io/badge/version-1.1.1-FF6A00?style=flat-square&labelColor=111111" alt="1.1.1">
<img src="https://img.shields.io/badge/base-OpenCode%202.4.1-FF6A00?style=flat-square&labelColor=111111" alt="OpenCode 2.4.1">
<img src="https://img.shields.io/badge/telemetry-none-FF6A00?style=flat-square&labelColor=111111" alt="No telemetry">
<img src="https://img.shields.io/badge/license-MIT-FF6A00?style=flat-square&labelColor=111111" alt="MIT">
</p>

<img src="ivy-inf/brand/ivyinf-banner-1280.png" width="100%" alt="IVY INFINITE">
</div>

## What this is

IVY INFINITE is a fork of [OpenCode](https://github.com/anomalyco/opencode) rebuilt for Windows and macOS with the outbound path under your control. Every provider request can leave through a rotating residential exit, a SOCKS5 tunnel, Tor or Psiphon. The session survives the moment a free-tier provider says no.

| Layer | What you get |
|---|---|
| **Egress** | Six routing modes, three rotation strategies, live exit proof in the panel |
| **Limit shield** | 402 and 429 both trigger rotate-and-replay, never a dead composer |
| **Identity** | One exit per connection; keep-alive off across rotations, so no TLS session survives the switch |
| **Footprint** | Sentry, OpenTelemetry export and phone-home removed at the source |
| **Base** | OpenCode 2.4.1 — Code Mode, automations, remote machines, session search |

---

## How a request moves

1. The provider call enters the egress layer with the active profile.
2. The router picks an exit: sticky for a TTL, rotating per connection, or random per request.
3. The request leaves through that exit; rotating exits send `connection: close` and disable keep-alive.
4. A 402 or 429 marks the provider's quota, rotates the exit and replays the call.
5. A dead exit fails over to the next one and is counted; the request still completes.

---

## Egress

Six modes, selected from the panel or saved as a profile:

| Mode | Path | Identity |
|---|---|---|
| `ivinf` | IVY INF gateway, local HTTP proxy | Rotating residential pool |
| `ipvanish` | IPVanish SOCKS5 | Datacenter, stable |
| `psiphon` | Psiphon console client, tunnelled | Psiphon network |
| `tor` | Tor, optional bridges | Tor exit |
| `ipv6` | Native IPv6 egress, IPv4 fallback | Your prefix |
| `custom` | Any HTTP, HTTPS or SOCKS5 URL | Whatever you point it at |

**Strategies.** `sticky` holds one exit for a TTL, `rotate` takes a fresh exit per connection, `random` picks per request.

**Failover.** A 402 or 429 rotates the active exit, clears that provider's quota state and replays the request. Exits that stop answering are cooled down and skipped.

**Exit proof.** The panel reads the live exit IP and ASN through the active proxy, not through the direct line. Device support reports IPv6 prefix availability, adapter bindings and VPN adapters on the machine.

---

## IVY INF gateway

The gateway lives in [`ivy-inf/`](ivy-inf/). It is a local HTTP proxy with a validated pool and a rotation cursor.

- **Pool** — residential endpoints, validated on load, ranked by first-byte latency.
- **Router** — round-robin, random or sticky; per-connection cursor; cooldown on failure.
- **Probe** — bare-IP check with passthrough rejection, so a proxy that answers with its own body is dropped.
- **Admin** — `GET /status`, `POST /rotate`, `POST /reload`, `POST /refresh`, `POST /config`.
- **Toolchain** — `proxy_check`, `rotator`, `ipv6_rotator`, `pool_refresh`, bundled beside the binary and reachable as subcommands.

```powershell
ivyinf --version              # IVY INF 1.1.0
ivyinf rotator --help         # SOCKS5 + HTTP rotator
ivyinf refresh --help         # rebuild and rank the pool
ivyinf ipv6 --status          # adapter and prefix report
```

Verify the path yourself:

```powershell
curl.exe -x http://127.0.0.1:60909 https://api.ipify.org
curl.exe -x http://127.0.0.1:60909 https://api.ipify.org
```

Two different addresses is the expected result.

---

## What was removed

- Sentry crash reporting, OpenTelemetry trace export, error-report phone-home.
- The provider auto-updater calls.
- The composer lockout panel and the upsell modal.

What replaced them: local session usage tracking, one-click session revival and egress preferences that persist across restarts.

---

## Install

**Windows x64, signed NSIS installer.**

Download: [iii.rocks/app](https://iii.rocks/app/) · checksums: [SHA256SUMS.txt](https://iii.rocks/downloads/SHA256SUMS.txt)

```
IVY-INF-Setup-1.1.1-x64.exe
sha256  357c44457f9716b848a8ec62dcf371a8a9239f10ca29d6f211d7a857ed5a7a08
```

The installer carries the CLI, the gateway binary and the network resources. No first-run download.

**macOS 13+, Apple Silicon or Intel, unsigned DMG/ZIP.**

The macOS build is produced by `ivy-inf/build-desktop.sh` (or the `Build macOS` GitHub Actions workflow on a tag):

```
IVY-INF-Setup-<version>-arm64.dmg
IVY-INF-Setup-<version>-x64.dmg
```

The bundle carries the same CLI, `ivyinf` gateway and Tor resources. It is not notarized; see the macOS build section below for the Gatekeeper step.

---

## Build

**Prerequisites** — [Bun](https://bun.sh) 1.4+, Python 3.12+ for the IVY INF gateway, and either Windows x64 or macOS 13+ (Apple Silicon or Intel). Go is only needed to rebuild `vpngate-proxy`.

```powershell
git clone https://github.com/jenaissant1e/ssante
cd ssante
bun install

# 1. CLI
cd packages/cli
bun run script/build.ts --single
Copy-Item -Recurse -Force dist\cli-windows-x64 dist\cli-windows-x64-baseline

# 2. Desktop
cd ..\desktop
$env:OPENCODE_CHANNEL = "prod"
$env:OPENCODE_VERSION = "1.1.1"
bun run build
Set-Content -NoNewline resources\opencode-cli.version "1.1.1"

# 3. Package
bun run pack
```

Installer output: `dist/desktop/opencode-desktop-win-x64.exe`.

### macOS

Build the DMG and ZIP for the current Mac:

```bash
cd ivy-inf
./build-desktop.sh
```

Artifacts land in `~/Downloads`:

- `IVY-INF-Setup-<version>-arm64.dmg` (Apple Silicon)
- `IVY-INF-Setup-<version>-x64.dmg` (Intel)
- matching `.zip` builds

The script builds the `ivyinf` gateway with PyInstaller, the CLI for the host architecture, the Electron app, and an unsigned DMG/ZIP. On first launch macOS may quarantine the unsigned bundle:

```bash
xattr -cr "/Applications/IVY INF.app"
```

For a Developer ID-signed build, set `CSC_LINK` / `CSC_KEY_PASSWORD` and drop `-c.mac.identity=null` from the script. Notarization is not wired into this fork yet.

The GitHub Actions workflow `.github/workflows/build-macos.yml` builds both architectures on tags.

Network binaries (`tor`, `ivyinf`) are fetched into `packages/desktop/resources/network/` by:

```bash
cd packages/desktop
bun run script/network-dependencies.ts
```

The script selects the Tor Expert Bundle for the host platform (Windows x64, macOS arm64 or macOS x64) and bundles the matching `ivyinf` binary.

---

## Repository

```
packages/
  app/         desktop renderer — egress panel, composer, session UI
  cli/         the opencode CLI, windows-x64 baseline build
  client/      typed API client and generated types
  desktop/     Electron shell, packaging, network resources
  protocol/    effect/http-api schemas, including egress
  server/      the service — egress-service, provider transport
  util/        shared helpers, egress router
ivy-inf/
  program/     gateway source, PyInstaller spec, build.sh / build.ps1
  brand/       logo, banner, social card, renderer
  toolchain/   standalone proxy and IPv6 utilities
```

---

## Verify the chain

```powershell
$svc = Get-Content "$env:USERPROFILE\.local\state\opencode\service.json" -Raw | ConvertFrom-Json
curl.exe -u "opencode:$($svc.password)" "$($svc.url)/api/experimental/egress"
```

```json
{"activeProvider":"ivinf","active":"http://127.0.0.1:60909","autoRotate429":true}
```

---

## Credits

- **IVY INF gateway, provider integration, limit shield** — III
- **Original fork** — [@itsmevoiden](https://github.com/itsmevoiden)
- **Build and distribution** — [@jenaissant1e](https://github.com/jenaissant1e)

Built on [anomalyco/opencode](https://github.com/anomalyco/opencode). MIT.

<div align="center"><pre>
.-==-. .-==-.      .-==-.
:#@@#:  :#@@#:    :#@@#:
.*@@*.   .*@@*.  .*@@*.
.*@@*.    .*@@*..*@@*.
.*@@*.     .*@@@@@@*.
:#@@#:      .*@@@@*.
'-==-'       '-==-'
</pre></div>
