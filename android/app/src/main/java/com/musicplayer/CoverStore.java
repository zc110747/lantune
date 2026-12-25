package com.musicplayer;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.util.Log;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Locale;

/**
 * Cover art cache for tracks without embedded artwork (e.g. Bilibili link imports).
 * Files live in filesDir/covers/&lt;sha1(relative audio path)&gt; and follow the audio file
 * through rename / move / delete via MusicLibrary hooks.
 */
public final class CoverStore {
    private static final String TAG = "MusicPlayer";
    private static final int MAX_SIDE = 640;

    private CoverStore() {
    }

    private static File coversDir(Context ctx) {
        return new File(ctx.getFilesDir(), "covers");
    }

    private static File fileForRel(Context ctx, String rel) {
        return new File(coversDir(ctx), sha1(rel));
    }

    private static File fileFor(Context ctx, File audio) {
        return fileForRel(ctx, MusicLibrary.relKey(ctx, audio));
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

    /** Store downloaded cover bytes for an audio file (overwrites any previous cover). */
    public static void save(Context ctx, File audio, byte[] data) {
        if (audio == null || data == null || data.length < 128) {
            return;
        }
        File dir = coversDir(ctx);
        if (!dir.exists() && !dir.mkdirs()) {
            return;
        }
        File target = fileFor(ctx, audio);
        File tmp = new File(dir, target.getName() + ".tmp");
        try (FileOutputStream fos = new FileOutputStream(tmp)) {
            fos.write(data);
        } catch (Exception e) {
            Log.w(TAG, "cover write failed: " + e.getMessage());
            //noinspection ResultOfMethodCallIgnored
            tmp.delete();
            return;
        }
        if (target.exists()) {
            //noinspection ResultOfMethodCallIgnored
            target.delete();
        }
        if (!tmp.renameTo(target)) {
            Log.w(TAG, "cover rename failed: " + target.getName());
            //noinspection ResultOfMethodCallIgnored
            tmp.delete();
        }
    }

    /** Decode the cached cover for a track; null when none is cached or decoding fails. */
    public static Bitmap load(Context ctx, Track track) {
        if (track == null || track.path == null) {
            return null;
        }
        File f = fileFor(ctx, new File(track.path));
        if (!f.isFile() || f.length() <= 0) {
            return null;
        }
        try {
            BitmapFactory.Options opt = new BitmapFactory.Options();
            opt.inJustDecodeBounds = true;
            BitmapFactory.decodeFile(f.getAbsolutePath(), opt);
            int sample = 1;
            int maxSide = Math.max(opt.outWidth, opt.outHeight);
            while (maxSide / sample > MAX_SIDE) {
                sample *= 2;
            }
            opt.inJustDecodeBounds = false;
            opt.inSampleSize = sample;
            return BitmapFactory.decodeFile(f.getAbsolutePath(), opt);
        } catch (Exception e) {
            return null;
        }
    }

    public static void removeCache(Context ctx, File audio) {
        if (audio == null) {
            return;
        }
        File f = fileFor(ctx, audio);
        if (f.exists()) {
            //noinspection ResultOfMethodCallIgnored
            f.delete();
        }
    }

    /** Keep the cached cover attached after the audio file was renamed or moved. */
    public static void migrateCache(Context ctx, File oldAudio, File newAudio) {
        if (oldAudio == null || newAudio == null) {
            return;
        }
        File oldFile = fileFor(ctx, oldAudio);
        File newFile = fileFor(ctx, newAudio);
        if (oldFile.getAbsolutePath().equals(newFile.getAbsolutePath()) || !oldFile.isFile()) {
            return;
        }
        if (newFile.exists()) {
            //noinspection ResultOfMethodCallIgnored
            newFile.delete();
        }
        if (!oldFile.renameTo(newFile)) {
            Log.w(TAG, "cover migrate failed: " + oldFile.getName());
        }
    }

    public static void clearAll(Context ctx) {
        File dir = coversDir(ctx);
        File[] files = dir.listFiles();
        if (files != null) {
            for (File f : files) {
                //noinspection ResultOfMethodCallIgnored
                f.delete();
            }
        }
        //noinspection ResultOfMethodCallIgnored
        dir.delete();
    }
}
