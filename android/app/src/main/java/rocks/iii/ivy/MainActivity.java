package rocks.iii.ivy;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * IVY INF mobile shell.
 *
 * The setup UI is served from an in-process loopback server so the WebView
 * origin is http://127.0.0.1 — a secure context, which getUserMedia requires.
 * Pairing runs natively, the token is stored per server, and the desktop
 * service's own web UI opens inside the WebView with a session cookie.
 */
public final class MainActivity extends Activity {

    private static final int FILE_PICKER = 41;
    private static final int CAMERA_ASK = 42;
    private static final String VIDEO_CAPTURE = "android.webkit.resource.VIDEO_CAPTURE";

    private WebView web;
    private ServerStore store;
    private AssetServer assets;
    private String home = "file:///android_asset/";
    private ValueCallback<Uri[]> pendingFiles;
    private PermissionRequest pendingCamera;
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        store = new ServerStore(this);
        getWindow().setStatusBarColor(Color.rgb(11, 11, 11));
        getWindow().setNavigationBarColor(Color.rgb(11, 11, 11));

        FrameLayout frame = new FrameLayout(this);
        frame.setBackgroundColor(Color.rgb(11, 11, 11));
        frame.setLayoutParams(new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(11, 11, 11));
        frame.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(frame);

        try {
            assets = new AssetServer(getAssets());
            home = assets.home();
        } catch (Exception e) {
            assets = null;
        }

        configure(web.getSettings());
        web.addJavascriptInterface(new Bridge(), "IvyNative");
        web.setWebViewClient(new Client());
        web.setWebChromeClient(new Chrome());
        WebView.setWebContentsDebuggingEnabled(true);

        if (state != null) web.restoreState(state);
        else loadSetup(false);
    }

    @SuppressLint("SetJavaScriptEnabled")
    private static void configure(WebSettings s) {
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setLoadWithOverviewMode(false);
        s.setUseWideViewPort(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setUserAgentString(s.getUserAgentString() + " IvyInf/1.2");
        CookieManager cookie = CookieManager.getInstance();
        cookie.setAcceptCookie(true);
    }

    private void loadSetup(boolean back) {
        web.loadUrl(home + "setup.html" + (back ? "?back=1" : ""));
    }

    private void openWeb(String base, String token) {
        ui.post(() -> {
            ServerLink.applyCookie(base, token);
            web.setHttpAuthUsernamePassword(ServerLink.host(base), null, "opencode", token);
            web.loadUrl(base + "/");
        });
    }

    private void emit(String kind, String message) {
        ui.post(() -> {
            try {
                JSONObject o = new JSONObject();
                o.put("kind", kind);
                o.put("message", message == null ? "" : message);
                String js = "window.ivyEvent && window.ivyEvent(" + JSONObject.quote(o.toString()) + ");";
                web.evaluateJavascript(js, null);
            } catch (Exception ignored) {
            }
        });
    }

    private final class Bridge {
        @JavascriptInterface
        public String servers() {
            return store.json();
        }

        @JavascriptInterface
        public void connect(String rawBase, String mode, String secret) {
            final String kind = "password".equals(mode) ? "password" : "code";
            final String raw = secret == null ? "" : secret.trim();
            final List<String> bases = new ArrayList<>();

            String base = ServerLink.normalize(rawBase);
            if (base != null) bases.add(base);

            if (kind.equals("password")) {
                if (base == null) {
                    emit("error", "Enter the server address, host:port.");
                    return;
                }
                if (raw.isEmpty()) {
                    emit("error", "Enter the server password.");
                    return;
                }
                emit("busy", "Pairing with " + ServerLink.label(base) + "...");
                new Thread(() -> pair(bases, kind, raw), "ivy-pair").start();
                return;
            }

            Invite invite = Invite.parse(raw);
            if (invite == null) {
                emit("error", "That is not a pairing link or code. Scan the QR again.");
                return;
            }
            for (String url : invite.urls) bases.add(url);

            List<String> targets = ServerLink.targets(bases);
            if (targets.isEmpty()) {
                emit("error", "That code carries no server address. Enter host:port first.");
                return;
            }
            emit("busy", "Pairing with " + ServerLink.label(targets.get(0)) + "...");
            final String code = invite.code;
            new Thread(() -> pair(bases, kind, code), "ivy-pair").start();
        }

        /** Runs on a worker thread: a pairing race must not block the UI. */
        private void pair(List<String> bases, String kind, String secret) {
            ServerLink.Pairing pairing = ServerLink.connect(bases, kind, secret);
            if (pairing.error != null) {
                emit("error", pairing.error);
                return;
            }
            String target = pairing.base;
            ServerLink.Info info = ServerLink.info(target, pairing.token);
            ServerStore.Entry entry = new ServerStore.Entry();
            entry.base = target;
            entry.token = pairing.token;
            entry.label = ServerLink.label(target);
            entry.version = info.version == null ? "" : info.version;
            entry.hostname = info.hostname == null ? "" : info.hostname;
            store.saveEntry(entry);
            ServerLink.applyCookie(target, pairing.token);
            emit("list", "");
            openWeb(target, pairing.token);
        }

        @JavascriptInterface
        public void open(int index) {
            ServerStore.State state = store.load();
            if (index < 0 || index >= state.items.size()) {
                emit("error", "That server is gone.");
                return;
            }
            ServerStore.Entry entry = state.items.get(index);
            if (entry.token.isEmpty()) {
                emit("error", "This server needs pairing again. Remove it and scan a new code.");
                return;
            }
            store.setCurrent(index);
            emit("busy", "Opening " + entry.label + "...");
            new Thread(() -> {
                ServerLink.Info info = ServerLink.info(entry.base, entry.token);
                if (info.error != null) {
                    store.dropToken(entry.base);
                    emit("list", "");
                    emit("error", info.error);
                    return;
                }
                entry.version = info.version == null ? "" : info.version;
                entry.hostname = info.hostname == null ? "" : info.hostname;
                store.saveEntry(entry);
                ServerLink.applyCookie(entry.base, entry.token);
                emit("list", "");
                openWeb(entry.base, entry.token);
            }, "ivy-open").start();
        }

        @JavascriptInterface
        public void remove(int index) {
            store.remove(index);
            CookieManager.getInstance().removeAllCookies(null);
            CookieManager.getInstance().flush();
            emit("list", "");
        }

        @JavascriptInterface
        public void clear() {
            store.clear();
            CookieManager.getInstance().removeAllCookies(null);
            CookieManager.getInstance().flush();
            emit("list", "");
        }
    }

    private final class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            String scheme = uri.getScheme() == null ? "" : uri.getScheme();
            if (scheme.equals("http") || scheme.equals("https")) return false;
            if (scheme.equals("mailto") || scheme.equals("tel")) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (Exception ignored) {
                }
                return true;
            }
            return true;
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
            if (!request.isForMainFrame() || response.getStatusCode() != 401) return;
            ServerStore.Entry active = store.active();
            if (active != null) store.dropToken(active.base);
            CookieManager.getInstance().removeAllCookies(null);
            CookieManager.getInstance().flush();
            loadSetup(true);
            emit("list", "");
            emit("error", "The session expired. Scan a new pairing code.");
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (!request.isForMainFrame()) return;
            String detail = String.valueOf(error.getDescription());
            ServerStore.Entry active = store.active();
            String label = active == null ? "The server" : active.label;
            view.loadDataWithBaseURL(home, errorPage(label, detail), "text/html", "utf-8", null);
        }

        @Override
        public void onReceivedHttpAuthRequest(WebView view, android.webkit.HttpAuthHandler handler, String host, String realm) {
            ServerStore.Entry active = store.active();
            if (active == null || active.token.isEmpty()) handler.cancel();
            else handler.proceed("opencode", active.token);
        }
    }

    private String errorPage(String host, String detail) {
        return "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
                + "<style>html,body{margin:0;height:100%;background:#0b0b0b;color:#e8e8e8;"
                + "font:15px/1.55 -apple-system,Segoe UI,Roboto,sans-serif;display:grid;place-items:center}"
                + "main{max-width:22rem;padding:2rem;text-align:center}h1{font-size:1.05rem;color:#ff6a00;"
                + "letter-spacing:.16em;text-transform:uppercase}p{color:#9a9a9a}code{color:#ff6a00}"
                + "button{margin-top:1.2rem;padding:.8rem 1.2rem;border:1px solid #ff6a00;background:none;"
                + "color:#ff6a00;border-radius:.6rem;font:inherit;width:100%}</style>"
                + "<main><h1>IVY INF</h1><p><strong>" + escape(host) + "</strong> did not answer.</p>"
                + "<p><code>" + escape(detail) + "</code></p>"
                + "<p>Check that the desktop service is running and reachable on this network.</p>"
                + "<button onclick=\"location.href='" + home + "setup.html?back=1'\">Servers</button></main>";
    }

    private static String escape(String s) {
        if (s == null) return "";
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&#39;");
    }

    private final class Chrome extends WebChromeClient {
        @Override
        public void onPermissionRequest(PermissionRequest request) {
            for (String resource : request.getResources()) {
                if (VIDEO_CAPTURE.equals(resource)) {
                    if (MainActivity.this.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                        request.grant(new String[]{ resource });
                    } else {
                        pendingCamera = request;
                        MainActivity.this.requestPermissions(new String[]{ Manifest.permission.CAMERA }, CAMERA_ASK);
                    }
                    return;
                }
            }
            request.deny();
        }

        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            if (pendingFiles != null) pendingFiles.onReceiveValue(null);
            pendingFiles = callback;
            Intent intent;
            try {
                intent = params.createIntent();
                intent.addCategory(Intent.CATEGORY_OPENABLE);
            } catch (Exception e) {
                pendingFiles = null;
                return false;
            }
            try {
                startActivityForResult(intent, FILE_PICKER);
            } catch (Exception e) {
                pendingFiles = null;
                return false;
            }
            return true;
        }
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        if (request == CAMERA_ASK) {
            PermissionRequest pending = pendingCamera;
            pendingCamera = null;
            if (pending == null) return;
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
                pending.grant(new String[]{ VIDEO_CAPTURE });
            } else {
                pending.deny();
                emit("error", "Camera permission was denied. You can still paste the pairing link.");
            }
            return;
        }
        super.onRequestPermissionsResult(request, permissions, results);
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == FILE_PICKER) {
            if (pendingFiles != null) {
                pendingFiles.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
                pendingFiles = null;
            }
            return;
        }
        super.onActivityResult(request, result, data);
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    protected void onPause() {
        web.onPause();
        CookieManager.getInstance().flush();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    public void onBackPressed() {
        String url = web.getUrl();
        if (assets != null && assets.isHome(url)) {
            finish();
            return;
        }
        if (web.canGoBack()) web.goBack();
        else loadSetup(true);
    }

    @Override
    protected void onDestroy() {
        if (assets != null) assets.close();
        if (web != null) {
            web.removeJavascriptInterface("IvyNative");
            web.destroy();
        }
        super.onDestroy();
    }
}
