/**
 * IVY Theme Studio: settings shape, palettes, mascot sprites and the small
 * pure functions the native components and tests share. Defaults match the
 * injected theme's DEFAULTS exactly, so an existing theme settings file can be
 * imported without a translation table.
 */

export type IvyBackground = "aurora" | "wallpaper" | "off"
export type IvyFit = "cover" | "contain" | "center" | "tile"
export type IvyPosition = "top" | "center" | "bottom"
export type IvyAccent = "cobalt" | "iris" | "cyan" | "amber" | "rose" | "mono"
export type IvyBubble = "neon" | "tidal" | "cosmic" | "obsidian"
export type IvyPalette =
  | "inferno"
  | "sunset"
  | "violet"
  | "ocean"
  | "toxic"
  | "sakura"
  | "gold"
  | "heat"
  | "rainbow"
export type IvyRingPalette = "match" | "aurora" | IvyPalette
export type IvyRingMode = "spin" | "pulse" | "still"
export type IvyUsageTab = "overview" | "models" | "daily"
export type IvyUsageRange = "7d" | "30d" | "all"

export type IvySettings = {
  enabled: boolean
  bg: IvyBackground
  fit: IvyFit
  pos: IvyPosition
  dim: number
  wallBlur: number
  bright: number
  sat: number
  glass: number
  blur: number
  glow: number
  accent: IvyAccent
  bubble: IvyBubble
  mascots: boolean
  mascotPick: string[]
  efColors: IvyPalette
  ringColors: IvyRingPalette
  ringMode: IvyRingMode
  liveCounter: boolean
  motion: boolean
  usageBox: boolean
  usageTab: IvyUsageTab
  usageRange: IvyUsageRange
  usageProject: string
  /** Data URL of a user-picked image; kept small enough for the settings store. */
  wallpaper?: string
  wallpaperName?: string
}

export const IVY_DEFAULTS: IvySettings = {
  enabled: true,
  bg: "aurora",
  fit: "cover",
  pos: "center",
  dim: 0.35,
  wallBlur: 0,
  bright: 1,
  sat: 1,
  glass: 0.45,
  blur: 0,
  glow: 0.7,
  accent: "cobalt",
  bubble: "tidal",
  mascots: true,
  mascotPick: ["ember", "plum", "bubbles", "dill"],
  efColors: "inferno",
  ringColors: "match",
  ringMode: "spin",
  liveCounter: true,
  motion: true,
  usageBox: true,
  usageTab: "overview",
  usageRange: "30d",
  usageProject: "",
}

export const IVY_ACCENTS: Record<IvyAccent, string> = {
  cobalt: "#2f71e3",
  iris: "#8b6cff",
  cyan: "#2fc6e3",
  amber: "#f0a040",
  rose: "#ff5a8a",
  mono: "#c8c8d0",
}

/** Four ring stops plus the halo rgb for each palette; "match" resolves to efColors. */
export const IVY_RING: Record<Exclude<IvyRingPalette, "match">, readonly [string, string, string, string, string]> = {
  aurora: ["var(--ivyt-accent)", "#b04cff", "#ff5a7a", "#ffb03b", "176 76 255"],
  inferno: ["#e0261b", "#ff4a1a", "#ff7a1a", "#ffd04a", "255 90 30"],
  sunset: ["#7a2bd0", "#c42a78", "#ff5e3a", "#ffc04a", "255 100 90"],
  violet: ["#5a34d6", "#8b5cf6", "#c58bff", "#f0b8ff", "160 100 255"],
  ocean: ["#1f6fff", "#2f9bff", "#36c8ff", "#c2f6ff", "60 170 255"],
  toxic: ["#2fb52a", "#6be03a", "#9cff3f", "#f0ff9e", "120 255 60"],
  sakura: ["#ff3f98", "#ff6fb4", "#ff9fcf", "#ffe6f3", "255 90 170"],
  gold: ["#d99a00", "#ffb81f", "#ffd23f", "#fff3b0", "255 200 60"],
  heat: ["#1f6fff", "#2fb52a", "#ff8a00", "#e0261b", "255 120 40"],
  rainbow: ["#ff3b3b", "#ffe83b", "#3bc8ff", "#ff4fd8", "255 120 220"],
}

export const IVY_PALETTES: readonly { id: IvyPalette; name: string; gradient: string }[] = [
  { id: "inferno", name: "Inferno", gradient: "linear-gradient(90deg,#6e0a0a,#e0261b 45%,#ff7a1a 75%,#ffd04a)" },
  { id: "sunset", name: "Sunset", gradient: "linear-gradient(90deg,#3a1580,#c42a78 45%,#ff5e3a 75%,#ffc04a)" },
  { id: "violet", name: "Violet", gradient: "linear-gradient(90deg,#4b32b8,#7c4dff 55%,#c58bff 85%,#f0b8ff)" },
  { id: "ocean", name: "Ocean", gradient: "linear-gradient(90deg,#0a2f7a,#1f6fff 50%,#36c8ff 80%,#c2f6ff)" },
  { id: "toxic", name: "Toxic", gradient: "linear-gradient(90deg,#0d4d16,#2fb52a 50%,#9cff3f 80%,#f0ff9e)" },
  { id: "sakura", name: "Sakura", gradient: "linear-gradient(90deg,#7a1650,#ff3f98 50%,#ff9fcf 80%,#ffe6f3)" },
  { id: "gold", name: "Gold", gradient: "linear-gradient(90deg,#5a3c00,#d99a00 50%,#ffd23f 80%,#fff3b0)" },
  { id: "heat", name: "Heat", gradient: "linear-gradient(90deg,#1f6fff,#2fb52a 33%,#ff8a00 66%,#e0261b)" },
  { id: "rainbow", name: "Rainbow", gradient: "linear-gradient(90deg,#ff3b3b,#ff9a1f,#ffe83b,#3bff6a,#3bc8ff,#7a5cff,#ff4fd8)" },
]

export const IVY_BUBBLES: readonly { id: IvyBubble; name: string }[] = [
  { id: "neon", name: "Neon Violet" },
  { id: "tidal", name: "Tidal Cyan" },
  { id: "cosmic", name: "Cosmic Gold" },
  { id: "obsidian", name: "Obsidian" },
]

export function ivyRingColors(settings: Pick<IvySettings, "efColors" | "ringColors">) {
  const id = settings.ringColors === "match" ? settings.efColors : settings.ringColors
  return IVY_RING[id] ?? IVY_RING.aurora
}

// ---------------------------------------------------------------------------
// Pixel mascots. Each sprite is a 1px-per-cell SVG, returned as a CSS
// background-image so a card and the composer share one source.
// ---------------------------------------------------------------------------

function sprite(rows: readonly string[], palette: Record<string, string>) {
  const width = rows[0]?.length ?? 1
  const height = rows.length
  let body = ""
  rows.forEach((row, y) =>
    [...row].forEach((cell, x) => {
      const fill = palette[cell]
      if (fill) body += `<rect x="${x}" y="${y}" width="1.02" height="1.02" fill="${fill}"/>`
    }),
  )
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" shape-rendering="crispEdges">${body}</svg>`
  return `url("data:image/svg+xml,${encodeURIComponent(svg)}")`
}

const EMBER_ROWS = ["..o......o..", "...o....o...", "..oooooooo..", ".oooooooooo.", "oodoooooodoo", "oooppoooppoo", ".oooommoooo.", ".oooooooooo.", ".o.o....o.o.", ".o.o....o.o."]
const PLUM_ROWS = [".v........v.", ".vv......vv.", ".vvvvvvvvvv.", "vvvvvvvvvvvv", "vvdwvvvvdwvv", "vvddvvvvddvv", "vvvvvppvvvvv", ".vvvvvvvvvv.", ".vv.vv.vv.vv", "............"]
const BUBBLES_ROWS = [".b.b............", ".bbb............", "..bb....bbbbb...", "..bbb.bbbbbbbbb.", "...bbbbbbbbbbbbb", "..bbbbbbbbbedbbb", ".bbbbbbbbbbddbbb", ".bbwwbbbbbbbbbb.", "..bwwwwwwwbbbb..", "...bwwwwwwbbb...", "....bbbbbbb....."]
const DILL_ROWS = ["......GG......", "....kGggGk....", "...klgggggk...", "...kgwkgwkk...", "...klggggGk...", ".k.kgkggkgk.k.", ".kkkggkkggkkk.", "...klGggggk...", "...klgggGgk...", "...kgGggggk...", "...kggggGgk...", "...kgGgggGk...", "....kggggk....", ".....kkkk.....", ".....k..k.....", "....kk..kk...."]

export type IvyMascot = { id: string; name: string; image: string; width: number; height: number }

export const IVY_MASCOTS: readonly IvyMascot[] = [
  { id: "ember", name: "Ember", image: sprite(EMBER_ROWS, { o: "#e8714a", d: "#2a120c", p: "#ffb0a0", m: "#7a2a18" }), width: 12, height: 10 },
  { id: "plum", name: "Plum", image: sprite(PLUM_ROWS, { v: "#9a7cf0", d: "#1e1440", w: "#ffffff", p: "#ff9fd0" }), width: 12, height: 10 },
  { id: "bubbles", name: "Bubbles", image: sprite(BUBBLES_ROWS, { b: "#4d6bfe", w: "#f4f6ff", e: "#ffffff", d: "#141a46" }), width: 16, height: 11 },
  { id: "dill", name: "Dill", image: sprite(DILL_ROWS, { G: "#5c9420", g: "#8fcb3c", l: "#c3ea6a", k: "#151515", w: "#ffffff" }), width: 14, height: 16 },
]

// ---------------------------------------------------------------------------
// Effort maths. The injected slider read the menu's radio labels; the native
// component receives the model's variant list directly.
// ---------------------------------------------------------------------------

/** Levels in menu order, with the explicit Default that the server records as no variant. */
export function ivyEffortLevels(variants: readonly string[]) {
  return ["default", ...variants.filter((id) => id !== "default")]
}

export function ivyEffortKind(level: string) {
  if (/max|xhigh|extra/i.test(level)) return "xhigh" as const
  if (/high/i.test(level)) return "high" as const
  if (/medium|default|auto/i.test(level)) return "medium" as const
  return "low" as const
}

/** The normalised position of a level, 0…1; a one-level model sits at the end. */
export function ivyEffortPosition(index: number, count: number) {
  return count > 1 ? Math.min(1, Math.max(0, index / (count - 1))) : 1
}

export function ivyEffortForKey(key: string, index: number, count: number): number | undefined {
  const next: Record<string, number> = {
    ArrowLeft: index - 1,
    ArrowDown: index - 1,
    ArrowRight: index + 1,
    ArrowUp: index + 1,
    Home: 0,
    End: count - 1,
  }
  const target = next[key]
  return target === undefined ? undefined : Math.max(0, Math.min(count - 1, target))
}

// ---------------------------------------------------------------------------
// Token maths shared by the live counter and the context panel.
// ---------------------------------------------------------------------------

export type IvyTokens = {
  input: number
  output: number
  reasoning: number
  cache: { read: number; write: number }
}

export function ivyMessageTotal(tokens: IvyTokens) {
  return tokens.input + tokens.output + tokens.reasoning + tokens.cache.read + tokens.cache.write
}

export function ivySessionTotal(messages: readonly { type: string; tokens?: IvyTokens }[]) {
  return messages.reduce((sum, message) => sum + (message.type === "assistant" && message.tokens ? ivyMessageTotal(message.tokens) : 0), 0)
}

export function ivyTokenParts(tokens: IvyTokens) {
  return {
    input: tokens.input,
    cacheRead: tokens.cache.read,
    cacheWrite: tokens.cache.write,
    output: tokens.output,
    reasoning: tokens.reasoning,
  }
}

export function ivyContextPercent(total: number | undefined, limit: number | undefined) {
  if (!total || !limit) return null
  return Math.max(0, Math.min(100, Math.round((total / limit) * 100)))
}

export function ivyFormatNumber(value: number, locale?: string) {
  return Math.round(value).toLocaleString(locale)
}

export function ivyFormatCompact(value: number) {
  if (value >= 1e9) return (value / 1e9).toFixed(value >= 1e10 ? 0 : 1) + "B"
  if (value >= 1e6) return (value / 1e6).toFixed(value >= 1e7 ? 0 : 1) + "M"
  if (value >= 1e4) return (value / 1e3).toFixed(0) + "K"
  return Math.round(value).toLocaleString()
}

/** The reference's "War and Peace" comparison: about 780k tokens. */
export const IVY_WAR_AND_PEACE_TOKENS = 780_000
