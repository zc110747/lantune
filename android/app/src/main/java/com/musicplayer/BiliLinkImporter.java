package com.musicplayer;

import android.content.Context;
import android.net.Uri;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Bilibili link import: resolve BV/av/b23.tv link -> read view info -> fetch DASH audio URL
 * -> download audio-only stream to cache -> decode to WAV in filesDir/music -> delete temp files.
 * Uses only platform APIs (HttpURLConnection + org.json + MediaCodec), no third-party libs.
 */
public final class BiliLinkImporter {
    private static final String TAG = "MusicPlayer";
    private static final String UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            + "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36";
    private static final String REFERER = "https://www.bilibili.com/";

    private static final Pattern URL_RE = Pattern.compile("https?://[^\\s<>\"'，。；、）)】]+", Pattern.CASE_INSENSITIVE);
    private static final Pattern BV_RE = Pattern.compile("[Bb][Vv]([0-9A-Za-z]{10})");
    private static final Pattern AV_RE = Pattern.compile("(?i)(?:^|[^0-9a-z])av(\\d+)");
    private static final Pattern PAGE_LINK_RE = Pattern.compile(
            "https?://(?:www\\.|m\\.)?bilibili\\.com/video/[Bb][Vv][0-9A-Za-z]{10}[^\"'<>\\s\\\\]*");

    public interface Progress {
        void onProgress(String text);
    }

    public static final class Result {
        public int imported;
        public int failed;
        public final List<String> files = new ArrayList<>();
        public final List<String> errors = new ArrayList<>();
    }

    /** One page ready to download; rawName/songTitle/artist are parsed and editable in the confirm dialog. */
    public static final class Item {
        public String bvid;
        public long aid;
        public String title;
        public String pic;
        public long cid;
        public int page;
        public String part;
        public long durationMs;
        public String rawName;   // full display title (list name)
        public String songTitle; // parsed song name (metadata)
        public String artist;    // parsed artist / composer
        public int linkNo;
        public int linkCount;
        public int pageNo;
        public int pageCount;
    }

    /** Result of resolving links and reading video info, before any download starts. */
    public static final class Plan {
        public final List<Item> items = new ArrayList<>();
        public final List<String> errors = new ArrayList<>();
        public int failed;
    }

    private interface Percent {
        void onPercent(int pct);
    }

    private static final class Resolved {
        String bvid;
        long aid;
        int page; // 0 = not specified
    }

    private static final class Page {
        long cid;
        int page;
        String part;
        long durationMs;
    }

    private static final class ViewInfo {
        String bvid;
        long aid;
        String title;
        String pic;
        final List<Page> pages = new ArrayList<>();
    }

    private static final class AudioSource {
        final List<String> urls = new ArrayList<>();
    }

    private BiliLinkImporter() {
    }

    /**
     * Resolve every link and read video info without downloading anything (background thread).
     * Errors are collected in Plan.errors / Plan.failed; never throws.
     */
    public static Plan prepare(Context ctx, String rawInput, boolean allPages) {
        Plan plan = new Plan();
        try {
            List<String> inputs = splitLinks(rawInput);
            if (inputs.isEmpty()) {
                plan.failed++;
                plan.errors.add("请输入 B 站视频链接");
                return plan;
            }
            int totalLinks = inputs.size();
            for (int li = 0; li < totalLinks; li++) {
                String one = inputs.get(li);
                try {
                    Resolved resolved = resolve(one);
                    ViewInfo view = fetchView(resolved);
                    List<Page> chosen = choosePages(view, resolved.page, allPages);
                    if (chosen.isEmpty()) {
                        throw new IOException("视频没有可导入的分 P");
                    }
                    int total = chosen.size();
                    Log.i(TAG, "link prepare: bvid=" + view.bvid + " title=" + view.title
                            + " pages=" + total + " (of " + view.pages.size() + ")");
                    for (int i = 0; i < total; i++) {
                        Page pg = chosen.get(i);
                        String rawName = displayName(view, pg, total);
                        TitleParser.Meta meta = TitleParser.parse(rawName);
                        Item it = new Item();
                        it.bvid = view.bvid;
                        it.aid = view.aid;
                        it.title = view.title;
                        it.pic = view.pic;
                        it.cid = pg.cid;
                        it.page = pg.page;
                        it.part = pg.part;
                        it.durationMs = pg.durationMs;
                        it.rawName = rawName;
                        it.songTitle = meta.title;
                        it.artist = meta.artist;
                        it.linkNo = li;
                        it.linkCount = totalLinks;
                        it.pageNo = i;
                        it.pageCount = total;
                        plan.items.add(it);
                    }
                } catch (Exception e) {
                    plan.failed++;
                    plan.errors.add((totalLinks > 1 ? "第 " + (li + 1) + " 条：" : "") + messageOf(e));
                    Log.w(TAG, "link prepare failed: " + one, e);
                }
            }
        } catch (Exception e) {
            plan.failed++;
            plan.errors.add(messageOf(e));
            Log.w(TAG, "link prepare failed", e);
        }
        return plan;
    }

    /**
     * Download / decode the pages in a prepared plan (background thread). The confirm dialog has
     * already applied any edits to item.rawName / songTitle / artist. Never throws.
     */
    public static Result execute(Context ctx, Plan plan, String targetFolder, Progress progress) {
        Result res = new Result();
        if (plan == null) {
            res.failed++;
            res.errors.add("没有可导入的链接");
            return res;
        }
        res.failed = plan.failed;
        res.errors.addAll(plan.errors);
        File tmpDir = new File(ctx.getCacheDir(), "link_import");
        cleanTmp(tmpDir);
        //noinspection ResultOfMethodCallIgnored
        tmpDir.mkdirs();
        final String fmt = MusicLibrary.getImportFormat(ctx); // "wav" (default) or "mp3"
        try {
            File dir = MusicLibrary.folderDir(ctx, targetFolder);
            if (!dir.isDirectory() && !dir.mkdirs()) {
                throw new IOException("目标目录不存在");
            }
            int total = plan.items.size();
            String coverUrl = null;
            byte[] coverBytes = null;
            for (int i = 0; i < total; i++) {
                Item it = plan.items.get(i);
                String rawName = it.rawName;
                String songTitle = it.songTitle != null ? it.songTitle.trim() : "";
                String artist = it.artist != null ? it.artist.trim() : "";
                String linkPrefix = it.linkCount > 1 ? "第 " + (it.linkNo + 1) + "/" + it.linkCount + " 条 · " : "";
                String prefix = linkPrefix + (it.pageCount > 1
                        ? "正在导入 " + (it.pageNo + 1) + "/" + it.pageCount + " · " : "正在导入 · ");
                String shortName = ellipsize(rawName, 12);
                ViewInfo view = new ViewInfo();
                view.bvid = it.bvid;
                view.aid = it.aid;
                view.title = it.title;
                view.pic = it.pic;
                Page pg = new Page();
                pg.cid = it.cid;
                pg.page = it.page;
                pg.part = it.part;
                pg.durationMs = it.durationMs;
                File tmp = new File(tmpDir, "audio_" + pg.cid + ".m4s");
                File tmpWav = new File(tmpDir, "audio_" + pg.cid + ".wav");
                File target = null;
                try {
                    report(progress, prefix + "获取音频地址…");
                    AudioSource source = fetchAudioSource(view, pg);
                    report(progress, prefix + "下载 0% · " + shortName);
                    downloadAudio(source.urls, tmp, pct ->
                            report(progress, prefix + "下载 " + pct + "% · " + shortName));

                    String safe = MusicLibrary.sanitize(rawName + "." + fmt);
                    target = MusicLibrary.uniqueTarget(dir, safe);
                    if ("mp3".equals(fmt)) {
                        report(progress, prefix + "转换 WAV 0% · " + shortName);
                        WavTranscoder.transcodeToWav(tmp, tmpWav, pg.durationMs * 1000L,
                                songTitle, artist, pct ->
                                        report(progress, prefix + "转换 WAV " + pct + "% · " + shortName));
                        //noinspection ResultOfMethodCallIgnored
                        tmp.delete();
                        report(progress, prefix + "编码 MP3 0% · " + shortName);
                        Mp3Encoder.encodeWavToMp3(tmpWav, target, 320, songTitle, artist, pct ->
                                report(progress, prefix + "编码 MP3 " + pct + "% · " + shortName));
                    } else {
                        report(progress, prefix + "转换 WAV 0% · " + shortName);
                        WavTranscoder.transcodeToWav(tmp, target, pg.durationMs * 1000L,
                                songTitle, artist, pct ->
                                        report(progress, prefix + "转换 WAV " + pct + "% · " + shortName));
                    }
                    if (!target.isFile() || target.length() <= 0) {
                        throw new IOException("生成的音频文件为空");
                    }
                    MusicLibrary.setTrackMeta(ctx, target, rawName, songTitle, artist);
                    if (it.pic != null && !it.pic.isEmpty() && !it.pic.equals(coverUrl)) {
                        coverUrl = it.pic;
                        coverBytes = downloadCover(it.pic);
                    }
                    if (coverBytes != null) {
                        CoverStore.save(ctx, target, coverBytes);
                    }
                    // Stagger mtimes so the import order survives the mtime sort.
                    //noinspection ResultOfMethodCallIgnored
                    target.setLastModified(System.currentTimeMillis() + res.imported);
                    res.imported++;
                    res.files.add(target.getName());
                    Log.i(TAG, "link import ok: " + target.getName() + " (" + target.length() + " bytes)"
                            + " title=" + songTitle + " artist=" + artist
                            + " cover=" + (coverBytes != null ? coverBytes.length : 0));
                } catch (Exception e) {
                    res.failed++;
                    String msg = messageOf(e);
                    res.errors.add(rawName + "：" + msg);
                    Log.w(TAG, "link import failed: " + rawName, e);
                    if (target != null) {
                        //noinspection ResultOfMethodCallIgnored
                        target.delete();
                    }
                } finally {
                    // Always remove intermediate files, whether the page succeeded or failed.
                    //noinspection ResultOfMethodCallIgnored
                    tmp.delete();
                    //noinspection ResultOfMethodCallIgnored
                    tmpWav.delete();
                }
            }
        } catch (Exception e) {
            res.failed++;
            res.errors.add(messageOf(e));
            Log.w(TAG, "link import failed", e);
        } finally {
            cleanTmp(tmpDir);
        }
        return res;
    }

    /** Split pasted text into link inputs: every URL found per line, or the line itself (BV / av). */
    private static List<String> splitLinks(String raw) {
        List<String> out = new ArrayList<>();
        if (raw == null) {
            return out;
        }
        for (String line : raw.split("\\r?\\n")) {
            String t = line.trim();
            if (t.isEmpty()) {
                continue;
            }
            Matcher m = URL_RE.matcher(t);
            boolean found = false;
            while (m.find()) {
                String u = stripTrailing(m.group());
                if (!u.isEmpty() && !out.contains(u)) {
                    out.add(u);
                    found = true;
                }
            }
            if (!found && !out.contains(t)) {
                out.add(t);
            }
        }
        return out;
    }

    // ------------------------------------------------------------------ resolve

    private static Resolved resolve(String rawInput) throws IOException {
        if (rawInput == null || rawInput.trim().isEmpty()) {
            throw new IOException("请输入 B 站视频链接");
        }
        String input = rawInput.trim();
        String candidate = extractUrl(input);
        if (candidate == null) {
            candidate = input;
        }
        // Only short links need a network redirect; direct BV/av URLs are parsed locally.
        if (findBv(candidate) == null && findAv(candidate) == 0 && looksLikeShortLink(candidate)) {
            candidate = resolveShortLink(candidate);
        }
        Resolved r = new Resolved();
        r.bvid = findBv(candidate);
        if (r.bvid == null) {
            r.aid = findAv(candidate);
        }
        if (r.bvid == null && r.aid <= 0) {
            throw new IOException("无法识别 B 站链接（需要 BV 号 / av 号 / b23.tv 短链）");
        }
        r.page = parsePage(candidate);
        return r;
    }

    private static String extractUrl(String input) {
        Matcher m = URL_RE.matcher(input);
        if (m.find()) {
            return stripTrailing(m.group());
        }
        // No scheme: pick a bare b23.tv / bilibili.com token from pasted share text.
        for (String tok : input.split("\\s+")) {
            String t = tok.trim();
            if (t.toLowerCase(Locale.ROOT).contains("b23.tv") || t.toLowerCase(Locale.ROOT).contains("bilibili.com")) {
                t = stripTrailing(t);
                return t.startsWith("http") ? t : "https://" + t;
            }
        }
        return null;
    }

    private static String stripTrailing(String s) {
        String out = s;
        while (out.length() > 0) {
            char c = out.charAt(out.length() - 1);
            if (c == '.' || c == ',' || c == ';' || c == ')' || c == ']' || c == '}' || c == '>' || c == '!' || c == '?') {
                // Keep a trailing '?' only if it is part of a query; harmless either way.
                if (c == '?') {
                    break;
                }
                out = out.substring(0, out.length() - 1);
            } else {
                break;
            }
        }
        return out;
    }

    private static boolean looksLikeShortLink(String url) {
        String lower = url.toLowerCase(Locale.ROOT);
        return lower.contains("b23.tv") || lower.contains("bili2233") || lower.contains("biliurl");
    }

    private static String findBv(String text) {
        if (text == null) {
            return null;
        }
        Matcher m = BV_RE.matcher(text);
        return m.find() ? "BV" + m.group(1) : null;
    }

    private static long findAv(String text) {
        if (text == null) {
            return 0;
        }
        Matcher m = AV_RE.matcher(text);
        if (m.find()) {
            try {
                return Long.parseLong(m.group(1));
            } catch (NumberFormatException ignored) {
            }
        }
        return 0;
    }

    private static int parsePage(String url) {
        try {
            String p = Uri.parse(url).getQueryParameter("p");
            if (p != null) {
                int n = Integer.parseInt(p.trim());
                if (n > 0) {
                    return n;
                }
            }
        } catch (Exception ignored) {
        }
        return 0;
    }

    private static String resolveShortLink(String url) throws IOException {
        String cur = url;
        for (int hop = 0; hop < 6; hop++) {
            HttpURLConnection c = open(cur, REFERER);
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("Accept", "text/html,application/xhtml+xml,*/*;q=0.8");
            try {
                int code = c.getResponseCode();
                String loc = c.getHeaderField("Location");
                if (code >= 300 && code < 400 && loc != null && !loc.isEmpty()) {
                    cur = new URL(new URL(cur), loc).toString();
                    continue;
                }
                String body = readText(c, code);
                Matcher m = PAGE_LINK_RE.matcher(body);
                if (m.find()) {
                    return m.group();
                }
                return cur;
            } finally {
                c.disconnect();
            }
        }
        return cur;
    }

    // --------------------------------------------------------------------- API

    private static ViewInfo fetchView(Resolved r) throws IOException {
        String api = "https://api.bilibili.com/x/web-interface/view?"
                + (r.bvid != null ? "bvid=" + r.bvid : "aid=" + r.aid);
        JSONObject root;
        try {
            root = new JSONObject(getString(api, REFERER));
        } catch (org.json.JSONException e) {
            throw new IOException("获取视频信息失败：返回内容不是有效 JSON");
        }
        int code = root.optInt("code", -1);
        if (code != 0) {
            throw new IOException("获取视频信息失败：" + root.optString("message", "code " + code)
                    + "（" + code + "）");
        }
        JSONObject data = root.optJSONObject("data");
        if (data == null) {
            throw new IOException("获取视频信息失败：返回数据为空");
        }
        ViewInfo v = new ViewInfo();
        v.bvid = data.optString("bvid", r.bvid);
        v.aid = data.optLong("aid", r.aid);
        v.title = data.optString("title", "").trim();
        v.pic = data.optString("pic", "").trim();
        if (v.title.isEmpty()) {
            v.title = v.bvid != null ? v.bvid : ("av" + v.aid);
        }
        JSONArray pages = data.optJSONArray("pages");
        if (pages != null) {
            for (int i = 0; i < pages.length(); i++) {
                JSONObject o = pages.optJSONObject(i);
                if (o == null) {
                    continue;
                }
                Page p = new Page();
                p.cid = o.optLong("cid", 0);
                p.page = o.optInt("page", i + 1);
                p.part = o.optString("part", "").trim();
                p.durationMs = Math.round(o.optDouble("duration", 0) * 1000.0);
                if (p.cid > 0) {
                    v.pages.add(p);
                }
            }
        }
        if (v.pages.isEmpty()) {
            long cid = data.optLong("cid", 0);
            if (cid <= 0) {
                throw new IOException("获取视频信息失败：缺少 cid");
            }
            Page p = new Page();
            p.cid = cid;
            p.page = 1;
            p.part = v.title;
            p.durationMs = Math.round(data.optDouble("duration", 0) * 1000.0);
            v.pages.add(p);
        }
        return v;
    }

    private static List<Page> choosePages(ViewInfo view, int pageNo, boolean allPages) {
        List<Page> out = new ArrayList<>();
        if (allPages && view.pages.size() > 1) {
            out.addAll(view.pages);
            return out;
        }
        if (pageNo > 0) {
            for (Page p : view.pages) {
                if (p.page == pageNo) {
                    out.add(p);
                    return out;
                }
            }
            // Requested page out of range: fall through to first page.
        }
        out.add(view.pages.get(0));
        return out;
    }

    private static AudioSource fetchAudioSource(ViewInfo view, Page pg) throws IOException {
        String referer = view.bvid != null
                ? "https://www.bilibili.com/video/" + view.bvid + "/"
                : REFERER;
        String api = "https://api.bilibili.com/x/player/playurl?"
                + (view.bvid != null ? "bvid=" + view.bvid : "aid=" + view.aid)
                + "&cid=" + pg.cid + "&fnval=16&qn=64&fourk=0";
        JSONObject root;
        try {
            root = new JSONObject(getString(api, referer));
        } catch (org.json.JSONException e) {
            throw new IOException("获取音频地址失败：返回内容不是有效 JSON");
        }
        int code = root.optInt("code", -1);
        if (code != 0) {
            throw new IOException("获取音频地址失败：" + root.optString("message", "code " + code)
                    + "（" + code + "）");
        }
        JSONObject data = root.optJSONObject("data");
        if (data == null) {
            throw new IOException("获取音频地址失败：返回数据为空");
        }
        AudioSource src = new AudioSource();
        JSONObject dash = data.optJSONObject("dash");
        JSONArray audios = dash != null ? dash.optJSONArray("audio") : null;
        if (audios != null && audios.length() > 0) {
            JSONObject best = null;
            long bestScore = -1;
            for (int i = 0; i < audios.length(); i++) {
                JSONObject a = audios.optJSONObject(i);
                if (a == null) {
                    continue;
                }
                String codecs = a.optString("codecs", "").toLowerCase(Locale.ROOT);
                if (codecs.contains("ec-3") || codecs.contains("ac-3")) {
                    continue; // Dolby tracks may not have a platform decoder
                }
                long bw = a.optLong("bandwidth", 0);
                long score;
                if (codecs.startsWith("mp4a.40.2")) {
                    score = 1_000_000_000L + bw; // AAC-LC preferred
                } else if (codecs.startsWith("mp4a.40")) {
                    score = 500_000_000L + bw;
                } else if (a.optString("mimeType", "").toLowerCase(Locale.ROOT).startsWith("audio/")) {
                    score = bw;
                } else {
                    continue;
                }
                if (score > bestScore) {
                    bestScore = score;
                    best = a;
                }
            }
            if (best != null) {
                addUrl(src.urls, best.optString("baseUrl", best.optString("base_url", "")));
                JSONArray backups = best.optJSONArray("backupUrl");
                if (backups == null) {
                    backups = best.optJSONArray("backup_url");
                }
                if (backups != null) {
                    for (int i = 0; i < backups.length(); i++) {
                        addUrl(src.urls, backups.optString(i, ""));
                    }
                }
            }
        }
        if (src.urls.isEmpty()) {
            // Fallback for legacy responses without DASH: progressive mp4 (audio track is extracted later).
            JSONArray durl = data.optJSONArray("durl");
            if (durl != null && durl.length() > 0) {
                JSONObject first = durl.optJSONObject(0);
                if (first != null) {
                    addUrl(src.urls, first.optString("url", ""));
                    JSONArray backups = first.optJSONArray("backup_url");
                    if (backups != null) {
                        for (int i = 0; i < backups.length(); i++) {
                            addUrl(src.urls, backups.optString(i, ""));
                        }
                    }
                }
            }
        }
        if (src.urls.isEmpty()) {
            throw new IOException("没有可用的音频流地址");
        }
        return src;
    }

    private static void addUrl(List<String> urls, String u) {
        if (u != null && !u.trim().isEmpty() && !urls.contains(u)) {
            urls.add(u);
        }
    }

    // ---------------------------------------------------------------- download

    private static void downloadAudio(List<String> urls, File dest, Percent progress) throws IOException {
        IOException last = null;
        for (String url : urls) {
            try {
                downloadOne(url, dest, progress);
                return;
            } catch (IOException e) {
                last = e;
                //noinspection ResultOfMethodCallIgnored
                dest.delete();
                Log.w(TAG, "audio download failed, trying next url", e);
            }
        }
        throw last != null ? last : new IOException("下载失败：没有可用地址");
    }

    private static void downloadOne(String url, File dest, Percent progress) throws IOException {
        File parent = dest.getParentFile();
        if (parent != null && !parent.exists()) {
            //noinspection ResultOfMethodCallIgnored
            parent.mkdirs();
        }
        String cur = url;
        for (int hop = 0; hop < 6; hop++) {
            HttpURLConnection c = open(cur, REFERER);
            c.setRequestProperty("Accept", "*/*");
            try {
                int code = c.getResponseCode();
                String loc = c.getHeaderField("Location");
                if (code >= 300 && code < 400 && loc != null && !loc.isEmpty()) {
                    cur = new URL(new URL(cur), loc).toString();
                    continue;
                }
                if (code != 200) {
                    String detail = readText(c, code);
                    throw new IOException("下载失败：HTTP " + code + " " + ellipsize(detail, 80));
                }
                long total = c.getContentLengthLong();
                long done = 0;
                int lastPct = -1;
                long lastReport = 0;
                byte[] buf = new byte[64 * 1024];
                try (InputStream in = c.getInputStream(); OutputStream os = new FileOutputStream(dest)) {
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        os.write(buf, 0, n);
                        done += n;
                        if (total > 0) {
                            int pct = (int) Math.min(100, done * 100 / total);
                            long now = System.currentTimeMillis();
                            if (pct != lastPct && (pct == 100 || now - lastReport >= 200)) {
                                lastPct = pct;
                                lastReport = now;
                                progress.onPercent(pct);
                            }
                        }
                    }
                }
                if (done < 4096) {
                    throw new IOException("下载失败：文件过小（" + done + " 字节）");
                }
                if (total > 0 && done < total) {
                    throw new IOException("下载中断（" + done + "/" + total + "）");
                }
                progress.onPercent(100);
                return;
            } finally {
                c.disconnect();
            }
        }
        throw new IOException("下载失败：重定向次数过多");
    }

    /** Fetch cover bytes (jpg/png) from the view API "pic" URL; null on any failure. */
    private static byte[] downloadCover(String url) {
        if (url == null || url.trim().isEmpty()) {
            return null;
        }
        String u = url.trim();
        if (u.startsWith("//")) {
            u = "https:" + u;
        } else if (u.startsWith("http://")) {
            u = "https://" + u.substring(7);
        }
        HttpURLConnection c = null;
        try {
            c = open(u, REFERER);
            int code = c.getResponseCode();
            if (code != 200) {
                return null;
            }
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[16 * 1024];
                int n;
                while ((n = in.read(buf)) > 0) {
                    bos.write(buf, 0, n);
                    if (bos.size() > 6 * 1024 * 1024) {
                        break;
                    }
                }
                return bos.toByteArray();
            }
        } catch (Exception e) {
            Log.w(TAG, "cover download failed: " + e.getMessage());
            return null;
        } finally {
            if (c != null) {
                c.disconnect();
            }
        }
    }

    // -------------------------------------------------------------- http utils

    private static HttpURLConnection open(String url, String referer) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(15000);
        c.setReadTimeout(30000);
        c.setInstanceFollowRedirects(false);
        c.setRequestMethod("GET");
        c.setRequestProperty("User-Agent", UA);
        c.setRequestProperty("Referer", referer);
        c.setRequestProperty("Accept-Language", "zh-CN,zh;q=0.9");
        return c;
    }

    private static String getString(String url, String referer) throws IOException {
        String cur = url;
        for (int hop = 0; hop < 5; hop++) {
            HttpURLConnection c = open(cur, referer);
            c.setRequestProperty("Accept", "application/json, text/plain, */*");
            try {
                int code = c.getResponseCode();
                String loc = c.getHeaderField("Location");
                if (code >= 300 && code < 400 && loc != null && !loc.isEmpty()) {
                    cur = new URL(new URL(cur), loc).toString();
                    continue;
                }
                String body = readText(c, code);
                if (code < 200 || code >= 300) {
                    throw new IOException("请求失败：HTTP " + code + " " + ellipsize(body, 80));
                }
                return body;
            } finally {
                c.disconnect();
            }
        }
        throw new IOException("请求失败：重定向次数过多");
    }

    private static String readText(HttpURLConnection c, int code) throws IOException {
        InputStream in = null;
        try {
            in = (code >= 200 && code < 400) ? c.getInputStream() : c.getErrorStream();
            if (in == null) {
                return "";
            }
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[16 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) {
                bos.write(buf, 0, n);
                if (bos.size() > 2 * 1024 * 1024) {
                    break;
                }
            }
            return new String(bos.toByteArray(), StandardCharsets.UTF_8);
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (IOException ignored) {
                }
            }
        }
    }

    // ------------------------------------------------------------------- misc

    private static void cleanTmp(File tmpDir) {
        File[] files = tmpDir.listFiles();
        if (files != null) {
            for (File f : files) {
                if (f.isDirectory()) {
                    cleanTmp(f);
                } else {
                    //noinspection ResultOfMethodCallIgnored
                    f.delete();
                }
            }
        }
        //noinspection ResultOfMethodCallIgnored
        tmpDir.delete();
    }

    private static String displayName(ViewInfo view, Page pg, int total) {
        if (total > 1 && pg.part != null && !pg.part.isEmpty()) {
            return pg.part;
        }
        return view.title;
    }

    private static void report(Progress p, String text) {
        if (p != null) {
            p.onProgress(text);
        }
    }

    private static String messageOf(Exception e) {
        String m = e.getMessage();
        if (m == null || m.trim().isEmpty()) {
            m = e.getClass().getSimpleName();
        }
        return m;
    }

    private static String ellipsize(String s, int max) {
        if (s == null) {
            return "";
        }
        String one = s.replaceAll("\\s+", " ").trim();
        return one.length() <= max ? one : one.substring(0, max - 1) + "…";
    }
}
