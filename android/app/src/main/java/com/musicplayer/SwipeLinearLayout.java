package com.musicplayer;

import android.content.Context;
import android.util.AttributeSet;
import android.view.MotionEvent;
import android.view.ViewConfiguration;
import android.widget.LinearLayout;

/**
 * Player page root: a vertical swipe anywhere on the page triggers previous / next track.
 * Taps, button clicks and horizontal drags (seek bar) are left to the child views; the swipe
 * is only consumed once vertical movement clearly dominates.
 */
public class SwipeLinearLayout extends LinearLayout {
    public interface OnSwipeListener {
        void onSwipeUp();

        void onSwipeDown();
    }

    private final int interceptSlop;
    private final int triggerDistance;
    private OnSwipeListener swipeListener;
    private float downX;
    private float downY;
    private boolean swiping;

    public SwipeLinearLayout(Context c) {
        this(c, null);
    }

    public SwipeLinearLayout(Context c, AttributeSet a) {
        super(c, a);
        float density = c.getResources().getDisplayMetrics().density;
        interceptSlop = ViewConfiguration.get(c).getScaledTouchSlop() * 2;
        triggerDistance = Math.round(48f * density);
    }

    public void setOnSwipeListener(OnSwipeListener l) {
        swipeListener = l;
    }

    @Override
    public boolean onInterceptTouchEvent(MotionEvent e) {
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                downX = e.getX();
                downY = e.getY();
                swiping = false;
                break;
            case MotionEvent.ACTION_MOVE: {
                float dx = Math.abs(e.getX() - downX);
                float dy = Math.abs(e.getY() - downY);
                if (dy > interceptSlop && dy > dx * 1.5f) {
                    swiping = true;
                    return true;
                }
                break;
            }
            default:
                break;
        }
        return super.onInterceptTouchEvent(e);
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                // No child consumed the DOWN: track the gesture ourselves.
                downX = e.getX();
                downY = e.getY();
                swiping = true;
                return true;
            case MotionEvent.ACTION_UP: {
                float dx = e.getX() - downX;
                float dy = e.getY() - downY;
                boolean wasSwipe = swiping;
                swiping = false;
                if (wasSwipe && Math.abs(dy) >= triggerDistance
                        && Math.abs(dy) > Math.abs(dx) * 1.2f && swipeListener != null) {
                    if (dy < 0) {
                        swipeListener.onSwipeUp();
                    } else {
                        swipeListener.onSwipeDown();
                    }
                }
                return true;
            }
            case MotionEvent.ACTION_CANCEL:
                swiping = false;
                return true;
            default:
                return true;
        }
    }
}
