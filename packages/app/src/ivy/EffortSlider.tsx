import { For, Show, createSignal } from "solid-js"
import { ivyEffortForKey, ivyEffortKind, ivyEffortPosition } from "./settings"

/**
 * The model-variant control's real slider. It reads the variant ids the model
 * declares and writes the selected one through the composer control, so the
 * value is the same state the old radio list edited.
 */
export function IvyEffortSlider(props: {
  levels: readonly string[]
  value: string
  onChange: (value: string) => void
  label?: string
}) {
  let track: HTMLDivElement | undefined
  const [dragging, setDragging] = createSignal(false)
  const [preview, setPreview] = createSignal<number | null>(null)

  const count = () => Math.max(1, props.levels.length)
  const index = () => Math.max(0, props.levels.indexOf(props.value))
  const shown = () => Math.min(count() - 1, preview() ?? index())
  const level = () => props.levels[shown()] ?? "default"
  const position = () => ivyEffortPosition(shown(), count())
  const kind = () => ivyEffortKind(level())

  const at = (clientX: number) => {
    const box = track?.getBoundingClientRect()
    if (!box || box.width === 0) return index()
    const ratio = (clientX - box.left - 11) / Math.max(1, box.width - 22)
    return Math.max(0, Math.min(count() - 1, Math.round(ratio * (count() - 1))))
  }

  const commit = (next: number) => {
    const value = props.levels[Math.max(0, Math.min(count() - 1, next))]
    if (value && value !== props.value) props.onChange(value)
    setPreview(null)
  }

  const onPointerDown = (event: PointerEvent & { currentTarget: HTMLDivElement }) => {
    event.preventDefault()
    event.stopPropagation()
    setDragging(true)
    event.currentTarget.setPointerCapture?.(event.pointerId)
    setPreview(at(event.clientX))
  }

  const onPointerMove = (event: PointerEvent) => {
    if (!dragging()) return
    event.stopPropagation()
    setPreview(at(event.clientX))
  }

  const onPointerUp = (event: PointerEvent) => {
    if (!dragging()) return
    event.stopPropagation()
    setDragging(false)
    commit(at(event.clientX))
  }

  const onKeyDown = (event: KeyboardEvent) => {
    const next = ivyEffortForKey(event.key, index(), count())
    if (next === undefined) return
    event.preventDefault()
    event.stopPropagation()
    commit(next)
  }

  return (
    <div
      class="ivyt-effort"
      classList={{ drag: dragging() }}
      data-level={kind()}
      style={{ "--p": String(position()) }}
      onClick={(event) => event.stopPropagation()}
      onPointerDown={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.stopPropagation()}
      onFocusIn={(event) => event.stopPropagation()}
    >
      <div class="ef-hd">
        <span>{props.label ?? "Reasoning effort"}</span>
        <b class="ef-val">{level() === "default" ? "Default" : level().charAt(0).toUpperCase() + level().slice(1)}</b>
      </div>
      <div
        ref={track}
        class="ef-track"
        role="slider"
        tabIndex={0}
        aria-label={props.label ?? "Reasoning effort"}
        aria-valuemin={0}
        aria-valuemax={count() - 1}
        aria-valuenow={shown()}
        aria-valuetext={level()}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onKeyDown={onKeyDown}
      >
        <div class="ef-fill">
          <i class="ef-spark a" />
          <i class="ef-spark b" />
        </div>
        <div class="ef-ticks">
          <For each={props.levels}>
            {(_, i) => (
              <i
                class={i() <= shown() ? "on" : ""}
                style={{ left: `${count() > 1 ? (100 * i()) / (count() - 1) : 100}%` }}
              />
            )}
          </For>
        </div>
        <div class="ef-knob" />
      </div>
      <Show when={preview() !== null}>
        <span class="sr-only" aria-live="polite">{level()}</span>
      </Show>
    </div>
  )
}
