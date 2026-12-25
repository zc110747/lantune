package com.musicplayer;

import android.content.Context;
import android.content.SharedPreferences;

/**
 * Remembers the last played track, its position and the browsed folder across app restarts.
 * Stored in the "playback_state" SharedPreferences file.
 */
public final class PlaybackStateStore {
    private static final String PREFS = "playback_state";
    private static final String KEY_PATH = "path";
    private static final String KEY_POS = "pos_ms";
    private static final String KEY_FOLDER = "folder";

    public static final class State {
        public String path;
        public int posMs;
        public String folder;
    }

    private PlaybackStateStore() {
    }

    private static SharedPreferences prefs(Context ctx) {
        return ctx.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /** Returns null when nothing was saved. */
    public static synchronized State load(Context ctx) {
        SharedPreferences p = prefs(ctx);
        String path = p.getString(KEY_PATH, null);
        if (path == null || path.isEmpty()) {
            return null;
        }
        State s = new State();
        s.path = path;
        s.posMs = p.getInt(KEY_POS, 0);
        s.folder = p.getString(KEY_FOLDER, "");
        return s;
    }

    /**
     * Save track + position. folder == null keeps the previously saved folder;
     * pass an explicit value (possibly "") when the user navigates folders.
     */
    public static synchronized void save(Context ctx, String path, int posMs, String folder) {
        SharedPreferences p = prefs(ctx);
        SharedPreferences.Editor ed = p.edit();
        if (path == null || path.isEmpty()) {
            ed.remove(KEY_PATH).remove(KEY_POS);
        } else {
            ed.putString(KEY_PATH, path).putInt(KEY_POS, Math.max(0, posMs));
        }
        if (folder != null) {
            ed.putString(KEY_FOLDER, folder);
        }
        ed.apply();
    }

    /** Remember the browsed folder without touching the saved track. */
    public static synchronized void saveFolder(Context ctx, String folder) {
        prefs(ctx).edit().putString(KEY_FOLDER, folder == null ? "" : folder).apply();
    }

    public static synchronized void clear(Context ctx) {
        prefs(ctx).edit().clear().apply();
    }
}
