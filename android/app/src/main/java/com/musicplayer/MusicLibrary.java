package com.musicplayer;

import android.content.ContentResolver;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.media.MediaMetadataRetriever;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.OpenableColumns;
import android.util.Log;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.RandomAccessFile;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;

/**
 * Local library stored in the app private folder (filesDir/music), optionally grouped
 * into nested sub folders (folder paths are relative, "/" separated). Import goes through
 * SAF or Bilibili link import; rename / delete / move / folder rename update the files and
 * the per-file metadata, lyric / cover caches and playlist memberships.
 */
public final class MusicLibrary {
    private static final String TAG = "MusicPlayer";
    private static final String PREFS = "library_meta";
    private static final String SETTINGS = "app_settings";
    private static final String TITLE_PREFIX = "title:";
    private static final String SONGTITLE_PREFIX = "songtitle:";
    private static final String ARTIST_PREFIX = "artist:";
    private static final String FORMAT_KEY = "import_format";

    /** A pending import item: content Uri + display name + info parsed for the confirm dialog. */
    public static final class Source {
        public final Uri uri;
        public final String name;
        public String displayTitle = ""; // list name (embedded title or file stem)
        public String songTitle = "";    // editable in the import confirm dialog
        public String artist = "";
        public String format = "";       // upper-case extension without dot
        public long size;
        public long durationMs;

        public Source(Uri uri, String name) {
            this.uri = uri;
            this.name = name;
        }
    }

    public static final class ImportResult {
        public int imported;
        public int skipped;
        public int failed;
    }

    public static final class FolderInfo {
        public final File dir;
        public final String name;
        public final String path; // relative to the music root, "/" separated
        public final int count;   // audio files directly inside
        public final int subCount; // immediate sub folders
        public final int depth;   // 0 for direct children of the root

        public FolderInfo(File dir, String name, String path, int count, int subCount, int depth) {
            this.dir = dir;
            this.name = name;
            this.path = path;
            this.count = count;
            this.subCount = subCount;
            this.depth = depth;
        }
    }

    public static final class MoveResult {
        public int moved;
        public int skipped;
        public int failed;
        public final List<String[]> moves = new ArrayList<>();
    }

    public interface Progress {
        void onProgress(int done, int total, String name);
    }

    private MusicLibrary() {
    }

    public static File musicDir(Context ctx) {
        File dir = new File(ctx.getFilesDir(), "music");
        if (!dir.exists()) {
            //noinspection ResultOfMethodCallIgnored
            dir.mkdirs();
        }
        return dir;
    }

    public static boolean isSupported(String name) {
        if (name == null) {
            return false;
        }
        String n = name.toLowerCase(Locale.ROOT);
        return n.endsWith(".mp3") || n.endsWith(".wav") || n.endsWith(".flac");
    }

    // ------------------------------------------------------------------ format

    /** Import output format: "wav" (default) or "mp3". */
    public static String getImportFormat(Context ctx) {
        String f = settings(ctx).getString(FORMAT_KEY, "wav");
        return "mp3".equalsIgnoreCase(f) ? "mp3" : "wav";
    }

    public static void setImportFormat(Context ctx, String format) {
        settings(ctx).edit().putString(FORMAT_KEY, "mp3".equalsIgnoreCase(format) ? "mp3" : "wav").apply();
    }

    private static SharedPreferences settings(Context ctx) {
        return ctx.getApplicationContext().getSharedPreferences(SETTINGS, Context.MODE_PRIVATE);
    }

    private static SharedPreferences prefs(Context ctx) {
        return ctx.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    // ----------------------------------------------------------------- folders

    /** Resolve a relative folder path to a directory under the music root ("" = root). */
    public static File folderDir(Context ctx, String folder) {
        if (folder == null || folder.isEmpty()) {
            return musicDir(ctx);
        }
        return new File(musicDir(ctx), cleanRel(folder));
    }

    public static String parentOf(String folder) {
        if (folder == null || folder.isEmpty()) {
            return "";
        }
        int i = folder.lastIndexOf('/');
        return i < 0 ? "" : folder.substring(0, i);
    }

    public static String baseName(String folder) {
        if (folder == null) {
            return "";
        }
        int i = folder.lastIndexOf('/');
        return i < 0 ? folder : folder.substring(i + 1);
    }

    /** Folder (relative path) that contains the given audio file path; "" for root or unknown. */
    public static String folderOfPath(Context ctx, String path) {
        if (path == null) {
            return "";
        }
        File root = musicDir(ctx);
        File parent = new File(path).getParentFile();
        if (parent == null) {
            return "";
        }
        String rootAbs = root.getAbsolutePath();
        String parentAbs = parent.getAbsolutePath();
        if (parentAbs.equals(rootAbs)) {
            return "";
        }
        if (!parentAbs.startsWith(rootAbs + File.separator)) {
            return "";
        }
        String rel = parentAbs.substring(rootAbs.length() + 1).replace(File.separatorChar, '/');
        return parent.isDirectory() ? rel : "";
    }

    /** Direct sub folders of the given folder ("" = root). */
    public static List<FolderInfo> listFolders(Context ctx, String parentFolder) {
        String parent = parentFolder == null ? "" : parentFolder;
        File root = folderDir(ctx, parent);
        File[] children = root.listFiles();
        List<FolderInfo> out = new ArrayList<>();
        if (children == null) {
            return out;
        }
        for (File d : children) {
            if (d.isDirectory() && !d.getName().startsWith(".")) {
                String path = parent.isEmpty() ? d.getName() : parent + "/" + d.getName();
                out.add(new FolderInfo(d, d.getName(), path, countAudio(d), countSubDirs(d), 0));
            }
        }
        Collections.sort(out, new Comparator<FolderInfo>() {
            @Override
            public int compare(FolderInfo a, FolderInfo b) {
                return a.name.compareToIgnoreCase(b.name);
            }
        });
        return out;
    }

    public static List<FolderInfo> listFolders(Context ctx) {
        return listFolders(ctx, "");
    }

    /** Every folder recursively (depth-first, sorted), with depth for indented display. */
    public static List<FolderInfo> allFolders(Context ctx) {
        List<FolderInfo> out = new ArrayList<>();
        collectFolders(ctx, "", 0, out);
        return out;
    }

    private static void collectFolders(Context ctx, String parent, int depth, List<FolderInfo> out) {
        if (depth > 16) {
            return;
        }
        for (FolderInfo f : listFolders(ctx, parent)) {
            out.add(new FolderInfo(f.dir, f.name, f.path, f.count, f.subCount, depth));
            collectFolders(ctx, f.path, depth + 1, out);
        }
    }

    private static int countAudio(File dir) {
        File[] files = dir.listFiles();
        int n = 0;
        if (files != null) {
            for (File f : files) {
                if (f.isFile() && isSupported(f.getName())) {
                    n++;
                }
            }
        }
        return n;
    }

    private static int countSubDirs(File dir) {
        File[] files = dir.listFiles();
        int n = 0;
        if (files != null) {
            for (File f : files) {
                if (f.isDirectory() && !f.getName().startsWith(".")) {
                    n++;
                }
            }
        }
        return n;
    }

    /** Create a sub folder under parentFolder; returns the created directory. */
    public static File createFolder(Context ctx, String parentFolder, String rawName) throws IOException {
        String name = sanitizeTitle(rawName);
        if (name.isEmpty()) {
            throw new IOException("目录名不能为空");
        }
        File parent = folderDir(ctx, parentFolder);
        if (!parent.isDirectory()) {
            throw new IOException("上级目录不存在");
        }
        File dir = new File(parent, name);
        if (dir.exists()) {
            throw new IOException("目录已存在");
        }
        if (!dir.mkdirs()) {
            throw new IOException("创建目录失败");
        }
        return dir;
    }

    public static File createFolder(Context ctx, String rawName) throws IOException {
        return createFolder(ctx, "", rawName);
    }

    /** Rename a folder in place; metadata / lyric / cover / playlist keys follow the files. */
    public static String renameFolder(Context ctx, String folder, String rawName) throws IOException {
        if (folder == null || folder.isEmpty()) {
            throw new IOException("不能重命名根目录");
        }
        String name = sanitizeTitle(rawName);
        if (name.isEmpty()) {
            throw new IOException("目录名不能为空");
        }
        File dir = folderDir(ctx, folder);
        if (!dir.isDirectory()) {
            throw new IOException("目录不存在");
        }
        String parent = parentOf(folder);
        String oldPrefix = folder;
        String newPrefix = parent.isEmpty() ? name : parent + "/" + name;
        if (newPrefix.equals(oldPrefix)) {
            return newPrefix;
        }
        File target = new File(folderDir(ctx, parent), name);
        if (target.exists()) {
            throw new IOException("同名目录已存在");
        }
        List<String> rels = new ArrayList<>();
        collectRelFiles(ctx, dir, rels);
        if (!dir.renameTo(target)) {
            throw new IOException("无法重命名目录");
        }
        SharedPreferences p = prefs(ctx);
        String from = oldPrefix + "/";
        for (String oldRel : rels) {
            if (oldRel.startsWith(from)) {
                String newRel = newPrefix + "/" + oldRel.substring(from.length());
                migrateKeys(ctx, p, oldRel, newRel);
            }
        }
        return newPrefix;
    }

    private static void collectRelFiles(Context ctx, File dir, List<String> out) {
        File[] files = dir.listFiles();
        if (files == null) {
            return;
        }
        for (File f : files) {
            if (f.isDirectory()) {
                collectRelFiles(ctx, f, out);
            } else {
                out.add(relKey(ctx, f));
            }
        }
    }

    /** Delete an empty folder (must contain no files or sub folders). */
    public static void deleteFolder(Context ctx, String folder) throws IOException {
        if (folder == null || folder.isEmpty()) {
            throw new IOException("不能删除根目录");
        }
        File dir = folderDir(ctx, folder);
        if (!dir.isDirectory()) {
            throw new IOException("目录不存在");
        }
        File[] children = dir.listFiles();
        if (children != null && children.length > 0) {
            throw new IOException("目录内还有歌曲或子目录，请先移出");
        }
        if (!dir.delete()) {
            throw new IOException("删除目录失败");
        }
    }

    // -------------------------------------------------------------------- load

    /** Songs in the music root, ordered by import time. */
    public static List<Track> load(Context ctx) {
        return load(ctx, "");
    }

    /** Load every track under the music root (root folder first, then all sub folders). */
    public static List<Track> loadAll(Context ctx) {
        List<Track> out = new ArrayList<>(load(ctx, ""));
        for (FolderInfo f : allFolders(ctx)) {
            out.addAll(load(ctx, f.path));
        }
        return out;
    }

    /** Songs directly inside the given folder ("" = root), ordered by import time. */
    public static List<Track> load(Context ctx, String folder) {
        File dir = folderDir(ctx, folder);
        File[] files = dir.listFiles();
        List<Track> out = new ArrayList<>();
        if (files == null) {
            return out;
        }
        List<File> audio = new ArrayList<>();
        for (File f : files) {
            if (f.isFile() && isSupported(f.getName())) {
                audio.add(f);
            }
        }
        Collections.sort(audio, new Comparator<File>() {
            @Override
            public int compare(File a, File b) {
                int c = Long.compare(a.lastModified(), b.lastModified());
                return c != 0 ? c : a.getName().compareToIgnoreCase(b.getName());
            }
        });
        SharedPreferences p = prefs(ctx);
        boolean root = isRoot(ctx, dir);
        for (File f : audio) {
            Track t = readTrack(f);
            applyMetaOverride(ctx, p, f, root, t);
            out.add(t);
        }
        return out;
    }

    /** Load a single track by its relative path under the music root (null when missing). */
    public static Track readTrackAt(Context ctx, String rel) {
        if (rel == null || rel.isEmpty()) {
            return null;
        }
        File f = new File(musicDir(ctx), cleanRel(rel));
        if (!f.isFile() || !isSupported(f.getName())) {
            return null;
        }
        Track t = readTrack(f);
        applyMetaOverride(ctx, prefs(ctx), f, isRoot(ctx, f.getParentFile()), t);
        return t;
    }

    public static Track readTrack(File f) {
        String title = null;
        String artist = null;
        long duration = 0;
        MediaMetadataRetriever mmr = new MediaMetadataRetriever();
        try {
            mmr.setDataSource(f.getAbsolutePath());
            title = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_TITLE);
            artist = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ARTIST);
            String d = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION);
            if (d != null) {
                try {
                    duration = Long.parseLong(d.trim());
                } catch (NumberFormatException ignored) {
                    duration = 0;
                }
            }
        } catch (Exception ignored) {
            // Unreadable metadata: fall back to file name and the WAV header below.
        } finally {
            try {
                mmr.release();
            } catch (Exception ignored) {
            }
        }
        if (duration <= 0 && f.getName().toLowerCase(Locale.ROOT).endsWith(".wav")) {
            duration = wavDuration(f);
        }
        String stem = f.getName();
        int dot = stem.lastIndexOf('.');
        if (dot > 0) {
            stem = stem.substring(0, dot);
        }
        if (title == null || title.trim().isEmpty()) {
            title = stem;
        }
        if (artist == null || artist.trim().isEmpty()) {
            artist = "未知歌手";
        }
        return new Track(title.trim(), artist.trim(), f.getAbsolutePath(), duration);
    }

    /** Minimal RIFF/WAVE header scan for PCM duration when the retriever returns nothing. */
    private static long wavDuration(File f) {
        try (RandomAccessFile raf = new RandomAccessFile(f, "r")) {
            byte[] hdr = new byte[12];
            if (raf.read(hdr) != 12 || hdr[0] != 'R' || hdr[1] != 'I' || hdr[2] != 'F' || hdr[3] != 'F') {
                return 0;
            }
            long byteRate = 0;
            long dataSize = 0;
            long len = raf.length();
            long pos = 12;
            byte[] ch = new byte[8];
            while (pos + 8 <= len) {
                raf.seek(pos);
                raf.readFully(ch);
                String id = new String(ch, 0, 4, "US-ASCII");
                long size = (ch[4] & 0xFFL) | ((ch[5] & 0xFFL) << 8) | ((ch[6] & 0xFFL) << 16) | ((ch[7] & 0xFFL) << 24);
                if ("fmt ".equals(id)) {
                    int fmtLen = (int) Math.min(size, 16);
                    byte[] fmt = new byte[fmtLen];
                    raf.readFully(fmt);
                    if (fmtLen >= 12) {
                        byteRate = (fmt[8] & 0xFFL) | ((fmt[9] & 0xFFL) << 8) | ((fmt[10] & 0xFFL) << 16) | ((fmt[11] & 0xFFL) << 24);
                    }
                } else if ("data".equals(id)) {
                    dataSize = size;
                    if (byteRate > 0 && dataSize > 0) {
                        return dataSize * 1000L / byteRate;
                    }
                }
                pos += 8 + size + (size & 1);
            }
            return (byteRate > 0 && dataSize > 0) ? dataSize * 1000L / byteRate : 0;
        } catch (Exception e) {
            return 0;
        }
    }

    // ------------------------------------------------------------------ import

    /**
     * Read file info (format / size / duration / embedded title + artist) and parse the song name
     * from the file name when tags are missing. Runs on a background thread.
     */
    public static void inspectSource(Context ctx, Source src) {
        if (src == null) {
            return;
        }
        src.format = extensionOf(src.name).replace(".", "").toUpperCase(Locale.ROOT);
        Long sz = querySize(ctx.getContentResolver(), src.uri);
        src.size = sz != null ? sz : 0;
        String title = null;
        String artist = null;
        long dur = 0;
        MediaMetadataRetriever mmr = new MediaMetadataRetriever();
        try {
            mmr.setDataSource(ctx, src.uri);
            title = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_TITLE);
            artist = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ARTIST);
            String d = mmr.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION);
            if (d != null) {
                try {
                    dur = Long.parseLong(d.trim());
                } catch (NumberFormatException ignored) {
                }
            }
        } catch (Exception ignored) {
        } finally {
            try {
                mmr.release();
            } catch (Exception ignored) {
            }
        }
        src.durationMs = dur;
        String stem = stemOf(src.name);
        TitleParser.Meta meta = TitleParser.parse(stem);
        boolean hasTitle = title != null && !title.trim().isEmpty();
        src.displayTitle = hasTitle ? title.trim() : stem;
        src.songTitle = hasTitle ? title.trim() : meta.title;
        boolean hasArtist = artist != null && !artist.trim().isEmpty();
        src.artist = hasArtist ? artist.trim() : meta.artist;
    }

    /** File name without folder and extension. */
    public static String stemOf(String name) {
        String s = name == null ? "" : name;
        int slash = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\'));
        if (slash >= 0) {
            s = s.substring(slash + 1);
        }
        int dot = s.lastIndexOf('.');
        if (dot > 0) {
            s = s.substring(0, dot);
        }
        return s;
    }

    /** Copy the given sources into the private folder root (runs on a background thread). */
    public static ImportResult importSources(Context ctx, List<Source> sources, Progress progress) {
        ImportResult res = new ImportResult();
        File dir = musicDir(ctx);
        ContentResolver cr = ctx.getContentResolver();
        int total = sources.size();
        int done = 0;
        for (Source src : sources) {
            done++;
            if (progress != null) {
                progress.onProgress(done, total, src.name);
            }
            if (!isSupported(src.name)) {
                res.skipped++;
                continue;
            }
            try {
                String safe = sanitize(src.name);
                File existing = new File(dir, safe);
                Long srcSize = querySize(cr, src.uri);
                if (existing.exists() && srcSize != null && existing.length() == srcSize) {
                    res.skipped++; // already imported
                    continue;
                }
                File target = uniqueTarget(dir, safe);
                copy(cr, src.uri, target);
                if (target.length() <= 0) {
                    //noinspection ResultOfMethodCallIgnored
                    target.delete();
                    res.failed++;
                    continue;
                }
                // Stagger mtimes so the import order survives the mtime sort.
                //noinspection ResultOfMethodCallIgnored
                target.setLastModified(System.currentTimeMillis() + res.imported);
                if (src.displayTitle != null && !src.displayTitle.isEmpty()) {
                    setTrackMeta(ctx, target, src.displayTitle, src.songTitle, src.artist);
                }
                res.imported++;
            } catch (Exception e) {
                res.failed++;
            }
        }
        return res;
    }

    /** Delete every song (including sub folders), metadata overrides, caches and playlists. */
    public static void clear(Context ctx) {
        deleteChildren(musicDir(ctx));
        prefs(ctx).edit().clear().apply();
        LyricsRepository.clearAll(ctx);
        CoverStore.clearAll(ctx);
        Playlists.clearAll(ctx);
    }

    private static void deleteChildren(File dir) {
        File[] files = dir.listFiles();
        if (files == null) {
            return;
        }
        for (File f : files) {
            if (f.isDirectory()) {
                deleteChildren(f);
            }
            //noinspection ResultOfMethodCallIgnored
            f.delete();
        }
    }

    // ------------------------------------------------------- rename / delete / move

    /**
     * Rename a track on disk (extension kept, stays in its folder). The new display title
     * is remembered so MP3 files with embedded title tags also show the new name.
     */
    public static void rename(Context ctx, Track track, String newTitle) throws IOException {
        String display = sanitizeTitle(newTitle);
        if (display.isEmpty()) {
            throw new IOException("名称不能为空");
        }
        File old = new File(track.path);
        if (!old.isFile()) {
            throw new IOException("原文件不存在");
        }
        String ext = extensionOf(old.getName());
        String safe = sanitize(display + ext);
        if (display.equals(track.title) && safe.equals(old.getName())) {
            return;
        }
        File target;
        if (safe.equals(old.getName())) {
            target = old;
        } else {
            File parent = old.getParentFile();
            target = uniqueTarget(parent != null ? parent : musicDir(ctx), safe);
        }
        String oldRel = relKey(ctx, old);
        String newRel = relKey(ctx, target);
        if (!target.getAbsolutePath().equals(old.getAbsolutePath())) {
            if (!old.renameTo(target)) {
                throw new IOException("无法重命名文件");
            }
            LyricsRepository.migrateCache(ctx, old, target);
            CoverStore.migrateCache(ctx, old, target);
            Playlists.migrateTrack(ctx, oldRel, newRel);
        }
        SharedPreferences p = prefs(ctx);
        boolean rootOld = isRoot(ctx, old.getParentFile());
        String artist = getMeta(p, ARTIST_PREFIX, oldRel, old, rootOld);
        String songTitle = getMeta(p, SONGTITLE_PREFIX, oldRel, old, rootOld);
        SharedPreferences.Editor ed = p.edit()
                .remove(TITLE_PREFIX + oldRel)
                .remove(SONGTITLE_PREFIX + oldRel)
                .remove(ARTIST_PREFIX + oldRel);
        if (rootOld) {
            ed.remove(TITLE_PREFIX + old.getName())
                    .remove(SONGTITLE_PREFIX + old.getName())
                    .remove(ARTIST_PREFIX + old.getName());
        }
        ed.putString(TITLE_PREFIX + newRel, display);
        if (songTitle != null && !songTitle.trim().isEmpty()) {
            ed.putString(SONGTITLE_PREFIX + newRel, songTitle);
        }
        if (artist != null && !artist.trim().isEmpty()) {
            ed.putString(ARTIST_PREFIX + newRel, artist);
        }
        ed.apply();
        track.title = display;
        track.path = target.getAbsolutePath();
    }

    /** Delete the track file, its metadata overrides, caches and playlist entries. */
    public static boolean delete(Context ctx, Track track) {
        File f = new File(track.path);
        boolean ok = !f.exists() || f.delete();
        if (ok) {
            LyricsRepository.removeCache(ctx, f);
            CoverStore.removeCache(ctx, f);
            Playlists.removeTrackEverywhere(ctx, track);
            String rel = relKey(ctx, f);
            SharedPreferences.Editor ed = prefs(ctx).edit()
                    .remove(TITLE_PREFIX + rel)
                    .remove(SONGTITLE_PREFIX + rel)
                    .remove(ARTIST_PREFIX + rel);
            if (isRoot(ctx, f.getParentFile())) {
                ed.remove(TITLE_PREFIX + f.getName())
                        .remove(SONGTITLE_PREFIX + f.getName())
                        .remove(ARTIST_PREFIX + f.getName());
            }
            ed.apply();
        }
        return ok;
    }

    /** Move tracks into a folder ("" = root); collisions get a " (2)" suffix. */
    public static MoveResult moveTracks(Context ctx, List<Track> tracks, String targetFolder) throws IOException {
        File destDir = folderDir(ctx, targetFolder);
        if (!destDir.isDirectory()) {
            throw new IOException("目标目录不存在");
        }
        MoveResult res = new MoveResult();
        SharedPreferences p = prefs(ctx);
        for (Track t : tracks) {
            File old = new File(t.path);
            if (!old.isFile()) {
                res.failed++;
                continue;
            }
            if (old.getParentFile() != null
                    && old.getParentFile().getAbsolutePath().equals(destDir.getAbsolutePath())) {
                res.skipped++;
                continue;
            }
            File target = uniqueTarget(destDir, sanitize(old.getName()));
            String oldRel = relKey(ctx, old);
            String newRel = relKey(ctx, target);
            if (!old.renameTo(target)) {
                res.failed++;
                continue;
            }
            migrateKeys(ctx, p, oldRel, newRel);
            res.moves.add(new String[]{old.getAbsolutePath(), target.getAbsolutePath()});
            res.moved++;
        }
        return res;
    }

    /** Move all per-file records (metadata, lyrics, cover, playlists) from oldRel to newRel. */
    private static void migrateKeys(Context ctx, SharedPreferences p, String oldRel, String newRel) {
        if (oldRel == null || newRel == null || oldRel.equals(newRel)) {
            return;
        }
        File root = musicDir(ctx);
        File oldF = new File(root, oldRel);
        File newF = new File(root, newRel);
        migrateMeta(ctx, p, oldF, newF);
        LyricsRepository.migrateCache(ctx, oldF, newF);
        CoverStore.migrateCache(ctx, oldF, newF);
        Playlists.migrateTrack(ctx, oldRel, newRel);
    }

    private static void migrateMeta(Context ctx, SharedPreferences p, File old, File target) {
        String oldRel = relKey(ctx, old);
        String newRel = relKey(ctx, target);
        boolean rootOld = isRoot(ctx, old.getParentFile());
        String title = getMeta(p, TITLE_PREFIX, oldRel, old, rootOld);
        String songTitle = getMeta(p, SONGTITLE_PREFIX, oldRel, old, rootOld);
        String artist = getMeta(p, ARTIST_PREFIX, oldRel, old, rootOld);
        SharedPreferences.Editor ed = p.edit()
                .remove(TITLE_PREFIX + oldRel)
                .remove(SONGTITLE_PREFIX + oldRel)
                .remove(ARTIST_PREFIX + oldRel);
        if (rootOld) {
            ed.remove(TITLE_PREFIX + old.getName())
                    .remove(SONGTITLE_PREFIX + old.getName())
                    .remove(ARTIST_PREFIX + old.getName());
        }
        if (title != null && !title.trim().isEmpty()) {
            ed.putString(TITLE_PREFIX + newRel, title);
        }
        if (songTitle != null && !songTitle.trim().isEmpty()) {
            ed.putString(SONGTITLE_PREFIX + newRel, songTitle);
        }
        if (artist != null && !artist.trim().isEmpty()) {
            ed.putString(ARTIST_PREFIX + newRel, artist);
        }
        ed.apply();
    }

    /**
     * Store list display name (full video title), metadata song name and artist for a file.
     * Display name wins over embedded tags; metadata song name/artist are shown in 歌曲信息.
     */
    public static void setTrackMeta(Context ctx, File file, String displayTitle, String songTitle, String artist) {
        SharedPreferences p = prefs(ctx);
        String rel = relKey(ctx, file);
        boolean root = isRoot(ctx, file.getParentFile());
        SharedPreferences.Editor ed = p.edit();
        putOrRemove(ed, TITLE_PREFIX + rel, displayTitle);
        putOrRemove(ed, SONGTITLE_PREFIX + rel, songTitle);
        putOrRemove(ed, ARTIST_PREFIX + rel, artist);
        if (root && !rel.equals(file.getName())) {
            ed.remove(TITLE_PREFIX + file.getName())
                    .remove(SONGTITLE_PREFIX + file.getName())
                    .remove(ARTIST_PREFIX + file.getName());
        }
        ed.apply();
    }

    private static void putOrRemove(SharedPreferences.Editor ed, String key, String value) {
        if (value != null && !value.trim().isEmpty()) {
            ed.putString(key, value.trim());
        } else {
            ed.remove(key);
        }
    }

    private static String getMeta(SharedPreferences p, String prefix, String rel, File f, boolean root) {
        String v = p.getString(prefix + rel, null);
        if (v == null && root) {
            v = p.getString(prefix + f.getName(), null);
        }
        return v;
    }

    // ------------------------------------------------------------ metadata keys

    private static void applyMetaOverride(Context ctx, SharedPreferences p, File f, boolean root, Track t) {
        String rel = relKey(ctx, f);
        String title = getMeta(p, TITLE_PREFIX, rel, f, root); // legacy v1.1 key uses file name
        if (title != null && !title.trim().isEmpty()) {
            t.title = title.trim();
        }
        String songTitle = getMeta(p, SONGTITLE_PREFIX, rel, f, root);
        if (songTitle != null && !songTitle.trim().isEmpty()) {
            t.songTitle = songTitle.trim();
        }
        String artist = getMeta(p, ARTIST_PREFIX, rel, f, root);
        if (artist != null && !artist.trim().isEmpty()) {
            t.artist = artist.trim();
        }
    }

    private static boolean isRoot(Context ctx, File dir) {
        return dir != null && dir.getAbsolutePath().equals(musicDir(ctx).getAbsolutePath());
    }

    static String relKey(Context ctx, File f) {
        String root = musicDir(ctx).getAbsolutePath();
        String p = f.getAbsolutePath();
        if (p.startsWith(root + File.separator)) {
            p = p.substring(root.length() + 1);
        }
        return p.replace(File.separatorChar, '/');
    }

    private static String cleanRel(String rel) {
        String[] parts = rel.replace('\\', '/').split("/");
        StringBuilder sb = new StringBuilder();
        for (String part : parts) {
            if (part.isEmpty() || ".".equals(part) || "..".equals(part)) {
                continue;
            }
            if (sb.length() > 0) {
                sb.append('/');
            }
            sb.append(part);
        }
        return sb.toString();
    }

    // ------------------------------------------------------------- SAF helpers

    public static String queryName(Context ctx, Uri uri) {
        ContentResolver cr = ctx.getContentResolver();
        Cursor c = null;
        try {
            c = cr.query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null);
            if (c != null && c.moveToFirst()) {
                String n = c.getString(0);
                if (n != null && !n.isEmpty()) {
                    return n;
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (c != null) {
                c.close();
            }
        }
        String last = uri.getLastPathSegment();
        return last != null ? last : "unknown";
    }

    private static Long querySize(ContentResolver cr, Uri uri) {
        Cursor c = null;
        try {
            c = cr.query(uri, new String[]{OpenableColumns.SIZE}, null, null, null);
            if (c != null && c.moveToFirst() && !c.isNull(0)) {
                return c.getLong(0);
            }
        } catch (Exception ignored) {
        } finally {
            if (c != null) {
                c.close();
            }
        }
        return null;
    }

    /** Collect supported audio files under a SAF tree Uri (recursive, depth limited). */
    public static void collectTree(Context ctx, Uri treeUri, List<Source> out) {
        try {
            String rootId = DocumentsContract.getTreeDocumentId(treeUri);
            collectChildren(ctx, treeUri, rootId, out, 0);
        } catch (Exception ignored) {
        }
    }

    private static void collectChildren(Context ctx, Uri treeUri, String parentId, List<Source> out, int depth) {
        if (depth > 12 || out.size() > 2000) {
            return;
        }
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, parentId);
        String[] cols = {
                DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                DocumentsContract.Document.COLUMN_MIME_TYPE,
        };
        Cursor c = null;
        try {
            c = ctx.getContentResolver().query(children, cols, null, null, null);
            while (c != null && c.moveToNext()) {
                String id = c.getString(0);
                String name = c.getString(1);
                String mime = c.getString(2);
                if (DocumentsContract.Document.MIME_TYPE_DIR.equals(mime)) {
                    collectChildren(ctx, treeUri, id, out, depth + 1);
                } else if (isSupported(name)) {
                    out.add(new Source(DocumentsContract.buildDocumentUriUsingTree(treeUri, id), name));
                }
            }
        } catch (Exception e) {
            Log.w(TAG, "collectChildren failed for " + parentId, e);
        } finally {
            if (c != null) {
                c.close();
            }
        }
    }

    // ------------------------------------------------------------- file helpers

    private static void copy(ContentResolver cr, Uri uri, File target) throws IOException {
        InputStream in = cr.openInputStream(uri);
        if (in == null) {
            throw new IOException("openInputStream returned null");
        }
        try (InputStream is = in; OutputStream os = new FileOutputStream(target)) {
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = is.read(buf)) > 0) {
                os.write(buf, 0, n);
            }
        }
    }

    static File uniqueTarget(File dir, String name) {
        File f = new File(dir, name);
        if (!f.exists() && !f.getName().startsWith(".trash")) {
            return f;
        }
        int dot = name.lastIndexOf('.');
        String stem = dot > 0 ? name.substring(0, dot) : name;
        String ext = dot > 0 ? name.substring(dot) : "";
        for (int i = 2; i < 1000; i++) {
            File c = new File(dir, stem + " (" + i + ")" + ext);
            if (!c.exists()) {
                return c;
            }
        }
        return new File(dir, System.currentTimeMillis() + ext);
    }

    static String sanitize(String name) {
        String s = name.replaceAll("[\\\\/:*?\"<>|\\x00-\\x1f]", "_").trim();
        if (s.isEmpty()) {
            s = "track_" + System.currentTimeMillis() + ".mp3";
        }
        if (s.length() > 100) {
            int dot = s.lastIndexOf('.');
            String ext = (dot > 0 && s.length() - dot <= 6) ? s.substring(dot) : "";
            s = s.substring(0, 100 - ext.length()) + ext;
        }
        return s;
    }

    static String sanitizeTitle(String title) {
        String s = (title == null ? "" : title).replaceAll("[\\\\/:*?\"<>|\\x00-\\x1f]", "_").trim();
        while (s.startsWith(".")) {
            s = s.substring(1).trim();
        }
        if (s.length() > 100) {
            s = s.substring(0, 100).trim();
        }
        return s;
    }

    private static String extensionOf(String name) {
        int dot = name.lastIndexOf('.');
        return (dot > 0 && name.length() - dot <= 6) ? name.substring(dot) : "";
    }
}
