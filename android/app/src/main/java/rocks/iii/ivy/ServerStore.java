package rocks.iii.ivy;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/** Saved servers, each with its own 30 day session token. */
final class ServerStore {

    private static final String KEY = "servers.v2";

    static final class Entry {
        String base = "";
        String token = "";
        String label = "";
        String version = "";
        String hostname = "";
    }

    static final class State {
        final List<Entry> items = new ArrayList<>();
        int current = -1;

        boolean hasCurrent() {
            return current >= 0 && current < items.size();
        }

        Entry active() {
            return hasCurrent() ? items.get(current) : null;
        }

        int indexOf(String base) {
            for (int i = 0; i < items.size(); i++) if (items.get(i).base.equals(base)) return i;
            return -1;
        }
    }

    private final SharedPreferences prefs;

    ServerStore(Context context) {
        prefs = context.getSharedPreferences("ivy", Context.MODE_PRIVATE);
    }

    synchronized State load() {
        State state = new State();
        String raw = prefs.getString(KEY, "");
        if (raw == null || raw.isEmpty()) return state;
        try {
            JSONObject root = new JSONObject(raw);
            state.current = root.optInt("current", -1);
            JSONArray items = root.optJSONArray("items");
            if (items != null) {
                for (int i = 0; i < items.length(); i++) {
                    JSONObject o = items.optJSONObject(i);
                    if (o == null) continue;
                    Entry e = new Entry();
                    e.base = o.optString("base", "");
                    e.token = o.optString("token", "");
                    e.label = o.optString("label", "");
                    e.version = o.optString("version", "");
                    e.hostname = o.optString("hostname", "");
                    if (!e.base.isEmpty()) state.items.add(e);
                }
            }
        } catch (Exception ignored) {
        }
        if (state.current >= state.items.size()) state.current = state.items.isEmpty() ? -1 : state.items.size() - 1;
        if (state.current < 0 && !state.items.isEmpty()) state.current = 0;
        return state;
    }

    synchronized void save(State state) {
        prefs.edit().putString(KEY, json(state).toString()).apply();
    }

    synchronized void saveEntry(Entry entry) {
        State state = load();
        int index = state.indexOf(entry.base);
        if (index >= 0) {
            Entry old = state.items.get(index);
            if (entry.token.isEmpty()) entry.token = old.token;
            state.items.set(index, entry);
        } else {
            state.items.add(entry);
            index = state.items.size() - 1;
        }
        state.current = index;
        save(state);
    }

    synchronized void setCurrent(int index) {
        State state = load();
        if (index < 0 || index >= state.items.size()) return;
        state.current = index;
        save(state);
    }

    synchronized void remove(int index) {
        State state = load();
        if (index < 0 || index >= state.items.size()) return;
        state.items.remove(index);
        if (state.items.isEmpty()) state.current = -1;
        else if (state.current >= state.items.size()) state.current = state.items.size() - 1;
        save(state);
    }

    synchronized String dropToken(String base) {
        State state = load();
        int index = state.indexOf(base);
        if (index < 0) return json(state).toString();
        state.items.get(index).token = "";
        save(state);
        return json(state).toString();
    }

    synchronized Entry active() {
        State state = load();
        return state.active();
    }

    synchronized void clear() {
        prefs.edit().remove(KEY).apply();
    }

    /** Safe projection for the WebView: never includes tokens. */
    synchronized String json() {
        return json(load()).toString();
    }

    synchronized String jsonAfterRemove(int index) {
        State state = load();
        if (index >= 0 && index < state.items.size()) {
            state.items.remove(index);
            if (state.items.isEmpty()) state.current = -1;
            else if (state.current >= state.items.size()) state.current = state.items.size() - 1;
            save(state);
        }
        return json(state).toString();
    }

    private static JSONObject json(State state) {
        JSONObject root = new JSONObject();
        JSONArray items = new JSONArray();
        try {
            root.put("current", state.current);
            for (Entry e : state.items) {
                JSONObject o = new JSONObject();
                o.put("base", e.base);
                o.put("label", e.label.isEmpty() ? ServerLink.label(e.base) : e.label);
                o.put("version", e.version);
                o.put("hostname", e.hostname);
                o.put("paired", !e.token.isEmpty());
                items.put(o);
            }
            root.put("items", items);
        } catch (Exception ignored) {
        }
        return root;
    }
}
