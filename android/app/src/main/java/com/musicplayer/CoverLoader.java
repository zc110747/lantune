package com.musicplayer;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.MediaMetadataRetriever;

/**
 * Resolves cover art for a track: embedded artwork first, then the CoverStore cache
 * (covers fetched during link import).
 */
public final class CoverLoader {
    private static final int MAX_SIDE = 640;

    private CoverLoader() {
    }

    public static Bitmap load(Context ctx, Track t) {
        if (t == null) {
            return null;
        }
        Bitmap bmp = embedded(t.path);
        if (bmp != null) {
            return bmp;
        }
        return ctx != null ? CoverStore.load(ctx, t) : null;
    }

    /** Read embedded ID3 / FLAC / MP4 artwork, downsampled to a reasonable size. */
    public static Bitmap embedded(String path) {
        if (path == null) {
            return null;
        }
        MediaMetadataRetriever mmr = new MediaMetadataRetriever();
        try {
            mmr.setDataSource(path);
            byte[] art = mmr.getEmbeddedPicture();
            if (art == null || art.length == 0) {
                return null;
            }
            BitmapFactory.Options opt = new BitmapFactory.Options();
            opt.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(art, 0, art.length, opt);
            int sample = 1;
            int maxSide = Math.max(opt.outWidth, opt.outHeight);
            while (maxSide / sample > MAX_SIDE) {
                sample *= 2;
            }
            opt.inJustDecodeBounds = false;
            opt.inSampleSize = sample;
            return BitmapFactory.decodeByteArray(art, 0, art.length, opt);
        } catch (Exception e) {
            return null;
        } finally {
            try {
                mmr.release();
            } catch (Exception ignored) {
            }
        }
    }
}
