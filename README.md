<div align="center">
<img src="assets/ssante-logo.png" width="112" alt="SSANTE">

<h1>SSANTE INFINITE</h1>

<p><strong>A privacy-first Windows coding agent.<br>
No telemetry. No usage wall. A different exit every request.</strong></p>

<p>
<img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS-FF2D78?style=flat-square&labelColor=111111" alt="Windows and macOS">
<img src="https://img.shields.io/badge/version-1.2.4-FF2D78?style=flat-square&labelColor=111111" alt="1.2.4">
<img src="https://img.shields.io/badge/base-OpenCode%202.4.1-FF2D78?style=flat-square&labelColor=111111" alt="OpenCode 2.4.1">
<img src="https://img.shields.io/badge/telemetry-none-FF2D78?style=flat-square&labelColor=111111" alt="No telemetry">
<img src="https://img.shields.io/badge/license-MIT-FF2D78?style=flat-square&labelColor=111111" alt="MIT">
</p>

<img src="assets/ssante-banner.png" width="100%" alt="SSANTE INFINITE">
</div>

## What this is

SSANTE INFINITE is a fork of [OpenCode](https://github.com/anomalyco/opencode)
rebuilt for Windows and macOS with the outbound path under your control. Every
provider request can leave through a rotating residential exit, a SOCKS5
tunnel, Tor or Psiphon. The session survives the moment a free-tier provider
says no.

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

## Network exits

| Mode | What it is | Rotation |
|---|---|---|
| **SSANTE gateway** | local HTTP proxy with a validated pool | timer, on 402/429, on demand |
| **SOCKS5** | any SOCKS5 endpoint, user supplied | per request or sticky |
| **Tor** | bundled Tor Expert Bundle | new circuit on demand |
| **Psiphon** | bundled Psiphon client | restart with a new region |
| **IPv6** | native prefix rotation | per request |
| **Custom** | one HTTP/SOCKS endpoint | none; manual |

The exit panel shows the active address, the last failover and the pool. The
gateway health-checks its exits; dead ones are benched.

---

## Install

Windows x64:

1. Download from [iii.rocks/app](https://iii.rocks/app/).
2. Run `SSANTE-INF-Setup-1.2.4-x64.exe`.
3. Launch, choose your project, say **Hi SSANTE**.

SHA-256 checksums: [SHA256SUMS.txt](https://iii.rocks/downloads/SHA256SUMS.txt).

macOS 13+, Apple Silicon or Intel, unsigned DMG/ZIP:

```
SSANTE-INF-Setup-<version>-arm64.dmg
SSANTE-INF-Setup-<version>-x64.dmg
```

The macOS build carries the same CLI, gateway and Tor resources. It is not
notarized; if Gatekeeper quarantines it:

```bash
xattr -cr "/Applications/SSANTE INFINITE.app"
```

---

## Build

**Prerequisites** — [Bun](https://bun.sh) 1.4+, Python 3.12+ for the gateway,
and Windows x64 or macOS 13+.

```powershell
git clone https://github.com/jenaissant1e/ssante
cd ssante
bun install
```

Build the gateway with its PyInstaller spec, then the CLI and desktop:

```powershell
bun run --cwd packages/cli build -- --single --baseline
bun run --cwd packages/desktop build
bun run --cwd packages/desktop pack
```

The desktop build script bundles the CLI, the gateway binary and the network
resources. Run the desktop build script on macOS to produce the DMG and ZIP:

```bash
./build-desktop.sh
```

Artifacts land in `~/Downloads`.

---

## Repository

```
packages/
  app/         renderer, routes, Theme Studio
  cli/         the CLI and the server
  desktop/     Electron shell, installer, icons
  server/      egress service, provider transport
  core/        session, provider plugins, usage
  schema/      protocol and data shapes
```

The gateway source, brand assets and toolchain ship beside the package tree.
Each subproject carries its own build instructions.

---

## Credits

- **SSANTE INF gateway, provider integration, limit shield** — SSANTE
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
