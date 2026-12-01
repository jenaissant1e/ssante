# IVY INF — Android

A paired client for the IVY INF desktop service. The phone is the window; the
agent, the egress gateway and the limit shield stay on the machine.

## How it connects

The desktop CLI already serves the full web UI and owns the egress stack, so the
APK does not reimplement any of it. It redeems a pairing code for a 30 day
session token and hands the service origin to a WebView.

The QR in **Pair a device** carries JSON, not a link: `{"code","urls"}`, exactly
what `opencode pair --remote` prints. The app parses that, plus `/auth/connect/<code>`
links and bare codes. When a payload carries several addresses they are redeemed
in parallel and the first that answers wins, because the code is single use and
the LAN address is useless off-LAN.

```
phone                                desktop service
  |  POST /api/pair                     (password mode only)
  |  GET  /auth/connect/<code>          -> { token }
  |  GET  /api/info                     -> version, hostname
  |  cookie opencode_session[_port]     = <token>
  |  GET  /                              full app, same origin, real sessions
```

Token, cookie and Basic auth all use the server's own session format. Rotating
the server password revokes every paired device.

## Setup screen and the camera

The setup UI is not loaded from `file://`. `AssetServer` serves it from
`http://127.0.0.1:<ephemeral>` inside the app:

- localhost is a secure context, which `getUserMedia` requires; `file://` is not
  a reliable camera origin inside a WebView;
- the bind is loopback only, the path list is fixed to the four assets, and
  nothing outside the APK is reachable;
- the same origin can reach nothing else, because pairing and API traffic go
  through the native bridge, not page fetches.

`WebChromeClient.onPermissionRequest` grants `VIDEO_CAPTURE` only after
`CAMERA` is granted at runtime. The camera stream stops when the sheet closes,
when the page hides, or on cancel.

## Pair

Desktop: **Settings → Pairing → Pair a device**, or `opencode pair`. The dialog
shows a QR and a copy link, both valid for five minutes and single use.

Phone: **Scan the pairing QR**, or paste the link, or use the server password.

A pairing link carries its own origin, including the remote tunnel
(`https://…opentunnel.xyz`), and overrides the Server field. That is the path
that works when the phone is not on the same network.

Same network alternatives:

- **Wi-Fi** — `opencode serve --hostname 0.0.0.0 --port 4096`, connect to `<pc-ip>:4096`.
- **USB** — `adb reverse tcp:4096 tcp:4096`, connect to `127.0.0.1:4096`.

## Saved servers

`ServerStore` keeps a list, each entry with its own token, version and hostname:

- the active server opens on launch;
- **Open** re-checks the session before loading;
- a 401 drops that server's token and says so, the entry stays for re-pairing;
- **×** removes after a second tap; **Forget** clears everything and the cookies.

## Build

### No Gradle

Uses the SDK build tools directly. Needs JDK 17, build-tools 34, platform 35.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build-apk.ps1
```

Output: `dist/IVY-INF-android-1.2.1.apk`, signed with `keystore/ivy-sideload.jks`
(generated on first run). Flags: `-SdkRoot`, `-VersionName`, `-VersionCode`, `-Output`.

The signed build is attached to the `android-1.2.1` release.

### Android Studio

Open this directory as a project. `app/build.gradle.kts` targets SDK 35 with no
dependencies.

## Layout

```
app/src/main/java/rocks/iii/ivy/
  MainActivity.java    WebView shell, bridge, camera permission, file picker
  Invite.java          pairing payload: {"code","urls"} JSON, links, bare codes
  AssetServer.java     loopback server for the setup UI, fixed path list
  ServerStore.java     saved servers, per-server tokens, current index
  ServerLink.java      normalize, pairing-link parse, pair, info, cookie
app/src/main/assets/
  setup.html           saved servers, scanner, manual pairing
  logo.png
  jsqr.min.js          QR decoder (Apache-2.0)
```

Assets sit at the asset root on purpose: aapt2 on Windows writes subdirectory
assets with backslashes, which `AssetManager` cannot open.

## Behaviour

- **Launch** opens the active server; **back** from the web root returns to the
  server list, a second back leaves the app.
- **401** on the main frame drops the token, clears cookies and reopens setup.
- **QR** — camera preview, jsQR on every frame, auto-connect on a hit. The
  decoder loop starts on `loadedmetadata` rather than on `video.play()`, because
  a WebView can leave that promise pending with the preview already live.
- **File uploads** in the composer open the system picker, multiple files.
- **Cookies** last 30 days and are flushed on pause.

## Limits

- The app does not run the agent on the phone. The service must be reachable.
- Cleartext HTTP is allowed for LAN use; use the tunnel or HTTPS off-LAN.
- The APK is signed with a local sideload key; another key needs an uninstall.
- Camera can be denied; the link still pastes.
