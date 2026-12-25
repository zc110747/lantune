package com.musicplayer;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.TypedValue;

/**
 * Light / dark theme preference and helpers. Stored in app_settings ("theme_mode"),
 * default light. Both themes define the app* color attributes used by layouts/drawables.
 */
public final class AppTheme {
    public static final String LIGHT = "light";
    public static final String DARK = "dark";
    private static final String PREFS = "app_settings";
    private static final String KEY = "theme_mode";

    private AppTheme() {
    }

    public static String getMode(Context ctx) {
        String v = prefs(ctx).getString(KEY, LIGHT);
        return DARK.equalsIgnoreCase(v) ? DARK : LIGHT;
    }

    public static void setMode(Context ctx, String mode) {
        prefs(ctx).edit().putString(KEY, DARK.equalsIgnoreCase(mode) ? DARK : LIGHT).apply();
    }

    public static boolean isDark(Context ctx) {
        return DARK.equals(getMode(ctx));
    }

    public static int themeRes(Context ctx) {
        return isDark(ctx) ? R.style.Theme_MusicPlayer_Dark : R.style.Theme_MusicPlayer_Light;
    }

    public static int dialogThemeRes(Context ctx) {
        return isDark(ctx) ? R.style.AppDialog_Dark : R.style.AppDialog_Light;
    }

    /** Resolve a theme color attribute (e.g. R.attr.appText) to an ARGB color int. */
    public static int color(Context ctx, int attr) {
        TypedValue tv = new TypedValue();
        if (ctx.getTheme().resolveAttribute(attr, tv, true)
                && tv.type >= TypedValue.TYPE_FIRST_COLOR_INT
                && tv.type <= TypedValue.TYPE_LAST_COLOR_INT) {
            return tv.data;
        }
        return 0xFF000000;
    }

    private static SharedPreferences prefs(Context ctx) {
        return ctx.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }
}
