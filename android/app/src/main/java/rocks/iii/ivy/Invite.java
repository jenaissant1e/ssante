package rocks.iii.ivy;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * A pairing payload from the desktop dialog. The QR and the copy button carry
 * {"code","urls","name"?}; older links carry /auth/connect/<code>; a bare code
 * is accepted when the server field supplies the address.
 */
final class Invite {

    private static final String CONNECT = "/auth/connect/";
    private static final Pattern CODE = Pattern.compile("\"code\"\\s*:\\s*\"([A-Za-z0-9_-]+)\"");
    private static final Pattern URLS = Pattern.compile("\"urls\"\\s*:\\s*\\[(.*?)\\]", Pattern.DOTALL);
    private static final Pattern STRING = Pattern.compile("\"([^\"]*)\"");
    private static final Pattern VALID = Pattern.compile("^[A-Za-z0-9_-]{8,}$");

    final String code;
    final List<String> urls;

    private Invite(String code, List<String> urls) {
        this.code = code;
        this.urls = urls;
    }

    static boolean validCode(String code) {
        return code != null && VALID.matcher(code).matches();
    }

    static Invite parse(String raw) {
        if (raw == null) return null;
        String text = raw.trim();
        if (text.isEmpty()) return null;

        if (text.charAt(0) == '{') {
            Matcher codeMatch = CODE.matcher(text);
            if (!codeMatch.find()) return null;
            String code = codeMatch.group(1);
            if (!validCode(code)) return null;
            List<String> urls = new ArrayList<>();
            Matcher urlsMatch = URLS.matcher(text);
            if (urlsMatch.find()) {
                Matcher string = STRING.matcher(urlsMatch.group(1));
                while (string.find()) {
                    String url = string.group(1);
                    if (url.startsWith("http://") || url.startsWith("https://")) urls.add(url);
                }
            }
            return new Invite(code, urls);
        }

        int at = text.indexOf(CONNECT);
        if (at >= 0) {
            String code = text.substring(at + CONNECT.length());
            int cut = code.indexOf('?');
            if (cut < 0) cut = code.indexOf('#');
            if (cut >= 0) code = code.substring(0, cut);
            if (!validCode(code)) return null;
            List<String> urls = new ArrayList<>();
            String prefix = text.substring(0, at);
            if (!prefix.isEmpty()) urls.add(prefix);
            return new Invite(code, urls);
        }

        if (validCode(text)) return new Invite(text, Collections.<String>emptyList());
        return null;
    }
}
