import { useIvyStudio } from "./theme-context"

/** Title-bar entry to the native Theme Studio. Ctrl+Alt+T is the keyboard path. */
export function IvyThemeButton() {
  const studio = useIvyStudio()
  return (
    <button
      type="button"
      class="ivyt-theme-button flex h-7 shrink-0 items-center gap-1.5 rounded-[6px] px-2 text-[12px] font-[440] leading-4 text-v2-text-text-faint hover:bg-v2-background-bg-layer-02 hover:text-v2-text-text-base focus-visible:-outline-offset-2 [app-region:no-drag]"
      title="Theme Studio (Ctrl+Alt+T)"
      aria-label="Theme Studio"
      aria-expanded={studio.open()}
      onClick={studio.toggle}
    >
      <i class="ivyt-theme-dot" aria-hidden="true" />
      <span>Theme</span>
    </button>
  )
}
