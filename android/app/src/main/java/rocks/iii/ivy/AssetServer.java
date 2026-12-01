package rocks.iii.ivy;

import android.content.res.AssetManager;

import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;

/**
 * Serves the setup UI over http://127.0.0.1 so the WebView origin is a secure
 * context. getUserMedia is refused on opaque origins; localhost is trustworthy
 * by definition, so the QR camera behaves as it does in a browser tab.
 *
 * Loopback bind, fixed path list, nothing outside assets/web is reachable.
 */
final class AssetServer implements Closeable {

    private static final String ROOT = "";
    private static final String CRLF = "" + (char) 13 + (char) 10;

    private final AssetManager assets;
    private final ServerSocket socket;
    private final Thread thread;
    private volatile boolean running = true;

    AssetServer(AssetManager assets) throws IOException {
        this.assets = assets;
        this.socket = new ServerSocket(0, 8, InetAddress.getByName("127.0.0.1"));
        this.thread = new Thread(this::loop, "ivy-assets");
        this.thread.setDaemon(true);
        this.thread.start();
    }

    String home() {
        return "http://127.0.0.1:" + socket.getLocalPort() + "/";
    }

    boolean isHome(String url) {
        return url != null && url.startsWith(home());
    }

    @Override
    public void close() {
        running = false;
        try {
            socket.close();
        } catch (IOException ignored) {
        }
    }

    private void loop() {
        while (running) {
            try {
                final Socket client = socket.accept();
                Thread worker = new Thread(() -> {
                    try (Socket open = client) {
                        handle(open);
                    } catch (IOException ignored) {
                    }
                }, "ivy-asset");
                worker.setDaemon(true);
                worker.start();
            } catch (IOException e) {
                if (!running) return;
            }
        }
    }

    private void handle(Socket client) {
        try {
            client.setSoTimeout(4000);
            String request = readLine(client.getInputStream(), 2048);
            if (request == null) return;
            String[] parts = request.split(" ");
            if (parts.length < 2 || !"GET".equals(parts[0])) {
                respond(client, 405, "text/plain; charset=utf-8", "method not allowed".getBytes(StandardCharsets.UTF_8));
                return;
            }
            String path = parts[1];
            int cut = path.indexOf('?');
            if (cut >= 0) path = path.substring(0, cut);
            cut = path.indexOf('#');
            if (cut >= 0) path = path.substring(0, cut);

            String name;
            String type;
            switch (path) {
                case "/":
                case "/setup.html":
                    name = "setup.html";
                    type = "text/html; charset=utf-8";
                    break;
                case "/logo.png":
                case "/favicon.ico":
                    name = "logo.png";
                    type = "image/png";
                    break;
                case "/jsqr.min.js":
                    name = "jsqr.min.js";
                    type = "application/javascript; charset=utf-8";
                    break;
                default:
                    respond(client, 404, "text/plain; charset=utf-8", "not found".getBytes(StandardCharsets.UTF_8));
                    return;
            }
            byte[] body = read(assets.open(ROOT + name));
            respond(client, 200, type, body);
        } catch (Exception ignored) {
        }
    }

    private static void respond(Socket client, int status, String type, byte[] body) throws IOException {
        String reason = status == 200 ? "OK" : status == 404 ? "Not Found" : "Method Not Allowed";
        String head = "HTTP/1.1 " + status + " " + reason + CRLF
                + "Content-Type: " + type + CRLF
                + "Content-Length: " + body.length + CRLF
                + "Cache-Control: no-store" + CRLF
                + "Connection: close" + CRLF
                + "X-Content-Type-Options: nosniff" + CRLF
                + CRLF;
        OutputStream out = client.getOutputStream();
        out.write(head.getBytes(StandardCharsets.US_ASCII));
        out.write(body);
        out.flush();
    }

    private static String readLine(InputStream in, int limit) throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == (char) 10) break;
            if (buffer.size() < limit) buffer.write(c);
        }
        if (buffer.size() == 0) return null;
        String line = buffer.toString("UTF-8");
        if (line.endsWith("" + (char) 13)) line = line.substring(0, line.length() - 1);
        return line;
    }

    private static byte[] read(InputStream in) throws IOException {
        try (InputStream stream = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] chunk = new byte[8192];
            int n;
            while ((n = stream.read(chunk)) > 0) out.write(chunk, 0, n);
            return out.toByteArray();
        }
    }
}
