import { $ } from "bun"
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
