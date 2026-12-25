package com.musicplayer;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.text.Editable;
import android.text.TextWatcher;
import android.util.Log;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.widget.AdapterView;
import android.widget.AbsListView;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.text.Collator;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * QQ Music style local player with three bottom tabs (home / player / playlists):
 * folder + song list with search and sort, full-screen now playing page with synced lyrics,
 * favorites and playlists (stored as links to songs), background playback through
 * PlaybackService (notification + lock screen controls), settings (import files / folder /
 * Bilibili link batch / output format / theme), share-to-app link import, multi-select,
 * play modes: order, repeat one, shuffle.
 */
public class MainActivity extends Activity implements PlayerEngine.Listener {
    private static final String TAG = "MusicPlayer";
    private static final int REQ_FILES = 101;
    private static final int REQ_TREE = 102;
    private static final int REQ_NOTIF = 103;
    private static final long LYRICS_TIMEOUT_MS = 10_000L;
    private static final long LYRIC_OFFSET_STEP_MS = 250L;
    private static final long MAX_LYRIC_OFFSET_MS = 30_000L;
    private static final String SETTINGS = "app_settings";
    private static final String KEY_SORT = "sort_mode";
    private static final int TAB_HOME = 0;
    private static final int TAB_PLAYER = 1;
    private static final int TAB_PLAYLIST = 2;
    private static final String OWNER_HOME = "home";
    private static final String OWNER_PLAYLIST_PREFIX = "playlist:";

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final List<Track> tracks = new ArrayList<>();       // filtered + sorted view
    private final List<Track> allTracks = new ArrayList<>();    // everything loaded for the view
    private final List<MusicLibrary.FolderInfo> folders = new ArrayList<>();
    private final List<MusicLibrary.FolderInfo> allFolders = new ArrayList<>();
    private final List<Playlists.Info> playlists = new ArrayList<>();
    private final List<Playlists.Info> allPlaylists = new ArrayList<>();
    private final List<Playlists.Info> plInfos = new ArrayList<>();   // playlist tab list
    private final List<Track> playlistTracks = new ArrayList<>();     // open playlist detail

    private PlayerEngine player;
    private PlaybackService service;
    private boolean serviceBound = false;
    private TrackAdapter adapter;
    private TrackAdapter playlistListAdapter;
    private TrackAdapter playlistTracksAdapter;

    private String currentFolder = "";
    private String currentPlaylist; // non-null while a playlist detail is open in the playlist tab
    private String queueOwner = OWNER_HOME; // which list owns the engine queue
    private int currentTab = TAB_HOME;
    private boolean selecting = false;
    private String searchQuery = "";
    private boolean suppressSearchWatcher = false;

    private PlaybackStateStore.State pendingRestore;
    private boolean libraryLoaded = false;
    private boolean resumedOnce = false;

    private ListView list;
    private View topBar;
    private View searchBar;
    private View selectBar;
    private View selectBottomBar;
    private TextView headerTitle;
    private TextView selectTitle;
    private TextView btnSelectAll;
    private TextView btnDeleteSelected;
    private TextView btnPlaylistSelected;
    private EditText searchBox;
    private TextView btnSort;
    private LinearLayout emptyState;
    private TextView searchEmpty;
    private LinearLayout miniPlayer;
    private TextView miniTitle;
    private TextView miniArtist;
    private TextView subtitle;
    private ImageButton miniPlay;
    private ImageButton miniNext;
    private ImageButton btnSettings;
    private View homePage;
    private View playlistPage;
    private View playlistListView;
    private View playlistDetail;
    private View playerPage;
    private View playerEmpty;
    private SwipeLinearLayout playerOverlay;
    private ListView playlistList;
    private ListView playlistTracksList;
    private TextView playlistSubtitle;
    private TextView playlistBackTitle;
    private TextView playlistDetailSubtitle;
    private TextView playlistTracksEmpty;
    private TextView playlistHint;
    private ImageButton btnPlaylistAdd;
    private ImageButton btnNewPlaylist;
    private View tabHome;
    private View tabPlayer;
    private View tabPlaylist;
    private ImageView tabHomeIcon;
    private ImageView tabPlayerIcon;
    private ImageView tabPlaylistIcon;
    private TextView tabHomeLabel;
    private TextView tabPlayerLabel;
    private TextView tabPlaylistLabel;
    private DiscView disc;
    private TextView playerTitle;
    private TextView playerArtist;
    private TextView curTime;
    private TextView totalTime;
    private SeekBar seekBar;
    private ImageButton btnPlay;
    private ImageButton btnPrev;
    private ImageButton btnNext;
    private ImageButton btnMode;
    private ImageButton playerBack;
    private ImageButton playerFav;
    private ImageButton playerQueue;
    private TextView playerLyrics;
    private LyricsView lyricsView;
    private LinearLayout lyricOffsetBar;
    private TextView lyricOffsetValue;

    private boolean importing = false;
    private boolean draggingSeek = false;

    private boolean lyricsVisible = false;
    private String lyricsTrackPath;
    private Lyrics currentLyrics;
    private LyricsRepository.Cached currentCached;
    private int lyricsSeq = 0;
    private AtomicBoolean lyricsTaskCancel;

    private final Runnable ticker = new Runnable() {
        @Override
        public void run() {
            updateProgress();
            updateLyricsPosition();
            ui.postDelayed(this, 200);
        }
    };

    private final ServiceConnection conn = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder binder) {
            service = ((PlaybackService.LocalBinder) binder).getService();
            player = service.getEngine();
            service.setUiListener(uiListener);
            Log.i(TAG, "playback service connected");
            onEngineBound();
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            Log.i(TAG, "playback service disconnected");
            service = null;
            player = null;
        }
    };

    private final PlaybackService.UiListener uiListener = new PlaybackService.UiListener() {
        @Override
        public void onTrackChanged(int index) {
            MainActivity.this.onTrackChanged(index);
        }

        @Override
        public void onStateChanged() {
            MainActivity.this.onStateChanged();
        }

        @Override
        public void onModeChanged() {
            MainActivity.this.onModeChanged();
        }

        @Override
        public void onError(String message) {
            MainActivity.this.onError(message);
        }
    };

    // ---------------------------------------------------------------- lifecycle

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        setTheme(AppTheme.themeRes(this));
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        bindViews();

        // Cold start: reopen the folder of the last played track so progress can be restored.
        pendingRestore = PlaybackStateStore.load(this);
        if (pendingRestore != null && pendingRestore.path != null) {
            currentFolder = MusicLibrary.folderOfPath(this, pendingRestore.path);
        }

        adapter = new TrackAdapter(this);
        list.setAdapter(adapter);
        playlistListAdapter = new TrackAdapter(this);
        playlistList.setAdapter(playlistListAdapter);
        playlistTracksAdapter = new TrackAdapter(this);
        playlistTracksAdapter.setShowRemove(true, this::removeFromCurrentPlaylist);
        playlistTracksList.setAdapter(playlistTracksAdapter);

        list.setOnItemClickListener((parent, view, position, id) -> onRowClick(position));
        list.setOnItemLongClickListener((parent, view, position, id) -> {
            onRowLongClick(position);
            return true;
        });
        playlistList.setOnItemClickListener((parent, view, position, id) -> {
            if (position >= 0 && position < plInfos.size()) {
                openPlaylistDetail(plInfos.get(position).id);
            }
        });
        playlistList.setOnItemLongClickListener((parent, view, position, id) -> {
            if (position >= 0 && position < plInfos.size()) {
                showPlaylistOptions(plInfos.get(position));
            }
            return true;
        });
        playlistList.setOnTouchListener(new View.OnTouchListener() {
            private float downX;
            private float downY;
            private boolean moved;

            @Override
            public boolean onTouch(View v, MotionEvent e) {
                switch (e.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        downX = e.getX();
                        downY = e.getY();
                        moved = false;
                        break;
                    case MotionEvent.ACTION_MOVE:
                        if (Math.abs(e.getX() - downX) > 16 || Math.abs(e.getY() - downY) > 16) {
                            moved = true;
                        }
                        break;
                    case MotionEvent.ACTION_UP:
                        if (!moved && playlistList.pointToPosition((int) e.getX(), (int) e.getY())
                                == AdapterView.INVALID_POSITION) {
                            showCreatePlaylistDialog();
                        }
                        break;
                    default:
                        break;
                }
                return false;
            }
        });
        playlistHint.setOnClickListener(v -> showCreatePlaylistDialog());
        playlistBackTitle.setOnClickListener(v -> closePlaylistDetail());
        btnPlaylistAdd.setOnClickListener(v -> showAddFromHomeDialog());
        btnNewPlaylist.setOnClickListener(v -> showCreatePlaylistDialog());
        playlistTracksList.setOnItemClickListener((parent, view, position, id) -> onPlaylistTrackClick(position));
        playlistTracksList.setOnItemLongClickListener((parent, view, position, id) -> {
            if (position >= 0 && position < playlistTracks.size()) {
                showPlaylistTrackOptions(playlistTracks.get(position));
            }
            return true;
        });
        playlistTracksList.setOnTouchListener(new View.OnTouchListener() {
            private float downX;
            private float downY;
            private boolean consumed;

            @Override
            public boolean onTouch(View v, MotionEvent e) {
                switch (e.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        downX = e.getX();
                        downY = e.getY();
                        consumed = false;
                        break;
                    case MotionEvent.ACTION_MOVE:
                        if (consumed) {
                            break;
                        }
                        float dx = e.getX() - downX;
                        float dy = e.getY() - downY;
                        if (Math.abs(dx) > dpToPx(30) && Math.abs(dx) > Math.abs(dy) * 1.5f) {
                            int pos = playlistTracksList.pointToPosition((int) downX, (int) downY);
                            if (pos != AdapterView.INVALID_POSITION && pos < playlistTracks.size()) {
                                if (dx < 0) {
                                    playlistTracksAdapter.openSwipe(playlistTracks.get(pos));
                                } else {
                                    playlistTracksAdapter.closeSwipe();
                                }
                                consumed = true;
                            }
                        }
                        break;
                    case MotionEvent.ACTION_UP:
                    case MotionEvent.ACTION_CANCEL:
                        consumed = false;
                        break;
                    default:
                        break;
                }
                return false;
            }
        });
        playlistTracksList.setOnScrollListener(new AbsListView.OnScrollListener() {
            @Override
            public void onScrollStateChanged(AbsListView view, int scrollState) {
                if (scrollState != SCROLL_STATE_IDLE) {
                    playlistTracksAdapter.closeSwipe();
                }
            }

            @Override
            public void onScroll(AbsListView view, int firstVisibleItem, int visibleItemCount, int totalItemCount) {
            }
        });
        tabHome.setOnClickListener(v -> switchTab(TAB_HOME));
        tabPlayer.setOnClickListener(v -> switchTab(TAB_PLAYER));
        tabPlaylist.setOnClickListener(v -> switchTab(TAB_PLAYLIST));

        btnSettings.setOnClickListener(v -> showSettings());
        headerTitle.setOnClickListener(v -> {
            if (!selecting) {
                navigateUp();
            }
        });
        findViewById(R.id.btnSelectCancel).setOnClickListener(v -> exitSelectionMode());
        btnSelectAll.setOnClickListener(v -> toggleSelectAll());
        btnDeleteSelected.setOnClickListener(v -> confirmDeleteSelected());
        btnPlaylistSelected.setOnClickListener(v -> addSelectedToPlaylist());
        findViewById(R.id.btnEmptyImport).setOnClickListener(v -> showSettings());

        searchBox.addTextChangedListener(new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {
            }

            @Override
            public void onTextChanged(CharSequence s, int start, int before, int count) {
            }

            @Override
            public void afterTextChanged(Editable s) {
                if (!suppressSearchWatcher) {
                    applyFilterAndSort();
                }
            }
        });
        btnSort.setOnClickListener(v -> showSortDialog());

        miniPlay.setOnClickListener(v -> {
            if (player != null) {
                player.toggle();
            }
        });
        miniNext.setOnClickListener(v -> {
            if (player != null) {
                player.next();
            }
        });
        miniPlayer.setOnClickListener(v -> switchTab(TAB_PLAYER));

        btnPlay.setOnClickListener(v -> {
            if (player != null) {
                player.toggle();
            }
        });
        btnPrev.setOnClickListener(v -> {
            if (player != null) {
                player.prev();
            }
        });
        btnNext.setOnClickListener(v -> {
            if (player != null) {
                player.next();
            }
        });
        btnMode.setOnClickListener(v -> {
            if (player != null) {
                player.cycleMode();
            }
        });
        playerBack.setOnClickListener(v -> switchTab(TAB_HOME));
        playerFav.setOnClickListener(v -> toggleFavCurrent());
        playerQueue.setOnClickListener(v -> showQueueDialog());
        playerLyrics.setOnClickListener(v -> showLyricsDialog(player != null ? player.getTrack() : null));
        lyricsView.setOnSeekListener(ms -> {
            if (player != null) {
                long offset = currentCached != null ? currentCached.offsetMs : 0L;
                player.seekTo((int) Math.max(0L, ms - offset));
                updateLyricsPosition();
                refreshService();
            }
        });

        seekBar.setMax(1000);
        seekBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar sb, int progress, boolean fromUser) {
                if (fromUser && player != null) {
                    int dur = player.getDuration();
                    if (dur > 0) {
                        curTime.setText(TrackAdapter.formatClock((long) progress * dur / 1000));
                    }
                }
            }

            @Override
            public void onStartTrackingTouch(SeekBar sb) {
                draggingSeek = true;
            }

            @Override
            public void onStopTrackingTouch(SeekBar sb) {
                draggingSeek = false;
                if (player == null) {
                    return;
                }
                int dur = player.getDuration();
                if (dur > 0) {
                    player.seekTo((int) ((long) sb.getProgress() * dur / 1000));
                    updateLyricsPosition();
                    refreshService();
                }
            }
        });

        requestNotificationPermission();
        updateModeUi();
        updateTabUi();
        updatePlayerEmpty();
        updateFavIcon();
        loadLibraryAsync();
        handleShareIntent(getIntent());
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (resumedOnce && LanSync.consumeLibraryDirty()) {
            loadLibraryAsync();
        }
        resumedOnce = true;
    }

    @Override
    protected void onStart() {
        super.onStart();
        bindPlayback();
        ui.removeCallbacks(ticker);
        ui.post(ticker);
    }

    @Override
    protected void onStop() {
        ui.removeCallbacks(ticker);
        unbindPlayback();
        super.onStop();
    }

    private void bindPlayback() {
        if (serviceBound) {
            return;
        }
        Intent i = new Intent(this, PlaybackService.class);
        serviceBound = bindService(i, conn, Context.BIND_AUTO_CREATE);
    }

    private void unbindPlayback() {
        if (serviceBound) {
            if (service != null) {
                service.clearUiListener(uiListener);
            }
            try {
                unbindService(conn);
            } catch (Exception ignored) {
            }
            serviceBound = false;
        }
        service = null;
        player = null;
    }

    private void requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_NOTIF);
        }
    }

    /** Called once the playback service is bound: sync the UI with the engine state. */
    private void onEngineBound() {
        if (player == null) {
            return;
        }
        Track cur = player.getTrack();
        if (cur != null) {
            String f = MusicLibrary.folderOfPath(this, cur.path);
            if (!f.equals(currentFolder)) {
                currentFolder = f;
                loadLibraryAsync();
            }
        }
        if (OWNER_HOME.equals(queueOwner) && (!tracks.isEmpty() || cur == null)) {
            player.setQueue(tracks);
        }
        refreshListState();
        updateModeUi();
        if (cur != null) {
            miniTitle.setText(cur.title);
            miniArtist.setText(cur.artist);
            playerTitle.setText(cur.title);
            playerArtist.setText(cur.artist);
            loadCover(cur);
            // Sync play/pause icons, disc spin and mini player with the engine state.
            onStateChanged();
            if (!cur.path.equals(lyricsTrackPath)) {
                loadLyricsFor(cur);
            }
        } else {
            onStateChanged();
        }
        restoreSavedIfNeeded();
    }

    private void refreshService() {
        if (service != null) {
            service.refresh();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleShareIntent(intent);
    }

    /** Share-to-app (ACTION_SEND text/plain): extract the Bilibili URL from shared text and import. */
    private void handleShareIntent(Intent intent) {
        if (intent == null || !Intent.ACTION_SEND.equals(intent.getAction())) {
            return;
        }
        String text = intent.getStringExtra(Intent.EXTRA_TEXT);
        if (text == null || text.trim().isEmpty()) {
            text = intent.getStringExtra(Intent.EXTRA_SUBJECT);
        }
        if (text == null || text.trim().isEmpty()) {
            return;
        }
        Log.i(TAG, "share intent received, text length=" + text.length());
        if (importing) {
            toast("正在导入，请稍候…");
            return;
        }
        startLinkImport(text, false, currentFolder);
    }

    @Override
    protected void onDestroy() {
        cancelLyricsTask();
        ui.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (selecting) {
            exitSelectionMode();
            return;
        }
        if (currentTab == TAB_PLAYLIST) {
            if (currentPlaylist != null) {
                closePlaylistDetail();
            } else {
                switchTab(TAB_HOME);
            }
            return;
        }
        if (currentTab != TAB_HOME) {
            switchTab(TAB_HOME);
            return;
        }
        if (!currentFolder.isEmpty()) {
            navigateUp();
            return;
        }
        super.onBackPressed();
    }

    private void bindViews() {
        list = findViewById(R.id.list);
        emptyState = findViewById(R.id.emptyState);
        searchEmpty = findViewById(R.id.searchEmpty);
        topBar = findViewById(R.id.topBar);
        searchBar = findViewById(R.id.searchBar);
        selectBar = findViewById(R.id.selectBar);
        selectBottomBar = findViewById(R.id.selectBottomBar);
        headerTitle = findViewById(R.id.headerTitle);
        selectTitle = findViewById(R.id.selectTitle);
        btnSelectAll = findViewById(R.id.btnSelectAll);
        btnDeleteSelected = findViewById(R.id.btnDeleteSelected);
        btnPlaylistSelected = findViewById(R.id.btnPlaylistSelected);
        searchBox = findViewById(R.id.searchBox);
        btnSort = findViewById(R.id.btnSort);
        miniPlayer = findViewById(R.id.miniPlayer);
        miniTitle = findViewById(R.id.miniTitle);
        miniArtist = findViewById(R.id.miniArtist);
        miniPlay = findViewById(R.id.miniPlay);
        miniNext = findViewById(R.id.miniNext);
        btnSettings = findViewById(R.id.btnSettings);
        subtitle = findViewById(R.id.subtitle);
        homePage = findViewById(R.id.homePage);
        playlistPage = findViewById(R.id.playlistPage);
        playlistListView = findViewById(R.id.playlistListView);
        playlistDetail = findViewById(R.id.playlistDetail);
        playerPage = findViewById(R.id.playerPage);
        playerEmpty = findViewById(R.id.playerEmpty);
        playlistList = findViewById(R.id.playlistList);
        playlistTracksList = findViewById(R.id.playlistTracks);
        playlistSubtitle = findViewById(R.id.playlistSubtitle);
        playlistBackTitle = findViewById(R.id.playlistBackTitle);
        playlistDetailSubtitle = findViewById(R.id.playlistDetailSubtitle);
        playlistTracksEmpty = findViewById(R.id.playlistTracksEmpty);
        playlistHint = findViewById(R.id.playlistHint);
        btnPlaylistAdd = findViewById(R.id.btnPlaylistAdd);
        btnNewPlaylist = findViewById(R.id.btnNewPlaylist);
        tabHome = findViewById(R.id.tabHome);
        tabPlayer = findViewById(R.id.tabPlayer);
        tabPlaylist = findViewById(R.id.tabPlaylist);
        tabHomeIcon = findViewById(R.id.tabHomeIcon);
        tabPlayerIcon = findViewById(R.id.tabPlayerIcon);
        tabPlaylistIcon = findViewById(R.id.tabPlaylistIcon);
        tabHomeLabel = findViewById(R.id.tabHomeLabel);
        tabPlayerLabel = findViewById(R.id.tabPlayerLabel);
        tabPlaylistLabel = findViewById(R.id.tabPlaylistLabel);
        playerOverlay = findViewById(R.id.playerOverlay);
        disc = findViewById(R.id.disc);
        playerTitle = findViewById(R.id.playerTitle);
        playerArtist = findViewById(R.id.playerArtist);
        curTime = findViewById(R.id.curTime);
        totalTime = findViewById(R.id.totalTime);
        seekBar = findViewById(R.id.seekBar);
        btnPlay = findViewById(R.id.btnPlay);
        btnPrev = findViewById(R.id.btnPrev);
        btnNext = findViewById(R.id.btnNext);
        btnMode = findViewById(R.id.btnMode);
        playerBack = findViewById(R.id.playerBack);
        playerFav = findViewById(R.id.playerFav);
        playerQueue = findViewById(R.id.playerQueue);
        playerLyrics = findViewById(R.id.playerLyrics);
        lyricsView = findViewById(R.id.lyricsView);
        lyricOffsetBar = findViewById(R.id.lyricOffsetBar);
        lyricOffsetValue = findViewById(R.id.lyricOffsetValue);
        findViewById(R.id.btnLyricMinus).setOnClickListener(v -> adjustLyricOffset(-LYRIC_OFFSET_STEP_MS));
        findViewById(R.id.btnLyricPlus).setOnClickListener(v -> adjustLyricOffset(LYRIC_OFFSET_STEP_MS));
        playerOverlay.setOnSwipeListener(new SwipeLinearLayout.OnSwipeListener() {
            @Override
            public void onSwipeUp() {
                if (player != null) {
                    player.next();
                }
            }

            @Override
            public void onSwipeDown() {
                if (player != null) {
                    player.prev();
                }
            }
        });
    }

    // -------------------------------------------------------------------- library

    private void loadLibraryAsync() {
        final String folder = currentFolder;
        new Thread(() -> {
            final List<MusicLibrary.FolderInfo> fs = new ArrayList<>();
            if (folder.isEmpty()) {
                fs.addAll(MusicLibrary.listFolders(this, ""));
            } else {
                fs.addAll(MusicLibrary.listFolders(this, folder));
            }
            final List<Track> loaded = MusicLibrary.load(this, folder);
            runOnUiThread(() -> {
                if (folder.equals(currentFolder)) {
                    applyLibrary(fs, loaded);
                }
            });
        }, "load-library").start();
    }

    private void applyLibrary(List<MusicLibrary.FolderInfo> fs, List<Track> loaded) {
        allFolders.clear();
        allFolders.addAll(fs);
        allTracks.clear();
        allTracks.addAll(loaded);
        libraryLoaded = true;
        applyFilterAndSort();
        Log.i(TAG, "library loaded: folder=[" + currentFolder + "] folders=" + allFolders.size()
                + " tracks=" + allTracks.size());
        restoreSavedIfNeeded();
    }

    /** Apply the search query and sort mode to the loaded lists, then refresh the adapter. */
    private void applyFilterAndSort() {
        String q = searchBox.getText().toString().trim().toLowerCase(Locale.ROOT);
        searchQuery = q;
        List<Track> filtered = new ArrayList<>();
        for (Track t : allTracks) {
            if (q.isEmpty() || matches(t, q)) {
                filtered.add(t);
            }
        }
        sortTracks(filtered);
        tracks.clear();
        tracks.addAll(filtered);

        folders.clear();
        for (MusicLibrary.FolderInfo f : allFolders) {
            if (q.isEmpty() || f.name.toLowerCase(Locale.ROOT).contains(q)) {
                folders.add(f);
            }
        }
        playlists.clear();
        if (player != null && OWNER_HOME.equals(queueOwner)) {
            player.setQueue(tracks);
        }
        refreshListState();
        adapter.setPlaylists(playlists);
        adapter.setFolders(folders);
        adapter.setItems(tracks);

        boolean trulyEmpty = allFolders.isEmpty() && allTracks.isEmpty();
        boolean noResult = !q.isEmpty() && folders.isEmpty() && tracks.isEmpty();
        emptyState.setVisibility(trulyEmpty ? View.VISIBLE : View.GONE);
        searchEmpty.setVisibility(noResult ? View.VISIBLE : View.GONE);
        list.setVisibility(trulyEmpty || noResult ? View.GONE : View.VISIBLE);
        updateHeader();
        if (selecting) {
            updateSelectionUi();
        }
    }

    private boolean matches(Track t, String q) {
        if (t.title != null && t.title.toLowerCase(Locale.ROOT).contains(q)) {
            return true;
        }
        if (t.songTitle != null && t.songTitle.toLowerCase(Locale.ROOT).contains(q)) {
            return true;
        }
        if (t.artist != null && t.artist.toLowerCase(Locale.ROOT).contains(q)) {
            return true;
        }
        String name = new File(t.path).getName();
        return name.toLowerCase(Locale.ROOT).contains(q);
    }

    private int getSortMode() {
        SharedPreferences p = getApplicationContext().getSharedPreferences(SETTINGS, Context.MODE_PRIVATE);
        return p.getInt(KEY_SORT, 0);
    }

    private void setSortMode(int mode) {
        getApplicationContext().getSharedPreferences(SETTINGS, Context.MODE_PRIVATE)
                .edit().putInt(KEY_SORT, mode).apply();
    }

    private void sortTracks(List<Track> list) {
        final int mode = getSortMode();
        if (mode == 0) {
            return; // keep loaded order: import time for folders, playlist order for playlists
        }
        final Collator col = Collator.getInstance(Locale.CHINA);
        Collections.sort(list, new Comparator<Track>() {
            @Override
            public int compare(Track a, Track b) {
                switch (mode) {
                    case 1:
                        return col.compare(a.title == null ? "" : a.title, b.title == null ? "" : b.title);
                    case 2: {
                        int c = col.compare(a.artist == null ? "" : a.artist, b.artist == null ? "" : b.artist);
                        return c != 0 ? c : col.compare(a.title == null ? "" : a.title, b.title == null ? "" : b.title);
                    }
                    case 3:
                        return Long.compare(a.durationMs, b.durationMs);
                    default:
                        return 0;
                }
            }
        });
    }

    private void showSortDialog() {
        final String[] labels = {"默认顺序（导入 / 歌单顺序）", "名称", "歌手", "时长（短→长）"};
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("排序方式")
                .setSingleChoiceItems(labels, getSortMode(), (d, which) -> {
                    setSortMode(which);
                    d.dismiss();
                    applyFilterAndSort();
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void clearSearchInternal() {
        suppressSearchWatcher = true;
        searchBox.setText("");
        suppressSearchWatcher = false;
    }

    /** Resume the last played track at its saved position (cold start only, paused). */
    private void restoreSavedIfNeeded() {
        if (pendingRestore == null || player == null || !libraryLoaded) {
            return;
        }
        if (player.getTrack() != null) {
            pendingRestore = null;
            return;
        }
        PlaybackStateStore.State st = pendingRestore;
        pendingRestore = null;
        int idx = -1;
        for (int i = 0; i < tracks.size(); i++) {
            if (tracks.get(i).path.equals(st.path)) {
                idx = i;
                break;
            }
        }
        if (idx < 0) {
            return;
        }
        Log.i(TAG, "restore saved playback: index=" + idx + " pos=" + st.posMs + " path=" + st.path);
        player.restoreAt(idx, Math.max(0, st.posMs), false);
    }

    private void updateHeader() {
        if (selecting) {
            return;
        }
        String title;
        boolean clickable;
        if (!currentFolder.isEmpty()) {
            title = "‹ " + MusicLibrary.baseName(currentFolder);
            clickable = true;
        } else {
            title = "本地音乐";
            clickable = false;
        }
        headerTitle.setText(title);
        headerTitle.setClickable(clickable);
        String sub;
        if (!searchQuery.isEmpty()) {
            sub = "找到 " + tracks.size() + " 首";
        } else if (!currentFolder.isEmpty()) {
            sub = tracks.size() + " 首歌曲 · " + currentFolder;
        } else {
            sub = tracks.size() + " 首歌曲";
        }
        subtitle.setText(sub);
    }

    private void openFolder(String folder) {
        if (selecting) {
            exitSelectionMode();
        }
        currentFolder = folder == null ? "" : folder;
        clearSearchInternal();
        clearLists();
        updateHeader();
        PlaybackStateStore.saveFolder(this, currentFolder);
        loadLibraryAsync();
    }

    private void clearLists() {
        libraryLoaded = false;
        folders.clear();
        playlists.clear();
        tracks.clear();
        allFolders.clear();
        allTracks.clear();
        adapter.setPlaylists(playlists);
        adapter.setFolders(folders);
        adapter.setItems(tracks);
    }

    private void navigateUp() {
        if (!currentFolder.isEmpty()) {
            openFolder(MusicLibrary.parentOf(currentFolder));
        }
    }

    // ---------------------------------------------------------------- list rows

    private void onRowClick(int position) {
        int fc = folders.size();
        if (position < fc) {
            if (!selecting) {
                openFolder(folders.get(position).path);
            }
            return;
        }
        int idx = position - fc;
        if (idx >= 0 && idx < tracks.size()) {
            if (selecting) {
                adapter.toggleSelected(tracks.get(idx));
                updateSelectionUi();
            } else if (player != null) {
                queueOwner = OWNER_HOME;
                player.setQueue(tracks);
                player.playAt(idx);
            }
        }
    }

    private void onRowLongClick(int position) {
        int fc = folders.size();
        if (position < fc) {
            if (!selecting) {
                showFolderOptions(folders.get(position));
            }
            return;
        }
        int idx = position - fc;
        if (idx >= 0 && idx < tracks.size()) {
            if (selecting) {
                adapter.toggleSelected(tracks.get(idx));
                updateSelectionUi();
            } else {
                showTrackOptions(tracks.get(idx));
            }
        }
    }

    // ------------------------------------------------------------- track options

    private void showTrackOptions(final Track t) {
        final List<String> items = new ArrayList<>();
        items.add("重命名");
        items.add("歌词");
        items.add("添加到歌单");
        if (currentPlaylist != null) {
            items.add("从歌单移除");
        }
        items.add("删除");
        items.add("多选");
        items.add("歌曲信息");
        final String[] arr = items.toArray(new String[0]);
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle(t.title)
                .setItems(arr, (d, which) -> {
                    String label = arr[which];
                    if ("重命名".equals(label)) {
                        showRenameDialog(t);
                    } else if ("歌词".equals(label)) {
                        showLyricsDialog(t);
                    } else if ("添加到歌单".equals(label)) {
                        List<Track> one = new ArrayList<>();
                        one.add(t);
                        showAddToPlaylistDialog(one);
                    } else if ("从歌单移除".equals(label)) {
                        if (currentPlaylist != null) {
                            Playlists.removeFromPlaylist(this, currentPlaylist, t);
                            toast("已从歌单移除");
                            loadLibraryAsync();
                        }
                    } else if ("删除".equals(label)) {
                        confirmDelete(t);
                    } else if ("多选".equals(label)) {
                        enterSelectionMode(t);
                    } else {
                        showTrackInfo(t);
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private interface TextCallback {
        void onText(String text);
    }

    private void showInputDialog(String title, String initial, String hint, String positive,
                                 final TextCallback callback) {
        View view = getLayoutInflater().inflate(R.layout.dialog_rename, null);
        TextView hintView = view.findViewById(R.id.dialogHint);
        hintView.setText(hint);
        final EditText input = view.findViewById(R.id.inputName);
        input.setText(initial == null ? "" : initial);
        if (input.getText().length() > 0) {
            input.setSelection(input.getText().length());
        }
        final AlertDialog dialog = new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle(title)
                .setView(view)
                .setPositiveButton(positive, null)
                .setNegativeButton("取消", null)
                .create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String text = input.getText().toString().trim();
            if (text.isEmpty()) {
                toast("名称不能为空");
                return;
            }
            dialog.dismiss();
            callback.onText(text);
        });
    }

    private void showFolderOptions(final MusicLibrary.FolderInfo folder) {
        final String[] items = {"打开", "重命名", "删除目录"};
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle(folder.name)
                .setItems(items, (d, which) -> {
                    if (which == 0) {
                        openFolder(folder.path);
                    } else if (which == 1) {
                        showRenameFolderDialog(folder);
                    } else {
                        confirmDeleteFolder(folder);
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void showRenameFolderDialog(final MusicLibrary.FolderInfo folder) {
        showInputDialog("重命名目录", folder.name,
                "输入新的目录名称（目录内歌曲、歌词、封面与歌单记录会一并迁移）", "保存", name -> {
                    try {
                        MusicLibrary.renameFolder(this, folder.path, name);
                        toast("已重命名为「" + name + "」");
                        loadLibraryAsync();
                    } catch (Exception e) {
                        toast("重命名失败：" + (e.getMessage() != null ? e.getMessage() : "未知错误"));
                    }
                });
    }

    private void confirmDeleteFolder(final MusicLibrary.FolderInfo folder) {
        if (folder.count > 0 || folder.subCount > 0) {
            toast("目录内还有歌曲或子目录，请先移出");
            return;
        }
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("删除目录")
                .setMessage("将删除空目录「" + folder.name + "」，确定吗？")
                .setPositiveButton("删除", (d, w) -> {
                    try {
                        MusicLibrary.deleteFolder(this, folder.path);
                        toast("已删除目录「" + folder.name + "」");
                        loadLibraryAsync();
                    } catch (Exception e) {
                        toast("删除失败：" + (e.getMessage() != null ? e.getMessage() : "未知错误"));
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    // --------------------------------------------------------------- playlists

    private void showPlaylistOptions(final Playlists.Info p) {
        final boolean fixed = p.favorite || p.recent;
        final String[] items = fixed
                ? new String[]{"打开", "清空列表"}
                : new String[]{"打开", "重命名", "删除歌单"};
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle(p.name)
                .setItems(items, (d, which) -> {
                    if (which == 0) {
                        openPlaylistDetail(p.id);
                    } else if (fixed) {
                        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                                .setTitle("清空列表")
                                .setMessage("将清空「" + p.name + "」里的全部"
                                        + (p.recent ? "播放记录" : "歌曲") + "（不删除文件），确定吗？")
                                .setPositiveButton("清空", (dd, ww) -> {
                                    Playlists.clearPlaylist(this, p.id);
                                    toast("已清空「" + p.name + "」");
                                    loadPlaylistsAsync();
                                    if (p.id.equals(currentPlaylist)) {
                                        loadPlaylistDetailAsync();
                                    }
                                })
                                .setNegativeButton("取消", null)
                                .show();
                    } else if (which == 1) {
                        showInputDialog("重命名歌单", p.name, "输入新的歌单名称", "保存", name -> {
                            if (Playlists.rename(this, p.id, name)) {
                                toast("已重命名为「" + name + "」");
                                loadPlaylistsAsync();
                                if (p.id.equals(currentPlaylist)) {
                                    playlistBackTitle.setText("‹ " + name);
                                }
                            } else {
                                toast("重命名失败：名称已存在或无效");
                            }
                        });
                    } else {
                        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                                .setTitle("删除歌单")
                                .setMessage("将删除歌单「" + p.name + "」（不删除歌曲文件），确定吗？")
                                .setPositiveButton("删除", (dd, ww) -> {
                                    Playlists.delete(this, p.id);
                                    toast("已删除歌单「" + p.name + "」");
                                    if (p.id.equals(currentPlaylist)) {
                                        closePlaylistDetail();
                                    }
                                    loadPlaylistsAsync();
                                })
                                .setNegativeButton("取消", null)
                                .show();
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void showAddToPlaylistDialog(final List<Track> targets) {
        if (targets == null || targets.isEmpty()) {
            toast("请先选择歌曲");
            return;
        }
        List<Playlists.Info> infos = Playlists.listInfos(this);
        final List<Playlists.Info> userLists = new ArrayList<>();
        for (Playlists.Info info : infos) {
            if (!info.recent) { // "最近播放" is automatic, not a manual target
                userLists.add(info);
            }
        }
        final String[] items = new String[userLists.size() + 1];
        for (int i = 0; i < userLists.size(); i++) {
            items[i] = userLists.get(i).name + "（" + userLists.get(i).count + " 首）";
        }
        items[items.length - 1] = "＋ 新建歌单…";
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("添加到歌单（" + targets.size() + " 首）")
                .setItems(items, (d, which) -> {
                    if (which == items.length - 1) {
                        showInputDialog("新建歌单", "", "输入歌单名称，创建后添加所选歌曲", "创建并添加", name -> {
                            String id = Playlists.create(this, name);
                            if (id == null) {
                                toast("歌单已存在或名称无效");
                                return;
                            }
                            int n = Playlists.addToPlaylist(this, id, targets);
                            toast("已添加 " + n + " 首到「" + name + "」");
                            loadPlaylistsAsync();
                        });
                    } else {
                        Playlists.Info p = userLists.get(which);
                        int n = Playlists.addToPlaylist(this, p.id, targets);
                        toast(n == 0 ? "歌曲已在该歌单中" : "已添加 " + n + " 首到「" + p.name + "」");
                        loadPlaylistsAsync();
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void addSelectedToPlaylist() {
        List<Track> selected = selectedTracks();
        if (selected.isEmpty()) {
            toast("请先选择歌曲");
            return;
        }
        showAddToPlaylistDialog(selected);
    }

    // ------------------------------------------------------------- move / select

    private List<Track> selectedTracks() {
        Set<String> paths = adapter.getSelectedPaths();
        List<Track> out = new ArrayList<>();
        for (Track t : tracks) {
            if (paths.contains(t.path)) {
                out.add(t);
            }
        }
        return out;
    }

    private void enterSelectionMode(Track initial) {
        selecting = true;
        adapter.setSelectionMode(true);
        if (initial != null) {
            adapter.toggleSelected(initial);
        }
        topBar.setVisibility(View.GONE);
        searchBar.setVisibility(View.GONE);
        selectBar.setVisibility(View.VISIBLE);
        selectBottomBar.setVisibility(View.VISIBLE);
        updateMiniVisibility();
        updateSelectionUi();
        Log.i(TAG, "selection mode on");
    }

    private void exitSelectionMode() {
        if (!selecting) {
            return;
        }
        selecting = false;
        adapter.setSelectionMode(false);
        selectBar.setVisibility(View.GONE);
        selectBottomBar.setVisibility(View.GONE);
        topBar.setVisibility(View.VISIBLE);
        searchBar.setVisibility(View.VISIBLE);
        updateMiniVisibility();
        updateHeader();
    }

    private void updateSelectionUi() {
        int n = adapter.selectedCount();
        selectTitle.setText("已选 " + n + " 首");
        boolean all = !tracks.isEmpty() && n == tracks.size();
        btnSelectAll.setText(all ? "取消全选" : "全选");
        float alpha = n > 0 ? 1f : 0.4f;
        btnDeleteSelected.setAlpha(alpha);
        btnPlaylistSelected.setAlpha(alpha);
    }

    private void toggleSelectAll() {
        if (tracks.isEmpty()) {
            return;
        }
        if (adapter.selectedCount() == tracks.size()) {
            adapter.clearSelection();
        } else {
            adapter.selectAll(tracks);
        }
        updateSelectionUi();
    }

    private void confirmDeleteSelected() {
        final List<Track> selected = selectedTracks();
        if (selected.isEmpty()) {
            toast("请先选择歌曲");
            return;
        }
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("删除歌曲")
                .setMessage("将删除选中的 " + selected.size() + " 首歌曲，确定吗？")
                .setPositiveButton("删除", (d, w) -> {
                    int ok = 0;
                    for (Track t : selected) {
                        String path = t.path;
                        if (MusicLibrary.delete(this, t)) {
                            if (player != null) {
                                player.onTrackDeleted(path);
                            }
                            ok++;
                        }
                    }
                    toast("已删除 " + ok + " 首");
                    Log.i(TAG, "batch delete done: " + ok + "/" + selected.size());
                    exitSelectionMode();
                    loadLibraryAsync();
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void showRenameDialog(final Track t) {
        View view = getLayoutInflater().inflate(R.layout.dialog_rename_track, null);
        final EditText input = view.findViewById(R.id.inputName);
        final EditText inputArtist = view.findViewById(R.id.inputArtist);
        input.setText(t.title);
        input.setSelection(input.getText().length());
        inputArtist.setText(normalizeArtist(t.artist));
        final AlertDialog dialog = new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("重命名")
                .setView(view)
                .setPositiveButton("保存", null)
                .setNegativeButton("取消", null)
                .create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String name = input.getText().toString().trim();
            if (name.isEmpty()) {
                toast("歌曲名不能为空");
                return;
            }
            String artist = inputArtist.getText().toString().trim();
            boolean nameChanged = !name.equals(t.title);
            boolean artistChanged = !artist.equals(normalizeArtist(t.artist));
            if (!nameChanged && !artistChanged) {
                dialog.dismiss();
                return;
            }
            if (nameChanged) {
                try {
                    MusicLibrary.rename(this, t, name);
                } catch (Exception e) {
                    Log.w(TAG, "rename failed: " + t.path, e);
                    toast("重命名失败：" + (e.getMessage() != null ? e.getMessage() : "未知错误"));
                    return;
                }
                // Keep the metadata song title in sync with the renamed track title.
                t.songTitle = t.title;
            }
            if (nameChanged || artistChanged) {
                MusicLibrary.setTrackMeta(this, new File(t.path), t.title,
                        t.songTitle == null ? "" : t.songTitle, artist);
                t.artist = artist.isEmpty() ? "未知歌手" : artist;
            }
            dialog.dismiss();
            if (player != null) {
                player.onTrackRenamed(t);
            }
            loadLibraryAsync();
            toast(nameChanged ? "已重命名为「" + t.title + "」" : "已更新歌手「" + t.artist + "」");
        });
    }

    private static String normalizeArtist(String artist) {
        if (artist == null) {
            return "";
        }
        String a = artist.trim();
        return "未知歌手".equals(a) ? "" : a;
    }

    private void confirmDelete(final Track t) {
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("删除歌曲")
                .setMessage("将删除「" + t.title + "」的文件，确定吗？")
                .setPositiveButton("删除", (d, w) -> {
                    String path = t.path;
                    if (!MusicLibrary.delete(this, t)) {
                        toast("删除失败：文件无法删除");
                        return;
                    }
                    if (player != null) {
                        player.onTrackDeleted(path);
                    }
                    loadLibraryAsync();
                    toast("已删除「" + t.title + "」");
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void showTrackInfo(final Track t) {
        File f = new File(t.path);
        String ext = "";
        int dot = f.getName().lastIndexOf('.');
        if (dot > 0) {
            ext = f.getName().substring(dot + 1).toUpperCase();
        }
        StringBuilder sb = new StringBuilder();
        sb.append("音乐名称：").append(t.title);
        if (t.songTitle != null && !t.songTitle.isEmpty()) {
            sb.append("\n歌曲名称：").append(t.songTitle);
        }
        sb.append("\n歌手/作曲：").append(t.artist);
        sb.append("\n时长：").append(TrackAdapter.formatClock(t.durationMs));
        sb.append("\n格式：").append(ext.isEmpty() ? "未知" : ext);
        sb.append("\n大小：").append(formatSize(f.length()));
        sb.append("\n文件名：").append(f.getName());
        if (Playlists.isFavorite(this, t)) {
            sb.append("\n收藏：已在「").append(Playlists.FAV_NAME).append("」");
        }
        String msg = sb.toString();
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("歌曲信息")
                .setMessage(msg)
                .setPositiveButton("关闭", null)
                .show();
    }

    private static String formatSize(long bytes) {
        if (bytes <= 0) {
            return "0 B";
        }
        double v = bytes;
        String[] units = {"B", "KB", "MB", "GB"};
        int u = 0;
        while (v >= 1024 && u < units.length - 1) {
            v /= 1024.0;
            u++;
        }
        return u == 0 ? bytes + " B" : String.format(Locale.ROOT, "%.1f %s", v, units[u]);
    }

    private static String indent(int depth) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < depth; i++) {
            sb.append("　");
        }
        return sb.toString();
    }

    // ------------------------------------------------------------------ settings

    private void showSettings() {
        if (importing) {
            toast("正在导入，请稍候…");
            return;
        }
        final String fmt = MusicLibrary.getImportFormat(this).toUpperCase();
        final String themeLabel = AppTheme.isDark(this) ? "深色" : "浅色";
        final String[] items = {
                "导入文件（可多选）",
                "导入文件夹（自动检索 MP3 / WAV / FLAC）",
                "链接导入（B 站视频链接，可批量）",
                "导入格式：" + fmt + "（WAV / MP3）",
                "主题：" + themeLabel + "（浅色 / 深色）",
                "局域网同步（发现 / 配对 / 连接）",
                "清空播放列表",
        };
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("设置")
                .setItems(items, (d, which) -> {
                    if (which == 0) {
                        pickFiles();
                    } else if (which == 1) {
                        pickFolder();
                    } else if (which == 2) {
                        showLinkDialog();
                    } else if (which == 3) {
                        showFormatDialog();
                    } else if (which == 4) {
                        showThemeDialog();
                    } else if (which == 5) {
                        startActivity(new Intent(MainActivity.this, SyncActivity.class));
                    } else {
                        confirmClear();
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void showThemeDialog() {
        final String cur = AppTheme.getMode(this);
        final String[] labels = {"浅色（默认）", "深色"};
        int checked = AppTheme.DARK.equals(cur) ? 1 : 0;
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("主题")
                .setSingleChoiceItems(labels, checked, (d, which) -> {
                    d.dismiss();
                    applyThemeMode(which == 1 ? AppTheme.DARK : AppTheme.LIGHT);
                })
                .setNegativeButton("取消", null)
                .show();
    }

    /** Switch light/dark theme; playback lives in the service so it keeps going untouched. */
    private void applyThemeMode(String mode) {
        if (mode.equals(AppTheme.getMode(this))) {
            return;
        }
        AppTheme.setMode(this, mode);
        Log.i(TAG, "theme changed to " + mode + ", recreating activity");
        recreate();
    }

    private void showFormatDialog() {
        final String cur = MusicLibrary.getImportFormat(this);
        final String[] labels = {"WAV（无损 PCM，默认）", "MP3（320 kbps）"};
        int checked = "mp3".equals(cur) ? 1 : 0;
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("链接导入输出格式")
                .setSingleChoiceItems(labels, checked, (d, which) -> {
                    String fmt = which == 1 ? "mp3" : "wav";
                    MusicLibrary.setImportFormat(this, fmt);
                    d.dismiss();
                    toast("导入格式已设为 " + fmt.toUpperCase());
                })
                .setNegativeButton("取消", null)
                .show();
    }

    // ------------------------------------------------------------- folder picker

    private interface FolderCallback {
        void onPicked(String folder);
    }

    /** Choose any existing folder (nested, indented) or create a new one under the current folder. */
    private void showFolderPicker(String title, final FolderCallback cb) {
        final List<MusicLibrary.FolderInfo> dests = MusicLibrary.allFolders(this);
        final String[] items = new String[dests.size() + 2];
        items[0] = "音乐根目录";
        for (int i = 0; i < dests.size(); i++) {
            MusicLibrary.FolderInfo f = dests.get(i);
            items[i + 1] = indent(f.depth) + f.name + "（" + f.count + " 首）";
        }
        items[items.length - 1] = "＋ 新建目录…";
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle(title)
                .setItems(items, (d, which) -> {
                    if (which == items.length - 1) {
                        showInputDialog("新建目录", "", "输入目录名称（创建在当前目录）", "创建", name -> {
                            try {
                                File dir = MusicLibrary.createFolder(this, currentFolder, name);
                                cb.onPicked(MusicLibrary.relKey(this, dir));
                            } catch (Exception e) {
                                toast("创建目录失败：" + (e.getMessage() != null ? e.getMessage() : "未知错误"));
                            }
                        });
                    } else if (which == 0) {
                        cb.onPicked("");
                    } else {
                        cb.onPicked(dests.get(which - 1).path);
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void showLinkDialog() {
        View view = getLayoutInflater().inflate(R.layout.dialog_link, null);
        final EditText input = view.findViewById(R.id.inputLink);
        final CheckBox allPages = view.findViewById(R.id.checkAllPages);
        TextView note = view.findViewById(R.id.linkNote);
        final TextView folderView = view.findViewById(R.id.linkFolder);
        final String[] target = {currentFolder};
        folderView.setText("保存到：" + (target[0].isEmpty() ? "音乐根目录" : target[0]));
        view.findViewById(R.id.linkFolderRow).setOnClickListener(v -> showFolderPicker("保存到", path -> {
            target[0] = path;
            folderView.setText("保存到：" + (path.isEmpty() ? "音乐根目录" : path));
        }));
        final String fmt = MusicLibrary.getImportFormat(this).toUpperCase();
        note.setText("当前输出格式：" + fmt + "（可在设置 → 导入格式中切换 WAV / MP3）。"
                + "每行一条链接可批量导入，分享文本自动提取网址；解析后会先弹出确认弹窗（可修改歌曲名），"
                + "确认后再下载并保存到所选目录、抓取封面；中间文件无论成功失败都会自动删除；"
                + "带 ?p=N 的链接只导入该 P，勾选后导入全部。");
        final AlertDialog dialog = new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("链接导入")
                .setView(view)
                .setPositiveButton("导入", null)
                .setNegativeButton("取消", null)
                .create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String link = input.getText().toString().trim();
            if (link.isEmpty()) {
                toast("请输入 B 站视频链接");
                return;
            }
            dialog.dismiss();
            startLinkImport(link, allPages.isChecked(), target[0]);
        });
    }

    private void startLinkImport(final String link, final boolean allPages, final String targetFolder) {
        if (importing) {
            return;
        }
        setImporting(true, "正在解析链接…");
        final Context appCtx = getApplicationContext();
        new Thread(() -> {
            final BiliLinkImporter.Plan plan = BiliLinkImporter.prepare(appCtx, link, allPages);
            Log.i(TAG, "link prepare done: items=" + plan.items.size() + " failed=" + plan.failed);
            runOnUiThread(() -> {
                setImporting(false, null);
                if (plan.items.isEmpty()) {
                    showLinkErrors("导入失败", joinErrors(plan.errors));
                    return;
                }
                showLinkConfirmDialog(plan, targetFolder);
            });
        }, "import-link-prepare").start();
    }

    /** Confirm parsed video info (title / song name / artist / duration) before downloading. */
    private void showLinkConfirmDialog(final BiliLinkImporter.Plan plan, final String targetFolder) {
        final String fmt = MusicLibrary.getImportFormat(this).toUpperCase();
        final String where = targetFolder.isEmpty() ? "音乐根目录" : "「" + targetFolder + "」";
        String summary = "解析到 " + plan.items.size() + " 首 · 输出格式 " + fmt + " · 保存到 " + where
                + "\n可修改：歌曲名（列表显示）/ 歌曲名称（歌曲信息）/ 歌手/作曲，确认后开始下载并转换";
        if (plan.failed > 0) {
            summary += "\n另有 " + plan.failed + " 条链接解析失败，完成后会提示原因";
        }
        showImportConfirmDialog("确认导入", summary, (box, edits) -> {
            for (BiliLinkImporter.Item it : plan.items) {
                StringBuilder info = new StringBuilder();
                info.append(fmt).append(" · ").append(TrackAdapter.formatClock(it.durationMs));
                if (it.pageCount > 1) {
                    info.append(" · 第 ").append(it.page).append(" P");
                }
                if (it.artist != null && !it.artist.isEmpty()) {
                    info.append(" · 歌手：").append(it.artist);
                }
                edits.add(addConfirmRow(box, it.rawName, info.toString(),
                        it.rawName, it.songTitle, it.artist));
            }
        }, edits -> {
            for (int i = 0; i < plan.items.size() && i < edits.size(); i++) {
                BiliLinkImporter.Item it = plan.items.get(i);
                ConfirmEdit e = edits.get(i);
                String display = e.display.getText().toString().trim();
                if (!display.isEmpty()) {
                    it.rawName = display;
                }
                String song = e.song.getText().toString().trim();
                if (!song.isEmpty()) {
                    it.songTitle = song;
                }
                String artist = e.artist.getText().toString().trim();
                if (!artist.isEmpty()) {
                    it.artist = artist;
                }
            }
            startLinkExecute(plan, targetFolder);
        });
    }

    private void startLinkExecute(final BiliLinkImporter.Plan plan, final String targetFolder) {
        if (importing) {
            return;
        }
        setImporting(true, "正在准备下载…");
        final Context appCtx = getApplicationContext();
        new Thread(() -> {
            BiliLinkImporter.Result r = BiliLinkImporter.execute(appCtx, plan, targetFolder, text ->
                    runOnUiThread(() -> {
                        if (importing) {
                            subtitle.setText(text);
                        }
                    }));
            Log.i(TAG, "link import done: imported=" + r.imported + " failed=" + r.failed
                    + " dir=[" + targetFolder + "]");
            runOnUiThread(() -> {
                loadLibraryAsync();
                setImporting(false, null);
                String where = targetFolder.isEmpty() ? "音乐根目录" : "「" + targetFolder + "」";
                if (r.failed == 0 && r.imported > 0) {
                    toast("已导入 " + r.imported + " 首到" + where);
                } else if (r.imported > 0) {
                    showLinkErrors("部分导入成功",
                            "已导入 " + r.imported + " 首到" + where + "，失败 " + r.failed + " 首\n" + joinErrors(r.errors));
                } else {
                    showLinkErrors("导入失败", joinErrors(r.errors));
                }
            });
        }, "import-link").start();
    }

    private static String joinErrors(List<String> errors) {
        StringBuilder sb = new StringBuilder();
        int limit = Math.min(errors.size(), 4);
        for (int i = 0; i < limit; i++) {
            if (i > 0) {
                sb.append('\n');
            }
            sb.append(errors.get(i));
        }
        if (errors.size() > limit) {
            sb.append("\n… 另有 ").append(errors.size() - limit).append(" 条错误");
        }
        return sb.length() > 0 ? sb.toString() : "未知错误";
    }

    private void showLinkErrors(String title, String message) {
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle(title)
                .setMessage(message)
                .setPositiveButton("知道了", null)
                .show();
    }

    private void pickFiles() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("*/*");
        i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        i.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"audio/*"});
        if (!launchPicker(i, REQ_FILES)) {
            toast("无法打开文件选择器");
        }
    }

    private void pickFolder() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        if (!launchPicker(i, REQ_TREE)) {
            toast("无法打开文件夹选择器");
        }
    }

    /**
     * Route through AOSP DocumentsUI when it exists: some vendor file managers answer
     * ACTION_OPEN_DOCUMENT_TREE with a synthetic tree whose children cannot be queried.
     */
    private boolean launchPicker(Intent base, int requestCode) {
        Intent std = new Intent(base).setPackage("com.android.documentsui");
        if (std.resolveActivity(getPackageManager()) != null) {
            try {
                startActivityForResult(std, requestCode);
                return true;
            } catch (Exception ignored) {
            }
        }
        try {
            if (base.resolveActivity(getPackageManager()) == null) {
                return false;
            }
            startActivityForResult(base, requestCode);
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null) {
            return;
        }
        if (requestCode == REQ_FILES) {
            List<Uri> uris = new ArrayList<>();
            ClipData clip = data.getClipData();
            if (clip != null) {
                for (int i = 0; i < clip.getItemCount(); i++) {
                    uris.add(clip.getItemAt(i).getUri());
                }
            } else if (data.getData() != null) {
                uris.add(data.getData());
            }
            if (!uris.isEmpty()) {
                startImportFromUris(uris);
            }
        } else if (requestCode == REQ_TREE) {
            Uri tree = data.getData();
            if (tree != null) {
                startImportFromTree(tree);
            }
        }
    }

    private void confirmClear() {
        if (allTracks.isEmpty() && allFolders.isEmpty() && allPlaylists.isEmpty()) {
            toast("播放列表已经是空的");
            return;
        }
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("清空播放列表")
                .setMessage("将删除应用内全部歌曲、目录、歌单、歌词与封面缓存，确定吗？")
                .setPositiveButton("清空", (d, w) -> {
                    if (player != null) {
                        player.stopAndClear();
                    }
                    MusicLibrary.clear(this);
                    PlaybackStateStore.clear(this);
                    currentFolder = "";
                    currentPlaylist = null;
                    playlistDetail.setVisibility(View.GONE);
                    playlistListView.setVisibility(View.VISIBLE);
                    clearSearchInternal();
                    clearLists();
                    libraryLoaded = true;
                    updateHeader();
                    updateFavIcon();
                    disc.setCover(null);
                    toast("已清空播放列表");
                    loadPlaylistsAsync();
                    Log.i(TAG, "library cleared");
                })
                .setNegativeButton("取消", null)
                .show();
    }

    // -------------------------------------------------------------------- import

    private void startImportFromUris(final List<Uri> uris) {
        if (importing) {
            return;
        }
        setImporting(true, "正在解析文件信息…");
        new Thread(() -> {
            List<MusicLibrary.Source> sources = new ArrayList<>();
            for (Uri u : uris) {
                sources.add(new MusicLibrary.Source(u, MusicLibrary.queryName(this, u)));
            }
            prepareSources(sources);
        }, "import-files").start();
    }

    private void startImportFromTree(final Uri treeUri) {
        if (importing) {
            return;
        }
        Log.i(TAG, "tree uri=" + treeUri);
        setImporting(true, "正在检索文件夹…");
        new Thread(() -> {
            List<MusicLibrary.Source> sources = new ArrayList<>();
            MusicLibrary.collectTree(this, treeUri, sources);
            Log.i(TAG, "folder scan found " + sources.size() + " audio files");
            if (sources.isEmpty()) {
                final String folder = folderLabel(treeUri);
                runOnUiThread(() -> {
                    setImporting(false, null);
                    toast("「" + folder + "」里没有找到 MP3 / WAV / FLAC 文件");
                });
                return;
            }
            prepareSources(sources);
        }, "import-folder").start();
    }

    /** Parse picked files (title / artist / size / duration) then ask for confirmation (background thread). */
    private void prepareSources(final List<MusicLibrary.Source> all) {
        final List<MusicLibrary.Source> supported = new ArrayList<>();
        for (MusicLibrary.Source s : all) {
            if (MusicLibrary.isSupported(s.name)) {
                supported.add(s);
            }
        }
        if (supported.isEmpty()) {
            runOnUiThread(() -> {
                setImporting(false, null);
                toast("没有可导入的音频文件（支持 MP3 / WAV / FLAC）");
            });
            return;
        }
        for (MusicLibrary.Source s : supported) {
            MusicLibrary.inspectSource(this, s);
        }
        runOnUiThread(() -> {
            setImporting(false, null);
            showLocalImportConfirm(supported);
        });
    }

    /** Confirm parsed local file info; song name / song title / artist can be edited before importing. */
    private void showLocalImportConfirm(final List<MusicLibrary.Source> sources) {
        String summary = "解析到 " + sources.size() + " 个音频文件，确认后复制到应用音乐目录"
                + "\n可修改：歌曲名（列表显示）/ 歌曲名称（歌曲信息）/ 歌手/作曲";
        showImportConfirmDialog(sources.size() == 1 ? "确认导入" : "确认导入（" + sources.size() + " 首）",
                summary, (box, edits) -> {
                    for (MusicLibrary.Source s : sources) {
                        StringBuilder info = new StringBuilder();
                        if (s.format != null && !s.format.isEmpty()) {
                            info.append(s.format);
                        }
                        if (s.size > 0) {
                            info.append(info.length() > 0 ? " · " : "").append(formatSize(s.size));
                        }
                        if (s.durationMs > 0) {
                            info.append(info.length() > 0 ? " · " : "").append(TrackAdapter.formatClock(s.durationMs));
                        }
                        if (s.name != null && !s.name.isEmpty()) {
                            info.append(info.length() > 0 ? " · " : "").append("文件：").append(s.name);
                        }
                        edits.add(addConfirmRow(box, s.displayTitle, info.toString(),
                                s.displayTitle, s.songTitle, s.artist));
                    }
                }, edits -> {
                    for (int i = 0; i < sources.size() && i < edits.size(); i++) {
                        MusicLibrary.Source s = sources.get(i);
                        ConfirmEdit e = edits.get(i);
                        String display = e.display.getText().toString().trim();
                        if (!display.isEmpty()) {
                            s.displayTitle = display;
                        }
                        String song = e.song.getText().toString().trim();
                        if (!song.isEmpty()) {
                            s.songTitle = song;
                        }
                        String artist = e.artist.getText().toString().trim();
                        if (!artist.isEmpty()) {
                            s.artist = artist;
                        }
                    }
                    startConfirmedImport(sources);
                });
    }

    private void startConfirmedImport(final List<MusicLibrary.Source> sources) {
        if (importing) {
            return;
        }
        setImporting(true, "正在导入 0/" + sources.size());
        new Thread(() -> doImport(sources), "import-files").start();
    }

    private static String folderLabel(Uri treeUri) {
        try {
            String id = android.provider.DocumentsContract.getTreeDocumentId(treeUri);
            int idx = id.lastIndexOf(':');
            String name = idx >= 0 ? id.substring(idx + 1) : id;
            int slash = name.lastIndexOf('/');
            if (slash >= 0) {
                name = name.substring(slash + 1);
            }
            if (name.isEmpty()) {
                name = id;
            }
            return ellipsize(name, 20);
        } catch (Exception e) {
            return "所选文件夹";
        }
    }

    /** Runs on a background thread; callbacks hop back to the UI thread. */
    private void doImport(List<MusicLibrary.Source> sources) {
        final MusicLibrary.ImportResult r = MusicLibrary.importSources(this, sources, (done, total, name) -> {
            final String label = "正在导入 " + done + "/" + total + " · " + ellipsize(name, 14);
            runOnUiThread(() -> {
                if (importing) {
                    subtitle.setText(label);
                }
            });
        });
        Log.i(TAG, "import done: imported=" + r.imported + " skipped=" + r.skipped + " failed=" + r.failed);
        runOnUiThread(() -> {
            loadLibraryAsync();
            setImporting(false, null);
            StringBuilder sb = new StringBuilder("已导入 " + r.imported + " 首");
            if (r.skipped > 0) {
                sb.append("，跳过 ").append(r.skipped).append(" 个");
            }
            if (r.failed > 0) {
                sb.append("，失败 ").append(r.failed).append(" 个");
            }
            toast(sb.toString());
        });
    }

    private void setImporting(boolean on, String text) {
        importing = on;
        btnSettings.setEnabled(!on);
        if (on) {
            subtitle.setText(text != null ? text : "正在导入…");
        } else {
            updateHeader();
        }
    }

    // ------------------------------------------------------- import confirmation

    /** Editable fields of one confirm row: list name / song title (info) / artist. */
    private static final class ConfirmEdit {
        EditText display;
        EditText song;
        EditText artist;
    }

    private interface ConfirmRows {
        void bind(LinearLayout box, List<ConfirmEdit> edits);
    }

    private interface ConfirmDone {
        void onConfirm(List<ConfirmEdit> edits);
    }

    private int dpToPx(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    /**
     * Shared confirmation dialog for external imports: shows the parsed info and lets the user
     * edit list name / song title / artist before anything is copied or downloaded.
     */
    private void showImportConfirmDialog(String title, String summary, ConfirmRows rows, ConfirmDone done) {
        View view = getLayoutInflater().inflate(R.layout.dialog_import_confirm, null);
        TextView summaryView = view.findViewById(R.id.confirmSummary);
        LinearLayout box = view.findViewById(R.id.confirmList);
        summaryView.setText(summary);
        final List<ConfirmEdit> edits = new ArrayList<>();
        rows.bind(box, edits);
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle(title)
                .setView(view)
                .setPositiveButton("导入", (d, w) -> done.onConfirm(edits))
                .setNegativeButton("取消", null)
                .show();
    }

    /** One editable row: title, parsed info line and three editable fields. */
    private ConfirmEdit addConfirmRow(LinearLayout parent, String title, String info,
                                      String displayTitle, String songTitle, String artist) {
        int textColor = AppTheme.color(this, R.attr.appText);
        int mutedColor = AppTheme.color(this, R.attr.appMuted);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.VERTICAL);
        row.setPadding(0, dpToPx(10), 0, dpToPx(10));
        TextView tvTitle = new TextView(this);
        tvTitle.setText(title == null ? "" : title);
        tvTitle.setTextColor(textColor);
        tvTitle.setTextSize(14);
        tvTitle.setTypeface(null, android.graphics.Typeface.BOLD);
        tvTitle.setMaxLines(2);
        tvTitle.setEllipsize(android.text.TextUtils.TruncateAt.END);
        row.addView(tvTitle);
        if (info != null && !info.isEmpty()) {
            TextView tvInfo = new TextView(this);
            tvInfo.setText(info);
            tvInfo.setTextColor(mutedColor);
            tvInfo.setTextSize(11);
            tvInfo.setPadding(0, dpToPx(3), 0, 0);
            row.addView(tvInfo);
        }
        ConfirmEdit edit = new ConfirmEdit();
        edit.display = addConfirmField(row, "歌曲名", "列表显示的名称（可修改）", displayTitle, textColor, mutedColor);
        edit.song = addConfirmField(row, "歌曲名称", "歌曲信息中的歌曲名称（可修改）", songTitle, textColor, mutedColor);
        edit.artist = addConfirmField(row, "歌手/作曲", "歌手或作曲者（可修改）", artist, textColor, mutedColor);
        parent.addView(row);
        return edit;
    }

    private EditText addConfirmField(LinearLayout parent, String labelText, String hint, String value,
                                     int textColor, int mutedColor) {
        LinearLayout line = new LinearLayout(this);
        line.setOrientation(LinearLayout.HORIZONTAL);
        line.setGravity(android.view.Gravity.CENTER_VERTICAL);
        line.setPadding(0, dpToPx(6), 0, 0);
        TextView label = new TextView(this);
        label.setText(labelText);
        label.setTextColor(mutedColor);
        label.setTextSize(12);
        line.addView(label);
        EditText et = new EditText(this);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        lp.leftMargin = dpToPx(8);
        et.setLayoutParams(lp);
        et.setText(value == null ? "" : value);
        et.setHint(hint);
        et.setSingleLine(true);
        et.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(60)});
        et.setTextSize(14);
        et.setTextColor(textColor);
        et.setHintTextColor(mutedColor);
        et.setBackgroundResource(R.drawable.bg_field);
        et.setPadding(dpToPx(10), dpToPx(8), dpToPx(10), dpToPx(8));
        et.setInputType(android.text.InputType.TYPE_CLASS_TEXT);
        et.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_DONE);
        line.addView(et);
        parent.addView(line);
        return et;
    }

    // -------------------------------------------------------------- player page

    // ---------------------------------------------------------------- tabs

    private void switchTab(int tab) {
        if (tab == currentTab) {
            if (tab == TAB_PLAYLIST && currentPlaylist != null) {
                closePlaylistDetail();
            }
            return;
        }
        if (selecting) {
            exitSelectionMode();
        }
        currentTab = tab;
        homePage.setVisibility(tab == TAB_HOME ? View.VISIBLE : View.GONE);
        playlistPage.setVisibility(tab == TAB_PLAYLIST ? View.VISIBLE : View.GONE);
        playerPage.setVisibility(tab == TAB_PLAYER ? View.VISIBLE : View.GONE);
        updateTabUi();
        updateMiniVisibility();
        if (tab == TAB_PLAYLIST) {
            loadPlaylistsAsync();
        } else if (tab == TAB_PLAYER) {
            updatePlayerEmpty();
            updateFavIcon();
            updateProgress();
            updateLyricsPosition();
        }
    }

    private void updateTabUi() {
        int active = AppTheme.color(this, R.attr.appText);
        int idle = AppTheme.color(this, R.attr.appMuted);
        boolean home = currentTab == TAB_HOME;
        boolean playerTab = currentTab == TAB_PLAYER;
        boolean list = currentTab == TAB_PLAYLIST;
        tabHomeIcon.setImageTintList(ColorStateList.valueOf(home ? active : idle));
        tabHomeLabel.setTextColor(home ? active : idle);
        tabPlayerIcon.setImageTintList(ColorStateList.valueOf(playerTab ? active : idle));
        tabPlayerLabel.setTextColor(playerTab ? active : idle);
        tabPlaylistIcon.setImageTintList(ColorStateList.valueOf(list ? active : idle));
        tabPlaylistLabel.setTextColor(list ? active : idle);
    }

    private void updateMiniVisibility() {
        boolean hasTrack = player != null && player.getTrack() != null;
        boolean show = hasTrack && !selecting && currentTab != TAB_PLAYER;
        miniPlayer.setVisibility(show ? View.VISIBLE : View.GONE);
    }

    private void updatePlayerEmpty() {
        boolean has = player != null && player.getTrack() != null;
        playerOverlay.setVisibility(has ? View.VISIBLE : View.GONE);
        playerEmpty.setVisibility(has ? View.GONE : View.VISIBLE);
    }

    private void updateFavIcon() {
        Track cur = player != null ? player.getTrack() : null;
        boolean fav = cur != null && Playlists.isFavorite(this, cur);
        playerFav.setImageResource(fav ? R.drawable.ic_heart : R.drawable.ic_heart_outline);
        int tint = fav ? 0xFFE5484D : AppTheme.color(this, R.attr.appText);
        playerFav.setImageTintList(ColorStateList.valueOf(tint));
    }

    private void toggleFavCurrent() {
        Track cur = player != null ? player.getTrack() : null;
        if (cur == null) {
            return;
        }
        boolean added = Playlists.toggleFavorite(this, cur);
        toast(added ? "已添加到「" + Playlists.FAV_NAME + "」" : "已从「" + Playlists.FAV_NAME + "」移除");
        updateFavIcon();
        if (currentTab == TAB_PLAYLIST) {
            if (currentPlaylist != null) {
                loadPlaylistDetailAsync();
            }
            loadPlaylistsAsync();
        }
    }

    // ---------------------------------------------------------------- playlists

    private void loadPlaylistsAsync() {
        new Thread(() -> {
            final List<Playlists.Info> infos = Playlists.listInfos(this);
            runOnUiThread(() -> {
                plInfos.clear();
                plInfos.addAll(infos);
                playlistListAdapter.setPlaylists(plInfos);
                playlistSubtitle.setText(plInfos.size() + " 个歌单 · 点击空白处新建歌单");
                if (currentPlaylist != null) {
                    playlistBackTitle.setText("‹ " + Playlists.nameOf(this, currentPlaylist));
                }
            });
        }, "load-playlists").start();
    }

    private void openPlaylistDetail(String id) {
        currentPlaylist = id;
        playlistListView.setVisibility(View.GONE);
        playlistDetail.setVisibility(View.VISIBLE);
        playlistBackTitle.setText("‹ " + Playlists.nameOf(this, id));
        btnPlaylistAdd.setVisibility(Playlists.RECENT_ID.equals(id) ? View.GONE : View.VISIBLE);
        loadPlaylistDetailAsync();
    }

    private void closePlaylistDetail() {
        currentPlaylist = null;
        playlistDetail.setVisibility(View.GONE);
        playlistListView.setVisibility(View.VISIBLE);
        loadPlaylistsAsync();
    }

    private void loadPlaylistDetailAsync() {
        final String id = currentPlaylist;
        if (id == null) {
            return;
        }
        new Thread(() -> {
            final List<Track> loaded = Playlists.loadTracks(this, id);
            runOnUiThread(() -> {
                if (!id.equals(currentPlaylist)) {
                    return;
                }
                playlistTracks.clear();
                playlistTracks.addAll(loaded);
                playlistTracksAdapter.setItems(playlistTracks);
                boolean recent = Playlists.RECENT_ID.equals(id);
                if (recent) {
                    playlistDetailSubtitle.setText(loaded.size() + " 首歌曲 · 自动记录最近 "
                            + Playlists.RECENT_LIMIT + " 首 · 点击播放（歌单内循环）· 左滑删除");
                    playlistTracksEmpty.setText("还没有播放记录\n播放过的歌曲会出现在这里");
                } else {
                    playlistDetailSubtitle.setText(loaded.size() + " 首歌曲 · 点击播放（歌单内循环）· 左滑删除");
                    playlistTracksEmpty.setText("歌单里还没有歌曲\n点右上角 ＋ 从主页添加歌曲");
                }
                playlistTracksEmpty.setVisibility(loaded.isEmpty() ? View.VISIBLE : View.GONE);
                playlistTracksList.setVisibility(loaded.isEmpty() ? View.GONE : View.VISIBLE);
                if (player != null && (OWNER_PLAYLIST_PREFIX + id).equals(queueOwner)) {
                    player.setQueue(playlistTracks);
                }
                refreshListState();
            });
        }, "load-playlist-tracks").start();
    }

    private void onPlaylistTrackClick(int position) {
        if (playlistTracksAdapter.hasSwipeOpen()) {
            playlistTracksAdapter.closeSwipe();
            return;
        }
        if (player == null || currentPlaylist == null) {
            return;
        }
        if (position < 0 || position >= playlistTracks.size()) {
            return;
        }
        queueOwner = OWNER_PLAYLIST_PREFIX + currentPlaylist;
        player.setQueue(playlistTracks);
        player.playAt(position);
    }

    private void showPlaylistTrackOptions(final Track t) {
        playlistTracksAdapter.closeSwipe();
        final String[] items = {"从歌单移除", "歌曲信息"};
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle(t.title)
                .setItems(items, (d, which) -> {
                    if (which == 0) {
                        removeFromCurrentPlaylist(t);
                    } else {
                        showTrackInfo(t);
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void removeFromCurrentPlaylist(final Track t) {
        final String id = currentPlaylist;
        if (id == null) {
            return;
        }
        if (Playlists.removeFromPlaylist(this, id, t)) {
            toast("已从歌单移除");
            loadPlaylistDetailAsync();
            loadPlaylistsAsync();
        }
    }

    private void showCreatePlaylistDialog() {
        showInputDialog("新建歌单", "", "输入歌单名称", "创建", name -> {
            String id = Playlists.create(this, name);
            if (id == null) {
                toast("歌单已存在或名称无效");
                return;
            }
            toast("已创建歌单「" + name + "」");
            loadPlaylistsAsync();
        });
    }

    /** Add songs from the home library as links in the open playlist. */
    private void showAddFromHomeDialog() {
        final String id = currentPlaylist;
        if (id == null) {
            return;
        }
        if (Playlists.RECENT_ID.equals(id)) {
            toast("最近播放自动记录，无需手动添加");
            return;
        }
        new Thread(() -> {
            final List<Track> all = MusicLibrary.loadAll(this);
            final List<Track> existing = Playlists.loadTracks(this, id);
            final Set<String> have = new HashSet<>();
            for (Track t : existing) {
                have.add(t.path);
            }
            final List<Track> candidates = new ArrayList<>();
            for (Track t : all) {
                if (!have.contains(t.path)) {
                    candidates.add(t);
                }
            }
            runOnUiThread(() -> {
                if (!id.equals(currentPlaylist)) {
                    return;
                }
                if (all.isEmpty()) {
                    toast("主页还没有歌曲");
                    return;
                }
                if (candidates.isEmpty()) {
                    toast("主页歌曲已全部在歌单中");
                    return;
                }
                final String[] labels = new String[candidates.size()];
                for (int i = 0; i < candidates.size(); i++) {
                    labels[i] = candidates.get(i).title;
                }
                final boolean[] checked = new boolean[candidates.size()];
                new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                        .setTitle("从主页添加歌曲（" + candidates.size() + "）")
                        .setMultiChoiceItems(labels, checked, (d, which, isChecked) -> checked[which] = isChecked)
                        .setPositiveButton("添加", (d, w) -> {
                            List<Track> picked = new ArrayList<>();
                            for (int i = 0; i < candidates.size(); i++) {
                                if (checked[i]) {
                                    picked.add(candidates.get(i));
                                }
                            }
                            if (picked.isEmpty()) {
                                toast("未选择歌曲");
                                return;
                            }
                            int n = Playlists.addToPlaylist(this, id, picked);
                            toast("已添加 " + n + " 首到「" + Playlists.nameOf(this, id) + "」");
                            loadPlaylistDetailAsync();
                            loadPlaylistsAsync();
                        })
                        .setNegativeButton("取消", null)
                        .show();
            });
        }, "load-home-tracks").start();
    }

    private void showQueueDialog() {
        final List<Track> q = player != null ? player.getQueue() : new ArrayList<>();
        if (q.isEmpty()) {
            toast("播放队列为空");
            return;
        }
        final String[] names = new String[q.size()];
        for (int i = 0; i < q.size(); i++) {
            names[i] = (i + 1) + ". " + q.get(i).title;
        }
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("播放列表（" + q.size() + "）")
                .setSingleChoiceItems(names, player != null ? player.getIndex() : -1, (d, which) -> {
                    if (player != null) {
                        player.playAt(which);
                    }
                    d.dismiss();
                })
                .setNegativeButton("关闭", null)
                .show();
    }

    private void updateProgress() {
        if (player == null) {
            return;
        }
        int pos = player.getPosition();
        int dur = player.getDuration();
        if (dur <= 0) {
            Track t = player.getTrack();
            if (t != null) {
                dur = (int) t.durationMs;
            }
        }
        if (!draggingSeek && dur > 0) {
            seekBar.setProgress((int) Math.round(pos * 1000.0 / dur));
        }
        curTime.setText(TrackAdapter.formatClock(pos));
        totalTime.setText(dur > 0 ? TrackAdapter.formatClock(dur) : "00:00");
    }

    private void loadCover(Track t) {
        Bitmap bmp = CoverLoader.load(this, t);
        disc.setCover(bmp);
    }

    // ------------------------------------------------------------------- lyrics

    /** Load cached lyrics immediately; otherwise search online (10 s budget) when connected. */
    private void loadLyricsFor(final Track t) {
        cancelLyricsTask();
        lyricsSeq++;
        showLyricsPanel(false);
        LyricsRepository.Cached cached = LyricsRepository.loadCache(this, t);
        if (cached != null) {
            applyLyrics(t, cached);
            return;
        }
        if (!LyricsRepository.isOnline(this)) {
            Log.i(TAG, "lyrics skip: offline, track=" + t.title);
            return;
        }
        final int seq = lyricsSeq;
        final AtomicBoolean cancel = new AtomicBoolean(false);
        lyricsTaskCancel = cancel;
        Log.i(TAG, "lyrics search start: " + t.title + " timeout=" + LYRICS_TIMEOUT_MS + "ms");
        new Thread(() -> {
            final LyricsRepository.Cached res = LyricsRepository.searchAndCache(
                    getApplicationContext(), t, LYRICS_TIMEOUT_MS, cancel);
            runOnUiThread(() -> {
                if (seq != lyricsSeq || cancel.get()) {
                    return;
                }
                Track cur = player != null ? player.getTrack() : null;
                if (cur == null || !cur.path.equals(t.path)) {
                    return;
                }
                if (res != null) {
                    applyLyrics(t, res);
                } else {
                    Log.i(TAG, "lyrics not found, keep current state: " + t.title);
                }
            });
        }, "lyrics-search").start();
    }

    private void cancelLyricsTask() {
        if (lyricsTaskCancel != null) {
            lyricsTaskCancel.set(true);
            lyricsTaskCancel = null;
        }
    }

    private void clearLyricsState() {
        cancelLyricsTask();
        lyricsSeq++;
        showLyricsPanel(false);
    }

    private void applyLyrics(Track t, LyricsRepository.Cached cached) {
        if (cached == null || cached.selected < 0 || cached.selected >= cached.candidates.size()) {
            showLyricsPanel(false);
            return;
        }
        LyricsRepository.Candidate c = cached.candidates.get(cached.selected);
        Lyrics lyrics = Lyrics.parse(c.lrc);
        if (lyrics.isEmpty()) {
            showLyricsPanel(false);
            return;
        }
        currentCached = cached;
        currentLyrics = lyrics;
        lyricsTrackPath = t.path;
        lyricsView.setLyrics(lyrics);
        showLyricsPanel(true);
        updateLyricsPosition();
        Log.i(TAG, "lyrics shown: " + t.title + " candidate=" + cached.selected
                + " [" + c.name + " - " + c.artist + "] lines=" + lyrics.lines.size()
                + " synced=" + lyrics.synced);
    }

    /** Show or hide the synced lyrics area; when hidden the disc keeps the original 292dp size. */
    private void showLyricsPanel(boolean show) {
        if (!show) {
            lyricsView.setLyrics(null);
            currentLyrics = null;
            currentCached = null;
            lyricsTrackPath = null;
        }
        lyricOffsetBar.setVisibility(show ? View.VISIBLE : View.GONE);
        updateLyricOffsetUi();
        if (lyricsVisible == show) {
            return;
        }
        lyricsVisible = show;
        lyricsView.setVisibility(show ? View.VISIBLE : View.GONE);
        int sizeDp = show ? 196 : 292;
        int px = Math.round(sizeDp * getResources().getDisplayMetrics().density);
        ViewGroup.LayoutParams lp = disc.getLayoutParams();
        if (lp.width != px || lp.height != px) {
            lp.width = px;
            lp.height = px;
            disc.setLayoutParams(lp);
        }
    }

    private void updateLyricsPosition() {
        if (!lyricsVisible || currentLyrics == null || player == null) {
            return;
        }
        long offset = currentCached != null ? currentCached.offsetMs : 0L;
        lyricsView.setPosition(player.getPosition() + offset);
    }

    /** Shift the synced lyric timeline by one step; stored inside this track's lyric cache. */
    private void adjustLyricOffset(long deltaMs) {
        if (currentCached == null || currentLyrics == null || player == null) {
            return;
        }
        Track cur = player.getTrack();
        if (cur == null) {
            return;
        }
        long target = currentCached.offsetMs + deltaMs;
        if (target > MAX_LYRIC_OFFSET_MS || target < -MAX_LYRIC_OFFSET_MS) {
            toast("歌词偏移已达上限（±30 秒）");
            return;
        }
        if (!LyricsRepository.saveOffset(this, cur, currentCached, target)) {
            toast("歌词偏移保存失败");
            return;
        }
        updateLyricOffsetUi();
        updateLyricsPosition();
        Log.i(TAG, "lyrics offset=" + target + "ms track=" + cur.title);
    }

    private void updateLyricOffsetUi() {
        long offset = currentCached != null ? currentCached.offsetMs : 0L;
        if (offset == 0L) {
            lyricOffsetValue.setText("0.00s");
        } else {
            lyricOffsetValue.setText(String.format(Locale.ROOT, "%+.2fs", offset / 1000.0));
        }
    }

    /** Lyrics button / track menu: choose among cached candidates, or search on demand. */
    private void showLyricsDialog(final Track t) {
        if (t == null) {
            return;
        }
        Track cur = player != null ? player.getTrack() : null;
        boolean isCurrent = cur != null && cur.path.equals(t.path);
        LyricsRepository.Cached cached = (isCurrent && currentCached != null)
                ? currentCached : LyricsRepository.loadCache(this, t);
        if (cached != null && !cached.candidates.isEmpty()) {
            showLyricsChooser(t, cached);
            return;
        }
        if (!LyricsRepository.isOnline(this)) {
            toast("未联网，无法搜索歌词");
            return;
        }
        toast("正在搜索歌词…");
        final Context appCtx = getApplicationContext();
        new Thread(() -> {
            final LyricsRepository.Cached res = LyricsRepository.searchAndCache(
                    appCtx, t, LYRICS_TIMEOUT_MS, new AtomicBoolean(false));
            runOnUiThread(() -> {
                if (res == null) {
                    toast("未找到歌词");
                    return;
                }
                Track now = player != null ? player.getTrack() : null;
                if (now != null && now.path.equals(t.path)) {
                    applyLyrics(t, res);
                }
                showLyricsChooser(t, res);
            });
        }, "lyrics-manual").start();
    }

    private void showLyricsChooser(final Track t, final LyricsRepository.Cached cached) {
        final String[] labels = new String[cached.candidates.size()];
        for (int i = 0; i < labels.length; i++) {
            LyricsRepository.Candidate c = cached.candidates.get(i);
            String dur = c.durationMs > 0 ? "  [" + TrackAdapter.formatClock(c.durationMs) + "]" : "";
            String mark = i == cached.selected ? "  ✓" : "";
            String pending = (c.lrc == null || c.lrc.trim().isEmpty()) ? "  (未缓存)" : "";
            labels[i] = (i + 1) + ". " + c.name
                    + (c.artist.isEmpty() ? "" : " - " + c.artist) + dur + mark + pending;
        }
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("歌词备选（点击切换）")
                .setSingleChoiceItems(labels, cached.selected, (d, which) -> {
                    d.dismiss();
                    selectLyricsCandidate(t, cached, which);
                })
                .setNegativeButton("关闭", null)
                .show();
    }

    private void selectLyricsCandidate(final Track t, final LyricsRepository.Cached cached, final int which) {
        if (which < 0 || which >= cached.candidates.size()) {
            return;
        }
        final LyricsRepository.Candidate c = cached.candidates.get(which);
        final boolean hasLrc = c.lrc != null && !c.lrc.trim().isEmpty();
        if (!hasLrc && !LyricsRepository.isOnline(this)) {
            toast("未联网，无法加载该候选歌词");
            return;
        }
        if (!hasLrc) {
            toast("正在加载歌词…");
        }
        final Context appCtx = getApplicationContext();
        new Thread(() -> {
            final LyricsRepository.Cached updated = LyricsRepository.selectCandidate(
                    appCtx, t, cached, which, 8000, new AtomicBoolean(false));
            runOnUiThread(() -> {
                if (updated == null) {
                    toast("该候选暂无歌词");
                    return;
                }
                Track now = player != null ? player.getTrack() : null;
                if (now != null && now.path.equals(t.path)) {
                    applyLyrics(t, updated);
                }
                LyricsRepository.Candidate picked = updated.candidates.get(updated.selected);
                toast("已切换歌词：" + picked.name + (picked.artist.isEmpty() ? "" : " - " + picked.artist));
            });
        }, "lyrics-switch").start();
    }

    // ------------------------------------------------------- PlayerEngine.Listener

    @Override
    public void onTrackChanged(int index) {
        Track t = player != null ? player.getTrack() : null;
        if (t == null) {
            return;
        }
        Log.i(TAG, "onTrackChanged index=" + index + " title=" + t.title);
        miniTitle.setText(t.title);
        miniArtist.setText(t.artist);
        playerTitle.setText(t.title);
        playerArtist.setText(t.artist);
        loadCover(t);
        disc.resetSpin();
        updateMiniVisibility();
        updatePlayerEmpty();
        updateFavIcon();
        refreshListState();
        updateProgress();
        loadLyricsFor(t);
    }

    @Override
    public void onStateChanged() {
        if (player == null) {
            return;
        }
        boolean playing = player.isPlaying();
        int icon = playing ? R.drawable.ic_pause : R.drawable.ic_play;
        miniPlay.setImageResource(icon);
        btnPlay.setImageResource(icon);
        disc.setSpinning(playing);
        boolean hasTrack = player.getTrack() != null;
        updateMiniVisibility();
        updatePlayerEmpty();
        updateFavIcon();
        if (!hasTrack) {
            disc.setCover(null);
            miniTitle.setText("");
            miniArtist.setText("");
            playerTitle.setText("");
            playerArtist.setText("");
            seekBar.setProgress(0);
            curTime.setText("00:00");
            totalTime.setText("00:00");
            clearLyricsState();
        }
        refreshListState();
        updateProgress();
    }

    @Override
    public void onModeChanged() {
        updateModeUi();
        String label = modeLabel(player != null ? player.getMode() : PlayerEngine.MODE_ORDER);
        Log.i(TAG, "mode=" + label);
        toast(label);
    }

    @Override
    public void onError(String message) {
        Log.w(TAG, "onError: " + message);
        toast(message);
    }

    private void refreshListState() {
        String path = player != null && player.getTrack() != null ? player.getTrack().path : null;
        boolean playing = player != null && player.isPlaying();
        adapter.setPlaying(path, playing);
        playlistTracksAdapter.setPlaying(path, playing);
    }

    private void updateModeUi() {
        int mode = player != null ? player.getMode() : PlayerEngine.MODE_ORDER;
        int icon;
        if (mode == PlayerEngine.MODE_SHUFFLE) {
            icon = R.drawable.ic_shuffle;
        } else if (mode == PlayerEngine.MODE_REPEAT_ONE) {
            icon = R.drawable.ic_repeat_one;
        } else {
            icon = R.drawable.ic_repeat;
        }
        btnMode.setImageResource(icon);
        btnMode.setContentDescription(modeLabel(mode));
    }

    private static String modeLabel(int mode) {
        switch (mode) {
            case PlayerEngine.MODE_REPEAT_ONE:
                return "单曲循环";
            case PlayerEngine.MODE_SHUFFLE:
                return "随机播放";
            default:
                return "顺序播放";
        }
    }

    // -------------------------------------------------------------------- utils

    private void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }

    private static String ellipsize(String s, int max) {
        if (s == null) {
            return "";
        }
        return s.length() <= max ? s : s.substring(0, max - 1) + "…";
    }
}
