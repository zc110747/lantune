package com.musicplayer;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.drawable.Icon;
import android.media.AudioManager;
import android.media.MediaMetadata;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Binder;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

/**
 * Foreground playback service: owns the PlayerEngine, exposes a MediaSession for lock screen
 * and headset controls, and keeps an ongoing notification with prev / play-pause / next.
 * The activity binds for UI callbacks and unbinds in onStop while playback keeps running.
 */
public class PlaybackService extends Service implements PlayerEngine.Listener {
    private static final String TAG = "MusicPlayer";
    private static final String CHANNEL_ID = "playback";
    private static final int NOTIF_ID = 1001;

    public static final String ACTION_TOGGLE = "com.musicplayer.action.TOGGLE";
    public static final String ACTION_PLAY = "com.musicplayer.action.PLAY";
    public static final String ACTION_PAUSE = "com.musicplayer.action.PAUSE";
    public static final String ACTION_NEXT = "com.musicplayer.action.NEXT";
    public static final String ACTION_PREV = "com.musicplayer.action.PREV";
    public static final String ACTION_STOP = "com.musicplayer.action.STOP";

    /** UI callbacks forwarded to the bound activity. */
    public interface UiListener {
        void onTrackChanged(int index);

        void onStateChanged();

        void onModeChanged();

        void onError(String message);
    }

    public class LocalBinder extends Binder {
        public PlaybackService getService() {
            return PlaybackService.this;
        }
    }

    private final LocalBinder binder = new LocalBinder();
    private final Handler main = new Handler(Looper.getMainLooper());
    private PlayerEngine engine;
    private MediaSession session;
    private UiListener ui;
    private Bitmap cover;
    private String coverPath;
    private boolean foreground = false;
    private boolean started = false;
    private int tickCount = 0;
    private String lastRecentPath;

    /** Pause when headphones are unplugged / audio is routed away from the speaker. */
    private final BroadcastReceiver noisyReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (intent != null && AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(intent.getAction())
                    && engine != null && engine.isPlaying()) {
                Log.i(TAG, "audio becoming noisy, pausing");
                engine.pause();
            }
        }
    };

    private final Runnable pausedSaver = new Runnable() {
        @Override
        public void run() {
            saveStateNow();
        }
    };

    private final Runnable ticker = new Runnable() {
        @Override
        public void run() {
            Track t = engine != null ? engine.getTrack() : null;
            if (t == null) {
                return;
            }
            tickCount++;
            updatePlaybackState();
            if (tickCount % 5 == 0) {
                saveStateNow();
                updateNotification();
            }
            main.postDelayed(this, 1000L);
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        createChannel();
        engine = new PlayerEngine(this, this);
        session = new MediaSession(this, "MusicPlayer");
        session.setFlags(MediaSession.FLAG_HANDLES_MEDIA_BUTTONS
                | MediaSession.FLAG_HANDLES_TRANSPORT_CONTROLS);
        session.setCallback(new MediaSession.Callback() {
            @Override
            public void onPlay() {
                engine.start();
            }

            @Override
            public void onPause() {
                engine.pause();
            }

            @Override
            public void onSkipToNext() {
                engine.next();
            }

            @Override
            public void onSkipToPrevious() {
                engine.prev();
            }

            @Override
            public void onSeekTo(long pos) {
                engine.seekTo((int) pos);
                updatePlaybackState();
            }

            @Override
            public void onStop() {
                engine.pause();
            }
        }, main);
        IntentFilter noisyFilter = new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY);
        try {
            if (Build.VERSION.SDK_INT >= 33) {
                registerReceiver(noisyReceiver, noisyFilter, Context.RECEIVER_NOT_EXPORTED);
            } else {
                registerReceiver(noisyReceiver, noisyFilter);
            }
        } catch (Exception e) {
            Log.w(TAG, "noisy receiver register failed: " + e.getMessage());
        }
        Log.i(TAG, "playback service created");
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        started = true;
        String action = intent != null ? intent.getAction() : null;
        if (action != null && engine != null) {
            switch (action) {
                case ACTION_TOGGLE:
                    engine.toggle();
                    break;
                case ACTION_PLAY:
                    engine.start();
                    break;
                case ACTION_PAUSE:
                    engine.pause();
                    break;
                case ACTION_NEXT:
                    engine.next();
                    break;
                case ACTION_PREV:
                    engine.prev();
                    break;
                case ACTION_STOP:
                    engine.pause();
                    stopPlayback();
                    break;
                default:
                    break;
            }
        }
        return START_NOT_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return binder;
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        if (engine != null && engine.getTrack() != null) {
            saveStateNow();
        }
        super.onTaskRemoved(rootIntent);
    }

    @Override
    public void onDestroy() {
        Log.i(TAG, "playback service destroyed");
        main.removeCallbacks(ticker);
        main.removeCallbacks(pausedSaver);
        try {
            unregisterReceiver(noisyReceiver);
        } catch (Exception ignored) {
        }
        if (engine != null && engine.getTrack() != null) {
            saveStateNow();
        }
        if (session != null) {
            try {
                session.setActive(false);
                session.release();
            } catch (Exception ignored) {
            }
        }
        if (engine != null) {
            engine.release();
        }
        if (foreground) {
            stopForeground(true);
            foreground = false;
        }
        super.onDestroy();
    }

    // ------------------------------------------------------------------ binding

    public PlayerEngine getEngine() {
        return engine;
    }

    public void setUiListener(UiListener l) {
        ui = l;
    }

    public void clearUiListener(UiListener l) {
        if (ui == l) {
            ui = null;
        }
    }

    /** Re-sync MediaSession + notification after the activity changed progress (seek). */
    public void refresh() {
        updatePlaybackState();
        updateNotification();
    }

    // ------------------------------------------------------------- engine callbacks

    @Override
    public void onTrackChanged(int index) {
        Track t = engine.getTrack();
        if (t != null) {
            loadCoverFor(t);
        }
        updateSession();
        updateNotification();
        if (ui != null) {
            ui.onTrackChanged(index);
        }
        restartTicker();
    }

    @Override
    public void onStateChanged() {
        Track t = engine.getTrack();
        if (t == null) {
            stopPlayback();
        } else {
            updateSession();
            updateNotification();
            if (engine.isPlaying()) {
                restartTicker();
                Track now = engine.getTrack();
                if (now != null && !now.path.equals(lastRecentPath)) {
                    lastRecentPath = now.path;
                    final Track recorded = now;
                    Log.i(TAG, "record recent: " + recorded.title);
                    new Thread(() -> Playlists.recordRecent(getApplicationContext(), recorded),
                            "record-recent").start();
                }
            } else {
                main.removeCallbacks(ticker);
                if (engine.isPrepared()) {
                    // Delay a little so a pending seek has completed before saving the position.
                    main.removeCallbacks(pausedSaver);
                    main.postDelayed(pausedSaver, 400L);
                }
            }
        }
        if (ui != null) {
            ui.onStateChanged();
        }
    }

    @Override
    public void onModeChanged() {
        if (ui != null) {
            ui.onModeChanged();
        }
    }

    @Override
    public void onError(String message) {
        if (ui != null) {
            ui.onError(message);
        }
    }

    // ------------------------------------------------------------------ session

    private void updateSession() {
        if (session == null) {
            return;
        }
        Track t = engine.getTrack();
        if (t == null) {
            session.setActive(false);
            return;
        }
        session.setActive(true);
        int dur = engine.getDuration();
        MediaMetadata.Builder mb = new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, t.title)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, t.artist)
                .putLong(MediaMetadata.METADATA_KEY_DURATION, dur > 0 ? dur : t.durationMs);
        if (cover != null) {
            mb.putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, cover);
        }
        session.setMetadata(mb.build());
        updatePlaybackState();
    }

    private void updatePlaybackState() {
        if (session == null || engine == null) {
            return;
        }
        Track t = engine.getTrack();
        if (t == null) {
            return;
        }
        boolean playing = engine.isPlaying();
        int state;
        if (playing) {
            state = PlaybackState.STATE_PLAYING;
        } else if (engine.isPrepared()) {
            state = PlaybackState.STATE_PAUSED;
        } else {
            state = PlaybackState.STATE_BUFFERING;
        }
        long actions = PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE
                | PlaybackState.ACTION_PLAY_PAUSE | PlaybackState.ACTION_SKIP_TO_NEXT
                | PlaybackState.ACTION_SKIP_TO_PREVIOUS | PlaybackState.ACTION_SEEK_TO
                | PlaybackState.ACTION_STOP;
        session.setPlaybackState(new PlaybackState.Builder()
                .setActions(actions)
                .setState(state, engine.getPosition(), playing ? 1f : 0f,
                        SystemClock.elapsedRealtime())
                .build());
    }

    // -------------------------------------------------------------- notification

    private void createChannel() {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm == null) {
            return;
        }
        NotificationChannel ch = new NotificationChannel(CHANNEL_ID, "播放控制",
                NotificationManager.IMPORTANCE_LOW);
        ch.setDescription("音乐播放状态与上一首 / 下一首控制");
        ch.setShowBadge(false);
        ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(ch);
    }

    private PendingIntent actionIntent(String action, int requestCode) {
        Intent i = new Intent(this, PlaybackService.class).setAction(action);
        return PendingIntent.getService(this, requestCode, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private Notification buildNotification() {
        Track t = engine.getTrack();
        Intent open = new Intent(this, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent content = PendingIntent.getActivity(this, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        boolean playing = engine.isPlaying();
        PendingIntent prev = actionIntent(ACTION_PREV, 1);
        PendingIntent toggle = actionIntent(playing ? ACTION_PAUSE : ACTION_PLAY, 2);
        PendingIntent next = actionIntent(ACTION_NEXT, 3);
        PendingIntent stop = actionIntent(ACTION_STOP, 4);

        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        b.setSmallIcon(R.drawable.ic_music)
                .setContentTitle(t != null ? t.title : "")
                .setContentText(t != null ? t.artist : "")
                .setContentIntent(content)
                .setDeleteIntent(stop)
                .setOnlyAlertOnce(true)
                .setShowWhen(false)
                .setOngoing(playing)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setCategory(Notification.CATEGORY_TRANSPORT);
        if (cover != null) {
            b.setLargeIcon(cover);
        }
        int dur = engine.getDuration();
        if (dur > 0) {
            int pos = Math.max(0, Math.min(dur, engine.getPosition()));
            b.setProgress(1000, (int) ((long) pos * 1000 / dur), false);
        }
        b.addAction(new Notification.Action.Builder(
                Icon.createWithResource(this, R.drawable.ic_prev), "上一首", prev).build());
        b.addAction(new Notification.Action.Builder(
                Icon.createWithResource(this, playing ? R.drawable.ic_pause : R.drawable.ic_play),
                playing ? "暂停" : "播放", toggle).build());
        b.addAction(new Notification.Action.Builder(
                Icon.createWithResource(this, R.drawable.ic_next), "下一首", next).build());
        b.addAction(new Notification.Action.Builder(
                Icon.createWithResource(this, R.drawable.ic_delete), "关闭", stop).build());
        b.setStyle(new Notification.MediaStyle()
                .setMediaSession(session.getSessionToken())
                .setShowActionsInCompactView(0, 1, 2));
        return b.build();
    }

    private void updateNotification() {
        if (engine == null || engine.getTrack() == null) {
            return;
        }
        // Restored-but-never-played tracks stay notification-free until playback starts.
        if (!foreground && !engine.isPlaying()) {
            return;
        }
        ensureStarted();
        try {
            Notification n = buildNotification();
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
            } else {
                startForeground(NOTIF_ID, n);
            }
            foreground = true;
        } catch (Exception e) {
            Log.w(TAG, "startForeground failed", e);
        }
    }

    /**
     * A service that was only created through bindService() is destroyed when the activity
     * unbinds; promote it to a started service the first time playback goes foreground.
     */
    private void ensureStarted() {
        if (started) {
            return;
        }
        started = true;
        try {
            startService(new Intent(this, PlaybackService.class));
        } catch (Exception e) {
            Log.w(TAG, "startService(self) failed: " + e.getMessage());
        }
    }

    private void stopPlayback() {
        started = false;
        main.removeCallbacks(ticker);
        if (session != null) {
            try {
                session.setActive(false);
            } catch (Exception ignored) {
            }
        }
        if (foreground) {
            stopForeground(true);
            foreground = false;
        }
        stopSelf();
    }

    // ------------------------------------------------------------------ helpers

    private void loadCoverFor(Track t) {
        if (t == null) {
            cover = null;
            coverPath = null;
            return;
        }
        if (t.path.equals(coverPath)) {
            return;
        }
        coverPath = t.path;
        cover = CoverLoader.load(this, t);
    }

    private void restartTicker() {
        main.removeCallbacks(ticker);
        tickCount = 0;
        main.postDelayed(ticker, 1000L);
    }

    private void saveStateNow() {
        if (engine == null || !engine.isPrepared()) {
            return;
        }
        Track t = engine.getTrack();
        if (t != null) {
            PlaybackStateStore.save(this, t.path, engine.getPosition(), null);
        }
    }
}
