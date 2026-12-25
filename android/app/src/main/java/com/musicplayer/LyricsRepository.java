package com.musicplayer;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Online lyrics lookup (Netease Cloud Music search + LRC API) with local cache.
 * Cache lives in filesDir/lyrics/<sha1(relative audio path)>.json and holds the selected
 * candidate plus the other search candidates (备选). Deleting / renaming / moving a track
 * removes or migrates its cache file via MusicLibrary.
 */
public final class LyricsRepository {
    private static final String TAG = "MusicPlayer";
    private static final String UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            + "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36";
    private static final String REFERER = "https://music.163.com/";
    private static final String SEARCH_URL = "https://music.163.com/api/search/get/web?s=";
    private static final String LYRIC_URL = "https://music.163.com/api/song/lyric?id=";
    private static final int MAX_CANDIDATES = 8;
    private static final int MAX_LYRIC_TRIES = 5;
    private static final int MIN_SCORE = 40;

    public static final class Candidate {
        public long id;
        public String name = "";
        public String artist = "";
        public String album = "";
        public long durationMs;
        public String lrc = "";
    }

    public static final class Cached {
        public int selected;
        public long offsetMs;
        public List<Candidate> candidates = new ArrayList<>();
    }

    private LyricsRepository() {
    }

    // ------------------------------------------------------------------ online

    /** True only when an active network reports internet capability; offline means "do not search". */
    public static boolean isOnline(Context ctx) {
        try {
            ConnectivityManager cm = (ConnectivityManager) ctx.getApplicationContext()
                    .getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) {
                return false;
            }
            Network n = cm.getActiveNetwork();
            if (n == null) {
                return false;
            }
            NetworkCapabilities caps = cm.getNetworkCapabilities(n);
            return caps != null && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
        } catch (Exception e) {
            return false;
        }
    }

    // ------------------------------------------------------------------ search

    /**
     * Search by track name, auto-pick the best matching candidate and cache the result.
     * Runs synchronously on a worker thread; returns null when offline / not found / timed out.
     */
    public static Cached searchAndCache(Context ctx, Track track, long timeoutMs, AtomicBoolean cancel) {
        if (track == null || track.path == null) {
            return null;
        }
        if (!isOnline(ctx)) {
            Log.i(TAG, "lyrics skip: offline, track=" + track.title);
            return null;
        }
        long start = SystemClock.elapsedRealtime();
        long deadline = start + timeoutMs;
        String song = track.songTitle != null ? track.songTitle.trim() : "";
        String artist = track.artist != null ? track.artist.trim() : "";
        if (artist.equals("未知歌手")) {
            artist = "";
        }
        if (song.isEmpty()) {
            TitleParser.Meta meta = TitleParser.parse(track.title);
            song = meta.title.trim();
            if (artist.isEmpty()) {
                artist = meta.artist.trim();
            }
        }
        if (song.isEmpty()) {
            song = track.title != null ? track.title.trim() : "";
        }
        if (song.isEmpty()) {
            return null;
        }
        String q1 = artist.isEmpty() ? song : song + " " + artist;
        String q2 = (!artist.isEmpty() && !q1.equals(song)) ? song : null;

        Log.i(TAG, "lyrics search: query=[" + q1 + "] timeout=" + timeoutMs + "ms track=" + track.title);
        List<Candidate> pool = new ArrayList<>();
        pool.addAll(searchNetease(q1, deadline, cancel));
        List<Candidate> ranked = rank(pool, song, artist, track.durationMs);
        if (ranked.isEmpty() && q2 != null && remaining(deadline) >= 1500 && !isCancelled(cancel)) {
            pool.addAll(searchNetease(q2, deadline, cancel));
            ranked = rank(pool, song, artist, track.durationMs);
        }
        if (ranked.isEmpty()) {
            Log.i(TAG, "lyrics not found: no matching candidate for [" + q1 + "] elapsed="
                    + (SystemClock.elapsedRealtime() - start) + "ms");
            return null;
        }
        Log.i(TAG, "lyrics candidates=" + ranked.size() + " top=[" + ranked.get(0).name + " - "
                + ranked.get(0).artist + "] elapsed=" + (SystemClock.elapsedRealtime() - start) + "ms");

        int selected = -1;
        int plainFallback = -1;
        int tries = 0;
        for (int i = 0; i < ranked.size() && tries < MAX_LYRIC_TRIES; i++) {
            if (isCancelled(cancel) || remaining(deadline) < 500) {
                break;
            }
            Candidate c = ranked.get(i);
            tries++;
            String lrc = fetchLyric(c.id, deadline, cancel);
            if (lrc == null) {
                continue;
            }
            c.lrc = lrc;
            Lyrics parsed = Lyrics.parse(lrc);
            if (parsed.isEmpty()) {
                continue;
            }
            if (parsed.synced) {
                selected = i;
                break;
            }
            if (plainFallback < 0) {
                plainFallback = i;
            }
        }
        if (selected < 0) {
            selected = plainFallback;
        }
        if (selected < 0) {
            Log.i(TAG, "lyrics not found: no usable lyric, elapsed="
                    + (SystemClock.elapsedRealtime() - start) + "ms");
            return null;
        }
        Cached cached = new Cached();
        cached.candidates = ranked;
        cached.selected = selected;
        if (!saveCache(ctx, track, cached)) {
            Log.w(TAG, "lyrics cache save failed: " + track.path);
        }
        Log.i(TAG, "lyrics found: selected=" + selected + " [" + ranked.get(selected).name + " - "
                + ranked.get(selected).artist + "] lines=" + Lyrics.parse(ranked.get(selected).lrc).lines.size()
                + " elapsed=" + (SystemClock.elapsedRealtime() - start) + "ms");
        return cached;
    }

    /** Switch to another candidate (备选), fetching its lyric on demand if not cached yet. */
    public static Cached selectCandidate(Context ctx, Track track, Cached cached, int index,
                                         long timeoutMs, AtomicBoolean cancel) {
        if (cached == null || index < 0 || index >= cached.candidates.size()) {
            return null;
        }
        Candidate c = cached.candidates.get(index);
        if (c.lrc == null || c.lrc.trim().isEmpty()) {
            if (!isOnline(ctx)) {
                Log.i(TAG, "lyrics switch skipped: offline");
                return null;
            }
            long deadline = SystemClock.elapsedRealtime() + timeoutMs;
            String lrc = fetchLyric(c.id, deadline, cancel);
            if (lrc == null || lrc.trim().isEmpty()) {
                return null;
            }
            Lyrics parsed = Lyrics.parse(lrc);
            if (parsed.isEmpty()) {
                return null;
            }
            c.lrc = lrc;
        }
        cached.selected = index;
        saveCache(ctx, track, cached);
        Log.i(TAG, "lyrics switched: selected=" + index + " [" + c.name + " - " + c.artist + "]");
        return cached;
    }

    private static List<Candidate> searchNetease(String query, long deadline, AtomicBoolean cancel) {
        List<Candidate> out = new ArrayList<>();
        try {
            String url = SEARCH_URL + URLEncoder.encode(query, "UTF-8") + "&type=1&limit=12&offset=0";
            String body = httpGet(url, deadline, cancel);
            if (body == null) {
                return out;
            }
            JSONObject root = new JSONObject(body);
            if (root.optInt("code", -1) != 200) {
                Log.w(TAG, "lyrics search api code=" + root.optInt("code", -1));
                return out;
            }
            JSONObject result = root.optJSONObject("result");
            JSONArray songs = result != null ? result.optJSONArray("songs") : null;
            if (songs == null) {
                return out;
            }
            for (int i = 0; i < songs.length(); i++) {
                JSONObject s = songs.optJSONObject(i);
                if (s == null) {
                    continue;
                }
                long id = s.optLong("id", 0);
                String name = s.optString("name", "").trim();
                if (id <= 0 || name.isEmpty()) {
                    continue;
                }
                Candidate c = new Candidate();
                c.id = id;
                c.name = name;
                c.durationMs = s.optLong("duration", 0);
                JSONArray artists = s.optJSONArray("artists");
                StringBuilder sb = new StringBuilder();
                if (artists != null) {
                    for (int j = 0; j < artists.length(); j++) {
                        JSONObject a = artists.optJSONObject(j);
                        String an = a != null ? a.optString("name", "").trim() : "";
                        if (!an.isEmpty()) {
                            if (sb.length() > 0) {
                                sb.append(" / ");
                            }
                            sb.append(an);
                        }
                    }
                }
                c.artist = sb.toString();
                JSONObject album = s.optJSONObject("album");
                c.album = album != null ? album.optString("name", "") : "";
                out.add(c);
            }
        } catch (Exception e) {
            Log.w(TAG, "lyrics search failed: " + e.getMessage());
        }
        return out;
    }

    private static String fetchLyric(long songId, long deadline, AtomicBoolean cancel) {
        String body = httpGet(LYRIC_URL + songId + "&lv=1&kv=1&tv=-1", deadline, cancel);
        if (body == null) {
            return null;
        }
        try {
            JSONObject root = new JSONObject(body);
            if (root.optInt("code", -1) != 200) {
                return null;
            }
            JSONObject lrc = root.optJSONObject("lrc");
            String text = lrc != null ? lrc.optString("lyric", "") : "";
            return text != null ? text : "";
        } catch (JSONException e) {
            return null;
        }
    }

    private static List<Candidate> rank(List<Candidate> pool, String song, String artist, long trackDurationMs) {
        Map<Long, Candidate> unique = new LinkedHashMap<>();
        for (Candidate c : pool) {
            if (!unique.containsKey(c.id)) {
                unique.put(c.id, c);
            }
        }
        List<Candidate> scored = new ArrayList<>();
        for (Candidate c : unique.values()) {
            if (score(c, song, artist, trackDurationMs) >= MIN_SCORE) {
                scored.add(c);
            }
        }
        Collections.sort(scored, new Comparator<Candidate>() {
            @Override
            public int compare(Candidate a, Candidate b) {
                return Integer.compare(score(b, song, artist, trackDurationMs),
                        score(a, song, artist, trackDurationMs));
            }
        });
        if (scored.size() > MAX_CANDIDATES) {
            return new ArrayList<>(scored.subList(0, MAX_CANDIDATES));
        }
        return scored;
    }

    private static int score(Candidate c, String song, String artist, long trackDurationMs) {
        int score = 0;
        String cn = norm(c.name);
        String sn = norm(song);
        if (!sn.isEmpty() && !cn.isEmpty()) {
            if (cn.equals(sn)) {
                score += 100;
            } else if (cn.contains(sn) || sn.contains(cn)) {
                score += 60;
            } else {
                score -= 60;
            }
        }
        if (!artist.isEmpty()) {
            String ca = norm(c.artist);
            String ar = norm(artist);
            if (!ca.isEmpty() && (ca.contains(ar) || ar.contains(ca))) {
                score += 50;
            } else if (!ca.isEmpty()) {
                score -= 10;
            }
        }
        if (trackDurationMs > 0 && c.durationMs > 0) {
            long diff = Math.abs(trackDurationMs - c.durationMs);
            if (diff <= 2000) {
                score += 30;
            } else if (diff <= 5000) {
                score += 20;
            } else if (diff <= 10000) {
                score += 10;
            } else if (diff > 30000) {
                score -= 20;
            }
        }
        return score;
    }

    private static String norm(String s) {
        if (s == null) {
            return "";
        }
        String v = s.toLowerCase(Locale.ROOT);
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < v.length(); i++) {
            char ch = v.charAt(i);
            if (Character.isLetterOrDigit(ch)) {
                sb.append(ch);
            }
        }
        return sb.toString();
    }

    // ------------------------------------------------------------------ http

    private static String httpGet(String url, long deadline, AtomicBoolean cancel) {
        long remaining = remaining(deadline);
        if (remaining < 500 || isCancelled(cancel)) {
            return null;
        }
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(url).openConnection();
            c.setConnectTimeout((int) Math.min(remaining, 3000));
            c.setReadTimeout((int) Math.min(remaining, 4000));
            c.setInstanceFollowRedirects(true);
            c.setRequestProperty("User-Agent", UA);
            c.setRequestProperty("Referer", REFERER);
            c.setRequestProperty("Accept", "application/json, text/plain, */*");
            int code = c.getResponseCode();
            if (code != 200) {
                Log.w(TAG, "lyrics http code=" + code + " url=" + url);
                return null;
            }
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                    if (isCancelled(cancel)) {
                        return null;
                    }
                }
                return new String(out.toByteArray(), StandardCharsets.UTF_8);
            }
        } catch (Exception e) {
            Log.w(TAG, "lyrics http failed: " + e.getClass().getSimpleName() + " " + e.getMessage());
            return null;
        } finally {
            if (c != null) {
                c.disconnect();
            }
        }
    }

    private static long remaining(long deadline) {
        return deadline - SystemClock.elapsedRealtime();
    }

    private static boolean isCancelled(AtomicBoolean cancel) {
        return cancel != null && cancel.get();
    }

    // ----------------------------------------------------------------- cache

    private static File lyricsDir(Context ctx) {
        return new File(ctx.getFilesDir(), "lyrics");
    }

    private static File cacheFile(Context ctx, File audio) {
        String rel = MusicLibrary.relKey(ctx, audio);
        return new File(lyricsDir(ctx), sha1(rel) + ".json");
    }

    private static String sha1(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-1");
            byte[] d = md.digest(s.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(d.length * 2);
            for (byte b : d) {
                sb.append(String.format(Locale.ROOT, "%02x", b & 0xFF));
            }
            return sb.toString();
        } catch (Exception e) {
            return Integer.toHexString(s.hashCode());
        }
    }

    /** Load cached lyrics for a track; returns null when nothing valid is cached. */
    public static Cached loadCache(Context ctx, Track track) {
        if (track == null || track.path == null) {
            return null;
        }
        File f = cacheFile(ctx, new File(track.path));
        if (!f.isFile()) {
            return null;
        }
        try {
            String body = readText(f);
            JSONObject root = new JSONObject(body);
            Cached cached = new Cached();
            cached.selected = root.optInt("selected", 0);
            cached.offsetMs = root.optLong("offsetMs", 0);
            JSONArray arr = root.optJSONArray("candidates");
            if (arr == null) {
                return null;
            }
            for (int i = 0; i < arr.length(); i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o == null) {
                    continue;
                }
                Candidate c = new Candidate();
                c.id = o.optLong("id", 0);
                c.name = o.optString("name", "");
                c.artist = o.optString("artist", "");
                c.album = o.optString("album", "");
                c.durationMs = o.optLong("durationMs", 0);
                c.lrc = o.optString("lrc", "");
                cached.candidates.add(c);
            }
            if (cached.candidates.isEmpty()
                    || cached.selected < 0 || cached.selected >= cached.candidates.size()) {
                return null;
            }
            String lrc = cached.candidates.get(cached.selected).lrc;
            if (lrc == null || lrc.trim().isEmpty() || Lyrics.parse(lrc).isEmpty()) {
                return null;
            }
            return cached;
        } catch (Exception e) {
            Log.w(TAG, "lyrics cache unreadable, dropping: " + f.getName());
            //noinspection ResultOfMethodCallIgnored
            f.delete();
            return null;
        }
    }

    private static boolean saveCache(Context ctx, Track track, Cached cached) {
        if (track == null || track.path == null || cached == null) {
            return false;
        }
        File dir = lyricsDir(ctx);
        if (!dir.exists() && !dir.mkdirs()) {
            return false;
        }
        File target = cacheFile(ctx, new File(track.path));
        File tmp = new File(dir, target.getName() + ".tmp");
        try {
            JSONObject root = new JSONObject();
            root.put("selected", cached.selected);
            root.put("offsetMs", cached.offsetMs);
            JSONArray arr = new JSONArray();
            for (Candidate c : cached.candidates) {
                JSONObject o = new JSONObject();
                o.put("id", c.id);
                o.put("name", c.name == null ? "" : c.name);
                o.put("artist", c.artist == null ? "" : c.artist);
                o.put("album", c.album == null ? "" : c.album);
                o.put("durationMs", c.durationMs);
                o.put("lrc", c.lrc == null ? "" : c.lrc);
                arr.put(o);
            }
            root.put("candidates", arr);
            try (FileOutputStream fos = new FileOutputStream(tmp)) {
                fos.write(root.toString().getBytes(StandardCharsets.UTF_8));
            }
            if (target.exists() && !target.delete()) {
                Log.w(TAG, "lyrics cache delete failed: " + target.getName());
            }
            if (!tmp.renameTo(target)) {
                Log.w(TAG, "lyrics cache rename failed: " + target.getName());
                //noinspection ResultOfMethodCallIgnored
                tmp.delete();
                return false;
            }
            return true;
        } catch (Exception e) {
            Log.w(TAG, "lyrics cache save failed: " + e.getMessage());
            //noinspection ResultOfMethodCallIgnored
            tmp.delete();
            return false;
        }
    }

    private static String readText(File f) throws IOException {
        try (InputStream in = new java.io.FileInputStream(f)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    /** Persist the manual lyric time offset (ms) of the cached lyrics for this track. */
    public static boolean saveOffset(Context ctx, Track track, Cached cached, long offsetMs) {
        if (track == null || cached == null || track.path == null) {
            return false;
        }
        cached.offsetMs = offsetMs;
        return saveCache(ctx, track, cached);
    }

    /** Delete cached lyrics for a deleted audio file. */
    public static void removeCache(Context ctx, File audio) {
        if (audio == null) {
            return;
        }
        File f = cacheFile(ctx, audio);
        if (f.exists() && !f.delete()) {
            Log.w(TAG, "lyrics cache delete failed: " + f.getName());
        }
    }

    /** Keep cached lyrics attached to a track after it was renamed or moved. */
    public static void migrateCache(Context ctx, File oldAudio, File newAudio) {
        if (oldAudio == null || newAudio == null) {
            return;
        }
        File oldFile = cacheFile(ctx, oldAudio);
        File newFile = cacheFile(ctx, newAudio);
        if (oldFile.getAbsolutePath().equals(newFile.getAbsolutePath()) || !oldFile.isFile()) {
            return;
        }
        if (newFile.exists() && !newFile.delete()) {
            Log.w(TAG, "lyrics cache delete failed: " + newFile.getName());
        }
        if (!oldFile.renameTo(newFile)) {
            Log.w(TAG, "lyrics cache migrate failed: " + oldFile.getName());
        }
    }

    /** Delete every cached lyric file (used when clearing the library). */
    public static void clearAll(Context ctx) {
        File dir = lyricsDir(ctx);
        File[] files = dir.listFiles();
        if (files != null) {
            for (File f : files) {
                if (f.isDirectory()) {
                    deleteTree(f);
                } else {
                    //noinspection ResultOfMethodCallIgnored
                    f.delete();
                }
            }
        }
        //noinspection ResultOfMethodCallIgnored
        dir.delete();
    }

    private static void deleteTree(File dir) {
        File[] files = dir.listFiles();
        if (files != null) {
            for (File f : files) {
                if (f.isDirectory()) {
                    deleteTree(f);
                } else {
                    //noinspection ResultOfMethodCallIgnored
                    f.delete();
                }
            }
        }
        //noinspection ResultOfMethodCallIgnored
        dir.delete();
    }
}
