package com.musicplayer;

import android.animation.ObjectAnimator;
import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapShader;
import android.graphics.Canvas;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.Shader;
import android.util.AttributeSet;
import android.view.View;
import android.view.animation.LinearInterpolator;

/** Circular vinyl-style disc: album cover clipped to a circle, rotates while playing. */
public class DiscView extends View {
    private Bitmap cover;
    private BitmapShader shader;
    private float shaderRadius = -1f;
    private ObjectAnimator spin;

    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ring = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint note = new Paint(Paint.ANTI_ALIAS_FLAG);

    public DiscView(Context c) {
        super(c);
        init();
    }

    public DiscView(Context c, AttributeSet a) {
        super(c, a);
        init();
    }

    public DiscView(Context c, AttributeSet a, int s) {
        super(c, a, s);
        init();
    }

    private void init() {
        ring.setStyle(Paint.Style.STROKE);
        note.setColor(0xFF8B919C);
        note.setTextAlign(Paint.Align.CENTER);
        note.setFakeBoldText(true);
    }

    public void setCover(Bitmap bmp) {
        cover = bmp;
        shader = null;
        shaderRadius = -1f;
        invalidate();
    }

    public void setSpinning(boolean spinOn) {
        if (spinOn) {
            if (spin == null) {
                spin = ObjectAnimator.ofFloat(this, "rotation", 0f, 360f);
                spin.setDuration(18000L);
                spin.setRepeatCount(ValueAnimator.INFINITE);
                spin.setInterpolator(new LinearInterpolator());
            }
            if (!spin.isStarted()) {
                spin.start();
            } else if (spin.isPaused()) {
                spin.resume();
            }
        } else if (spin != null && spin.isStarted() && !spin.isPaused()) {
            spin.pause();
        }
    }

    /** Restart from angle 0 when the track changes. */
    public void resetSpin() {
        boolean running = spin != null && spin.isStarted() && !spin.isPaused();
        if (spin != null) {
            spin.cancel();
            spin = null;
        }
        setRotation(0f);
        if (running) {
            setSpinning(true);
        }
    }

    private float dp(float v) {
        return v * getResources().getDisplayMetrics().density;
    }

    @Override
    protected void onDraw(Canvas canvas) {
        float w = getWidth();
        float h = getHeight();
        if (w == 0 || h == 0) {
            return;
        }
        float cx = w / 2f;
        float cy = h / 2f;
        float r = Math.min(w, h) / 2f - dp(3);

        // vinyl plate
        fill.setShader(null);
        fill.setStyle(Paint.Style.FILL);
        fill.setColor(0xFF17191E);
        canvas.drawCircle(cx, cy, r, fill);

        // grooves
        ring.setColor(0xFF262A32);
        ring.setStrokeWidth(dp(1));
        for (int i = 0; i < 4; i++) {
            canvas.drawCircle(cx, cy, r - dp(5) - i * dp(10), ring);
        }

        float cr = r * 0.60f;
        if (cover != null && !cover.isRecycled()) {
            if (shader == null || shaderRadius != cr) {
                shader = buildShader(cover, cr, cx - cr, cy - cr);
                shaderRadius = cr;
            }
            if (shader != null) {
                fill.setShader(shader);
                canvas.drawCircle(cx, cy, cr, fill);
                fill.setShader(null);
            }
        } else {
            fill.setColor(0xFF232730);
            canvas.drawCircle(cx, cy, cr, fill);
            note.setTextSize(cr * 0.80f);
            canvas.drawText("\u266A", cx, cy + cr * 0.28f, note);
        }

        // ring around the cover + center hole
        ring.setColor(0xFF0E0F12);
        ring.setStrokeWidth(dp(4));
        canvas.drawCircle(cx, cy, cr, ring);
        fill.setColor(0xFF0E0F12);
        canvas.drawCircle(cx, cy, dp(5), fill);
    }

    private BitmapShader buildShader(Bitmap src, float radius, float left, float top) {
        int size = Math.max(8, Math.round(radius * 2));
        int side = Math.min(src.getWidth(), src.getHeight());
        Bitmap square = Bitmap.createBitmap(src, (src.getWidth() - side) / 2, (src.getHeight() - side) / 2, side, side);
        Bitmap scaled = Bitmap.createScaledBitmap(square, size, size, true);
        if (scaled != square) {
            square.recycle();
        }
        BitmapShader s = new BitmapShader(scaled, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP);
        Matrix m = new Matrix();
        m.setTranslate(left, top);
        s.setLocalMatrix(m);
        return s;
    }
}
