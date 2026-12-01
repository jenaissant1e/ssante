# IVY INF — Android

A paired client for the IVY INF desktop service. The phone is the window; the
agent, the egress gateway and the limit shield stay on the machine.

## How it connects

The desktop CLI already serves the full web UI and owns the egress stack, so the
APK does not reimplement any of it. It redeems a pairing code for a 30 day
session token and hands the service origin to a WebView.

```
phone                          desktop service
  |  POST /api/pair               (password mode only)
  |  GET  /auth/connect/<code>    -> { token }
  |  cookie opencode_session_<port>=<token>
  |  GET  /                        full app, same origin
```

Token, cookie and Basic auth all use the server's own session format. Rotating
the server password revokes every paired device.

## Pair

On the desktop:

```powershell
opencode pair
```

Paste the printed link (or just its code) into the app within five minutes. It is single use.

The same link is shown as a QR in **Settings → Pairing → Pair a device**. Tap
**Scan QR with camera** on the setup screen and point the phone at it. The app
decodes the QR itself with jsQR, so no Play Services and no scanner app are
involved. Camera permission is requested on first use.

A pairing link carries its own origin, including the remote tunnel address, and
overrides whatever is in the Server field.

The phone must be able to reach the service:

- **Same Wi-Fi** — start it on the LAN: `opencode serve --hostname 0.0.0.0 --port 4096`, then connect to `<pc-ip>:4096`.
- **USB** — `adb reverse tcp:4096 tcp:4096`, then connect to `127.0.0.1:4096`.

Password mode skips the code: the app calls `POST /api/pair` with the server
password, then redeems the code it returns.

## Build

### No Gradle

Uses the SDK build tools directly. Needs JDK 17, build-tools 34, platform 35.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build-apk.ps1
```

Output: `dist/IVY-INF-android-1.1.0.apk`, signed with `keystore/ivy-sideload.jks`
(generated on first run). Flags: `-SdkRoot`, `-VersionName`, `-VersionCode`, `-Output`.

The signed build is attached to the `android-1.1.0` release.

### Android Studio

Open this directory as a project. `app/build.gradle.kts` targets SDK 35 with no
dependencies.

## Layout

```
app/src/main/java/rocks/iii/ivy/
  MainActivity.java    WebView shell, bridge, file picker, back handling
  ServerLink.java      normalize, pair, verify, cookie
app/src/main/assets/
  setup.html           pairing screen
  logo.png
```

## Behaviour

- **Back** at the web root returns to the server card, not to the launcher.
- **401** on the main frame clears the token and reopens setup.
- **QR** — camera preview, jsQR decode on every frame, auto-connect on a hit, camera released when the sheet closes.
- **File uploads** in the composer open the system picker, multiple files allowed.
- **Long sessions** keep the cookie for 30 days; the app flushes cookies on pause.

## Limits

- The app does not run the agent on the phone. The service must be reachable.
- Cleartext HTTP is enabled for LAN use. Use a tunnel or HTTPS listener off-LAN.
- The APK is signed with a local sideload key; builds from another key need an
  uninstall first.
- QR scanning needs a camera; the permission can be denied and the link pasted
  instead.
