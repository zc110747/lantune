package com.musicplayer;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.text.TextPaint;
import android.text.TextUtils;
import android.util.AttributeSet;
import android.view.MotionEvent;
import android.view.View;

import java.util.ArrayList;
import java.util.List;

/**
 * Synced lyrics view: shows the active line highlighted in the center with neighbouring lines
 * fading out above/below, scrolling smoothly between line timestamps. Tap a line to seek.
 */
public class LyricsView extends View {
    public interface OnSeekListener {
        void onSeek(long timeMs);
    }

    private final List<Lyrics.Line> lines = new ArrayList<>();
    private final TextPaint paint = new TextPaint(Paint.ANTI_ALIAS_FLAG);
    private final int colorActive;
    private final int colorInactive;
    private boolean synced;
    private int current = -1;
    private float lineFrac;
    private long positionMs;
    private long lastPosition = -1;
    private OnSeekListener seekListener;
    private float downX;
    private float downY;
    private final float density;

    public LyricsView(Context c) {
        this(c, null);
    }

    public LyricsView(Context c, AttributeSet a) {
        super(c, a);
        density = c.getResources().getDisplayMetrics().density;
        colorActive = AppTheme.color(c, R.attr.appText);
        colorInactive = AppTheme.color(c, R.attr.appMuted);
        paint.setTextAlign(Paint.Align.CENTER);
        paint.setColor(colorInactive);
        paint.setTextSize(dp(13));
    }

    public void setOnSeekListener(OnSeekListener l) {
        seekListener = l;
    }

    public void setLyrics(Lyrics lyrics) {
        lines.clear();
        synced = false;
        current = -1;
        lineFrac = 0f;
        lastPosition = -1;
        if (lyrics != null && !lyrics.isEmpty()) {
            lines.addAll(lyrics.lines);
            synced = lyrics.synced;
            current = synced ? 0 : -1;
        }
        invalidate();
    }

    public void setPosition(long posMs) {
        if (lines.isEmpty()) {
            return;
        }
        positionMs = Math.max(0, posMs);
        if (positionMs == lastPosition) {
            return;
        }
        lastPosition = positionMs;
        if (synced) {
            int idx = indexAt(positionMs);
            if (idx != current) {
                current = idx;
            }
            lineFrac = fractionAt(idx, positionMs);
        }
        invalidate();
    }

    private int indexAt(long posMs) {
        int lo = 0;
        int hi = lines.size() - 1;
        int ans = 0;
        while (lo <= hi) {
            int mid = (lo + hi) >>> 1;
            if (lines.get(mid).timeMs <= posMs) {
                ans = mid;
                lo = mid + 1;
            } else {
                hi = mid - 1;
            }
        }
        return ans;
    }

    private float fractionAt(int idx, long posMs) {
        if (idx < 0 || idx + 1 >= lines.size()) {
            return 0f;
        }
        long t0 = lines.get(idx).timeMs;
        long t1 = lines.get(idx + 1).timeMs;
        if (t1 <= t0) {
            return 0f;
        }
        float f = (posMs - t0) / (float) (t1 - t0);
        if (f < 0f) {
            return 0f;
        }
        return Math.min(f, 1f);
    }

    private float dp(float v) {
        return v * density;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        int n = lines.size();
        if (n == 0) {
            return;
        }
        float w = getWidth();
        float h = getHeight();
        if (w <= 0 || h <= 0) {
            return;
        }
        float lineH = dp(32);
        float cy = h / 2f;
        int cur = current < 0 ? 0 : Math.min(current, n - 1);
        float frac = synced ? lineFrac : 0f;
        int span = Math.max(2, Math.round(h / 2f / lineH));
        // Symmetric side inset keeps lyrics centered on screen and clear of the offset column.
        float maxWidth = Math.max(dp(80), w - dp(96));

        for (int i = cur - span; i <= cur + span; i++) {
            if (i < 0 || i >= n) {
                continue;
            }
            float d = Math.abs(i - cur - frac);
            float scale = Math.max(0f, 1f - d / (span + 0.6f));
            if (i == cur) {
                scale = Math.max(scale, 0.85f);
            }
            float size = dp(13) + dp(5) * scale;
            paint.setTextSize(size);
            paint.setFakeBoldText(i == cur);
            paint.setColor(blend(colorInactive, colorActive, scale));
            CharSequence text = TextUtils.ellipsize(lines.get(i).text, paint, maxWidth,
                    TextUtils.TruncateAt.END);
            Paint.FontMetrics fm = paint.getFontMetrics();
            float baseline = cy + (i - cur - frac) * lineH - (fm.ascent + fm.descent) / 2f;
            canvas.drawText(text, 0, text.length(), w / 2f, baseline, paint);
        }
    }

    private static int blend(int from, int to, float t) {
        float k = Math.max(0f, Math.min(1f, t));
        int r = Math.round(Color.red(from) + (Color.red(to) - Color.red(from)) * k);
        int g = Math.round(Color.green(from) + (Color.green(to) - Color.green(from)) * k);
        int b = Math.round(Color.blue(from) + (Color.blue(to) - Color.blue(from)) * k);
        return Color.rgb(r, g, b);
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        if (lines.isEmpty()) {
            return false;
        }
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                downX = e.getX();
                downY = e.getY();
                return true;
            case MotionEvent.ACTION_UP:
                if (Math.abs(e.getX() - downX) < dp(12) && Math.abs(e.getY() - downY) < dp(12)) {
                    handleTap(e.getY());
                }
                return true;
            default:
                return super.onTouchEvent(e);
        }
    }

    private void handleTap(float y) {
        if (!synced || seekListener == null) {
            return;
        }
        int cur = current < 0 ? 0 : Math.min(current, lines.size() - 1);
        float lineH = dp(32);
        int idx = cur + Math.round((y - getHeight() / 2f) / lineH + lineFrac);
        if (idx >= 0 && idx < lines.size() && lines.get(idx).timeMs >= 0) {
            seekListener.onSeek(lines.get(idx).timeMs);
        }
    }
}
