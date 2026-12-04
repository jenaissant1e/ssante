import { $ } from "bun"
import { createHash } from "node:crypto"
import { existsSync } from "node:fs"
import { chmod, copyFile, mkdir } from "node:fs/promises"
import path from "node:path"
import { getCurrentCli } from "./utils"

// Only portable userspace binaries and geo-IP data enter the bundle.
// Windows: Tor Expert Bundle + Psiphon + ssanteinf.exe. macOS: Tor Expert Bundle (x86_64/aarch64) + ssanteinf.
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

// 2. Psiphon console client (Windows only; macOS uses Tor and the SSANTE INF gateway).
if (cli.os === "win32") {
  const psiphonDir = path.join(root, "psiphon")
  await mkdir(psiphonDir, { recursive: true })
  const psiphonExe = path.join(psiphonDir, "psiphon-tunnel-core.exe")
  if (!existsSync(psiphonExe)) {
    const source = process.env.PSIPHON_BINARY
    if (source) {
      if (!existsSync(source)) throw new Error(`PSIPHON_BINARY does not exist: ${source}`)
      await copyFile(source, psiphonExe)
    } else {
      const response = await fetch(
        "https://raw.githubusercontent.com/Psiphon-Inc/psiphon-windows/master/src/3rdParty/psiphon-tunnel-core.exe",
      )
      if (!response.ok) throw new Error(`Psiphon client download failed: ${response.status}`)
      await Bun.write(psiphonExe, await response.arrayBuffer())
    }
  }
}

// 3. SSANTE INF rotating exit gateway. Build it from ssante-inf/program with build.sh (macOS) or build.ps1 (Windows).
const gatewayDir = path.join(root, "ssanteinf")
await mkdir(gatewayDir, { recursive: true })
const binaryName = cli.os === "win32" ? "ssanteinf.exe" : "ssanteinf"
const binary = path.join(gatewayDir, binaryName)
if (!existsSync(binary)) {
  const built = path.resolve(import.meta.dir, "../../../ssante-inf/program/dist", binaryName)
  const source =
    process.env.SSANTEINF_BINARY ??
    process.env.IVYINF_BINARY ??
    (existsSync(built) ? built : undefined)
  if (!source) {
    throw new Error(
      "SSANTE INF binary is not bundled. Build ssante-inf/program (build.sh on macOS, build.ps1 on Windows) and set SSANTEINF_BINARY to the built binary.",
    )
  }
  if (!existsSync(source)) throw new Error(`SSANTEINF_BINARY does not exist: ${source}`)
  await copyFile(source, binary)
}
if (cli.os !== "win32") await chmod(binary, 0o755)

console.log(`Portable network dependencies prepared in ${root}`)
