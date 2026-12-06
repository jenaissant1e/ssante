import { execFile, spawn, type ChildProcess } from "node:child_process"
import { createHash, randomBytes } from "node:crypto"
import { lookup } from "node:dns/promises"
import { existsSync, readFileSync } from "node:fs"
import { mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile } from "node:fs/promises"
import { createServer as createHttpServer, request as httpRequest, type Server as HttpServer } from "node:http"
import { createConnection, createServer as createNetServer, isIP, isIPv6, type AddressInfo } from "node:net"
import { homedir, networkInterfaces } from "node:os"
import { dirname, join } from "node:path"
import { promisify } from "node:util"
import { sharedEgress } from "@opencode/util/egress"
import type {
  EgressExit,
  EgressProvider,
  EgressPublicFeed,
  EgressState,
  EgressSupportCheck,
  EgressTier,
  EgressUpdatePayload,
} from "@opencode/protocol/groups/egress"

const execute = promisify(execFile)

export type ManagedProvider = Exclude<EgressProvider, "custom" | "ipvanish">

type ManagedDaemon = {
  provider: ManagedProvider
  child?: ChildProcess
  server?: HttpServer
  cleanup?: () => Promise<void> | void
  url: string
  port: number
  controlPort?: number
  cookiePath?: string
  dataDir: string
  ephemeralDir?: string
}

function daemonAlive(daemon: ManagedDaemon | undefined): boolean {
  if (!daemon) return false
  if (daemon.server) return daemon.server.listening
  return daemon.child ? daemon.child.exitCode === null : false
}

export function resolveNetworkResources(): string | undefined {
  const candidates: string[] = []
  if (process.env.OPENCODE_NETWORK_RESOURCES) candidates.push(process.env.OPENCODE_NETWORK_RESOURCES)
  const execDir = dirname(process.execPath)
  candidates.push(
    join(execDir, "network"),
    join(execDir, "..", "network"),
    join(execDir, "..", "resources", "network"),
  )
  if (process.platform === "win32") {
    const localAppData = process.env.LOCALAPPDATA
    if (localAppData) {
      candidates.push(
        join(localAppData, "Programs", "IVY INF", "resources", "network"),
        join(localAppData, "Programs", "Ivy", "resources", "network"),
        join(localAppData, "Programs", "IV", "resources", "network"),
      )
    }
    const programFiles = process.env.ProgramFiles
    if (programFiles) {
      candidates.push(join(programFiles, "Ivy", "resources", "network"))
    }
  }
  if (process.platform === "darwin") {
    // Electron passes OPENCODE_NETWORK_RESOURCES from process.resourcesPath, but the
    // bundled CLI and a manually installed .app also need a filesystem fallback.
    candidates.push(
      join(execDir, "..", "Resources", "network"),
      join(homedir(), "Applications", "IVY INF.app", "Contents", "Resources", "network"),
      "/Applications/IVY INF.app/Contents/Resources/network",
    )
  }
  return candidates.find((dir) => existsSync(dir))
}

function appDataDir() {
  if (process.platform === "win32") {
    return process.env.LOCALAPPDATA ?? join(homedir(), "AppData", "Local")
  }
  if (process.platform === "darwin") {
    return join(homedir(), "Library", "Application Support")
  }
  return process.env.XDG_CONFIG_HOME ?? join(homedir(), ".config")
}

function appNetworkDir(...segments: string[]) {
  return join(appDataDir(), "Ivy", "network", ...segments)
}

/** Reserve an ephemeral free TCP port on 127.0.0.1 for a spawned local proxy. */
export async function allocatePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = createNetServer()
    server.unref()
    server.once("error", reject)
    server.listen(0, "127.0.0.1", () => {
      const address = server.address()
      const port = typeof address === "object" && address ? address.port : 0
      server.close((err) => {
        if (err) reject(err)
        else if (!port) reject(new Error("Failed to allocate local port."))
        else resolve(port)
      })
    })
  })
}

export function normalizeCountry(raw: string | null | undefined): string | null {
  if (!raw) return null
  const clean = raw.trim().toUpperCase()
  if (!clean || clean === "AUTO") return null
  if (!/^[A-Z]{2}$/.test(clean)) {
    throw new Error(`Invalid country code "${raw}". Expected a 2-letter ISO code like DE, NL, GB, JP, or US.`)
  }
  return clean
}

export function normalizeProxyUrl(raw: string): string {
  const trimmed = raw.trim()
  if (!trimmed) throw new Error("Proxy URL cannot be empty.")
  const withScheme = /^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(trimmed) ? trimmed : `http://${trimmed}`
  let parsed: URL
  try {
    parsed = new URL(withScheme)
  } catch {
    throw new Error(`Invalid proxy URL: ${raw}`)
  }
  if (!["http:", "https:", "socks4:", "socks5:", "socks5h:"].includes(parsed.protocol)) {
    throw new Error(`Unsupported proxy scheme: ${parsed.protocol}`)
  }
  if (!parsed.hostname || !parsed.port) {
    throw new Error(`Proxy URL must include host and port: ${raw}`)
  }
  return parsed.toString().replace(/\/$/, "")
}

function listening(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = createConnection({ host: "127.0.0.1", port })
    const finish = (ready: boolean) => {
      socket.destroy()
      resolve(ready)
    }
    socket.setTimeout(1000)
    socket.once("connect", () => finish(true))
    socket.once("error", () => finish(false))
    socket.once("timeout", () => finish(false))
  })
}

function probeHttpConnect(port: number, timeoutMs = 10_000): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = createConnection({ host: "127.0.0.1", port })
    let settled = false
    const finish = (ready: boolean) => {
      if (settled) return
      settled = true
      socket.destroy()
      resolve(ready)
    }
    socket.setTimeout(timeoutMs)
    socket.once("connect", () => socket.write("CONNECT api.ipify.org:443 HTTP/1.1\r\nHost: api.ipify.org:443\r\n\r\n"))
    socket.once("data", (chunk) => finish(/^HTTP\/1\.[01] 200/.test(chunk.toString("latin1"))))
    socket.once("timeout", () => finish(false))
    socket.once("error", () => finish(false))
    socket.once("close", () => finish(false))
  })
}

async function stopChild(daemon: ManagedDaemon) {
  if (daemon.server) {
    await new Promise<void>((resolve) => daemon.server!.close(() => resolve()))
  }
  if (daemon.child) {
    const child = daemon.child
    const exited =
      child.exitCode !== null
        ? Promise.resolve()
        : new Promise<void>((resolve) => {
            const timer = setTimeout(resolve, 5_000)
            child.once("exit", () => {
              clearTimeout(timer)
              resolve()
            })
          })
    child.kill()
    await exited
  }
  if (daemon.cleanup) {
    await Promise.resolve(daemon.cleanup()).catch(() => undefined)
  }
  if (daemon.ephemeralDir) {
    void rm(daemon.ephemeralDir, { recursive: true, force: true }).catch(() => {})
  }
}

function torControl(commands: string[], port: number): Promise<void> {
  return new Promise((resolve, reject) => {
    const socket = createConnection({ host: "127.0.0.1", port })
    const pending = [...commands]
    let buffer = ""
    const fail = (error: Error) => {
      socket.destroy()
      reject(error)
    }
    const next = () => {
      const command = pending.shift()
      if (command) {
        socket.write(`${command}\r\n`)
        return
      }
      socket.destroy()
      resolve()
    }
    socket.setTimeout(5000)
    socket.once("connect", next)
    socket.once("error", fail)
    socket.once("timeout", () => fail(new Error("Tor control request timed out.")))
    socket.once("end", () => fail(new Error("Tor closed the control connection before completing the request.")))
    socket.on("data", (chunk) => {
      buffer += chunk.toString()
      const lines = buffer.split("\r\n")
      buffer = lines.pop() ?? ""
      for (const line of lines) {
        if (line.startsWith("250 ")) {
          next()
          return
        }
        if (/^[45]\d\d[ -]/.test(line)) fail(new Error(`Tor control: ${line}`))
      }
    })
  })
}

async function spawnAndWait(
  binary: string,
  args: string[],
  cwd?: string,
  env?: NodeJS.ProcessEnv,
): Promise<ChildProcess> {
  const child = spawn(binary, args, { cwd, env: env ? { ...process.env, ...env } : undefined, windowsHide: true, stdio: "ignore" })
  await new Promise<void>((resolve, reject) => {
    child.once("spawn", resolve)
    child.once("error", reject)
  })
  return child
}

function waitDelay(ms: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) return Promise.resolve()
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      resolve()
    }
    signal?.addEventListener("abort", onAbort, { once: true })
  })
}

async function startTor(bridges: boolean, country: string | null, signal?: AbortSignal): Promise<ManagedDaemon> {
  const resources = resolveNetworkResources()
  const binary =
    process.env.OPENCODE_TOR_BINARY ??
    join(resources ?? appNetworkDir("tor"), "tor", process.platform === "win32" ? "tor.exe" : "tor")
  if (!existsSync(binary)) {
    throw new Error(`Tor binary not found at ${binary}. Run desktop network-dependencies or set OPENCODE_TOR_BINARY.`)
  }

  // Tor keeps a lock file inside DataDirectory. A fixed path leaves the next
  // launch stuck behind a lock held by a tor that outlived its parent, so every
  // launch gets its own run directory and the previous ones are swept.
  const dataRoot = appNetworkDir("tor-data")
  await mkdir(dataRoot, { recursive: true })
  const cutoff = Date.now() - 24 * 60 * 60 * 1000
  for (const entry of await readdir(dataRoot, { withFileTypes: true }).catch(() => [])) {
    if (!entry.isDirectory() || !entry.name.startsWith("run-")) continue
    const stale = join(dataRoot, entry.name)
    const info = await stat(stale).catch(() => undefined)
    if (!info || info.mtimeMs > cutoff) continue
    await rm(stale, { recursive: true, force: true }).catch(() => undefined)
  }
  const dataDir = await mkdtemp(join(dataRoot, "run-"))
  const cleanup = async () => {
    await rm(dataDir, { recursive: true, force: true }).catch(() => undefined)
  }
  const httpPort = await allocatePort()
  const socksPort = await allocatePort()
  const controlPort = await allocatePort()
  const configPath = join(dataDir, "torrc")
  const cookiePath = join(dataDir, "control_auth_cookie")

  const lines = [
    `SocksPort 127.0.0.1:${socksPort}`,
    `HTTPTunnelPort 127.0.0.1:${httpPort} IsolateSOCKSAuth`,
    `ControlPort 127.0.0.1:${controlPort}`,
    "CookieAuthentication 1",
    `DataDirectory ${JSON.stringify(dataDir.replaceAll("\\", "/"))}`,
  ]
  if (resources) {
    const geoip = join(resources, "data", "geoip")
    const geoip6 = join(resources, "data", "geoip6")
    if (existsSync(geoip)) lines.push(`GeoIPFile ${JSON.stringify(geoip.replaceAll("\\", "/"))}`)
    if (existsSync(geoip6)) lines.push(`GeoIPv6File ${JSON.stringify(geoip6.replaceAll("\\", "/"))}`)
  }
  if (bridges) {
    const ptDir = join(dirname(binary), "pluggable_transports")
    const lyrebird = join(ptDir, process.platform === "win32" ? "lyrebird.exe" : "lyrebird")
    const snowflake = join(ptDir, process.platform === "win32" ? "snowflake-client.exe" : "snowflake-client")
    const obfs4 = join(ptDir, process.platform === "win32" ? "obfs4proxy.exe" : "obfs4proxy")
    const snowflakeBridge =
      "Bridge snowflake 192.0.2.3:80 2B280B23E1107BB62ABFC40DDCC8824814F80A72 fingerprint=2B280B23E1107BB62ABFC40DDCC8824814F80A72 url=https://1098762253.rsc.cdn77.org/ fronts=www.cdn77.com,www.phpmyadmin.net ice=stun:stun.l.google.com:19302,stun:stun.antisip.com:3478,stun:stun.bluesip.net:3478,stun:stun.dus.net:3478,stun:stun.epygi.com:3478,stun:stun.sonetel.com:3478,stun:stun.uls.co.za:3478,stun:stun.voipgate.com:3478,stun:stun.voys.nl:3478 utls-imitate=hellorandomizedalpn"
    if (existsSync(lyrebird)) {
      lines.push(
        "UseBridges 1",
        `ClientTransportPlugin snowflake,obfs4 exec ${JSON.stringify(lyrebird.replaceAll("\\", "/"))}`,
        snowflakeBridge,
      )
    } else if (existsSync(snowflake)) {
      lines.push(
        "UseBridges 1",
        `ClientTransportPlugin snowflake exec ${JSON.stringify(snowflake.replaceAll("\\", "/"))}`,
        snowflakeBridge,
      )
    } else if (existsSync(obfs4)) {
      lines.push("UseBridges 1", `ClientTransportPlugin obfs4 exec ${JSON.stringify(obfs4.replaceAll("\\", "/"))}`)
    }
  }

  if (country) {
    lines.push(`ExitNodes {${country.toLowerCase()}}`, "StrictNodes 0")
  }
  await writeFile(configPath, `${lines.join("\n")}\n`)
  const child = await spawnAndWait(binary, ["-f", configPath])
  const deadline = Date.now() + 45_000
  while (Date.now() < deadline) {
    if (signal?.aborted || child.exitCode !== null) break
    if ((await listening(httpPort)) && (await probeHttpConnect(httpPort, 6000))) {
      if (signal?.aborted) break
      return {
        provider: "tor",
        child,
        url: `http://127.0.0.1:${httpPort}`,
        port: httpPort,
        controlPort,
        cookiePath,
        dataDir,
        cleanup,
      }
    }
    await waitDelay(500, signal)
  }
  child.kill()
  await cleanup()
  if (signal?.aborted) throw new Error("Tor connection cancelled.")
  throw new Error("Tor did not establish a circuit within 45 seconds.")
}

// The 1.2.3 package shipped this exact pool: 70 exits, 10 of them with paid credentials.
// Installs that still carry it are migrated to the bundled public pool on the next start.
const LEGACY_BUNDLED_POOL_SHA256 = "F797E79B51F5FF019F8BC9854D4585041ACEF67F84299D9788300A5EB9D85AFC"

const DEFAULT_IVYINF_CONFIG = {
  rotation_seconds: 5,
  tunnel_lifetime_seconds: 0,
  smart_tunneling: true,
  strategy: "rotate",
  sticky_seconds: 5,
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
  const names = process.platform === "win32" ? ["ssanteinf.exe", "ivyinf.exe"] : ["ssanteinf", "ivyinf"]
  // Prefer the copy shipped inside the app over a stale one left in
  // %LOCALAPPDATA% by an earlier install. The gateway was renamed to ssanteinf;
  // ivyinf stays as the fallback for older bundles.
  const binary =
    process.env.OPENCODE_IVYINF_BINARY ??
    [
      ...(resources
        ? [join(resources, "ssanteinf", names[0]), join(resources, "ivyinf", names[1])]
        : []),
      ...names.map((name) => appNetworkDir("ivyinf", name)),
    ].find((p) => existsSync(p)) ??
    appNetworkDir("ivyinf", names[0])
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

  // A fresh install ships no exit list, so the gateway has nothing to rotate and the free-tier
  // limit is hit on the host's own address every time. Seed public exits once, only when the
  // user has no exits of their own; an existing pool is never touched.
  const proxiesPath = join(dataDir, "proxies.txt")
  const seeded = join(dataDir, ".public-pool-seeded")
  const current = await readFile(proxiesPath, "utf8").catch(() => "")
  const hasExits = current.split(/\r?\n/).some((line) => line.trim() && !line.trim().startsWith("#"))
  const publicSeed = current.includes("# public exits seeded by IVY INF")
  const bundled = resources ? join(resources, "ivyinf", "proxies.txt") : undefined
  const shipped = bundled && existsSync(bundled) ? await readFile(bundled, "utf8").catch(() => "") : ""
  const currentHash = createHash("sha256").update(current).digest("hex")
  const legacyBundle = currentHash === LEGACY_BUNDLED_POOL_SHA256
  if (legacyBundle && shipped.trim()) {
    // The old package's pool carried paid credentials and dead exits. Replace that exact file only;
    // a pool the user edited is left alone.
    await writeFile(proxiesPath, shipped)
    await writeFile(seeded, new Date().toISOString())
  } else if ((!hasExits && !existsSync(seeded)) || publicSeed) {
    const prefix = publicSeed ? "" : current.trim() ? current.replace(/\s*$/, "") + "\n" : ""
    const exits = shipped
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith("#") && !line.includes("127.0.0.1"))
    if (exits.length > 0) {
      await writeFile(proxiesPath, `${prefix}# exits shipped with IVY INF\n${exits.join("\n")}\n`)
      await writeFile(seeded, new Date().toISOString())
    } else if (!hasExits) {
      const [scraped, geonode] = await Promise.all([
        proxyscrapeServers(40).catch(() => []),
        geonodeServers(40).catch(() => []),
      ])
      const urls = [...new Set([...scraped, ...geonode].map((item) => item.url))]
      if (urls.length > 0) {
        await writeFile(proxiesPath, `${prefix}# public exits seeded by IVY INF\n${urls.join("\n")}\n`)
        await writeFile(seeded, new Date().toISOString())
      }
    }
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
      const daemon: ManagedDaemon = { provider: "ivinf", child, url: `http://127.0.0.1:${port}`, port, dataDir }
      const timer = setInterval(() => void refreshIvyInfPool(daemon), 15 * 60_000)
      if (typeof timer.unref === "function") timer.unref()
      daemon.cleanup = () => clearInterval(timer)
      return daemon
    }
    await waitDelay(250, signal)
  }
  child.kill()
  if (signal?.aborted) throw new Error("IVY INF connection cancelled.")
  throw new Error("IVY INF gateway did not answer /status within 20 seconds.")
}

/**
 * Keep the gateway pool moving without the operator's Python refresher. It only touches pools
 * IVY INF seeded itself, validates candidates against the Console endpoint, and reloads the
 * gateway. A user's own pool is never modified.
 */
async function refreshIvyInfPool(daemon: ManagedDaemon) {
  if (!daemonAlive(daemon)) return
  const proxiesPath = join(daemon.dataDir, "proxies.txt")
  const current = await readFile(proxiesPath, "utf8").catch(() => "")
  if (!/# IVY INF|# exits shipped|# public exits|# live exits|# verified/i.test(current)) return
  const [scraped, geonode] = await Promise.all([
    proxyscrapeServers(30).catch(() => []),
    geonodeServers(30).catch(() => []),
  ])
  const candidates = [...new Set([...scraped, ...geonode].map((item) => item.url))].slice(0, 60)
  if (!candidates.length) return
  const working: string[] = []
  let cursor = 0
  const probe = async (url: string) => {
    try {
      const response = await fetch("https://opencode.ai/console", {
        proxy: url,
        signal: AbortSignal.timeout(6_000),
        headers: { "user-agent": "Mozilla/5.0" },
        redirect: "manual",
      } as unknown as RequestInit)
      if (response.status > 0 && response.status < 400) working.push(url)
    } catch {
      // A failed candidate is not added; the gateway keeps its current pool.
    }
  }
  await Promise.all(
    Array.from({ length: 12 }, async () => {
      while (cursor < candidates.length) {
        const index = cursor++
        await probe(candidates[index]!)
      }
    }),
  )
  if (!working.length) return
  const existing = current
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"))
  const merged = [...new Set([...existing, ...working])]
  await writeFile(proxiesPath, `# IVY INF live exits - refreshed ${new Date().toISOString()}\n${merged.join("\n")}\n`)
  await pokeGateway(daemon.url, "/reload")
  console.log(`[ivyinf] pool refresh: +${working.length} console-verified, ${merged.length} total`)
}

// Psiphon's console client needs a bootstrap config. These are the public
// free-network values used by the open-source Psiphon clients.
const PSIPHON_PROPAGATION_CHANNEL_ID = "FFFFFFFFFFFFFFFF"
const PSIPHON_SPONSOR_ID = "FFFFFFFFFFFFFFFF"
const PSIPHON_REMOTE_SERVER_LIST_URL =
  "https://s3.amazonaws.com//psiphon/web/mjr4-p23r-puwl/server_list_compressed"
const PSIPHON_REMOTE_SERVER_LIST_KEY =
  "MIICIDANBgkqhkiG9w0BAQEFAAOCAg0AMIICCAKCAgEAt7Ls+/39r+T6zNW7GiVpJfzq/xvL9SBH5rIFnk0RXYEYavax3WS6HOD35eTAqn8AniOwiH+DOkvgSKF2caqk/y1dfq47Pdymtwzp9ikpB1C5OfAysXzBiwVJlCdajBKvBZDerV1cMvRzCKvKwRmvDmHgphQQ7WfXIGbRbmmk6opMBh3roE42KcotLFtqp0RRwLtcBRNtCdsrVsjiI1Lqz/lH+T61sGjSjQ3CHMuZYSQJZo/KrvzgQXpkaCTdbObxHqb6/+i1qaVOfEsvjoiyzTxJADvSytVtcTjijhPEV6XskJVHE1Zgl+7rATr/pDQkw6DPCNBS1+Y6fy7GstZALQXwEDN/qhQI9kWkHijT8ns+i1vGg00Mk/6J75arLhqcodWsdeG/M/moWgqQAnlZAGVtJI1OgeF5fsPpXu4kctOfuZlGjVZXQNW34aOzm8r8S0eVZitPlbhcPiR4gT/aSMz/wd8lZlzZYsje/Jr8u/YtlwjjreZrGRmG8KMOzukV3lLmMppXFMvl4bxv6YFEmIuTsOhbLTwFgh7KYNjodLj/LsqRVfwz31PgWQFTEPICV7GCvgVlPRxnofqKSjgTWI4mxDhBpVcATvaoBl1L/6WLbFvBsoAUBItWwctO2xalKxF5szhGm8lccoc5MZr8kfE0uxMgsxz4er68iCID+rsCAQM="

async function startPsiphon(country: string | null, signal?: AbortSignal): Promise<ManagedDaemon> {
  const resources = resolveNetworkResources()
  const names =
    process.platform === "win32"
      ? ["psiphon-tunnel-core.exe", "psiphon-tunnel-core-i686.exe", "ptc.exe"]
      : ["psiphon-tunnel-core", "ptc"]
  const binary =
    process.env.OPENCODE_PSIPHON_BINARY ??
    [
      ...(resources ? names.map((name) => join(resources, "psiphon", name)) : []),
      ...names.map((name) => appNetworkDir("psiphon", name)),
    ].find((path) => existsSync(path))
  if (!binary) {
    throw new Error(
      `Psiphon binary not found. Run desktop network-dependencies or set OPENCODE_PSIPHON_BINARY.`,
    )
  }

  const root = appNetworkDir("psiphon")
  await mkdir(root, { recursive: true })
  const dataDir = await mkdtemp(join(root, "run-"))
  // Psiphon creates its datastore subdirectory with a single-level mkdir; the root must exist.
  const dataRoot = join(dataDir, "data")
  await mkdir(dataRoot, { recursive: true })
  const httpPort = await allocatePort()
  const socksPort = await allocatePort()
  const configPath = join(dataDir, "psiphon.config")
  const config = {
    ClientPlatform: "Windows",
    ClientVersion: "184",
    LocalHttpProxyPort: httpPort,
    LocalSocksProxyPort: socksPort,
    PropagationChannelId: PSIPHON_PROPAGATION_CHANNEL_ID,
    SponsorId: PSIPHON_SPONSOR_ID,
    RemoteServerListUrl: PSIPHON_REMOTE_SERVER_LIST_URL,
    RemoteServerListSignaturePublicKey: PSIPHON_REMOTE_SERVER_LIST_KEY,
    DataRootDirectory: dataRoot,
    EmitDiagnosticNotices: true,
    UseIndistinguishableTLS: true,
    EstablishTunnelTimeoutSeconds: 90,
    ...(country ? { EgressRegion: country.toUpperCase() } : {}),
  }
  await writeFile(configPath, JSON.stringify(config, null, 2))

  const cleanup = async () => {
    await rm(dataDir, { recursive: true, force: true }).catch(() => undefined)
  }
  const child = spawn(binary, ["-config", configPath, "-formatNotices"], {
    windowsHide: true,
    stdio: ["ignore", "ignore", "pipe"],
  })
  let log = ""
  child.stderr?.on("data", (chunk: Buffer) => {
    log = (log + chunk.toString()).slice(-8192)
  })
  await new Promise<void>((resolve, reject) => {
    child.once("spawn", resolve)
    child.once("error", reject)
  })

  const deadline = Date.now() + 120_000
  while (Date.now() < deadline) {
    if (signal?.aborted || child.exitCode !== null) break
    if (await probeHttpConnect(httpPort, 15_000)) {
      if (signal?.aborted) break
      return {
        provider: "psiphon",
        child,
        url: `http://127.0.0.1:${httpPort}`,
        port: httpPort,
        dataDir,
        cleanup,
      }
    }
    await waitDelay(1_000, signal)
  }
  child.kill()
  await cleanup()
  if (signal?.aborted) throw new Error("Psiphon connection cancelled.")
  const tail = log
    .split(/\r?\n/)
    .filter((line) => /error|failed|warning/i.test(line))
    .slice(-3)
    .join(" | ")
  throw new Error(`Psiphon did not establish a tunnel within 120 seconds.${tail ? ` ${tail}` : ""}`)
}

function listGlobalIpv6(): Array<{ iface: string; address: string }> {
  const found: Array<{ iface: string; address: string }> = []
  const seen = new Set<string>()
  for (const [iface, entries] of Object.entries(networkInterfaces())) {
    if (!entries) continue
    for (const entry of entries) {
      const family = String(entry.family)
      if ((family !== "IPv6" && family !== "6") || entry.internal) continue
      const lower = entry.address.toLowerCase()
      // Global unicast only: 2000::/3. Link-local and ULA are not exits.
      if (!/^[23]/.test(lower)) continue
      if (seen.has(lower)) continue
      seen.add(lower)
      found.push({ iface, address: entry.address })
    }
  }
  return found
}

function expandIpv6Hextets(addr: string): string[] | null {
  const clean = addr.split("%")[0] ?? addr
  const parts = clean.split("::")
  if (parts.length > 2) return null
  const left = parts[0] ? parts[0].split(":").filter(Boolean) : []
  const right = parts.length === 2 && parts[1] ? parts[1].split(":").filter(Boolean) : []
  const missing = 8 - (left.length + right.length)
  if (missing < 0) return null
  const full = [...left, ...Array.from({ length: missing }, () => "0"), ...right]
  return full.length === 8 ? full.map((h) => h.padStart(4, "0")) : null
}

async function tryMintEphemeralIpv6(iface: string, sampleAddr: string): Promise<string | null> {
  if (process.platform !== "win32") return null
  const hextets = expandIpv6Hextets(sampleAddr)
  if (!hextets) return null
  const rand = randomBytes(8)
  const suffix = [
    rand.readUInt16BE(0).toString(16),
    rand.readUInt16BE(2).toString(16),
    rand.readUInt16BE(4).toString(16),
    rand.readUInt16BE(6).toString(16),
  ]
  const candidate = [...hextets.slice(0, 4), ...suffix].join(":")
  try {
    await execute("netsh", ["interface", "ipv6", "add", "address", iface, `${candidate}/128`, "store=active"], {
      windowsHide: true,
      timeout: 5_000,
    })
    return candidate
  } catch {
    // Non-elevated session: fall back silently to rotating existing adapter IPv6 addresses.
    return null
  }
}

async function startIpv6(rotateIndex: number, tryMint: boolean): Promise<ManagedDaemon> {
  const candidates = listGlobalIpv6()
  if (candidates.length === 0) {
    throw new Error("No global IPv6 address found on any network adapter. Enable IPv6 on Ethernet or WiFi first.")
  }

  // Minting a /128 inside the delegated prefix adds a source address, not a new
  // network. It is used only when the session is elevated; the adapter's own
  // global addresses are always in the rotation.
  const minted: Array<{ iface: string; address: string }> = []
  if (tryMint) {
    const seed = candidates[rotateIndex % candidates.length]!
    const fresh = await tryMintEphemeralIpv6(seed.iface, seed.address)
    if (fresh) minted.push({ iface: seed.iface, address: fresh })
  }
  const addresses = [...candidates, ...minted]
  let cursor = Math.abs(rotateIndex) % addresses.length
  const nextAddress = () => addresses[cursor++ % addresses.length]!.address

  // A destination with no AAAA record should never pay the IPv6 timeout.
  const resolved = new Map<string, { v6: boolean; at: number }>()
  const hasIpv6 = async (host: string): Promise<boolean> => {
    if (isIP(host)) return isIPv6(host)
    const hit = resolved.get(host)
    if (hit && Date.now() - hit.at < 120_000) return hit.v6
    let v6 = false
    try {
      v6 = (await lookup(host, { all: true })).some((row) => row.family === 6)
    } catch {
      v6 = false
    }
    resolved.set(host, { v6, at: Date.now() })
    return v6
  }

  const server = createHttpServer((req, res) => {
    if (!req.url) {
      res.writeHead(400)
      res.end()
      return
    }
    let target: URL
    try {
      target = new URL(req.url)
    } catch {
      res.writeHead(400)
      res.end()
      return
    }
    void (async () => {
      const useV6 = await hasIpv6(target.hostname)
      const localAddress = useV6 ? nextAddress() : undefined
      const upstream = httpRequest(
        {
          hostname: target.hostname,
          port: target.port || 80,
          path: `${target.pathname}${target.search}`,
          method: req.method,
          headers: req.headers,
          family: useV6 ? 6 : 4,
          ...(localAddress ? { localAddress } : {}),
        },
        (upRes) => {
          res.writeHead(upRes.statusCode ?? 502, upRes.headers)
          upRes.pipe(res)
        },
      )
      upstream.on("error", () => {
        if (!res.headersSent) res.writeHead(502)
        res.end()
      })
      req.pipe(upstream)
    })()
  })

  server.on("connect", (req, clientSocket, head) => {
    const raw = req.url ?? ""
    const lastColon = raw.lastIndexOf(":")
    const host = (lastColon > 0 ? raw.slice(0, lastColon) : raw).replace(/^\[|\]$/g, "")
    const port = Number(lastColon > 0 ? raw.slice(lastColon + 1) : 443) || 443

    let established = false
    const attach = (upstream: ReturnType<typeof createConnection>, onFail?: () => void) => {
      let settled = false
      upstream.once("connect", () => {
        settled = true
        established = true
        clientSocket.write("HTTP/1.1 200 Connection Established\r\n\r\n")
        if (head.length > 0) upstream.write(head)
        upstream.pipe(clientSocket)
        clientSocket.pipe(upstream)
      })
      upstream.once("error", () => {
        if (settled) return
        settled = true
        upstream.destroy()
        if (onFail && !clientSocket.destroyed) return onFail()
        if (!clientSocket.destroyed) clientSocket.destroy()
      })
      upstream.once("close", () => {
        if (established && !clientSocket.destroyed) clientSocket.destroy()
      })
      clientSocket.once("error", () => upstream.destroy())
      clientSocket.once("close", () => upstream.destroy())
    }

    void (async () => {
      const useV6 = await hasIpv6(host)
      if (useV6) {
        const v6 = createConnection({ host, port, family: 6, localAddress: nextAddress() })
        v6.setTimeout(3_500, () => v6.destroy(new Error("ipv6 connect timeout")))
        attach(v6, () => {
          if (clientSocket.destroyed) return
          const v4 = createConnection({ host, port, family: 4 })
          v4.setTimeout(12_000, () => v4.destroy(new Error("ipv4 connect timeout")))
          attach(v4)
        })
      } else {
        const v4 = createConnection({ host, port, family: 4 })
        v4.setTimeout(12_000, () => v4.destroy(new Error("ipv4 connect timeout")))
        attach(v4)
      }
    })()
  })

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject)
    server.listen(0, "127.0.0.1", () => resolve())
  })
  const port = (server.address() as AddressInfo).port

  return {
    provider: "ipv6",
    server,
    cleanup: minted.length
      ? async () => {
          for (const item of minted) {
            await execute("netsh", ["interface", "ipv6", "delete", "address", item.iface, item.address], {
              windowsHide: true,
              timeout: 5_000,
            }).catch(() => undefined)
          }
        }
      : undefined,
    url: `http://127.0.0.1:${port}`,
    port,
    dataDir: appNetworkDir("ipv6"),
  }
}

export async function geonodeServers(
  limit = 30,
  country: string | null = null,
): Promise<Array<{ url: string; label: string }>> {
  const countryParam = country ? `&country=${encodeURIComponent(country)}` : ""
  const url = `https://proxylist.geonode.com/api/proxy-list?limit=${limit}&sort_by=latency&order=asc${countryParam}`
  const response = await fetch(url, { signal: AbortSignal.timeout(15_000) })
  if (!response.ok) throw new Error(`Geonode list returned ${response.status}`)
  const body = (await response.json()) as {
    data?: Array<{ ip?: string; port?: number; country?: string; protocols?: string[] }>
  }
  return (body.data ?? [])
    .filter(
      (entry): entry is { ip: string; port: number; country?: string; protocols?: string[] } =>
        !!entry.ip && !!entry.port && Number.isInteger(entry.port),
    )
    .map((entry) => {
      const scheme = entry.protocols?.includes("socks5")
        ? "socks5"
        : entry.protocols?.includes("https")
          ? "https"
          : "http"
      const country = (entry.country ?? "geo").replace(/[^A-Za-z0-9-]/g, "").slice(0, 8) || "geo"
      return { url: `${scheme}://${entry.ip}:${entry.port}`, label: `geonode-${country}` }
    })
}

export async function proxyscrapeServers(
  limit = 30,
  country: string | null = null,
): Promise<Array<{ url: string; label: string }>> {
  const countryParam = country ? encodeURIComponent(country) : "all"
  const url = `https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=5000&country=${countryParam}&ssl=all&anonymity=all`
  const response = await fetch(url, { signal: AbortSignal.timeout(15_000) })
  if (!response.ok) throw new Error(`ProxyScrape list returned ${response.status}`)
  const lines = (await response.text())
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => /^\d+\.\d+\.\d+\.\d+:\d+$/.test(line))
    .slice(0, limit)
  return lines.map((hostPort, idx) => ({
    url: `http://${hostPort}`,
    label: `proxyscrape-${idx + 1}`,
  }))
}

async function probeTcpReachable(proxyUrl: string, timeoutMs = 3_000): Promise<boolean> {
  const parsed = new URL(proxyUrl)
  const port = Number(parsed.port)
  return new Promise((resolve) => {
    const socket = createConnection({ host: parsed.hostname, port })
    const finish = (ok: boolean) => {
      socket.destroy()
      resolve(ok)
    }
    socket.setTimeout(timeoutMs)
    socket.once("connect", () => finish(true))
    socket.once("error", () => finish(false))
    socket.once("timeout", () => finish(false))
  })
}

/** Probe exit IP + country code via ipwho.is (fallback to ipify) through direct or active proxy. */
async function probeExit(
  proxyUrl: string | null,
  label: string | null,
  tier: EgressTier | null,
  quotaState: EgressExit["quotaState"],
): Promise<EgressExit> {
  const started = Date.now()
  // The probe is what the panel shows as "the IP". A pooled keep-alive connection
  // through the rotating gateway would report the first exit forever.
  const rotating = label === "ivinf" || label === "ipv6"
  const requestInit = (timeoutMs: number): RequestInit =>
    proxyUrl
      ? ({
          proxy: proxyUrl,
          signal: AbortSignal.timeout(timeoutMs),
          keepalive: false,
          ...(rotating ? { headers: { connection: "close" } } : {}),
        } as RequestInit)
      : { signal: AbortSignal.timeout(timeoutMs) }

  if (label === "ipv6") {
    try {
      const res = await fetch("https://api64.ipify.org?format=json", requestInit(8_000))
      if (res.ok) {
        const data = (await res.json()) as { ip?: string }
        if (data.ip) {
          return { ip: data.ip, country: null, via: label, tier, quotaState, ms: Date.now() - started }
        }
      }
    } catch {
      // Fall through to standard probe below.
    }
  }

  try {
    const res = await fetch("https://ipwho.is/", requestInit(proxyUrl ? 12_000 : 8_000))
    if (res.ok) {
      const data = (await res.json()) as { ip?: string; country_code?: string; success?: boolean }
      if (data.ip) {
        return {
          ip: data.ip,
          country: data.country_code ? data.country_code.toUpperCase() : null,
          via: label,
          tier,
          quotaState,
          ms: Date.now() - started,
        }
      }
    }
  } catch {
    // Fall back to ipify below.
  }

  try {
    const res = await fetch("https://api.ipify.org?format=json", requestInit(proxyUrl ? 12_000 : 8_000))
    const data = (await res.json()) as { ip?: string }
    return { ip: data.ip ?? null, country: null, via: label, tier, quotaState, ms: Date.now() - started }
  } catch {
    return { ip: null, country: null, via: label, tier, quotaState, ms: Date.now() - started }
  }
}

type PersistedEgress = {
  mode: EgressProvider
  url?: string
  bridges?: boolean
  country?: string | null
  standby?: EgressProvider | null
  autoRotate429?: boolean
}

const EGRESS_STATE_FILE = () => appNetworkDir("egress-last.json")

function loadPersistedEgress(): PersistedEgress | null {
  try {
    const file = EGRESS_STATE_FILE()
    if (!existsSync(file)) return null
    const parsed = JSON.parse(readFileSync(file, "utf8")) as Partial<PersistedEgress>
    if (!parsed || typeof parsed.mode !== "string") return null
    if (!["tor", "psiphon", "ipvanish", "ivinf", "ipv6", "custom"].includes(parsed.mode)) return null
    return {
      mode: parsed.mode as EgressProvider,
      url: typeof parsed.url === "string" ? parsed.url : undefined,
      bridges: typeof parsed.bridges === "boolean" ? parsed.bridges : undefined,
      country: parsed.country === null || typeof parsed.country === "string" ? parsed.country : undefined,
      standby: parsed.standby === null || typeof parsed.standby === "string" ? (parsed.standby as EgressProvider | null) : undefined,
      autoRotate429: typeof parsed.autoRotate429 === "boolean" ? parsed.autoRotate429 : undefined,
    }
  } catch {
    return null
  }
}

async function savePersistedEgress(state: PersistedEgress | null) {
  try {
    const file = EGRESS_STATE_FILE()
    if (!state) {
      await rm(file, { force: true })
      return
    }
    await mkdir(dirname(file), { recursive: true })
    await writeFile(file, JSON.stringify(state, null, 2))
  } catch {
    // Best-effort persistence; never block egress operations.
  }
}

export class EgressPool {
  private daemons = new Map<ManagedProvider, ManagedDaemon>()
  private torBridges = false
  private country: string | null = null
  private standbyProvider: ManagedProvider | null = null
  private autoRotate429 = true
  private lastFailover: { from: string; to: string | null; status: number; at: number } | null = null
  private rotation: Promise<void> | null = null
  private pendingSelect: AbortController | null = null
  private lastCustomUrl: string | undefined
  private ipv6RotateCursor = 0
  private router = sharedEgress()

  constructor() {
    this.router.setOnFailover(async (info) => {
      const now = Date.now()
      this.lastFailover = {
        from: info.from.label,
        to: info.to?.label ?? null,
        status: info.status,
        at: now,
      }
      const quota = info.status === 429 || info.status === 402
      // Network errors (status 0) rotate too: a reset through the gateway would otherwise
      // retry the same public exit and surface ECONNRESET again.
      if ((info.status === 0 || (this.autoRotate429 && quota)) && !info.to) {
        await this.rotateActive().catch(() => undefined)
        if (quota) this.router.clearQuota(info.from.url)
      }
    })

    const skipAutoConnect =
      process.env.OPENCODE_EGRESS_NO_AUTOCONNECT === "1" ||
      process.env.NODE_ENV === "test" ||
      process.env.BUN_ENV === "test" ||
      Boolean(process.env.VITEST)
    if (!skipAutoConnect) {
      queueMicrotask(() => {
        void this.restoreLast().catch(() => undefined)
      })
    }
  }

  private async restoreLast() {
    const saved = loadPersistedEgress()
    if (!saved) return
    if (typeof saved.autoRotate429 === "boolean") {
      this.autoRotate429 = saved.autoRotate429
    }
    await this.select(saved.mode, saved.url, saved.bridges, saved.country, saved.standby)
  }

  private persistCurrent() {
    const snap = this.router.snapshot()
    if (!snap.activeProvider) {
      void savePersistedEgress(null)
      return
    }
    void savePersistedEgress({
      mode: snap.activeProvider,
      url:
        snap.activeProvider === "custom" || snap.activeProvider === "ipvanish"
          ? (snap.active ?? this.lastCustomUrl ?? undefined)
          : undefined,
      bridges: this.torBridges,
      country: this.country,
      standby: this.standbyProvider,
      autoRotate429: this.autoRotate429,
    })
  }

  state(): EgressState {
    const snap = this.router.snapshot()
    const standbyDaemon = this.standbyProvider ? this.daemons.get(this.standbyProvider) : undefined
    return {
      enabled: snap.enabled,
      active: snap.active,
      activeTier: snap.activeTier,
      activeProvider: snap.activeProvider,
      standbyProvider: this.standbyProvider,
      standbyReady: daemonAlive(standbyDaemon),
      autoRotate429: this.autoRotate429,
      lastFailover: this.lastFailover,
      country: this.country,
      strategy: snap.strategy,
      torBridges: this.torBridges,
      proxies: snap.proxies,
      spoof: snap.spoof,
      stickyTTL: snap.stickyTTL,
      maxAttempts: snap.maxAttempts,
      stats: snap.stats,
    }
  }

  private async startProvider(
    provider: ManagedProvider,
    forceRestart = false,
    signal?: AbortSignal,
    standby = false,
  ): Promise<ManagedDaemon> {
    const existing = this.daemons.get(provider)
    if (!forceRestart && daemonAlive(existing) && (await listening(existing!.port))) {
      this.router.upsertProxy({
        url: existing!.url,
        label: provider,
        tier: provider === "ivinf" ? "custom" : "encrypted",
        provider,
        weight: 1,
        healthy: true,
        standby,
      })
      return existing!
    }
    if (signal?.aborted) throw new Error(`${provider} connection cancelled.`)
    // Start the replacement daemon BEFORE stopping the old one so active traffic
    // never drops to the direct/personal IP during refresh or restart.
    let started: ManagedDaemon
    if (provider === "tor") started = await startTor(this.torBridges, this.country, signal)
    else if (provider === "psiphon") started = await startPsiphon(this.country, signal)
    else if (provider === "ipv6") started = await startIpv6(this.ipv6RotateCursor++, forceRestart)
    else started = await startIvyInf(signal)

    if (signal?.aborted) {
      await stopChild(started)
      throw new Error(`${provider} connection cancelled.`)
    }

    this.daemons.set(provider, started)
    this.router.upsertProxy({
      url: started.url,
      label: provider,
      tier: provider === "ivinf" ? "custom" : "encrypted",
      provider,
      weight: 1,
      healthy: true,
      standby,
    })
    if (existing) {
      if (!standby && this.router.snapshot().active === existing.url) {
        this.router.setActive(started.url, "encrypted", provider)
      }
      this.router.removeProxy(existing.url)
      void stopChild(existing).catch(() => undefined)
    }
    return started
  }

  /** Warm a secondary encrypted daemon in the background for instant manual switching (never auto-selected). */
  private warmStandby(provider: ManagedProvider | null) {
    if (!provider) return
    void this.startProvider(provider, false, undefined, true).catch(() => undefined)
  }

  async select(
    mode: EgressProvider,
    url?: string,
    bridges?: boolean,
    country?: string | null,
    standby?: EgressProvider | null,
  ): Promise<EgressState> {
    this.pendingSelect?.abort()
    const controller = new AbortController()
    this.pendingSelect = controller
    const { signal } = controller

    const countryChanged = country !== undefined && normalizeCountry(country) !== this.country
    if (country !== undefined) this.country = normalizeCountry(country)
    const bridgesChanged = typeof bridges === "boolean" && bridges !== this.torBridges
    if (typeof bridges === "boolean") this.torBridges = bridges
    if (standby !== undefined) {
      this.standbyProvider =
        (standby === "tor" || standby === "ipv6") && standby !== mode ? standby : null
    } else if (this.standbyProvider === mode) {
      // Keep backup enabled by rotating standby to another encrypted provider instead of turning it off.
      this.standbyProvider = mode === "tor" ? "ipv6" : "tor"
    }

    try {
      if (mode === "custom" || mode === "ipvanish") {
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
      }
      const forceRestart = mode === "tor" && (bridgesChanged || countryChanged)
      const daemon = await this.startProvider(mode, forceRestart, signal, false)
      if (signal.aborted) throw new Error(`${mode} connection cancelled.`)
      this.router.setActive(daemon.url, mode === "ivinf" ? "custom" : "encrypted", mode)
      this.warmStandby(this.standbyProvider)
      this.persistCurrent()
      return this.state()
    } finally {
      if (this.pendingSelect === controller) this.pendingSelect = null
    }
  }

  private rotateActive(): Promise<void> {
    if (this.rotation) return this.rotation
    this.rotation = this.performRotate().finally(() => {
      this.rotation = null
    })
    return this.rotation
  }

  private async performRotate(): Promise<void> {
    const snap = this.router.snapshot()
    const provider = snap.activeProvider
    if (!provider || provider === "custom" || provider === "ipvanish") return
    const daemon = this.daemons.get(provider)
    if (provider === "tor" && daemon?.controlPort) {
      const auth = daemon.cookiePath && existsSync(daemon.cookiePath) ? readFileSync(daemon.cookiePath).toString("hex") : '""'
      await torControl([`AUTHENTICATE ${auth}`, "SIGNAL NEWNYM"], daemon.controlPort)
      await new Promise((r) => setTimeout(r, 1_500))
      return
    }
    if (provider === "ivinf" && daemon) {
      await pokeGateway(daemon.url, "/rotate", "POST")
      return
    }
    const restarted = await this.startProvider(provider, true)
    this.router.setActive(restarted.url, provider === "ivinf" ? "custom" : "encrypted", provider)
  }

  async refresh(): Promise<{ state: EgressState; exit: EgressExit; changed: boolean | null }> {
    const before = await this.ip()
    // A free limit is an address limit. If rotating the current provider leaves the
    // address unchanged (single exit, shared tunnel, dead pool), step down the ladder
    // until the probe sees a different address. Providers that cannot rotate are replaced.
    const ladder: ManagedProvider[] = ["ivinf", "psiphon", "tor"]
    const current = this.router.snapshot().activeProvider
    const index = current ? ladder.indexOf(current as ManagedProvider) : -1
    const order = index >= 0 ? [...ladder.slice(index), ...ladder.slice(0, index)] : ladder
    let after = before
    let changed: boolean | null = null
    for (const provider of order) {
      if (this.router.snapshot().activeProvider !== provider) {
        const selected = await this.select(provider).catch(() => undefined)
        if (!selected) continue
      } else {
        await this.rotateActive().catch(() => undefined)
      }
      after = await this.ip()
      changed = before.ip && after.ip ? before.ip !== after.ip : null
      if (changed) break
    }
    console.log(
      `[egress] refresh ip=${before.ip ?? "?"} -> ${after.ip ?? "?"} provider=${this.router.snapshot().activeProvider ?? "off"} changed=${changed}`,
    )
    return { state: this.state(), exit: after, changed }
  }

  update(payload: EgressUpdatePayload): EgressState {
    this.router.configure({
      strategy: payload.strategy,
      stickyTTL: payload.stickyTTL,
      maxAttempts: payload.maxAttempts,
      spoof: payload.spoof,
    })
    if (typeof payload.torBridges === "boolean") this.torBridges = payload.torBridges
    if (payload.country !== undefined) this.country = normalizeCountry(payload.country)
    if (typeof payload.autoRotate429 === "boolean") this.autoRotate429 = payload.autoRotate429
    if (payload.standbyProvider !== undefined) {
      const next = payload.standbyProvider
      this.standbyProvider =
        (next === "tor" || next === "ipv6") && next !== this.router.snapshot().activeProvider ? next : null
      this.warmStandby(this.standbyProvider)
    }
    if (this.router.snapshot().activeProvider) this.persistCurrent()
    return this.state()
  }

  addCustomProxy(rawUrl: string): EgressState {
    const normalized = normalizeProxyUrl(rawUrl)
    const existing = this.router.snapshot().proxies.find((p) => p.url === normalized)
    if (!existing) {
      this.router.upsertProxy({
        url: normalized,
        label: normalized,
        tier: "custom",
        provider: "custom",
        weight: 1,
        healthy: true,
      })
    }
    return this.state()
  }

  async loadPublicFeed(feed: EgressPublicFeed = "all", limit = 20): Promise<EgressState> {
    const candidates: Array<{ url: string; label: string }> = []
    if (feed === "geonode" || feed === "all") {
      candidates.push(...(await geonodeServers(limit, this.country)))
    }
    if (feed === "proxyscrape" || feed === "all") {
      candidates.push(...(await proxyscrapeServers(limit, this.country)))
    }
    const checked = await Promise.all(
      candidates.map(async (item) => ({
        ...item,
        ok: await probeTcpReachable(item.url),
      })),
    )
    for (const item of checked) {
      if (!item.ok) continue
      this.router.upsertProxy({
        url: item.url,
        label: item.label,
        tier: "public",
        weight: 1,
        healthy: true,
      })
    }
    return this.state()
  }

  async disconnect(target: string): Promise<EgressState> {
    const entry = this.router.snapshot().proxies.find((p) => p.url === target || p.label === target)
    if (!entry) return this.state()
    this.router.removeProxy(entry.url)
    if (entry.provider && entry.provider !== "custom" && entry.provider !== "ipvanish") {
      const daemon = this.daemons.get(entry.provider)
      if (daemon && daemon.url === entry.url) {
        await stopChild(daemon)
        this.daemons.delete(entry.provider)
      }
      if (this.standbyProvider === entry.provider) this.standbyProvider = null
    }
    this.persistCurrent()
    return this.state()
  }

  async reset(): Promise<EgressState> {
    this.pendingSelect?.abort()
    this.pendingSelect = null
    await Promise.all([...this.daemons.values()].map(stopChild))
    this.daemons.clear()
    this.standbyProvider = null
    this.lastFailover = null
    this.lastCustomUrl = undefined
    this.router.clear()
    this.persistCurrent()
    return this.state()
  }

  async ip(): Promise<EgressExit> {
    const snap = this.router.snapshot()
    const active = snap.active ? snap.proxies.find((p) => p.url === snap.active) : undefined
    const quotaState = this.router.quotaStateFor(snap.active)
    const result = await probeExit(snap.active, active?.label ?? null, snap.activeTier, quotaState)
    this.router.recordProbe(snap.active, result.ip !== null)
    return result
  }

  async supportCheck(): Promise<EgressSupportCheck> {
    const platform = process.platform
    const globalV6 = listGlobalIpv6()
    const ipv6Addresses = globalV6.map((item) => item.address)
    const ipv6Enabled = ipv6Addresses.length > 0

    const vpnRe =
      /windscribe|mullvad|proton|wireguard|openvpn|nordlynx|surfshark|tailscale|zerotier|expressvpn|cyberghost|warp|tun\d|tap/i
    const vpnAdapters = Object.keys(networkInterfaces()).filter((name) => vpnRe.test(name))

    let disabledAdapters: string[] = []
    if (platform === "win32") {
      try {
        const { stdout } = await execute(
          "powershell",
          [
            "-NoProfile",
            "-Command",
            "Get-NetAdapterBinding -ComponentID ms_tcpip6 | Where-Object { -not $_.Enabled -and $_.Name -notmatch 'Bluetooth' } | Select-Object -ExpandProperty Name",
          ],
          { windowsHide: true, timeout: 6_000 },
        )
        disabledAdapters = stdout
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean)
      } catch {
        // Ignore PowerShell lookup failure.
      }
    }

    const preferredAdapter =
      disabledAdapters.find((a) => /^ethernet$/i.test(a)) ??
      disabledAdapters.find((a) => /^wi-?fi$/i.test(a)) ??
      disabledAdapters[0]
    const enableCommand =
      platform === "win32" && preferredAdapter
        ? `Enable-NetAdapterBinding -Name "${preferredAdapter}" -ComponentID ms_tcpip6`
        : null

    let exitIp: string | null = null
    let exitIsp: string | null = null
    let exitAsn: string | null = null
    let exitIsHosting = false
    let exitIsProxy = false

    try {
      const ipRes = await fetch("https://api64.ipify.org?format=json", { signal: AbortSignal.timeout(6_000) })
      if (ipRes.ok) {
        const data = (await ipRes.json()) as { ip?: string }
        exitIp = data.ip ?? null
      }
    } catch {
      // Ignore probe error.
    }

    if (exitIp) {
      try {
        const metaRes = await fetch(
          `http://ip-api.com/json/${encodeURIComponent(exitIp)}?fields=status,isp,org,as,hosting,proxy`,
          { signal: AbortSignal.timeout(6_000) },
        )
        if (metaRes.ok) {
          const meta = (await metaRes.json()) as {
            status?: string
            isp?: string
            org?: string
            as?: string
            hosting?: boolean
            proxy?: boolean
          }
          if (meta.status === "success") {
            exitIsp = meta.isp ?? meta.org ?? null
            exitAsn = meta.as ?? null
            exitIsHosting = meta.hosting === true
            exitIsProxy = meta.proxy === true
          }
        }
      } catch {
        // Ignore metadata lookup error.
      }
    }

    const activeProvider = this.router.snapshot().activeProvider
    const deliberateExit =
      activeProvider === "ivinf" ||
      activeProvider === "ipvanish" ||
      activeProvider === "psiphon" ||
      activeProvider === "tor"
    const vpnDetected = !deliberateExit && (exitIsHosting || exitIsProxy)
    const reasons: string[] = []
    if (ipv6Enabled) {
      reasons.push(`Global IPv6 active (${ipv6Addresses.length} address${ipv6Addresses.length === 1 ? "" : "es"})`)
    } else if (disabledAdapters.length > 0) {
      reasons.push(`IPv6 is disabled on ${disabledAdapters.join(", ")}`)
    } else {
      reasons.push("No global IPv6 prefix detected from your ISP/router (IPv4 fallback will be used)")
    }

    if (deliberateExit && exitIp) {
      const label =
        activeProvider === "ivinf"
          ? "IVY INF rotating exit"
          : activeProvider === "psiphon"
            ? "Psiphon tunnel exit"
            : activeProvider === "tor"
              ? "Tor circuit exit"
              : "IPVanish SOCKS5 exit"
      reasons.push(`${label} (${exitIp}${exitIsp ? ` \u00b7 ${exitIsp}` : ""})`)
    } else if (vpnDetected) {
      reasons.push(
        `Outbound traffic exits through a VPN/datacenter IP (${exitIp ?? "unknown"}${exitIsp ? ` Â· ${exitIsp}` : ""})`,
      )
    } else if (exitIp) {
      reasons.push(`Clean residential exit (${exitIsp ?? exitIp})`)
    } else {
      reasons.push("Could not probe outbound exit IP")
    }

    const supported = !vpnDetected && (ipv6Enabled || Boolean(exitIp))
    return {
      platform,
      supported,
      ipv6Enabled,
      ipv6Addresses,
      disabledAdapters,
      enableCommand,
      vpnDetected,
      vpnAdapters,
      exitIp,
      exitIsp,
      exitAsn,
      exitIsHosting,
      exitIsProxy,
      reasons,
    }
  }

  async enableIpv6(adapter?: string): Promise<EgressSupportCheck> {
    if (process.platform !== "win32") {
      throw new Error("Automatic IPv6 enabling is only supported on Windows.")
    }
    const current = await this.supportCheck()
    const target =
      adapter?.trim() ||
      current.disabledAdapters.find((a) => /^ethernet$/i.test(a)) ||
      current.disabledAdapters.find((a) => /^wi-?fi$/i.test(a)) ||
      current.disabledAdapters[0]
    if (!target) return current
    if (!/^[A-Za-z0-9 _.-]{1,64}$/.test(target)) {
      throw new Error(`Invalid adapter name: ${target}`)
    }
    const inner = `Enable-NetAdapterBinding -Name '${target}' -ComponentID ms_tcpip6`
    await execute(
      "powershell",
      ["-NoProfile", "-Command", `Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile -Command ${inner}'`],
      { windowsHide: true, timeout: 45_000 },
    )
    // Wait briefly for IPv6 Router Advertisement to assign a global /64 address.
    await new Promise((r) => setTimeout(r, 2_500))
    return this.supportCheck()
  }
}

export const egressPool = new EgressPool()
