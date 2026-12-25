package com.musicplayer;

import android.content.Context;
import android.graphics.drawable.GradientDrawable;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** ListView adapter: playlist rows, folder rows, then song rows, with optional multi-select checks. */
public class TrackAdapter extends BaseAdapter {
    private static final int TYPE_PLAYLIST = 0;
    private static final int TYPE_FOLDER = 1;
    private static final int TYPE_TRACK = 2;

    /** Remove button callback for song rows in the playlist detail list. */
    public interface OnTrackRemoveListener {
        void onRemove(Track t);
    }

    private static final int[] COVER_COLORS = {
            0xFF2B3A4A, 0xFF3B2F4A, 0xFF2F4440, 0xFF4A3A2F,
            0xFF33384A, 0xFF44324A, 0xFF2F3A44, 0xFF3F3A2C,
    };

    private final LayoutInflater inflater;
    private final float density;
    private final int colorText;
    private final int colorTextDim;
    private final int colorMuted;
    private final List<Track> items = new ArrayList<>();
    private final List<MusicLibrary.FolderInfo> folders = new ArrayList<>();
    private final List<Playlists.Info> playlists = new ArrayList<>();
    private final Set<String> selected = new HashSet<>();
    private String playingPath;
    private boolean playing = false;
    private boolean selectionMode = false;
    private boolean showRemove = false;
    private OnTrackRemoveListener removeListener;
    private String swipeOpenPath; // playlist row currently swiped left to reveal "删除"
    private final float swipeWidth;

    public TrackAdapter(Context ctx) {
        this.inflater = LayoutInflater.from(ctx);
        this.density = ctx.getResources().getDisplayMetrics().density;
        this.swipeWidth = 84f * density;
        this.colorText = AppTheme.color(ctx, R.attr.appText);
        this.colorTextDim = AppTheme.color(ctx, R.attr.appTextDim);
        this.colorMuted = AppTheme.color(ctx, R.attr.appMuted);
    }

    public void setItems(List<Track> tracks) {
        items.clear();
        if (tracks != null) {
            items.addAll(tracks);
        }
        swipeOpenPath = null;
        notifyDataSetChanged();
    }

    public void setFolders(List<MusicLibrary.FolderInfo> list) {
        folders.clear();
        if (list != null) {
            folders.addAll(list);
        }
        notifyDataSetChanged();
    }

    public void setPlaylists(List<Playlists.Info> list) {
        playlists.clear();
        if (list != null) {
            playlists.addAll(list);
        }
        notifyDataSetChanged();
    }

    public void setPlaying(String path, boolean isPlaying) {
        this.playingPath = path;
        this.playing = isPlaying;
        notifyDataSetChanged();
    }

    /** Enable swipe-left-to-delete on song rows (playlist detail list). */
    public void setShowRemove(boolean show, OnTrackRemoveListener listener) {
        this.showRemove = show;
        this.removeListener = listener;
        if (!show) {
            swipeOpenPath = null;
        }
        notifyDataSetChanged();
    }

    // ------------------------------------------------------------ swipe delete

    /** Reveal the delete button on the row of this track (only when showRemove is on). */
    public void openSwipe(Track t) {
        if (!showRemove || t == null) {
            return;
        }
        swipeOpenPath = t.path;
        notifyDataSetChanged();
    }

    public void closeSwipe() {
        if (swipeOpenPath == null) {
            return;
        }
        swipeOpenPath = null;
        notifyDataSetChanged();
    }

    public boolean hasSwipeOpen() {
        return swipeOpenPath != null;
    }

    // ------------------------------------------------------------- selection

    public void setSelectionMode(boolean on) {
        selectionMode = on;
        if (!on) {
            selected.clear();
        }
        notifyDataSetChanged();
    }

    public boolean isSelectionMode() {
        return selectionMode;
    }

    public boolean isSelected(Track t) {
        return selected.contains(t.path);
    }

    public void toggleSelected(Track t) {
        if (selected.contains(t.path)) {
            selected.remove(t.path);
        } else {
            selected.add(t.path);
        }
        notifyDataSetChanged();
    }

    public void selectAll(List<Track> tracks) {
        selected.clear();
        for (Track t : tracks) {
            selected.add(t.path);
        }
        notifyDataSetChanged();
    }

    public void clearSelection() {
        selected.clear();
        notifyDataSetChanged();
    }

    public int selectedCount() {
        return selected.size();
    }

    public Set<String> getSelectedPaths() {
        return new HashSet<>(selected);
    }

    // ---------------------------------------------------------------- adapter

    public int getPlaylistCount() {
        return playlists.size();
    }

    public int getFolderCount() {
        return folders.size();
    }

    public MusicLibrary.FolderInfo getFolder(int position) {
        return folders.get(position - playlists.size());
    }

    @Override
    public int getCount() {
        return playlists.size() + folders.size() + items.size();
    }

    @Override
    public Track getItem(int position) {
        int i = position - playlists.size() - folders.size();
        return (i >= 0 && i < items.size()) ? items.get(i) : null;
    }

    @Override
    public long getItemId(int position) {
        return position;
    }

    @Override
    public int getViewTypeCount() {
        return 3;
    }

    @Override
    public int getItemViewType(int position) {
        if (position < playlists.size()) {
            return TYPE_PLAYLIST;
        }
        return position < playlists.size() + folders.size() ? TYPE_FOLDER : TYPE_TRACK;
    }

    @Override
    public View getView(int position, View convertView, ViewGroup parent) {
        int type = getItemViewType(position);
        if (type == TYPE_PLAYLIST) {
            PlaylistHolder ph;
            if (convertView == null) {
                convertView = inflater.inflate(R.layout.item_playlist, parent, false);
                ph = new PlaylistHolder();
                ph.icon = convertView.findViewById(R.id.playlistIcon);
                ph.name = convertView.findViewById(R.id.playlistName);
                ph.count = convertView.findViewById(R.id.playlistCount);
                convertView.setTag(ph);
            } else {
                ph = (PlaylistHolder) convertView.getTag();
            }
            Playlists.Info p = playlists.get(position);
            ph.name.setText(p.name);
            if (p.favorite) {
                ph.count.setText("收藏 · " + p.count + " 首");
                ph.icon.setImageResource(R.drawable.ic_heart);
            } else if (p.recent) {
                ph.count.setText("自动记录 · " + p.count + " 首");
                ph.icon.setImageResource(R.drawable.ic_recent);
            } else {
                ph.count.setText(p.count + " 首歌曲");
                ph.icon.setImageResource(R.drawable.ic_playlist);
            }
            return convertView;
        }
        if (type == TYPE_FOLDER) {
            FolderHolder fh;
            if (convertView == null) {
                convertView = inflater.inflate(R.layout.item_folder, parent, false);
                fh = new FolderHolder();
                fh.name = convertView.findViewById(R.id.folderName);
                fh.count = convertView.findViewById(R.id.folderCount);
                convertView.setTag(fh);
            } else {
                fh = (FolderHolder) convertView.getTag();
            }
            MusicLibrary.FolderInfo folder = folders.get(position - playlists.size());
            fh.name.setText(folder.name);
            String extra = folder.subCount > 0 ? " · " + folder.subCount + " 个子目录" : "";
            fh.count.setText(folder.count + " 首歌曲" + extra);
            return convertView;
        }

        Holder h;
        if (convertView == null) {
            convertView = inflater.inflate(R.layout.item_track, parent, false);
            h = new Holder();
            h.content = convertView.findViewById(R.id.trackContent);
            h.cover = convertView.findViewById(R.id.cover);
            h.title = convertView.findViewById(R.id.trackTitle);
            h.artist = convertView.findViewById(R.id.trackArtist);
            h.duration = convertView.findViewById(R.id.trackDuration);
            h.check = convertView.findViewById(R.id.selectCheck);
            h.swipeDelete = convertView.findViewById(R.id.swipeDelete);
            convertView.setTag(h);
        } else {
            h = (Holder) convertView.getTag();
        }
        int trackIndex = position - playlists.size() - folders.size();
        Track t = items.get(trackIndex);
        boolean current = playingPath != null && playingPath.equals(t.path);
        boolean swiped = showRemove && swipeOpenPath != null && swipeOpenPath.equals(t.path);
        h.content.setTranslationX(swiped ? -swipeWidth : 0f);
        h.swipeDelete.setVisibility(showRemove ? View.VISIBLE : View.GONE);
        final Track rowTrack = t;
        h.swipeDelete.setOnClickListener(v -> {
            if (removeListener != null) {
                closeSwipe();
                removeListener.onRemove(rowTrack);
            }
        });
        h.title.setText(t.title);
        h.artist.setText(t.artist);
        h.title.setTextColor(current ? colorText : colorTextDim);
        h.title.getPaint().setFakeBoldText(current);
        if (selectionMode) {
            h.content.setTranslationX(0f);
            h.duration.setVisibility(View.GONE);
            h.check.setVisibility(View.VISIBLE);
            boolean on = selected.contains(t.path);
            h.check.setImageResource(on ? R.drawable.ic_check_on : R.drawable.ic_check_off);
            h.check.setImageTintList(android.content.res.ColorStateList.valueOf(on ? colorText : colorMuted));
        } else {
            h.duration.setVisibility(View.VISIBLE);
            h.check.setVisibility(View.GONE);
            if (current) {
                h.duration.setText(playing ? "播放中" : "已暂停");
                h.duration.setTextColor(colorText);
            } else {
                h.duration.setText(formatDuration(t.durationMs));
                h.duration.setTextColor(colorMuted);
            }
        }
        // Low-saturation cover block whose tint is derived from the title.
        int color = COVER_COLORS[(hash(t.title) & 0x7FFFFFFF) % COVER_COLORS.length];
        GradientDrawable bg = new GradientDrawable();
        bg.setShape(GradientDrawable.RECTANGLE);
        bg.setCornerRadius(10 * density);
        bg.setColor(color);
        h.cover.setBackground(bg);
        return convertView;
    }

    private static int hash(String s) {
        int h = 0;
        if (s != null) {
            for (int i = 0; i < s.length(); i++) {
                h = 31 * h + s.charAt(i);
            }
        }
        return h;
    }

    /** List style: unknown duration renders as --:-- (or m:ss). */
    public static String formatDuration(long ms) {
        if (ms <= 0) {
            return "--:--";
        }
        return formatClock(ms);
    }

    /** Player style: always mm:ss (or h:mm:ss). */
    public static String formatClock(long ms) {
        if (ms < 0) {
            ms = 0;
        }
        long total = (ms + 500) / 1000;
        long h = total / 3600;
        long m = (total % 3600) / 60;
        long s = total % 60;
        if (h > 0) {
            return String.format("%d:%02d:%02d", h, m, s);
        }
        return String.format("%02d:%02d", m, s);
    }

    static class Holder {
        View content;
        FrameLayout cover;
        TextView title;
        TextView artist;
        TextView duration;
        ImageView check;
        TextView swipeDelete;
    }

    static class FolderHolder {
        TextView name;
        TextView count;
    }

    static class PlaylistHolder {
        ImageView icon;
        TextView name;
        TextView count;
    }
}
