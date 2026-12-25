package com.musicplayer;

import android.content.Context;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/**
 * Favorites ("我喜欢") and user playlists stored in filesDir/playlists.json.
 * Tracks are referenced by relative path under filesDir/music so the list survives
 * restarts; MusicLibrary migrates / removes entries when files are renamed, moved or deleted.
 */
public final class Playlists {
    private static final String TAG = "MusicPlayer";
    public static final String FAV_ID = "__fav__";
    public static final String FAV_NAME = "我喜欢";
    public static final String RECENT_ID = "__recent__";
    public static final String RECENT_NAME = "最近播放";
    public static final int RECENT_LIMIT = 20;
    private static final String FILE_NAME = "playlists.json";

    public static final class Info {
        public final String id;
        public final String name;
        public final int count;
        public final boolean favorite;
        public final boolean recent;

        public Info(String id, String name, int count, boolean favorite, boolean recent) {
            this.id = id;
            this.name = name;
            this.count = count;
            this.favorite = favorite;
            this.recent = recent;
        }
    }

    private Playlists() {
    }

    private static File file(Context ctx) {
        return new File(ctx.getFilesDir(), FILE_NAME);
    }

    private static synchronized JSONObject read(Context ctx) {
        File f = file(ctx);
        if (f.isFile()) {
            try (InputStream in = new FileInputStream(f)) {
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) {
                    bos.write(buf, 0, n);
                }
                return new JSONObject(new String(bos.toByteArray(), StandardCharsets.UTF_8));
            } catch (Exception e) {
                Log.w(TAG, "playlists unreadable: " + e.getMessage());
            }
        }
        JSONObject root = new JSONObject();
        try {
            root.put("favorites", new JSONArray());
            root.put("recent", new JSONArray());
            root.put("playlists", new JSONArray());
        } catch (Exception ignored) {
        }
        return root;
    }

    private static synchronized void write(Context ctx, JSONObject root) {
        File f = file(ctx);
        File tmp = new File(f.getParentFile(), FILE_NAME + ".tmp");
        try (FileOutputStream fos = new FileOutputStream(tmp)) {
            fos.write(root.toString().getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) {
            Log.w(TAG, "playlists write failed: " + e.getMessage());
            //noinspection ResultOfMethodCallIgnored
            tmp.delete();
            return;
        }
        if (f.exists()) {
            //noinspection ResultOfMethodCallIgnored
            f.delete();
        }
        if (!tmp.renameTo(f)) {
            Log.w(TAG, "playlists rename failed");
        }
    }

    private static List<String> strings(JSONArray arr) {
        List<String> out = new ArrayList<>();
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                String s = arr.optString(i, "");
                if (!s.isEmpty()) {
                    out.add(s);
                }
            }
        }
        return out;
    }

    private static JSONArray arrayOf(List<String> items) {
        JSONArray arr = new JSONArray();
        for (String s : items) {
            arr.put(s);
        }
        return arr;
    }

    private static JSONObject findPlaylist(JSONObject root, String id) {
        JSONArray arr = root.optJSONArray("playlists");
        if (arr == null) {
            return null;
        }
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o != null && id.equals(o.optString("id", ""))) {
                return o;
            }
        }
        return null;
    }

    private static List<String> relsOf(JSONObject root, String id) {
        if (FAV_ID.equals(id)) {
            return strings(root.optJSONArray("favorites"));
        }
        if (RECENT_ID.equals(id)) {
            return strings(root.optJSONArray("recent"));
        }
        JSONObject p = findPlaylist(root, id);
        return p != null ? strings(p.optJSONArray("tracks")) : new ArrayList<>();
    }

    // ------------------------------------------------------------------ queries

    /** Favorites, fixed "最近播放", then user playlists in creation order. */
    public static List<Info> listInfos(Context ctx) {
        JSONObject root = read(ctx);
        List<Info> out = new ArrayList<>();
        out.add(new Info(FAV_ID, FAV_NAME, strings(root.optJSONArray("favorites")).size(), true, false));
        out.add(new Info(RECENT_ID, RECENT_NAME, strings(root.optJSONArray("recent")).size(), false, true));
        JSONArray arr = root.optJSONArray("playlists");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o == null) {
                    continue;
                }
                String id = o.optString("id", "");
                if (id.isEmpty()) {
                    continue;
                }
                out.add(new Info(id, o.optString("name", "歌单"),
                        strings(o.optJSONArray("tracks")).size(), false, false));
            }
        }
        return out;
    }

    public static String nameOf(Context ctx, String id) {
        if (FAV_ID.equals(id)) {
            return FAV_NAME;
        }
        if (RECENT_ID.equals(id)) {
            return RECENT_NAME;
        }
        JSONObject p = findPlaylist(read(ctx), id);
        return p != null ? p.optString("name", "歌单") : "歌单";
    }

    /** Resolve playlist entries to tracks in playlist order; duplicates and missing files are skipped. */
    public static List<Track> loadTracks(Context ctx, String id) {
        List<String> rels = relsOf(read(ctx), id);
        List<Track> out = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (String rel : rels) {
            if (!seen.add(rel)) {
                continue;
            }
            Track t = MusicLibrary.readTrackAt(ctx, rel);
            if (t != null) {
                out.add(t);
            }
        }
        return out;
    }

    public static boolean isFavorite(Context ctx, Track t) {
        if (t == null || t.path == null) {
            return false;
        }
        String rel = MusicLibrary.relKey(ctx, new File(t.path));
        return strings(read(ctx).optJSONArray("favorites")).contains(rel);
    }

    // ------------------------------------------------------------------ mutations

    public static boolean toggleFavorite(Context ctx, Track t) {
        if (t == null || t.path == null) {
            return false;
        }
        String rel = MusicLibrary.relKey(ctx, new File(t.path));
        JSONObject root = read(ctx);
        List<String> favs = strings(root.optJSONArray("favorites"));
        boolean added;
        if (favs.contains(rel)) {
            favs.remove(rel);
            added = false;
        } else {
            favs.add(rel);
            added = true;
        }
        try {
            root.put("favorites", arrayOf(favs));
        } catch (Exception ignored) {
        }
        write(ctx, root);
        return added;
    }

    /** Returns null when the name is empty or already used by another playlist. */
    public static String create(Context ctx, String rawName) {
        String name = rawName == null ? "" : rawName.trim();
        if (name.isEmpty() || name.length() > 40) {
            return null;
        }
        JSONObject root = read(ctx);
        JSONArray arr = root.optJSONArray("playlists");
        if (arr == null) {
            arr = new JSONArray();
        }
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o != null && name.equals(o.optString("name", ""))) {
                return null;
            }
        }
        String id = "p" + System.currentTimeMillis();
        try {
            JSONObject o = new JSONObject();
            o.put("id", id);
            o.put("name", name);
            o.put("tracks", new JSONArray());
            arr.put(o);
            root.put("playlists", arr);
        } catch (Exception e) {
            return null;
        }
        write(ctx, root);
        return id;
    }

    /** Add tracks to a playlist (favorites or user playlist); duplicates are skipped. */
    public static int addToPlaylist(Context ctx, String id, List<Track> tracks) {
        if (tracks == null || tracks.isEmpty()) {
            return 0;
        }
        JSONObject root = read(ctx);
        if (RECENT_ID.equals(id)) {
            return 0; // "最近播放" is recorded automatically, never added by hand
        }
        List<String> rels = new ArrayList<>(new LinkedHashSet<>(relsOf(root, id)));
        if (!FAV_ID.equals(id) && findPlaylist(root, id) == null) {
            return 0;
        }
        int added = 0;
        for (Track t : tracks) {
            if (t == null || t.path == null) {
                continue;
            }
            String rel = MusicLibrary.relKey(ctx, new File(t.path));
            if (!rels.contains(rel)) {
                rels.add(rel);
                added++;
            }
        }
        if (added == 0) {
            return 0;
        }
        putRels(root, id, rels);
        write(ctx, root);
        return added;
    }

    private static void putRels(JSONObject root, String id, List<String> rels) {
        try {
            if (FAV_ID.equals(id)) {
                root.put("favorites", arrayOf(rels));
                return;
            }
            if (RECENT_ID.equals(id)) {
                root.put("recent", arrayOf(rels));
                return;
            }
            JSONObject p = findPlaylist(root, id);
            if (p != null) {
                p.put("tracks", arrayOf(rels));
            }
        } catch (Exception ignored) {
        }
    }

    /**
     * Record a played track in the fixed "最近播放" list: newest first, deduped, capped at
     * RECENT_LIMIT links. Runs on a background thread (called by the playback service).
     */
    public static void recordRecent(Context ctx, Track t) {
        if (t == null || t.path == null) {
            return;
        }
        String rel = MusicLibrary.relKey(ctx, new File(t.path));
        if (rel.isEmpty()) {
            return;
        }
        JSONObject root = read(ctx);
        List<String> recent = strings(root.optJSONArray("recent"));
        recent.remove(rel);
        recent.add(0, rel);
        while (recent.size() > RECENT_LIMIT) {
            recent.remove(recent.size() - 1);
        }
        try {
            root.put("recent", arrayOf(recent));
        } catch (Exception ignored) {
        }
        write(ctx, root);
        Log.i(TAG, "recent saved: " + rel + " count=" + recent.size());
    }

    public static boolean removeFromPlaylist(Context ctx, String id, Track t) {
        if (t == null || t.path == null) {
            return false;
        }
        JSONObject root = read(ctx);
        String rel = MusicLibrary.relKey(ctx, new File(t.path));
        List<String> rels = relsOf(root, id);
        boolean removed = false;
        while (rels.remove(rel)) {
            removed = true;
        }
        if (!removed) {
            return false;
        }
        putRels(root, id, rels);
        write(ctx, root);
        return true;
    }

    public static boolean rename(Context ctx, String id, String rawName) {
        if (FAV_ID.equals(id) || RECENT_ID.equals(id)) {
            return false;
        }
        String name = rawName == null ? "" : rawName.trim();
        if (name.isEmpty() || name.length() > 40) {
            return false;
        }
        JSONObject root = read(ctx);
        JSONArray arr = root.optJSONArray("playlists");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o != null && !id.equals(o.optString("id", ""))
                        && name.equals(o.optString("name", ""))) {
                    return false;
                }
            }
        }
        JSONObject p = findPlaylist(root, id);
        if (p == null) {
            return false;
        }
        try {
            p.put("name", name);
        } catch (Exception e) {
            return false;
        }
        write(ctx, root);
        return true;
    }

    public static boolean delete(Context ctx, String id) {
        if (FAV_ID.equals(id) || RECENT_ID.equals(id)) {
            return false;
        }
        JSONObject root = read(ctx);
        JSONArray arr = root.optJSONArray("playlists");
        if (arr == null) {
            return false;
        }
        JSONArray next = new JSONArray();
        boolean removed = false;
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) {
                continue;
            }
            if (id.equals(o.optString("id", ""))) {
                removed = true;
            } else {
                next.put(o);
            }
        }
        if (!removed) {
            return false;
        }
        try {
            root.put("playlists", next);
        } catch (Exception ignored) {
        }
        write(ctx, root);
        return true;
    }

    public static void clearPlaylist(Context ctx, String id) {
        JSONObject root = read(ctx);
        putRels(root, id, new ArrayList<>());
        write(ctx, root);
    }

    // ------------------------------------------------------------- maintenance

    /** Remove a deleted track from favorites and every playlist. */
    public static void removeTrackEverywhere(Context ctx, Track t) {
        if (t == null || t.path == null) {
            return;
        }
        String rel = MusicLibrary.relKey(ctx, new File(t.path));
        JSONObject root = read(ctx);
        boolean changed = false;
        List<String> favs = strings(root.optJSONArray("favorites"));
        if (favs.remove(rel)) {
            try {
                root.put("favorites", arrayOf(favs));
            } catch (Exception ignored) {
            }
            changed = true;
        }
        List<String> recent = strings(root.optJSONArray("recent"));
        if (recent.remove(rel)) {
            try {
                root.put("recent", arrayOf(recent));
            } catch (Exception ignored) {
            }
            changed = true;
        }
        JSONArray arr = root.optJSONArray("playlists");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o == null) {
                    continue;
                }
                List<String> rels = strings(o.optJSONArray("tracks"));
                if (rels.remove(rel)) {
                    try {
                        o.put("tracks", arrayOf(rels));
                    } catch (Exception ignored) {
                    }
                    changed = true;
                }
            }
        }
        if (changed) {
            write(ctx, root);
        }
    }

    /** Follow a renamed / moved track. */
    public static void migrateTrack(Context ctx, String oldRel, String newRel) {
        if (oldRel == null || newRel == null || oldRel.equals(newRel)) {
            return;
        }
        JSONObject root = read(ctx);
        boolean changed = false;
        List<String> favs = strings(root.optJSONArray("favorites"));
        int idx = favs.indexOf(oldRel);
        if (idx >= 0) {
            favs.set(idx, newRel);
            try {
                root.put("favorites", arrayOf(favs));
            } catch (Exception ignored) {
            }
            changed = true;
        }
        List<String> recent = strings(root.optJSONArray("recent"));
        boolean recentHit = false;
        for (int j = 0; j < recent.size(); j++) {
            if (recent.get(j).equals(oldRel)) {
                recent.set(j, newRel);
                recentHit = true;
            }
        }
        if (recentHit) {
            try {
                root.put("recent", arrayOf(recent));
            } catch (Exception ignored) {
            }
            changed = true;
        }
        JSONArray arr = root.optJSONArray("playlists");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o == null) {
                    continue;
                }
                List<String> rels = strings(o.optJSONArray("tracks"));
                boolean hit = false;
                for (int j = 0; j < rels.size(); j++) {
                    if (rels.get(j).equals(oldRel)) {
                        rels.set(j, newRel);
                        hit = true;
                    }
                }
                if (hit) {
                    try {
                        o.put("tracks", arrayOf(rels));
                    } catch (Exception ignored) {
                    }
                    changed = true;
                }
            }
        }
        if (changed) {
            write(ctx, root);
        }
    }

    /** Follow a folder rename: rewrite every entry under oldPrefix (relative path, no trailing slash). */
    public static void migratePrefix(Context ctx, String oldPrefix, String newPrefix) {
        if (oldPrefix == null || newPrefix == null || oldPrefix.isEmpty()
                || oldPrefix.equals(newPrefix)) {
            return;
        }
        String from = oldPrefix + "/";
        JSONObject root = read(ctx);
        boolean changed = false;
        List<String> favs = strings(root.optJSONArray("favorites"));
        for (int i = 0; i < favs.size(); i++) {
            String r = favs.get(i);
            if (r.startsWith(from)) {
                favs.set(i, newPrefix + "/" + r.substring(from.length()));
                changed = true;
            }
        }
        if (changed) {
            try {
                root.put("favorites", arrayOf(favs));
            } catch (Exception ignored) {
            }
        }
        List<String> recent = strings(root.optJSONArray("recent"));
        boolean recentHit = false;
        for (int j = 0; j < recent.size(); j++) {
            String r = recent.get(j);
            if (r.startsWith(from)) {
                recent.set(j, newPrefix + "/" + r.substring(from.length()));
                recentHit = true;
            }
        }
        if (recentHit) {
            try {
                root.put("recent", arrayOf(recent));
            } catch (Exception ignored) {
            }
            changed = true;
        }
        JSONArray arr = root.optJSONArray("playlists");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o == null) {
                    continue;
                }
                List<String> rels = strings(o.optJSONArray("tracks"));
                boolean hit = false;
                for (int j = 0; j < rels.size(); j++) {
                    String r = rels.get(j);
                    if (r.startsWith(from)) {
                        rels.set(j, newPrefix + "/" + r.substring(from.length()));
                        hit = true;
                    }
                }
                if (hit) {
                    try {
                        o.put("tracks", arrayOf(rels));
                    } catch (Exception ignored) {
                    }
                    changed = true;
                }
            }
        }
        if (changed) {
            write(ctx, root);
        }
    }

    public static void clearAll(Context ctx) {
        File f = file(ctx);
        if (f.exists()) {
            //noinspection ResultOfMethodCallIgnored
            f.delete();
        }
    }
}
