package com.musicplayer;

import android.content.Context;
import android.content.SharedPreferences;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.Random;

/**
 * MediaPlayer wrapper: play queue, play modes (order / repeat-one / shuffle),
 * previous / next, seek and audio focus handling. Volume follows the system media stream.
 * All callbacks arrive on the main thread.
 */
public class PlayerEngine {
    private static final String TAG = "MusicPlayer";
    private static final String SETTINGS = "app_settings";
    private static final String KEY_MODE = "play_mode";

    public static final int MODE_ORDER = 0;      // 顺序播放（播完最后一首回到第一首）
    public static final int MODE_REPEAT_ONE = 1; // 单曲循环
    public static final int MODE_SHUFFLE = 2;    // 随机播放

    public interface Listener {
        void onTrackChanged(int index);

        void onStateChanged();

        void onModeChanged();

        void onError(String message);
    }

    private final Context ctx;
    private final Listener listener;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Random random = new Random();
    private final List<Integer> shuffleHistory = new ArrayList<>();
    private final AudioManager audioManager;

    private List<Track> queue = new ArrayList<>();
    private MediaPlayer mp;
    private Track playingTrack; // track currently loaded in MediaPlayer (may be outside the queue)
    private int index = -1;
    private int mode = MODE_ORDER;
    private boolean prepared = false;
    private boolean playWhenReady = false;
    private boolean resumeAfterFocusGain = false;
    private int errorStreak = 0;
    private int pendingSeekMs = 0;

    private final AudioManager.OnAudioFocusChangeListener focusListener = new AudioManager.OnAudioFocusChangeListener() {
        @Override
        public void onAudioFocusChange(int focusChange) {
            if (focusChange == AudioManager.AUDIOFOCUS_LOSS || focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) {
                if (mp != null && prepared && mp.isPlaying()) {
                    pause();
                    resumeAfterFocusGain = focusChange == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT;
                }
            } else if (focusChange >= AudioManager.AUDIOFOCUS_GAIN && resumeAfterFocusGain) {
                resumeAfterFocusGain = false;
                start();
            }
        }
    };

    public PlayerEngine(Context ctx, Listener listener) {
        this.ctx = ctx.getApplicationContext();
        this.listener = listener;
        this.audioManager = (AudioManager) this.ctx.getSystemService(Context.AUDIO_SERVICE);
        SharedPreferences p = prefs();
        mode = ((p.getInt(KEY_MODE, MODE_ORDER) % 3) + 3) % 3;
    }

    private SharedPreferences prefs() {
        return ctx.getSharedPreferences(SETTINGS, Context.MODE_PRIVATE);
    }

    // ------------------------------------------------------------------ queue

    /**
     * Replace the queue. Keeps the playing track when its path is still in the list;
     * otherwise playback continues with index -1 (the playing track is remembered apart).
     */
    public void setQueue(List<Track> tracks) {
        queue = new ArrayList<>(tracks != null ? tracks : new ArrayList<Track>());
        if (playingTrack != null) {
            for (int i = 0; i < queue.size(); i++) {
                if (queue.get(i).path.equals(playingTrack.path)) {
                    index = i;
                    playingTrack = queue.get(i);
                    return;
                }
            }
        }
        index = -1;
    }

    public void stopAndClear() {
        releasePlayer();
        playingTrack = null;
        queue = new ArrayList<>();
        index = -1;
        playWhenReady = false;
        shuffleHistory.clear();
        errorStreak = 0;
        notifyState();
    }

    public List<Track> getQueue() {
        return queue;
    }

    /** Call after a track object was renamed in place so the UI can refresh its labels. */
    public void onTrackRenamed(Track track) {
        int i = queue.indexOf(track);
        boolean isPlayingTrack = playingTrack != null && playingTrack.path.equals(track.path);
        if (isPlayingTrack) {
            playingTrack = track;
        }
        if ((i >= 0 && i == index) || isPlayingTrack) {
            if (listener != null) {
                listener.onTrackChanged(index);
                notifyState();
            }
        }
    }

    /** Update queue paths after files were moved to another folder; playback keeps going. */
    public void onTrackMoved(String oldPath, String newPath) {
        for (Track t : queue) {
            if (t.path.equals(oldPath)) {
                t.path = newPath;
            }
        }
        if (playingTrack != null && playingTrack.path.equals(oldPath)) {
            playingTrack.path = newPath;
        }
    }

    /** Stop playback when the currently playing file was deleted; other tracks keep playing. */
    public void onTrackDeleted(String path) {
        if (playingTrack != null && playingTrack.path.equals(path)) {
            releasePlayer();
            playingTrack = null;
            index = -1;
            playWhenReady = false;
            shuffleHistory.clear();
            errorStreak = 0;
            notifyState();
        }
    }

    public Track getTrack() {
        if (playingTrack != null) {
            return playingTrack;
        }
        return (index >= 0 && index < queue.size()) ? queue.get(index) : null;
    }

    public int getIndex() {
        if (playingTrack != null) {
            if (index >= 0 && index < queue.size()
                    && queue.get(index).path.equals(playingTrack.path)) {
                return index;
            }
            return -1;
        }
        return (index >= 0 && index < queue.size()) ? index : -1;
    }

    public int size() {
        return queue.size();
    }

    // ------------------------------------------------------------------ state

    public int getMode() {
        return mode;
    }

    public boolean isPlaying() {
        return mp != null && prepared && mp.isPlaying();
    }

    public boolean isPrepared() {
        return prepared;
    }

    public int getPosition() {
        try {
            return (mp != null && prepared) ? mp.getCurrentPosition() : 0;
        } catch (Exception e) {
            return 0;
        }
    }

    public int getDuration() {
        try {
            return (mp != null && prepared) ? mp.getDuration() : 0;
        } catch (Exception e) {
            return 0;
        }
    }

    public void setMode(int newMode) {
        mode = ((newMode % 3) + 3) % 3;
        shuffleHistory.clear();
        prefs().edit().putInt(KEY_MODE, mode).apply();
        if (listener != null) {
            listener.onModeChanged();
        }
    }

    public void cycleMode() {
        setMode(mode + 1);
    }

    // ---------------------------------------------------------------- control

    public void playAt(int i) {
        if (i < 0 || i >= queue.size()) {
            return;
        }
        if (i == index && mp != null && playingTrack != null && playingTrack.path.equals(queue.get(i).path)) {
            if (prepared) {
                mp.seekTo(0);
                start();
            } else {
                playWhenReady = true;
            }
            return;
        }
        index = i;
        shuffleHistory.clear();
        pendingSeekMs = 0;
        loadCurrent(true);
    }

    /** Restore playback after restart: load track i, seek to positionMs, honor autoPlay. */
    public void restoreAt(int i, int positionMs, boolean autoPlay) {
        if (i < 0 || i >= queue.size()) {
            return;
        }
        index = i;
        shuffleHistory.clear();
        pendingSeekMs = Math.max(0, positionMs);
        loadCurrent(autoPlay);
    }

    public void toggle() {
        if (mp != null && prepared) {
            if (mp.isPlaying()) {
                pause();
            } else {
                start();
            }
            return;
        }
        if (mp != null) {
            playWhenReady = true; // still preparing
            return;
        }
        if (!queue.isEmpty()) {
            if (getTrack() == null) {
                playAt(0);
            } else {
                loadCurrent(true);
            }
        }
    }

    public void start() {
        if (mp != null && !prepared) {
            playWhenReady = true;
            return;
        }
        if (mp != null && prepared) {
            requestFocus();
            mp.start();
            playWhenReady = true;
            notifyState();
        } else if (!queue.isEmpty()) {
            if (getTrack() == null) {
                playAt(0);
            } else {
                loadCurrent(true);
            }
        }
    }

    public void pause() {
        if (mp != null && prepared && mp.isPlaying()) {
            mp.pause();
            playWhenReady = false;
            notifyState();
        }
    }

    public void next() {
        if (queue.isEmpty()) {
            return;
        }
        index = nextIndex();
        pendingSeekMs = 0;
        loadCurrent(true);
    }

    public void prev() {
        if (queue.isEmpty()) {
            return;
        }
        if (mode == MODE_SHUFFLE) {
            if (!shuffleHistory.isEmpty()) {
                int i = shuffleHistory.remove(shuffleHistory.size() - 1);
                if (i >= 0 && i < queue.size()) {
                    index = i;
                    pendingSeekMs = 0;
                    loadCurrent(true);
                    return;
                }
            }
            index = randomIndex();
        } else if (index < 0) {
            index = 0;
        } else {
            index = (index - 1 + queue.size()) % queue.size();
        }
        pendingSeekMs = 0;
        loadCurrent(true);
    }

    public void seekTo(int ms) {
        if (mp != null && prepared) {
            try {
                mp.seekTo(Math.max(0, ms));
            } catch (Exception ignored) {
            }
        }
    }

    public void release() {
        releasePlayer();
        if (audioManager != null) {
            try {
                audioManager.abandonAudioFocus(focusListener);
            } catch (Exception ignored) {
            }
        }
    }

    // --------------------------------------------------------------- internal

    private int nextIndex() {
        if (queue.isEmpty()) {
            return -1;
        }
        if (mode == MODE_SHUFFLE) {
            shuffleHistory.add(index);
            return randomIndex();
        }
        if (index < 0 || index >= queue.size()) {
            return 0;
        }
        return (index + 1) % queue.size();
    }

    private int randomIndex() {
        int n = queue.size();
        if (n <= 1) {
            return 0;
        }
        int i;
        do {
            i = random.nextInt(n);
        } while (i == index);
        return i;
    }

    private void loadCurrent(boolean autoPlay) {
        Track t = (index >= 0 && index < queue.size()) ? queue.get(index) : null;
        releasePlayer();
        prepared = false;
        playWhenReady = autoPlay;
        playingTrack = t;
        if (t == null) {
            notifyState();
            return;
        }
        if (!new File(t.path).isFile()) {
            handleFailure("文件不存在: " + t.title);
            return;
        }
        Log.i(TAG, "load index=" + index + " title=" + t.title);
        if (listener != null) {
            listener.onTrackChanged(index);
        }
        try {
            final MediaPlayer p = new MediaPlayer();
            p.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build());
            p.setDataSource(t.path);
            p.setOnPreparedListener(player -> {
                if (player != mp) {
                    return;
                }
                prepared = true;
                errorStreak = 0;
                Track cur = getTrack();
                if (cur != null && player.getDuration() > 0) {
                    cur.durationMs = player.getDuration();
                }
                int seek = pendingSeekMs;
                pendingSeekMs = 0;
                if (seek > 0) {
                    int dur = player.getDuration();
                    if (dur > 0) {
                        player.seekTo(Math.min(seek, Math.max(0, dur - 500)));
                    }
                }
                if (playWhenReady) {
                    requestFocus();
                    player.start();
                }
                notifyState();
            });
            p.setOnCompletionListener(player -> {
                if (player != mp) {
                    return;
                }
                onTrackCompleted();
            });
            p.setOnErrorListener((player, what, extra) -> {
                if (player != mp) {
                    return false;
                }
                Log.w(TAG, "MediaPlayer error what=" + what + " extra=" + extra);
                prepared = false;
                handleFailure("播放失败: " + (getTrack() != null ? getTrack().title : ""));
                return true;
            });
            mp = p;
            p.prepareAsync();
            notifyState();
        } catch (Exception e) {
            Log.w(TAG, "load failed", e);
            prepared = false;
            handleFailure("无法播放: " + t.title);
        }
    }

    private void onTrackCompleted() {
        if (mode == MODE_REPEAT_ONE) {
            if (mp != null) {
                mp.seekTo(0);
                playWhenReady = true;
                mp.start();
            }
            return;
        }
        index = nextIndex();
        pendingSeekMs = 0;
        loadCurrent(true);
    }

    /** Skip to the next track on failure; stop once every track has failed in a row. */
    private void handleFailure(String message) {
        if (listener != null) {
            listener.onError(message);
        }
        errorStreak++;
        if (queue.size() > 1 && errorStreak < queue.size()) {
            index = nextIndex();
            pendingSeekMs = 0;
            main.post(() -> loadCurrent(true));
        } else {
            errorStreak = 0;
            playWhenReady = false;
            notifyState();
        }
    }

    private void releasePlayer() {
        if (mp != null) {
            try {
                mp.reset();
            } catch (Exception ignored) {
            }
            try {
                mp.release();
            } catch (Exception ignored) {
            }
            mp = null;
        }
        prepared = false;
    }

    private void notifyState() {
        if (listener != null) {
            listener.onStateChanged();
        }
    }

    @SuppressWarnings("deprecation")
    private void requestFocus() {
        if (audioManager != null) {
            audioManager.requestAudioFocus(focusListener, AudioManager.STREAM_MUSIC, AudioManager.AUDIOFOCUS_GAIN);
        }
    }
}
