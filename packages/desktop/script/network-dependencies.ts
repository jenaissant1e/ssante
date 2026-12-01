import { $ } from "bun"
import { createHash } from "node:crypto"
import { existsSync } from "node:fs"
import { copyFile, mkdir } from "node:fs/promises"
import path from "node:path"
import { getCurrentCli } from "./utils"

// Only portable userspace binaries and geo-IP data enter the bundle.
// No MSI installs, Windows services, or TUN drivers are used.
const cli = getCurrentCli()
if (cli.os !== "win32" || cli.cpu !== "x64") {
  throw new Error(`Bundled network dependencies currently target windows-x64 only, not ${cli.target}`)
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

// 1. Tor Expert Bundle (tor.exe + pluggable_transports: snowflake/lyrebird/obfs4)
const torArchive = path.join(root, "tor-bundle.tar.gz")
await fetchVerified(
  "https://archive.torproject.org/tor-package-archive/torbrowser/15.0.26/tor-expert-bundle-windows-x86_64-15.0.26.tar.gz",
  torArchive,
  "c1988c701de2f24f7d098d1d6d7f507b58f27740d097f29c246e0524d639b252",
  "Tor expert bundle",
)
await $`tar -xf ${torArchive} tor data/geoip data/geoip6 docs`.cwd(root)

// 2. Psiphon console client. It bootstraps from Psiphon's signed remote list.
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

// 3. IVY INF rotating exit gateway. Built from ivy-inf/program by build.ps1.
const ivyinfDir = path.join(root, "ivyinf")
await mkdir(ivyinfDir, { recursive: true })
const ivyinfExe = path.join(ivyinfDir, "ivyinf.exe")
if (!existsSync(ivyinfExe)) {
  const source = process.env.IVYINF_BINARY
  if (!source) {
    throw new Error(
      "IVY INF binary is not bundled. Build ivy-inf/program/build.ps1 and set IVYINF_BINARY to dist\\ivyinf.exe.",
    )
  }
  if (!existsSync(source)) throw new Error(`IVYINF_BINARY does not exist: ${source}`)
  await copyFile(source, ivyinfExe)
}

console.log(`Portable network dependencies prepared in ${root}`)
