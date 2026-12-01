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
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

/** Server pairing and session handling for the mobile shell. */
final class ServerLink {

    static final class Pairing {
        final String base;
        final String token;
        final String error;
        /** The server answered 401: the code is spent, so no other address is worth trying. */
        final boolean spent;

        private Pairing(String base, String token, String error, boolean spent) {
            this.base = base;
            this.token = token;
            this.error = error;
            this.spent = spent;
        }

        static Pairing ok(String base, String token) {
            return new Pairing(base, token, null, false);
        }

        static Pairing fail(String base, String message) {
            return new Pairing(base, null, message, false);
        }

        static Pairing spent(String base) {
            return new Pairing(base, null, "That pairing code is expired or already used. Open Pair a device again.", true);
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

    /** Normalized, de-duplicated, order preserved. */
    static List<String> targets(List<String> raw) {
        List<String> out = new ArrayList<>();
        if (raw == null) return out;
        for (String value : raw) {
            String base = normalize(value);
            if (base != null && !out.contains(base)) out.add(base);
        }
        return out;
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

    /**
     * Redeems a pairing code against every address the link carried. The code is
     * single use, so the first success wins and the rest are abandoned; an
     * address that cannot be reached does not stop the next one.
     */
    static Pairing connect(List<String> raw, String mode, String secret) {
        List<String> bases = targets(raw);
        if (bases.isEmpty()) return Pairing.fail(null, "That is not a valid server address.");

        if ("password".equals(mode)) return withPassword(bases, secret);

        String code = secret == null ? "" : secret.trim();
        if (!Invite.validCode(code)) return Pairing.fail(null, "That pairing code does not look right. Scan the QR again.");
        if (bases.size() == 1) return redeem(bases.get(0), code);

        ExecutorService pool = Executors.newFixedThreadPool(Math.min(bases.size(), 4), runnable -> {
            Thread thread = new Thread(runnable, "ivy-redeem");
            thread.setDaemon(true);
            return thread;
        });
        CompletionService<Pairing> done = new ExecutorCompletionService<>(pool);
        List<Future<Pairing>> pending = new ArrayList<>();
        for (String base : bases) pending.add(done.submit(() -> redeem(base, code)));

        Pairing success = null;
        List<Pairing> failures = new ArrayList<>();
        try {
            for (int i = 0; i < bases.size(); i++) {
                Future<Pairing> finished = done.poll(22, TimeUnit.SECONDS);
                if (finished == null) break;
                Pairing result = finished.get();
                if (result.token != null) {
                    success = result;
                    break;
                }
                failures.add(result);
            }
        } catch (Exception ignored) {
        } finally {
            pool.shutdownNow();
        }

        if (success != null) return success;
        for (Pairing failure : failures) if (failure.spent) return failure;
        if (!failures.isEmpty()) return failures.get(0);
        return Pairing.fail(bases.get(0), unreachable(bases.get(0)));
    }

    private static Pairing withPassword(List<String> bases, String secret) {
        String password = secret == null ? "" : secret;
        if (password.isEmpty()) return Pairing.fail(bases.get(0), "Enter the server password.");

        Pairing last = Pairing.fail(bases.get(0), "The server did not answer.");
        for (String base : bases) {
            HttpURLConnection post = null;
            String code = null;
            try {
                post = open(base + "/api/pair", "POST", password);
                post.setRequestProperty("Accept", "application/json");
                int status = post.getResponseCode();
                String body = read(post);
                if (status == 401 || status == 403) {
                    return Pairing.fail(base, "The server rejected that password.");
                }
                if (status >= 200 && status < 300) {
                    code = new JSONObject(body).optString("code", "");
                    if (code.isEmpty()) return Pairing.fail(base, "The server did not return a pairing code.");
                } else {
                    last = Pairing.fail(base, message(body, "Pairing failed (" + status + ")."));
                }
            } catch (Exception e) {
                last = Pairing.fail(base, unreachable(base));
            } finally {
                if (post != null) post.disconnect();
            }
            if (code != null) return redeem(base, code);
        }
        return last;
    }

    private static Pairing redeem(String base, String code) {
        HttpURLConnection get = null;
        try {
            get = open(base + "/auth/connect/" + Uri.encode(code), "GET", null);
            get.setRequestProperty("Accept", "application/json");
            int status = get.getResponseCode();
            String body = read(get);
            if (status == 401 || status == 403) return Pairing.spent(base);
            if (status < 200 || status >= 300) {
                return Pairing.fail(base, message(body, "Pairing failed (" + status + ")."));
            }
            String token = new JSONObject(body).optString("token", "");
            if (token.isEmpty()) return Pairing.fail(base, "The server did not return a session token.");
            return Pairing.ok(base, token);
        } catch (Exception e) {
            return Pairing.fail(base, unreachable(base));
        } finally {
            if (get != null) get.disconnect();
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
            CookieManager manager = CookieManager.getInstance();
            manager.setCookie(base + "/", value);
            manager.flush();
        } catch (Exception ignored) {
        }
    }

    private static HttpURLConnection open(String url, String method, String password) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(9000);
        c.setReadTimeout(20000);
        c.setInstanceFollowRedirects(false);
        c.setRequestProperty("User-Agent", "IVY-INF-Android/1.2");
        if (password != null) {
            String basic = Base64.encodeToString(("opencode:" + password).getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
            c.setRequestProperty("Authorization", "Basic " + basic);
        }
        if (method.equals("POST")) {
            c.setDoOutput(true);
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
        return "Could not reach " + label(base) + ". Check the connection, and that the desktop service is running.";
    }

    static List<String> single(String base) {
        return base == null ? Collections.<String>emptyList() : Collections.singletonList(base);
    }
}
