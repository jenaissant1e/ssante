import { createEffect, createSignal, onCleanup, Show, type ParentProps } from "solid-js"
import { Portal } from "solid-js/web"
import { useSettings } from "@/settings/model"
import { IVY_ACCENTS, ivyRingColors } from "./settings"
import { ThemeStudio } from "./ThemeStudio"

const [studioOpen, setStudioOpen] = createSignal(false)

export function useIvyStudio() {
  return {
    open: studioOpen,
    show: () => setStudioOpen(true),
    hide: () => setStudioOpen(false),
    toggle: () => setStudioOpen((value) => !value),
  }
}

/**
 * Applies the IVY skin from the settings store and owns the Theme Studio panel.
 * Every value is a CSS custom property or a data attribute on <html>; the CSS
 * file only reads those, so no feature depends on a DOM selector written by the
 * old injection script.
 */
export function IvyThemeProvider(props: ParentProps) {
  const settings = useSettings()
  const ivy = () => settings.ivy.current()

  createEffect(() => {
    if (typeof document === "undefined") return
    const value = ivy()
    const root = document.documentElement
    root.classList.toggle("ivyt-on", value.enabled)
    root.classList.toggle("ivyt-motion-off", !value.motion)
    root.dataset.ivytBubble = value.bubble
    root.dataset.ivytEf = value.efColors
    root.dataset.ivytRing = value.ringColors === "match" ? value.efColors : value.ringColors
    root.dataset.ivytRingmode = value.ringMode
    root.dataset.ivyLiveCounter = String(value.liveCounter)

    const ring = ivyRingColors(value)
    ring.slice(0, 4).forEach((color, index) => root.style.setProperty(`--ivyt-rc${index + 1}`, color))
    root.style.setProperty("--ivyt-rcg", ring[4])
    root.style.setProperty("--ivyt-accent", IVY_ACCENTS[value.accent])
    root.style.setProperty("--ivyt-glass", String(value.glass))
    root.style.setProperty("--ivyt-blur", `${value.blur}px`)
    root.style.setProperty("--ivyt-glow", String(value.glow))
    root.style.setProperty("--ivyt-dim", value.bg === "wallpaper" ? String(value.dim) : "0")
    root.style.setProperty("--ivyt-wall-blur", `${value.wallBlur}px`)
    root.style.setProperty("--ivyt-wall-bright", String(value.bright))
    root.style.setProperty("--ivyt-wall-sat", String(value.sat))
    root.style.setProperty(
      "--ivyt-wall-size",
      { cover: "cover", contain: "contain", center: "auto", tile: "auto" }[value.fit],
    )
    root.style.setProperty("--ivyt-wall-repeat", value.fit === "tile" ? "repeat" : "no-repeat")
    root.style.setProperty(
      "--ivyt-wall-pos",
      { top: "center top", center: "center", bottom: "center bottom" }[value.pos],
    )
    root.style.setProperty("--ivyt-wall-image", value.wallpaper ? `url("${value.wallpaper}")` : "none")
  })

  const onKey = (event: KeyboardEvent) => {
    if (event.ctrlKey && event.altKey && (event.key === "t" || event.key === "T")) {
      event.preventDefault()
      event.stopPropagation()
      setStudioOpen((value) => !value)
      return
    }
    if (event.key === "Escape" && studioOpen()) setStudioOpen(false)
  }
  window.addEventListener("keydown", onKey, true)
  onCleanup(() => window.removeEventListener("keydown", onKey, true))

  return (
    <>
      <Show when={ivy().enabled}>
        <Portal mount={document.body}>
          <div id="ivyt-bg" aria-hidden="true">
            <div class="ivyt-wall" classList={{ on: ivy().bg === "wallpaper" && !!ivy().wallpaper }} />
            <div
              class="ivyt-aurora"
              classList={{ soft: ivy().bg === "wallpaper" && !!ivy().wallpaper }}
              style={{ display: ivy().bg === "off" ? "none" : undefined }}
            />
            <div class="ivyt-dim" />
          </div>
        </Portal>
      </Show>
      {props.children}
      <ThemeStudio open={studioOpen()} onClose={() => setStudioOpen(false)} />
    </>
  )
}
