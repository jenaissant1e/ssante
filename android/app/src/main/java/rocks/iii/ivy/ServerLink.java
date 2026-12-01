package rocks.iii.ivy;

import android.net.Uri;
import android.util.Base64;
import android.webkit.CookieManager;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Server pairing and session handling for the mobile shell. */
final class ServerLink {

    static final class Pairing {
        final String token;
        final String error;

        Pairing(String token, String error) {
            this.token = token;
            this.error = error;
        }

        static Pairing fail(String message) {
            return new Pairing(null, message);
        }
    }

    private ServerLink() {
    }

    static String normalize(String raw) {
        if (raw == null) return null;
        String value = raw.trim();
        if (value.isEmpty()) return null;
        if (!value.contains("://")) value = "http://" + value;
        while (value.endsWith("/")) value = value.substring(0, value.length() - 1);
        try {
            URI uri = URI.create(value);
            String scheme = uri.getScheme();
            if (scheme == null) return null;
            if (!scheme.equals("http") && !scheme.equals("https")) return null;
            if (uri.getHost() == null || uri.getHost().isEmpty()) return null;
            if (uri.getQuery() != null || uri.getFragment() != null) return null;
            return value;
        } catch (Exception e) {
            return null;
        }
    }

    static final class Link {
        final String base;
        final String code;

        Link(String base, String code) {
            this.base = base;
            this.code = code;
        }
    }

    /** Accepts a full pairing link from `opencode pair`, or a bare code. */
    static Link link(String raw) {
        if (raw == null) return null;
        String value = raw.trim();
        int at = value.indexOf("/auth/connect/");
        if (at < 0) return null;
        String code = value.substring(at + "/auth/connect/".length());
        int cut = code.indexOf('?');
        if (cut >= 0) code = code.substring(0, cut);
        cut = code.indexOf('#');
        if (cut >= 0) code = code.substring(0, cut);
        code = code.trim();
        if (code.isEmpty()) return null;
        String prefix = value.substring(0, at);
        String base = prefix.isEmpty() ? null : normalize(prefix);
        return new Link(base, Uri.decode(code));
    }

    static String label(String base) {
        try {
            URI uri = URI.create(base);
            String host = uri.getHost();
            int port = uri.getPort();
            return port > 0 ? host + ":" + port : host;
        } catch (Exception e) {
            return base;
        }
    }

    static String host(String base) {
        try {
            return URI.create(base).getHost();
        } catch (Exception e) {
            return "";
        }
    }

    static Pairing connect(String base, String mode, String secret) {
        String code = secret;
        if (mode.equals("password")) {
            HttpURLConnection post = null;
            try {
                post = open(base + "/api/pair", "POST", secret);
                post.setRequestProperty("Accept", "application/json");
                post.setRequestProperty("Content-Length", "0");
                int status = post.getResponseCode();
                String body = read(post);
                if (status == 401) return Pairing.fail("The server rejected that password.");
                if (status < 200 || status >= 300) return Pairing.fail(message(body, "Pairing failed (" + status + ")."));
                code = new JSONObject(body).optString("code", "");
                if (code.isEmpty()) return Pairing.fail("The server did not return a pairing code.");
            } catch (Exception e) {
                return Pairing.fail(unreachable(base));
            } finally {
                if (post != null) post.disconnect();
            }
        }

        HttpURLConnection get = null;
        try {
            get = open(base + "/auth/connect/" + Uri.encode(code), "GET", null);
            get.setRequestProperty("Accept", "application/json");
            int status = get.getResponseCode();
            String body = read(get);
            if (status == 401) return Pairing.fail("That pairing code is expired or already used. Run the pairing command again.");
            if (status < 200 || status >= 300) return Pairing.fail(message(body, "Pairing failed (" + status + ")."));
            String token = new JSONObject(body).optString("token", "");
            if (token.isEmpty()) return Pairing.fail("The server did not return a session token.");
            return new Pairing(token, null);
        } catch (Exception e) {
            return Pairing.fail(unreachable(base));
        } finally {
            if (get != null) get.disconnect();
        }
    }

    static final class Info {
        final String error;
        final String version;
        final String hostname;

        Info(String error, String version, String hostname) {
            this.error = error;
            this.version = version;
            this.hostname = hostname;
        }

        static Info fail(String message) {
            return new Info(message, null, null);
        }
    }

    /** Session check plus the server identity shown on the saved-server card. */
    static Info info(String base, String token) {
        HttpURLConnection get = null;
        try {
            get = open(base + "/api/info", "GET", token);
            get.setRequestProperty("Accept", "application/json");
            int status = get.getResponseCode();
            String body = read(get);
            if (status == 401 || status == 403) return Info.fail("The session expired. Pair this device again.");
            if (status < 200 || status >= 300) return Info.fail("The server answered " + status + ".");
            JSONObject json = new JSONObject(body);
            return new Info(null, json.optString("version", ""), json.optString("hostname", ""));
        } catch (Exception e) {
            return Info.fail(unreachable(base));
        } finally {
            if (get != null) get.disconnect();
        }
    }

    static void applyCookie(String base, String token) {
        try {
            URI uri = URI.create(base);
            int port = uri.getPort();
            String name = port > 0 ? "opencode_session_" + port : "opencode_session";
            String value = name + "=" + token + "; Path=/; Max-Age=2592000; SameSite=Lax";
            String url = base + "/";
            CookieManager manager = CookieManager.getInstance();
            manager.setCookie(url, value);
            manager.flush();
        } catch (Exception ignored) {
        }
    }

    private static HttpURLConnection open(String url, String method, String password) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(15000);
        c.setReadTimeout(20000);
        c.setInstanceFollowRedirects(false);
        c.setRequestProperty("User-Agent", "IVY-INF-Android/1.0");
        if (password != null) {
            String basic = Base64.encodeToString(("opencode:" + password).getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            c.setRequestProperty("Authorization", "Basic " + basic);
        }
        if (method.equals("POST")) c.setDoOutput(true);
        if (c.getDoOutput()) {
            try (OutputStream out = c.getOutputStream()) {
                out.write(new byte[0]);
            }
        }
        return c;
    }

    private static String read(HttpURLConnection c) {
        try {
            InputStream in = c.getResponseCode() >= 400 ? c.getErrorStream() : c.getInputStream();
            if (in == null) return "";
            ByteArrayOutputStream buffer = new ByteArrayOutputStream();
            byte[] chunk = new byte[8192];
            int n;
            while ((n = in.read(chunk)) > 0) buffer.write(chunk, 0, n);
            in.close();
            return buffer.toString("UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    private static String message(String body, String fallback) {
        try {
            String text = new JSONObject(body).optString("message", "");
            return text.isEmpty() ? fallback : text;
        } catch (Exception e) {
            return fallback;
        }
    }

    private static String unreachable(String base) {
        return "Could not reach " + label(base) + ". Check the address, the Wi-Fi, and that the desktop service is running.";
    }
}
