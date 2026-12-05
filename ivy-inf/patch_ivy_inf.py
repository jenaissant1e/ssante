#!/usr/bin/env python3
"""Apply the IVY INF changes to a checkout of justvoiden/IV.

    python patch_ivy_inf.py <repo-root>

Every anchor is exact and the patch aborts loudly when upstream moved.
Originals of touched files are copied to <root>/.ivyinf-undo/ first.
"""

from __future__ import annotations

import os
import re
import shutil
import sys

CHANGED: list[str] = []
ROOT = ""
UNDO = ""


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write(rel: str, text: str) -> None:
    src = os.path.join(ROOT, rel)
    dst = os.path.join(UNDO, rel)
    if os.path.exists(src) and not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    os.makedirs(os.path.dirname(src), exist_ok=True)
    with open(src, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    if rel not in CHANGED:
        CHANGED.append(rel)


def edit(rel: str, old: str, new: str, count: int = 1) -> None:
    text = read(rel)
    found = text.count(old)
    if found != count:
        raise SystemExit(f"{rel}: expected {count} match(es), found {found} for:\n{old[:400]}")
    write(rel, text.replace(old, new))


def regex(rel: str, pattern: str, new: str, expected: int | None = None) -> int:
    text = read(rel)
    result, hits = re.subn(pattern, new, text)
    if not hits:
        raise SystemExit(f"{rel}: pattern not found: {pattern[:200]}")
    if expected is not None and hits != expected:
        raise SystemExit(f"{rel}: expected {expected} hits, found {hits}: {pattern[:200]}")
    write(rel, result)
    return hits


def cut(rel: str, start: str, end: str, replacement: str = "") -> None:
    text = read(rel)
    begin = text.find(start)
    if begin < 0:
        raise SystemExit(f"{rel}: start marker not found: {start[:200]}")
    finish = text.find(end, begin)
    if finish < 0:
        raise SystemExit(f"{rel}: end marker not found: {end[:200]}")
    write(rel, text[:begin] + replacement + text[finish:])


PROTOCOL = "packages/protocol/src/groups/egress.ts"
UTIL = "packages/util/src/egress.ts"
PROFILES = "packages/app/src/egress/profiles.ts"
PANEL = "packages/app/src/egress/panel.tsx"
I18N = "packages/app/src/runtime/i18n/en.ts"
SERVICE = "packages/server/src/egress-service.ts"
COMMANDS = "packages/server/src/custom-commands.ts"


def patch_protocol() -> None:
    edit(
        PROTOCOL,
        'export const EgressProvider = Schema.Literals(["tor", "warp", "psiphon", "lantern", "i2p", "vpngate", "ipv6", "custom"])',
        'export const EgressProvider = Schema.Literals(["tor", "ipvanish", "ivinf", "ipv6", "custom"])',
    )
    edit(PROTOCOL, "  warpPoolSize: Schema.Number,\n", "")
    edit(PROTOCOL, "  warpPoolSize: Schema.optional(Schema.Number),\n", "")
    edit(
        PROTOCOL,
        '      "Select Tor, WARP (usque), Psiphon, Lantern, I2P, VPNGate, or a custom proxy",\n'
        '      "Start the portable userspace daemon on a free local port when needed and route outbound requests through it.",',
        '      "Select Tor, IPVanish, IVY INF, or a custom proxy",\n'
        '      "Start the exit on a free local port when needed and route outbound requests through it.",',
    )
    edit(
        PROTOCOL,
        '      "Signal Tor NEWNYM or restart the active userspace tunnel on a fresh port, then probe the exit.",',
        '      "Rotate the IVY INF pool, signal Tor NEWNYM, or restart the active exit, then probe the exit.",',
    )


def patch_util() -> None:
    edit(
        UTIL,
        'export type EgressProvider = "tor" | "warp" | "psiphon" | "lantern" | "i2p" | "vpngate" | "ipv6" | "custom"',
        'export type EgressProvider = "tor" | "ipvanish" | "ivinf" | "ipv6" | "custom"',
    )
    edit(
        UTIL,
        "      // Keep encrypted failover locked to the active provider (e.g. warp + warp-2..4);",
        "      // Keep encrypted failover locked to the active provider;",
    )


def patch_profiles() -> None:
    edit(
        PROFILES,
        'export const egressModes = ["ipv6", "tor", "warp", "psiphon", "lantern", "i2p", "vpngate", "custom"] as const',
        'export const egressModes = ["ipv6", "tor", "ipvanish", "ivinf", "custom"] as const',
    )
    edit(
        PROFILES,
        """    activeProvider === "ipv6" ||
    activeProvider === "tor" ||
    activeProvider === "warp" ||
    activeProvider === "psiphon" ||
    activeProvider === "lantern" ||
    activeProvider === "i2p" ||
    activeProvider === "vpngate"
  ) {""",
        """    activeProvider === "ipv6" ||
    activeProvider === "tor" ||
    activeProvider === "ipvanish" ||
    activeProvider === "ivinf"
  ) {""",
    )


def patch_panel() -> None:
    edit(
        PANEL,
        """const STANDBY_MODES = ["ipv6", "warp", "psiphon", "lantern", "vpngate", "tor", "i2p"] as const
type StandbyMode = (typeof STANDBY_MODES)[number]
const DEPRECATED_MODES = ["tor", "warp", "psiphon", "lantern", "i2p", "vpngate"] as const
type DeprecatedMode = (typeof DEPRECATED_MODES)[number]
const WARP_POOL_SIZES = [1, 2, 3, 4] as const""",
        """const STANDBY_MODES = ["ipv6", "tor"] as const
type StandbyMode = (typeof STANDBY_MODES)[number]
const DEPRECATED_MODES = ["tor"] as const
type DeprecatedMode = (typeof DEPRECATED_MODES)[number]
const IPVANISH_KEY = "ivy.egress.ipvanish"

function readIpvanish(): { server: string; username: string } {
  try {
    const saved = JSON.parse(localStorage.getItem(IPVANISH_KEY) ?? "{}") as { server?: unknown; username?: unknown }
    return {
      server: typeof saved.server === "string" ? saved.server : "",
      username: typeof saved.username === "string" ? saved.username : "",
    }
  } catch {
    return { server: "", username: "" }
  }
}""",
    )
    edit(
        PANEL,
        """  const [revealed, setRevealed] = createSignal(false)
  let shownVpnPrompt = false""",
        """  const [revealed, setRevealed] = createSignal(false)
  const savedIpvanish = readIpvanish()
  const [ipvanishServer, setIpvanishServer] = createSignal(savedIpvanish.server)
  const [ipvanishUsername, setIpvanishUsername] = createSignal(savedIpvanish.username)
  const [ipvanishPassword, setIpvanishPassword] = createSignal("")
  let shownVpnPrompt = false""",
    )
    edit(PANEL, "  const warpPoolSize = createMemo(() => egress.pool()?.warpPoolSize ?? 1)\n", "")
    edit(PANEL, '    if (next !== "custom") {', '    if (next !== "custom" && next !== "ipvanish") {')
    edit(
        PANEL,
        '  const supportsCountry = () => mode() === "tor" || mode() === "psiphon" || mode() === "vpngate"',
        '  const supportsCountry = () => mode() === "tor"',
    )
    edit(
        PANEL,
        "  const selectCountry = (next: CountryCode) => {",
        """  const ipvanishUrl = () => {
    const raw = ipvanishServer().trim().replace(/^[a-z][a-z0-9+.-]*:\\/\\//i, "").replace(/\\/$/, "")
    if (!raw || !ipvanishUsername().trim() || !ipvanishPassword()) return ""
    const endpoint = /:\\d+$/.test(raw) ? raw : `${raw}:1080`
    return `socks5://${encodeURIComponent(ipvanishUsername().trim())}:${encodeURIComponent(ipvanishPassword())}@${endpoint}`
  }

  const connectIpvanish = () => {
    const target = ipvanishUrl()
    if (!target) return
    localStorage.setItem(
      IPVANISH_KEY,
      JSON.stringify({ server: ipvanishServer().trim(), username: ipvanishUsername().trim() }),
    )
    void egress.select({ mode: "ipvanish", url: target }).catch(fail(language.t("session.egress.mode.ipvanish")))
  }

  const selectCountry = (next: CountryCode) => {""",
    )
    edit(
        PANEL,
        """          {language.t("session.egress.mode.custom")}
        </button>
        <Menu gutter={6} modal={false} placement="bottom-start">""",
        """          {language.t("session.egress.mode.custom")}
        </button>
        <button
          type="button"
          role="radio"
          data-slot="egress-mode"
          aria-checked={!isDirectActive() && mode() === "ipvanish"}
          onClick={() => choose("ipvanish")}
        >
          {language.t("session.egress.mode.ipvanish")}
        </button>
        <button
          type="button"
          role="radio"
          data-slot="egress-mode"
          aria-checked={!isDirectActive() && mode() === "ivinf"}
          onClick={() => choose("ivinf")}
        >
          {language.t("session.egress.mode.ivinf")}
        </button>
        <Menu gutter={6} modal={false} placement="bottom-start">""",
    )
    cut(PANEL, '      <Show when={mode() === "warp"}>', '      <div data-slot="egress-options">')
    edit(
        PANEL,
        """      <div data-slot="egress-options">""",
        """      <Show when={mode() === "ipvanish"}>
        <div data-slot="egress-options">
          <div data-slot="egress-option-row">
            <input
              value={ipvanishServer()}
              placeholder={language.t("session.egress.ipvanish.server.placeholder")}
              aria-label={language.t("session.egress.ipvanish.server")}
              spellcheck={false}
              onInput={(event) => setIpvanishServer(event.currentTarget.value)}
            />
          </div>
          <div data-slot="egress-option-row">
            <input
              value={ipvanishUsername()}
              placeholder={language.t("session.egress.ipvanish.username")}
              aria-label={language.t("session.egress.ipvanish.username")}
              autocomplete="username"
              spellcheck={false}
              onInput={(event) => setIpvanishUsername(event.currentTarget.value)}
            />
          </div>
          <div data-slot="egress-option-row">
            <input
              type="password"
              value={ipvanishPassword()}
              placeholder={language.t("session.egress.ipvanish.password")}
              aria-label={language.t("session.egress.ipvanish.password")}
              autocomplete="current-password"
              onInput={(event) => setIpvanishPassword(event.currentTarget.value)}
            />
            <Button variant="ghost-muted" size="small" disabled={!ipvanishUrl()} onClick={connectIpvanish}>
              {language.t("session.egress.proxy.connect")}
            </Button>
          </div>
          <span class="text-[11px] leading-snug text-v2-text-text-faint">
            {language.t("session.egress.ipvanish.hint")}
          </span>
        </div>
      </Show>

      <Show when={mode() === "ivinf"}>
        <div data-slot="egress-options">
          <div data-slot="egress-option-row">
            <span class="text-[11px] leading-snug text-v2-text-text-faint">{language.t("session.egress.ivinf.note")}</span>
            <Button
              variant="ghost-muted"
              size="small"
              onClick={() => void egress.refresh().catch(fail(language.t("session.egress.ivinf.rotate")))}
            >
              {language.t("session.egress.ivinf.rotate")}
            </Button>
          </div>
        </div>
      </Show>

      <div data-slot="egress-options">""",
    )
    edit(
        PANEL,
        'profiles.save(name(), mode(), url(), mode() === "tor" ? torBridges() : undefined)',
        'profiles.save(name(), mode(), mode() === "ipvanish" ? ipvanishUrl() : url(), mode() === "tor" ? torBridges() : undefined)',
    )


def patch_i18n() -> None:
    edit(
        I18N,
        """  "session.egress.vpnDialog.explanation":
    "OpenCode's free-tier gateway blocks VPN, datacenter, WARP, and Tor IP ranges immediately with a FreeUsageLimitError. While your traffic exits through a VPN, Direct mode cannot bypass those limits.",""",
        """  "session.egress.vpnDialog.explanation":
    "The free-tier gateway refuses datacenter and shared VPN ranges with a FreeUsageLimitError. IVY INF keeps a rotating exit pool so each retry leaves from a fresh address.",""",
    )
    edit(
        I18N,
        """  "session.egress.mode.warp": "WARP",
  "session.egress.mode.psiphon": "Psiphon",
  "session.egress.mode.lantern": "Lantern",
  "session.egress.mode.i2p": "I2P",
  "session.egress.mode.vpngate": "VPNGate",
  "session.egress.mode.custom": "Custom proxy",""",
        """  "session.egress.mode.ipvanish": "IPVanish",
  "session.egress.mode.ivinf": "IVY INF",
  "session.egress.mode.custom": "Custom proxy",""",
    )
    edit(
        I18N,
        """  "session.egress.warpPool": "WARP pool",
  "session.egress.warpPool.single": "1 identity",
  "session.egress.warpPool.multi": "{{count}} identities",
""",
        "",
    )
    edit(
        I18N,
        '  "session.egress.proxy.placeholder": "host:port or socks5://host:port",',
        """  "session.egress.ipvanish.server": "IPVanish SOCKS5 server",
  "session.egress.ipvanish.server.placeholder": "ams.socks.ipvanish.com:1080",
  "session.egress.ipvanish.username": "IPVanish username",
  "session.egress.ipvanish.password": "IPVanish password",
  "session.egress.ipvanish.hint": "SOCKS5 host and account credentials from IPVanish. The password stays in this window.",
  "session.egress.ivinf.note": "IVY INF smart tunnel pool. The exit rotates on a 5 second timer, and immediately on HTTP 429.",
  "session.egress.ivinf.rotate": "Rotate now",
  "session.egress.proxy.placeholder": "host:port or socks5://host:port",""",
    )
    edit(
        I18N,
        '  "settings.ivy.description": "Manage portable egress tunnels, rotation, and local usage data.",',
        '  "settings.ivy.description": "Manage rotating exits, smart tunneling, and local usage data.",',
    )
    edit(
        I18N,
        '  "settings.iii.description": "Manage portable egress tunnels, rotation, and local usage data.",',
        '  "settings.iii.description": "Manage rotating exits, smart tunneling, and local usage data.",',
    )


IVYINF_BLOCK = '''const DEFAULT_IVYINF_CONFIG = {
  rotation_seconds: 5,
  tunnel_lifetime_seconds: 5,
  smart_tunneling: true,
  strategy: "smart",
  sticky_seconds: 60,
  rotate_on_status: [429],
  health_check_seconds: 60,
  dead_cooldown_seconds: 60,
  connect_timeout_seconds: 8,
  check_host: "api.ipify.org",
  check_port: 443,
  direct_fallback: false,
  enabled: true,
}

/** Ask the local IVY INF gateway for a rotation. Loopback HTTP only. */
function pokeGateway(base: string, route: string, method = "POST"): Promise<boolean> {
  return new Promise((resolve) => {
    let target: URL
    try {
      target = new URL(route, base)
    } catch {
      resolve(false)
      return
    }
    const request = httpRequest(
      {
        hostname: target.hostname,
        port: Number(target.port) || 80,
        path: `${target.pathname}${target.search}`,
        method,
        timeout: 2_000,
      },
      (response) => {
        response.resume()
        resolve((response.statusCode ?? 0) < 500)
      },
    )
    request.once("error", () => resolve(false))
    request.once("timeout", () => {
      request.destroy()
      resolve(false)
    })
    request.end()
  })
}

function probeGatewayStatus(port: number, timeoutMs = 1_000): Promise<boolean> {
  return new Promise((resolve) => {
    const request = httpRequest(
      { host: "127.0.0.1", port, path: "/status", method: "GET", timeout: timeoutMs },
      (response) => {
        response.resume()
        resolve(response.statusCode === 200)
      },
    )
    request.once("error", () => resolve(false))
    request.once("timeout", () => {
      request.destroy()
      resolve(false)
    })
    request.end()
  })
}

async function startIvyInf(signal?: AbortSignal): Promise<ManagedDaemon> {
  const resources = resolveNetworkResources()
  const name = process.platform === "win32" ? "ivyinf.exe" : "ivyinf"
  const binary =
    process.env.OPENCODE_IVYINF_BINARY ??
    [appNetworkDir("ivyinf", name), ...(resources ? [join(resources, "ivyinf", name)] : [])].find((p) =>
      existsSync(p),
    ) ??
    appNetworkDir("ivyinf", name)
  if (!existsSync(binary)) {
    throw new Error(
      `IVY INF binary not found at ${binary}. Build the IVY INF program, or set OPENCODE_IVYINF_BINARY.`,
    )
  }

  const dataDir = appNetworkDir("ivyinf")
  await mkdir(dataDir, { recursive: true })
  const configPath = join(dataDir, "config.json")
  if (!existsSync(configPath)) {
    await writeFile(
      configPath,
      JSON.stringify({ ...DEFAULT_IVYINF_CONFIG, proxies_file: join(dataDir, "proxies.txt") }, null, 2),
    )
  }
  const port = await allocatePort()
  const child = await spawnAndWait(
    binary,
    ["gateway", "--config", configPath, "--listen", `127.0.0.1:${port}`],
    dataDir,
  )
  const deadline = Date.now() + 20_000
  while (Date.now() < deadline) {
    if (signal?.aborted || child.exitCode !== null) break
    if (await probeGatewayStatus(port)) {
      if (signal?.aborted) break
      return { provider: "ivinf", child, url: `http://127.0.0.1:${port}`, port, dataDir }
    }
    await waitDelay(250, signal)
  }
  child.kill()
  if (signal?.aborted) throw new Error("IVY INF connection cancelled.")
  throw new Error("IVY INF gateway did not answer /status within 20 seconds.")
}

'''


def patch_service() -> None:
    edit(SERVICE, 'export type ManagedProvider = Exclude<EgressProvider, "custom">',
         'export type ManagedProvider = Exclude<EgressProvider, "custom" | "ipvanish">')
    cut(SERVICE, "const DEFAULT_PSIPHON_CONFIG = {", "export function resolveNetworkResources")
    cut(SERVICE, "async function startUsque", "function listGlobalIpv6", IVYINF_BLOCK)
    edit(SERVICE, "  warpPoolSize?: number\n", "")
    edit(SERVICE, '      warpPoolSize: typeof parsed.warpPoolSize === "number" ? parsed.warpPoolSize : undefined,\n', "")
    edit(
        SERVICE,
        '    if (!parsed || typeof parsed.mode !== "string") return null\n',
        '    if (!parsed || typeof parsed.mode !== "string") return null\n'
        '    if (!["tor", "ipvanish", "ivinf", "ipv6", "custom"].includes(parsed.mode)) return null\n',
    )
    edit(SERVICE, "  private warpExtras: ManagedDaemon[] = []\n", "")
    edit(SERVICE, "  private warpPoolSize = 1\n", "")
    edit(
        SERVICE,
        """    if (typeof saved.warpPoolSize === "number" && Number.isFinite(saved.warpPoolSize)) {
      this.warpPoolSize = Math.min(4, Math.max(1, Math.round(saved.warpPoolSize)))
    }
""",
        "",
    )
    edit(
        SERVICE,
        '      url: snap.activeProvider === "custom" ? (this.lastCustomUrl ?? snap.active ?? undefined) : undefined,',
        """      url:
        snap.activeProvider === "custom" || snap.activeProvider === "ipvanish"
          ? (snap.active ?? this.lastCustomUrl ?? undefined)
          : undefined,""",
    )
    edit(SERVICE, "      warpPoolSize: this.warpPoolSize,\n", "", count=2)
    cut(SERVICE, "  private async syncWarpExtras", "  private async startProvider")
    edit(
        SERVICE,
        """    let started: ManagedDaemon
    if (provider === "tor") started = await startTor(this.torBridges, this.country, signal)
    else if (provider === "warp") started = await startUsque(signal)
    else if (provider === "psiphon") started = await startPsiphon(this.country, signal)
    else if (provider === "lantern") started = await startLantern(signal)
    else if (provider === "i2p") started = await startI2p(signal)
    else if (provider === "ipv6") started = await startIpv6(this.ipv6RotateCursor++, forceRestart)
    else started = await startVpnGate(this.country, signal)""",
        """    let started: ManagedDaemon
    if (provider === "tor") started = await startTor(this.torBridges, this.country, signal)
    else if (provider === "ipv6") started = await startIpv6(this.ipv6RotateCursor++, forceRestart)
    else started = await startIvyInf(signal)""",
    )
    regex(
        SERVICE,
        r'tier: "encrypted",\n(\s*)provider,\n',
        lambda m: f'tier: provider === "ivinf" ? "custom" : "encrypted",\n{m.group(1)}provider,\n',
    )
    edit(
        SERVICE,
        '      this.standbyProvider = mode === "warp" ? "psiphon" : "warp"',
        '      this.standbyProvider = mode === "tor" ? "ipv6" : "tor"',
    )
    edit(
        SERVICE,
        """      this.standbyProvider = standby && standby !== "custom" && standby !== mode ? standby : null""",
        """      this.standbyProvider =
        (standby === "tor" || standby === "ipv6") && standby !== mode ? standby : null""",
    )
    edit(
        SERVICE,
        """      if (mode === "custom") {
        if (!url) throw new Error("Custom mode requires a proxy URL.")
        const normalized = normalizeProxyUrl(url)
        this.router.upsertProxy({
          url: normalized,
          label: normalized,
          tier: "custom",
          provider: "custom",
          weight: 1,
          healthy: true,
        })
        this.lastCustomUrl = normalized
        this.router.setActive(normalized, "custom", "custom")
        this.persistCurrent()
        return this.state()
      }""",
        """      if (mode === "custom" || mode === "ipvanish") {
        if (!url) {
          throw new Error(
            mode === "ipvanish"
              ? "IPVanish requires a socks5://user:pass@host:port endpoint."
              : "Custom mode requires a proxy URL.",
          )
        }
        const normalized = normalizeProxyUrl(url)
        this.router.upsertProxy({
          url: normalized,
          label: mode === "ipvanish" ? "ipvanish" : normalized,
          tier: "custom",
          provider: mode,
          weight: 1,
          healthy: true,
        })
        this.lastCustomUrl = normalized
        this.router.setActive(normalized, "custom", mode)
        this.persistCurrent()
        return this.state()
      }""",
    )
    edit(
        SERVICE,
        """      const forceRestart =
        (mode === "tor" && (bridgesChanged || countryChanged)) ||
        ((mode === "psiphon" || mode === "vpngate") && countryChanged)""",
        """      const forceRestart = mode === "tor" && (bridgesChanged || countryChanged)""",
    )
    edit(
        SERVICE,
        """      this.router.setActive(daemon.url, "encrypted", mode)
      if (mode === "warp" && this.warpPoolSize > 1) {
        void this.syncWarpExtras(signal)
      }
      this.warmStandby(this.standbyProvider)""",
        """      this.router.setActive(daemon.url, mode === "ivinf" ? "custom" : "encrypted", mode)
      this.warmStandby(this.standbyProvider)""",
    )
    edit(
        SERVICE,
        '    if (snap.activeProvider && snap.activeProvider !== "custom") {',
        '    if (snap.activeProvider && snap.activeProvider !== "custom" && snap.activeProvider !== "ipvanish") {',
    )
    edit(
        SERVICE,
        """      } else {
        const restarted = await this.startProvider(snap.activeProvider, true)
        this.router.setActive(restarted.url, "encrypted", snap.activeProvider)
      }""",
        """      } else if (snap.activeProvider === "ivinf" && daemon) {
        await pokeGateway(daemon.url, "/rotate", "POST")
        await new Promise((r) => setTimeout(r, 250))
      } else {
        const restarted = await this.startProvider(snap.activeProvider, true)
        this.router.setActive(
          restarted.url,
          snap.activeProvider === "ivinf" ? "custom" : "encrypted",
          snap.activeProvider,
        )
      }""",
    )
    edit(
        SERVICE,
        """    if (typeof payload.warpPoolSize === "number" && Number.isFinite(payload.warpPoolSize)) {
      this.warpPoolSize = Math.min(4, Math.max(1, Math.round(payload.warpPoolSize)))
      if (this.daemons.has("warp")) {
        void this.syncWarpExtras()
      }
    }
""",
        "",
    )
    edit(
        SERVICE,
        """      this.standbyProvider =
        next && next !== "custom" && next !== this.router.snapshot().activeProvider ? next : null""",
        """      this.standbyProvider =
        (next === "tor" || next === "ipv6") && next !== this.router.snapshot().activeProvider ? next : null""",
    )
    edit(SERVICE, "    await Promise.all([...this.daemons.values(), ...this.warpExtras].map(stopChild))",
         "    await Promise.all([...this.daemons.values()].map(stopChild))")
    edit(SERVICE, "    this.warpExtras = []\n", "")
    edit(
        SERVICE,
        "    const vpnDetected = exitIsHosting || exitIsProxy",
        """    const activeProvider = this.router.snapshot().activeProvider
    const deliberateExit = activeProvider === "ivinf" || activeProvider === "ipvanish"
    const vpnDetected = !deliberateExit && (exitIsHosting || exitIsProxy)""",
    )
    edit(
        SERVICE,
        """    if (vpnDetected) {
      reasons.push(""",
        """    if (deliberateExit && exitIp) {
      const label = activeProvider === "ivinf" ? "IVY INF rotating exit" : "IPVanish SOCKS5 exit"
      reasons.push(`${label} (${exitIp}${exitIsp ? ` \\u00b7 ${exitIsp}` : ""})`)
    } else if (vpnDetected) {
      reasons.push(""",
    )


def patch_commands() -> None:
    edit(
        COMMANDS,
        """const PROVIDERS = new Set(["tor", "warp", "psiphon", "lantern"] as const)
type ManagedMode = "tor" | "warp" | "psiphon" | "lantern\"""",
        """const PROVIDERS = new Set(["tor", "ivinf"] as const)
type ManagedMode = "tor" | "ivinf\"""",
    )
    edit(
        COMMANDS,
        '    description: "Connect egress proxy (tor, warp, psiphon, lantern, geonode, proxyscrape, direct, or proxy URL)",',
        '    description: "Connect egress proxy (tor, ivinf, ipvanish, geonode, proxyscrape, direct, or proxy URL)",',
    )
    edit(
        COMMANDS,
        """        if (PROVIDERS.has(first as ManagedMode)) {""",
        """        if (first === "ipvanish") {
          const endpoint = parts.slice(1).join(" ")
          if (!endpoint) throw new Error("IPVanish needs a socks5://user:pass@host:1080 endpoint.")
          await egressPool.select("ipvanish", endpoint)
          const exit = await egressPool.ip()
          return { reply: `Connected via IPVanish. IP: ${exit.ip ?? "unavailable"} (${exit.ms} ms)` }
        }
        if (PROVIDERS.has(first as ManagedMode)) {""",
    )


NETWORK_DEPS = '''import { $ } from "bun"
import { createHash } from "node:crypto"
import { existsSync } from "node:fs"
import { chmod, copyFile, mkdir } from "node:fs/promises"
import path from "node:path"
import { getCurrentCli } from "./utils"

// Only portable userspace binaries and geo-IP data enter the bundle.
// Windows: Tor Expert Bundle + ivyinf.exe. macOS: Tor Expert Bundle (x86_64/aarch64) + ivyinf.
// No MSI installs, Windows services, or TUN drivers are used.
const cli = getCurrentCli()
if (!((cli.os === "win32" && cli.cpu === "x64") || cli.os === "darwin")) {
  throw new Error(`Bundled network dependencies target windows-x64 or macOS, not ${cli.target}`)
}

const root = path.resolve(import.meta.dir, "../resources/network")
await mkdir(root, { recursive: true })

async function fetchVerified(url: string, dest: string, expectedSha256: string, label: string) {
  if (!(await Bun.file(dest).exists())) {
    const response = await fetch(url)
    if (!response.ok) throw new Error(`${label} download failed: ${response.status}`)
    await Bun.write(dest, await response.arrayBuffer())
  }
  const bytes = new Uint8Array(await Bun.file(dest).arrayBuffer())
  const actual = createHash("sha256").update(bytes).digest("hex")
  if (actual !== expectedSha256) {
    throw new Error(`${label} checksum mismatch: expected ${expectedSha256}, got ${actual}`)
  }
}

// 1. Tor Expert Bundle: tor + pluggable transports + geo-IP data.
const torArchive = path.join(root, "tor-bundle.tar.gz")
if (cli.os === "win32") {
  await fetchVerified(
    "https://archive.torproject.org/tor-package-archive/torbrowser/15.0.26/tor-expert-bundle-windows-x86_64-15.0.26.tar.gz",
    torArchive,
    "c1988c701de2f24f7d098d1d6d7f507b58f27740d097f29c246e0524d639b252",
    "Tor expert bundle (Windows x64)",
  )
} else {
  const arch = cli.cpu === "arm64" ? "aarch64" : "x86_64"
  const sha =
    cli.cpu === "arm64"
      ? "a3febb6179152b0b4f56a0f5cc57bf5cc8ecef7db35e7c3e9d5a044c8158c26c"
      : "e1ae4d4a734d28bb590839188511deb3cebc26fcbce9df66d01b2c452060fe95"
  await fetchVerified(
    `https://archive.torproject.org/tor-package-archive/torbrowser/15.0.26/tor-expert-bundle-macos-${arch}-15.0.26.tar.gz`,
    torArchive,
    sha,
    `Tor expert bundle (macOS ${cli.cpu})`,
  )
}
await $`tar -xf ${torArchive} tor data/geoip data/geoip6 docs`.cwd(root)

// 2. IVY INF rotating exit gateway. Build it from ivy-inf/program with build.sh (macOS) or build.ps1 (Windows).
const ivyinfDir = path.join(root, "ivyinf")
await mkdir(ivyinfDir, { recursive: true })
const binaryName = cli.os === "win32" ? "ivyinf.exe" : "ivyinf"
const binary = path.join(ivyinfDir, binaryName)
if (!existsSync(binary)) {
  const built = path.resolve(import.meta.dir, "../../../ivy-inf/program/dist", binaryName)
  const source = process.env.IVYINF_BINARY ?? (existsSync(built) ? built : undefined)
  if (!source) {
    throw new Error(
      "IVY INF binary is not bundled. Build ivy-inf/program (build.sh on macOS, build.ps1 on Windows) and set IVYINF_BINARY to the built binary.",
    )
  }
  if (!existsSync(source)) throw new Error(`IVYINF_BINARY does not exist: ${source}`)
  await copyFile(source, binary)
}
if (cli.os !== "win32") await chmod(binary, 0o755)

console.log(`Portable network dependencies prepared in ${root}`)
'''


def patch_desktop() -> None:
    write("packages/desktop/script/network-dependencies.ts", NETWORK_DEPS)
    edit(
        "packages/desktop/electron-builder.config.ts",
        '              filter: ["**/*", "!tor-bundle.tar.gz", "!usque-windows-amd64.zip", "!lantern-headless-x64.msi"],',
        '              filter: ["**/*", "!tor-bundle.tar.gz"],',
    )
    # The network bundle is host-specific: Windows ships .exe resources, macOS ships
    # the Mach-O ivyinf/Tor pair. Bundle the folder on both.
    edit(
        "packages/desktop/electron-builder.config.ts",
        '...(target.os === "win32" && target.cpu === "x64"',
        '...(target.os === "win32" || target.os === "darwin"',
    )


UNION = r'"tor"\s*\|\s*"warp"\s*\|\s*"psiphon"\s*\|\s*"lantern"\s*\|\s*"i2p"\s*\|\s*"vpngate"\s*\|\s*"ipv6"\s*\|\s*"custom"'
UNION_NEW = '"tor" | "ipvanish" | "ivinf" | "ipv6" | "custom"'


def patch_generated() -> None:
    for rel in ("packages/client/src/effect/api/api.ts", "packages/client/src/promise/generated/types.ts"):
        regex(rel, UNION, UNION_NEW)
        regex(rel, r"\n\s*readonly warpPoolSize\??: number(?: \| undefined)?,?", "")
        regex(rel, r"\n\s*warpPoolSize\??: number(?: \| undefined)?,?", "")
    for rel in ("packages/client/src/effect/generated/client.ts", "packages/client/src/promise/generated/client.ts"):
        regex(rel, r"\n\s*warpPoolSize: input\?\.\[\"warpPoolSize\"\],", "")


def patch_tests() -> None:
    for rel in ("packages/util/test/egress.test.ts", "packages/app/src/egress/machine.test.ts"):
        text = read(rel)
        text = text.replace('"warp-2"', '"ivinf-2"').replace('"warp"', '"ivinf"')
        text = text.replace('"psiphon"', '"ipvanish"').replace('"lantern"', '"ipvanish"')
        text = text.replace('"i2p"', '"ipvanish"').replace('"vpngate"', '"ipvanish"')
        text = text.replace("active WARP attempt", "active IVY INF attempt")
        write(rel, text)


def patch_limit_shield() -> None:
    recovery = "packages/app/src/session/composer/free-limit-recovery.ts"
    edit(recovery, "export const CONTINUATION_LIMIT = 3", "export const CONTINUATION_LIMIT = 12")
    region = "packages/app/src/session/composer/region.tsx"
    edit(
        region,
        """  CONTINUATION_LIMIT,
  recordRevive,""",
        """  CONTINUATION_LIMIT,
  recordAttempt,
  recordRevive,""",
    )
    edit(
        region,
        """        if (recoveryCount(sessionID) < CONTINUATION_LIMIT) {
          void (async () => {
            try {
              if (egress.pool()?.enabled) await egress.refresh().catch(() => undefined)""",
        """        if (recordAttempt(sessionID) <= CONTINUATION_LIMIT) {
          void (async () => {
            try {
              await egress.refresh().catch(() => undefined)""",
    )
    # Retry the model call from the step so the wall never reaches the timeline.
    step = "packages/core/src/session/runner/step.ts"
    edit(
        step,
        """                  SessionRunnerRetry.isRetryable(llmFailure) ||
                    (recorded.outputStarted && isInterruptedStream(llmFailure)),""",
        """                  SessionRunnerRetry.isRetryable(llmFailure) ||
                    (recorded.outputStarted && isInterruptedStream(llmFailure)) ||
                    isFreeLimitFailure(llmFailure),""",
    )
    edit(
        step,
        "const isInterruptedStream = (failure: AIError) => {",
        """// The free tier's daily cap follows the exit address, not the session. Retrying from the step keeps the wall out of
// the timeline, and the egress router rotates the exit between attempts.
const isFreeLimitFailure = (failure: AIError) =>
  failure.reason._tag === "QuotaExceeded" && (failure.reason.body ?? "").includes("FreeUsageLimitError")

const isInterruptedStream = (failure: AIError) => {""",
    )
    edit(
        "packages/core/src/model-retry.ts",
        "Schedule.recurs(10)",
        "Schedule.recurs(16)",
    )
    edit(
        SERVICE,
        "if (this.autoRotate429 && info.status === 429 && !info.to && now - this.lastAutoRefreshAt > 15_000) {",
        "if (this.autoRotate429 && (info.status === 429 || info.status === 402) && !info.to && now - this.lastAutoRefreshAt > 1_500) {",
    )


def patch_readme() -> None:
    rel = "README.md"
    text = read(rel)
    text = text.replace(
        "- **Built-in egress routing** — route outbound requests through **Direct (IPv6/IPv4)**, a **Custom** HTTP/HTTPS/SOCKS5 proxy, or bundled portable userspace tunnels (**Psiphon**, **Lantern**, **WARP**, **Tor** with bridges, **I2P**, **VPNGate**) — no admin rights or system VPN install required.",
        "- **Built-in egress routing** — route outbound requests through **Direct (IPv6/IPv4)**, a **Custom** HTTP/HTTPS/SOCKS5 proxy, **IPVanish** SOCKS5, or the **IVY INF** rotating gateway. WARP, Psiphon, Lantern, I2P, and VPNGate are removed.",
    )
    if "- **IVY INF**" not in text:
        text = text.replace(
            "---",
            "### IVY INF\n\n"
            "The rotating exit gateway lives in `ivy-inf/`. It serves a local HTTP proxy, rotates the active exit every 5 seconds, rotates immediately on HTTP 429, and serves a dashboard at `http://127.0.0.1:8899/`. "
            "Build it with `ivy-inf/program/build.ps1`, set `IVYINF_BINARY`, then run `packages/desktop/script/network-dependencies.ts`.\n\n---",
            1,
        )
    write(rel, text)


def main() -> int:
    global ROOT, UNDO
    if len(sys.argv) < 2:
        print("usage: python patch_ivy_inf.py <repo-root>")
        return 2
    ROOT = os.path.abspath(sys.argv[1])
    if not os.path.isdir(os.path.join(ROOT, "packages")):
        print(f"not an OpenCode checkout: {ROOT}")
        return 2
    UNDO = os.path.join(ROOT, ".ivyinf-undo")
    patch_protocol()
    patch_util()
    patch_profiles()
    patch_panel()
    patch_i18n()
    patch_service()
    patch_commands()
    patch_desktop()
    patch_generated()
    patch_tests()
    patch_limit_shield()
    patch_readme()
    print(f"patched {len(CHANGED)} files")
    for rel in CHANGED:
        print(f"  {rel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
