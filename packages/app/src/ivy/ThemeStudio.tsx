import { For, Show, createSignal, type JSX } from "solid-js"
import { Portal } from "solid-js/web"
import { useSettings } from "@/settings/model"
import {
  IVY_ACCENTS,
  IVY_BUBBLES,
  IVY_MASCOTS,
  IVY_PALETTES,
  type IvyAccent,
  type IvyBubble,
  type IvyFit,
  type IvyPalette,
  type IvyPosition,
  type IvyRingMode,
  type IvyRingPalette,
} from "./settings"

const WALLPAPER_LIMIT = 3 * 1024 * 1024

function Seg<T extends string | number | boolean>(props: {
  value: T
  options: readonly { value: T; label: string; dot?: string }[]
  onChange: (value: T) => void
}) {
  return (
    <div class="ivyt-seg">
      <For each={props.options}>
        {(option) => (
          <button type="button" class={props.value === option.value ? "on" : ""} onClick={() => props.onChange(option.value)}>
            <Show when={option.dot}>
              {(dot) => <span class="dot" style={{ background: dot() }} />}
            </Show>
            {option.label}
          </button>
        )}
      </For>
    </div>
  )
}

function Slider(props: {
  label: string
  value: number
  min: number
  max: number
  step: number
  format?: (value: number) => string
  onInput: (value: number) => void
}) {
  const text = () => (props.format ?? ((value: number) => String(value)))(props.value)
  return (
    <div class="row">
      <span class="rl">{props.label}</span>
      <div class="sl">
        <input
          type="range"
          min={props.min}
          max={props.max}
          step={props.step}
          value={props.value}
          onInput={(event) => props.onInput(Number(event.currentTarget.value))}
        />
        <output>{text()}</output>
      </div>
    </div>
  )
}

function Row(props: { label: string; children: JSX.Element }) {
  return (
    <div class="row">
      <span class="rl">{props.label}</span>
      {props.children}
    </div>
  )
}

const percent = (value: number) => Math.round(value * 100) + "%"

export function ThemeStudio(props: { open: boolean; onClose: () => void }) {
  const settings = useSettings()
  const ivy = () => settings.ivy.current()
  const set = settings.ivy.set
  const [error, setError] = createSignal("")
  let file: HTMLInputElement | undefined

  const chooseWallpaper = () => file?.click()

  const readWallpaper = (event: Event & { currentTarget: HTMLInputElement }) => {
    const picked = event.currentTarget.files?.[0]
    event.currentTarget.value = ""
    if (!picked) return
    if (!picked.type.startsWith("image/")) {
      setError("Choose an image file.")
      return
    }
    if (picked.size > WALLPAPER_LIMIT) {
      setError("Images up to 3 MB are stored with the theme.")
      return
    }
    const reader = new FileReader()
    reader.onload = () => {
      const result = typeof reader.result === "string" ? reader.result : ""
      if (!result) return setError("That image could not be read.")
      setError("")
      settings.ivy.patch({ wallpaper: result, wallpaperName: picked.name, bg: "wallpaper" })
    }
    reader.onerror = () => setError("That image could not be read.")
    reader.readAsDataURL(picked)
  }

  const toggleMascot = (id: string) => {
    const current = new Set(ivy().mascotPick)
    if (current.has(id)) current.delete(id)
    else current.add(id)
    settings.ivy.patch({ mascots: true, mascotPick: IVY_MASCOTS.map((item) => item.id).filter((item) => current.has(item)) })
  }

  return (
    <Show when={props.open}>
      <Portal>
        <div id="ivyt-panel" role="dialog" aria-modal="false" aria-label="Theme Studio">
          <button type="button" class="x" title="Close (Esc)" onClick={props.onClose}>
            ×
          </button>
          <div class="ttl">
            Theme Studio <span class="v">native</span>
          </div>
          <div class="subt">IVY INF · glass surfaces · your own background · usage stats</div>

          <Row label="Theme">
            <Seg
              value={ivy().enabled}
              options={[
                { value: true, label: "On" },
                { value: false, label: "Off" },
              ]}
              onChange={(value) => set("enabled", value)}
            />
          </Row>

          <div class="sec">Background</div>
          <Row label="Mode">
            <Seg
              value={ivy().bg}
              options={[
                { value: "wallpaper" as const, label: "My image" },
                { value: "aurora" as const, label: "Aurora" },
                { value: "off" as const, label: "Plain" },
              ]}
              onChange={(value) => set("bg", value)}
            />
          </Row>
          <div class="wallrow">
            <div
              class={"thumb" + (ivy().wallpaper ? "" : " none")}
              style={ivy().wallpaper ? { "background-image": `url("${ivy().wallpaper}")` } : undefined}
              onClick={chooseWallpaper}
            >
              <Show when={!ivy().wallpaper}>
                <span>+ Add your image</span>
              </Show>
            </div>
            <div class="wallbtns">
              <button type="button" class="btn pri" onClick={chooseWallpaper}>
                {ivy().wallpaper ? "Change image…" : "Choose image…"}
              </button>
              <Show when={ivy().wallpaper}>
                <button type="button" class="btn" onClick={() => settings.ivy.patch({ wallpaper: undefined, wallpaperName: undefined })}>
                  Remove
                </button>
              </Show>
              <div class="hintsm">{ivy().wallpaperName || "PNG, JPG or WebP · up to 3 MB"}</div>
              <input ref={file} type="file" accept="image/*" hidden onChange={readWallpaper} />
            </div>
          </div>
          <Show when={error()}>
            <div class="hint" role="alert">{error()}</div>
          </Show>
          <Row label="Fit">
            <Seg
              value={ivy().fit}
              options={[
                { value: "cover" as IvyFit, label: "Fill" },
                { value: "contain" as IvyFit, label: "Fit" },
                { value: "center" as IvyFit, label: "Center" },
                { value: "tile" as IvyFit, label: "Tile" },
              ]}
              onChange={(value) => set("fit", value)}
            />
          </Row>
          <Row label="Position">
            <Seg
              value={ivy().pos}
              options={[
                { value: "top" as IvyPosition, label: "Top" },
                { value: "center" as IvyPosition, label: "Middle" },
                { value: "bottom" as IvyPosition, label: "Bottom" },
              ]}
              onChange={(value) => set("pos", value)}
            />
          </Row>
          <Slider label="Darken" value={ivy().dim} min={0} max={0.9} step={0.05} format={percent} onInput={(value) => set("dim", value)} />
          <Slider label="Blur" value={ivy().wallBlur} min={0} max={30} step={1} format={(value) => value + "px"} onInput={(value) => set("wallBlur", value)} />
          <Slider label="Brightness" value={ivy().bright} min={0.4} max={1.6} step={0.05} format={percent} onInput={(value) => set("bright", value)} />
          <Slider label="Saturation" value={ivy().sat} min={0} max={2} step={0.05} format={percent} onInput={(value) => set("sat", value)} />

          <div class="sec">Surfaces</div>
          <Slider label="Panel opacity" value={ivy().glass} min={0.1} max={0.95} step={0.01} format={percent} onInput={(value) => set("glass", value)} />
          <Slider label="Panel blur" value={ivy().blur} min={0} max={30} step={1} format={(value) => value + "px"} onInput={(value) => set("blur", value)} />
          <Row label="Glow">
            <Seg
              value={ivy().glow}
              options={[
                { value: 0, label: "Off" },
                { value: 0.35, label: "35%" },
                { value: 0.7, label: "70%" },
                { value: 1, label: "100%" },
              ]}
              onChange={(value) => set("glow", value)}
            />
          </Row>
          <Row label="Accent">
            <Seg
              value={ivy().accent}
              options={(Object.keys(IVY_ACCENTS) as IvyAccent[]).map((value) => ({
                value,
                label: value[0].toUpperCase() + value.slice(1),
                dot: IVY_ACCENTS[value],
              }))}
              onChange={(value) => set("accent", value)}
            />
          </Row>

          <div class="sec">Your chat bubble</div>
          <div class="bubbles">
            <For each={IVY_BUBBLES}>
              {(bubble) => (
                <button type="button" class={"bub" + (ivy().bubble === bubble.id ? " on" : "")} onClick={() => set("bubble", bubble.id as IvyBubble)}>
                  <span class={"pv " + bubble.id}>Hello</span>
                  <span class="bn">{bubble.name}</span>
                </button>
              )}
            </For>
          </div>

          <div class="sec">Pixel mascots</div>
          <div class="mascotpick">
            <For each={IVY_MASCOTS}>
              {(mascot) => {
                const picked = () => ivy().mascotPick.includes(mascot.id)
                return (
                  <button
                    type="button"
                    class={"mcard" + (picked() ? " on" : "")}
                    title={(picked() ? "Hide " : "Show ") + mascot.name}
                    onClick={() => toggleMascot(mascot.id)}
                  >
                    <span
                      class="mpv"
                      style={{ "background-image": mascot.image, "aspect-ratio": `${mascot.width} / ${mascot.height}` }}
                    />
                    <span class="mn">{mascot.name}</span>
                    <span class="mck">{picked() ? "✓" : ""}</span>
                  </button>
                )
              }}
            </For>
          </div>
          <Row label="Pixel mascots">
            <Seg
              value={ivy().mascots}
              options={[
                { value: true, label: "On" },
                { value: false, label: "Off" },
              ]}
              onChange={(value) => set("mascots", value)}
            />
          </Row>

          <div class="sec">Effort slider colours</div>
          <div class="efpick">
            <For each={IVY_PALETTES}>
              {(palette) => (
                <button
                  type="button"
                  class={"efcard" + (ivy().efColors === palette.id ? " on" : "")}
                  onClick={() => set("efColors", palette.id as IvyPalette)}
                >
                  <span class={"efbar ef-" + palette.id} style={{ background: palette.gradient }} />
                  <span class="efn">{palette.name}</span>
                </button>
              )}
            </For>
          </div>

          <div class="sec">Composer glow</div>
          <Row label="Motion">
            <Seg
              value={ivy().ringMode}
              options={[
                { value: "spin" as IvyRingMode, label: "Spin" },
                { value: "pulse" as IvyRingMode, label: "Pulse" },
                { value: "still" as IvyRingMode, label: "Still" },
              ]}
              onChange={(value) => set("ringMode", value)}
            />
          </Row>
          <div class="efpick">
            <button
              type="button"
              class={"efcard" + (ivy().ringColors === "match" ? " on" : "")}
              onClick={() => set("ringColors", "match")}
            >
              <span class="efbar ring" style={{ background: IVY_PALETTES.find((item) => item.id === ivy().efColors)?.gradient }} />
              <span class="efn">Match slider</span>
            </button>
            <button
              type="button"
              class={"efcard" + (ivy().ringColors === "aurora" ? " on" : "")}
              onClick={() => set("ringColors", "aurora")}
            >
              <span class="efbar ring" style={{ background: "linear-gradient(90deg,var(--ivyt-accent),#b04cff,#ff5a7a,#ffb03b)" }} />
              <span class="efn">Aurora</span>
            </button>
            <For each={IVY_PALETTES}>
              {(palette) => (
                <button
                  type="button"
                  class={"efcard" + (ivy().ringColors === palette.id ? " on" : "")}
                  onClick={() => set("ringColors", palette.id as IvyRingPalette)}
                >
                  <span class={"efbar ring ef-" + palette.id} style={{ background: palette.gradient }} />
                  <span class="efn">{palette.name}</span>
                </button>
              )}
            </For>
          </div>

          <div class="sec">Extras</div>
          <Row label="Usage box on home">
            <Seg
              value={ivy().usageBox}
              options={[
                { value: true, label: "On" },
                { value: false, label: "Off" },
              ]}
              onChange={(value) => set("usageBox", value)}
            />
          </Row>
          <Row label="Live token counter">
            <Seg
              value={ivy().liveCounter}
              options={[
                { value: true, label: "On" },
                { value: false, label: "Off" },
              ]}
              onChange={(value) => set("liveCounter", value)}
            />
          </Row>
          <Row label="Animations">
            <Seg
              value={ivy().motion}
              options={[
                { value: true, label: "On" },
                { value: false, label: "Off" },
              ]}
              onChange={(value) => set("motion", value)}
            />
          </Row>
          <div class="hint">Ctrl+Alt+T opens this panel. Every value is stored in Settings → IVY.</div>
        </div>
      </Portal>
    </Show>
  )
}
