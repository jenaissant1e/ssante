# IVY Theme Studio

The Theme Studio is part of the app. It is not injected into `app.asar` and does
not need `theme.js`, `theme.css` or a loader at runtime.

## Open it

- Title-bar **Theme** button, or
- **Ctrl+Alt+T**.

## What is native

- Theme Studio panel with theme on/off, background (aurora, plain, custom image),
  wallpaper fit/position/dim/blur/brightness/saturation, panel glass and blur,
  glow, accent, chat-bubble style, mascots, effort palettes, ring palette and
  motion, live counter, usage box and animations.
- Pixel mascots Ember, Plum, Bubbles and Dill on the composer.
- Reasoning-effort slider in the model-variant menu (drag, arrow keys, Home/End,
  sparks that grow with the level).
- Composer glow ring with `match`/palette colours and spin/pulse/still motion.
- Live token counter in the session header: exact last-reply context tokens,
  context bar, session total, busy shimmer and a breakdown tooltip.
- Context panel hero card, stacked token bar, legend, tiles and raw-message cards.
- Home usage box with Overview, Models and Daily tabs; the server queries the
  local database off the UI thread.

Settings live under the `ivy` object in the app's settings store (`settings.v3`).
Defaults match the injected theme's `DEFAULTS`.

## Remove the injected mod

Order matters: uninstall the old mod **before** installing this native build, so
the mod's backup restore cannot overwrite the new `app.asar`.

1. In `C:\Users\Administrator\ivy-theme`:

   ```powershell
   node install.mjs --uninstall
   ```

   This restores `app.asar` from `app.asar.ivyt-backup`.

2. Run the native installer:

   ```powershell
   & "$env:USERPROFILE\Downloads\IVY-INF-Setup-1.2.2-x64.exe"
   ```

3. Open the app and press **Ctrl+Alt+T**. The panel is the native one; the old
   floating Theme button and selector styles are gone.

If the mod left a second copy of the loader in the installed app, the installer
replaces the whole `app.asar`, so no manual deletion is needed.

## Verify

```powershell
cd C:\Users\Administrator\Downloads\iv-build\IV-main\packages\app
bun test --conditions=solid --isolate --preload ../ui/test/solid-jsx.ts --preload ./happydom.ts src/ivy/settings.test.ts src/settings/model.test.ts
bun x tsc -b
bun run build
```

The database reads are read-only. No credential or account table is touched, and
the Theme Studio makes no network calls.
