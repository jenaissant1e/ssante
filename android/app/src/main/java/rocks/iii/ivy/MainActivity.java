package rocks.iii.ivy;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import org.json.JSONObject;

/**
 * IVY INF mobile shell.
 *
 * The desktop service already serves the full web UI and owns the egress
 * gateway, so this app is a paired client: it redeems a pairing code (or the
 * server password) for a 30 day session token, stores the token as the same
 * cookie the browser flow uses, and hands the service origin to a WebView.
 */
public final class MainActivity extends Activity {

    private static final String PREFS = "ivy";
    private static final String KEY_BASE = "base";
    private static final String KEY_TOKEN = "token";
    private static final String KEY_LABEL = "label";
    private static final int FILE_PICKER = 41;
    private static final int CAMERA_ASK = 42;
    private static final String VIDEO_CAPTURE = "android.webkit.resource.VIDEO_CAPTURE";

    private WebView web;
    private SharedPreferences prefs;
    private ValueCallback<Uri[]> pendingFiles;
    private PermissionRequest pendingCamera;
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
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

        configure(web.getSettings());
        web.addJavascriptInterface(new Bridge(), "IvyNative");
        web.setWebViewClient(new Client());
        web.setWebChromeClient(new Chrome());
        WebView.setWebContentsDebuggingEnabled(true);

        if (state != null) web.restoreState(state);
        else web.loadUrl("file:///android_asset/setup.html");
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
        s.setUserAgentString(s.getUserAgentString() + " IvyInf/1.0");
        CookieManager cookie = CookieManager.getInstance();
        cookie.setAcceptCookie(true);
    }

    private final class Bridge {
        @JavascriptInterface
        public String state() {
            try {
                JSONObject o = new JSONObject();
                String base = prefs.getString(KEY_BASE, "");
                o.put("configured", !base.isEmpty() && !prefs.getString(KEY_TOKEN, "").isEmpty());
                o.put("base", base);
                o.put("label", prefs.getString(KEY_LABEL, ""));
                o.put("revision", "1.0.0");
                return o.toString();
            } catch (Exception e) {
                return "{\"configured\":false}";
            }
        }

        @JavascriptInterface
        public void connect(String rawBase, String mode, String secret) {
            String raw = secret == null ? "" : secret.trim();
            String base = ServerLink.normalize(rawBase);
            ServerLink.Link link = mode.equals("code") ? ServerLink.link(raw) : null;
            if (link != null) {
                // The pairing link carries its own origin, including the remote tunnel.
                if (link.base != null) base = ServerLink.normalize(link.base);
                raw = link.code;
            }
            if (base == null) {
                emit("error", "That is not a valid server address. Use host:port, for example 192.168.1.20:4096.");
                return;
            }
            if (raw.isEmpty()) {
                emit("error", mode.equals("password") ? "Enter the server password." : "Paste the pairing link or code.");
                return;
            }
            final String target = base;
            final String credential = raw;
            emit("busy", "Contacting " + ServerLink.label(target) + "...");
            new Thread(() -> {
                ServerLink.Pairing pairing = ServerLink.connect(target, mode, credential);
                if (pairing.error != null) {
                    emit("error", pairing.error);
                    return;
                }
                prefs.edit()
                        .putString(KEY_BASE, target)
                        .putString(KEY_TOKEN, pairing.token)
                        .putString(KEY_LABEL, ServerLink.label(target))
                        .apply();
                ServerLink.applyCookie(target, pairing.token);
                openWeb(target, pairing.token);
            }, "ivy-pair").start();
        }

        @JavascriptInterface
        public void open() {
            final String base = prefs.getString(KEY_BASE, "");
            final String token = prefs.getString(KEY_TOKEN, "");
            if (base.isEmpty() || token.isEmpty()) {
                emit("state", "");
                return;
            }
            emit("busy", "Opening " + ServerLink.label(base) + "...");
            new Thread(() -> {
                String error = ServerLink.verify(base, token);
                if (error != null) {
                    prefs.edit().remove(KEY_TOKEN).apply();
                    emit("error", error);
                    return;
                }
                ServerLink.applyCookie(base, token);
                openWeb(base, token);
            }, "ivy-open").start();
        }

        @JavascriptInterface
        public void forget() {
            prefs.edit().clear().apply();
            ui.post(() -> {
                CookieManager.getInstance().removeAllCookies(null);
                CookieManager.getInstance().flush();
                web.loadUrl("file:///android_asset/setup.html");
            });
        }
    }

    private void openWeb(String base, String token) {
        ui.post(() -> {
            web.setWebViewClient(new Client());
            web.loadUrl(base + "/");
        });
        // Basic fallback for any surface the cookie does not cover.
        ui.post(() -> web.setHttpAuthUsernamePassword(ServerLink.host(base), null, "opencode", token));
    }

    private void emit(String kind, String message) {
        ui.post(() -> {
            try {
                JSONObject o = new JSONObject();
                o.put("kind", kind);
                o.put("message", message);
                String js = "window.ivyEvent && window.ivyEvent(" + JSONObject.quote(o.toString()) + ");";
                web.evaluateJavascript(js, null);
            } catch (Exception ignored) {
            }
        });
    }

    private final class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            String scheme = uri.getScheme() == null ? "" : uri.getScheme();
            if (scheme.equals("http") || scheme.equals("https")) return false;
            if (scheme.equals("file") && uri.toString().startsWith("file:///android_asset/")) return false;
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
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            if (url != null && url.startsWith("file://")) emit("state", "");
        }

        @Override
        public void onReceivedHttpError(WebView view, WebResourceRequest request, android.webkit.WebResourceResponse response) {
            if (request.isForMainFrame() && response.getStatusCode() == 401) {
                prefs.edit().remove(KEY_TOKEN).apply();
                CookieManager.getInstance().removeAllCookies(null);
                CookieManager.getInstance().flush();
                view.loadUrl("file:///android_asset/setup.html");
            }
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (!request.isForMainFrame()) return;
            String text = String.valueOf(error.getDescription());
            view.loadDataWithBaseURL("file:///android_asset/",
                    errorPage(ServerLink.label(prefs.getString(KEY_BASE, "")), text),
                    "text/html", "utf-8", null);
        }

        @Override
        public void onReceivedHttpAuthRequest(WebView view, android.webkit.HttpAuthHandler handler, String host, String realm) {
            String token = prefs.getString(KEY_TOKEN, "");
            if (token.isEmpty()) handler.cancel();
            else handler.proceed("opencode", token);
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
                + "<button onclick=\"location.href='file:///android_asset/setup.html?back=1'\">Settings</button></main>";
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
        if (url != null && url.startsWith("file://")) {
            finish();
            return;
        }
        if (web.canGoBack()) web.goBack();
        else web.loadUrl("file:///android_asset/setup.html?back=1");
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.removeJavascriptInterface("IvyNative");
            web.destroy();
        }
        super.onDestroy();
    }
}
