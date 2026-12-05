import { For, Show } from "solid-js"
import { useSettings } from "@/settings/model"
import { IVY_MASCOTS, type IvyMascot } from "./settings"

function hop(event: MouseEvent & { currentTarget: HTMLDivElement }) {
  const element = event.currentTarget
  element.classList.remove("hop")
  void element.offsetWidth
  element.classList.add("hop")
  setTimeout(() => element.classList.remove("hop"), 520)
}

function extra(mascot: IvyMascot) {
  if (mascot.id === "ember") return <span class="ivyt-note">♪</span>
  if (mascot.id === "bubbles")
    return (
      <span class="ivyt-spout" aria-hidden="true">
        <i />
        <i />
        <i />
      </span>
    )
  return null
}

/** The picked pixel mascots, anchored to the composer's top-right edge by the caller. */
export function IvyMascots() {
  const settings = useSettings()
  const ivy = () => settings.ivy.current()
  const picked = () => IVY_MASCOTS.filter((mascot) => ivy().mascotPick.includes(mascot.id))

  return (
    <Show when={ivy().enabled && ivy().mascots}>
      <div class="ivyt-mascots ivyt-mascots-native" aria-hidden="true">
        <For each={picked()}>
          {(mascot) => (
            <div
              class={"ivyt-mascot" + (mascot.id === "bubbles" ? " ivyt-whale" : mascot.id === "dill" ? " ivyt-dill" : "")}
              style={{
                width: mascot.id === "bubbles" ? "38px" : mascot.id === "dill" ? "26px" : "32px",
                height: mascot.id === "bubbles" ? "26px" : mascot.id === "dill" ? "30px" : "28px",
                "background-image": mascot.image,
              }}
              title={mascot.name}
              onClick={hop}
            >
              {extra(mascot)}
            </div>
          )}
        </For>
      </div>
    </Show>
  )
}
