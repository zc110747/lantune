"""Self-contained regression suite for the Windows desktop player.

Usage:
    python tools/run_tests.py              # core + UI tests
    python tools/run_tests.py --core-only
    python tools/run_tests.py --ui-only

All data goes to a throw-away temp folder; the UI part runs offline
(MUSICPLAYER_OFFLINE=1) so no network is needed.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["MUSICPLAYER_OFFLINE"] = "1"
os.environ.pop("MUSICPLAYER_FORCE_ONLINE", None)

from app import (  # noqa: E402
    bili, covers, library, lyrics, lyrics_repo, paths, playlists, store, tags, theme,
    title_parser,
)
from app.models import Track  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="mp_tests_"))
SRC = TMP / "src"


# ------------------------------------------------------------------ harness

class Checker:
    def __init__(self, title: str):
        self.title = title
        self.passed = 0
        self.failed = 0
        self.failures: list[str] = []

    def ok(self, name: str, cond, detail="") -> None:
        if cond:
            self.passed += 1
        else:
            self.failed += 1
            line = "%s / %s%s" % (self.title, name, (" :: " + str(detail)) if detail else "")
            self.failures.append(line)
            print("  [FAIL] " + line, flush=True)

    def eq(self, name: str, actual, expected) -> None:
        self.ok(name, actual == expected, "actual=%r expected=%r" % (actual, expected))


def fresh_data(name: str) -> None:
    d = TMP / name
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    paths.set_data_dir(d)


def run_cmd(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("command failed (%s): %s" % (cmd[0], (r.stderr or "")[-400:]))


def make_sources() -> None:
    if SRC.is_dir():
        return
    SRC.mkdir(parents=True, exist_ok=True)
    ff = str(paths.ffmpeg())
    base = [ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i"]
    run_cmd(base + ["sine=frequency=440:duration=2", "-ac", "2", "-ar", "44100", str(SRC / "a.wav")])
    run_cmd(base + ["sine=frequency=550:duration=2", "-ac", "2", "-ar", "44100", "-acodec",
                    "libmp3lame", "-b:a", "128k", "-metadata", "title=麻雀", "-metadata",
                    "artist=李荣浩", str(SRC / "b.mp3")])
    run_cmd(base + ["sine=frequency=600:duration=2", "-ac", "2", "-ar", "44100", str(SRC / "c.wav")])
    run_cmd(base + ["sine=frequency=660:duration=2", "-ac", "2", "-ar", "44100", str(SRC / "d.wav")])
    folder = SRC / "folder"
    folder.mkdir(exist_ok=True)
    shutil.copyfile(SRC / "c.wav", folder / "e.wav")
    www = SRC / "www"
    www.mkdir(exist_ok=True)
    run_cmd([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "sine=frequency=440:duration=2", "-ac", "2", "-ar", "44100", "-c:a", "aac",
             "-b:a", "128k", "-f", "adts", str(www / "audio.m4s")])
    run_cmd([ff, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "color=c=red:s=160x160:d=1", "-frames:v", "1", str(www / "cover.png")])


# ------------------------------------------------------------------ core tests

def test_title_and_lrc(c: Checker) -> None:
    cases = [
        ("【4K修复】麻雀-李荣浩【Hi-Res无损音质】", "麻雀", "李荣浩"),
        ("[精彩音乐汇]歌曲《把未来点亮》 演唱：李昕融", "把未来点亮", "李昕融"),
        ("经典古诗儿歌《咏鹅》唐·骆宾王", "咏鹅", ""),
        ("【官方MV】起风了-买辣椒也用券", "起风了", "买辣椒也用券"),
        ("周杰伦-晴天", "晴天", "周杰伦"),
        ("独自行走在他乡", "独自行走在他乡", ""),
    ]
    for raw, title, artist in cases:
        meta = title_parser.parse(raw)
        c.eq("parse " + raw, (meta.title, meta.artist), (title, artist))

    parsed = lyrics.parse("[ti:song]\n[00:01.50]第一句\n[00:03.000]第二句\n[00:02.00]插队句\n")
    c.ok("lrc synced", parsed.synced)
    c.eq("lrc order", [(l.time_ms, l.text) for l in parsed.lines],
         [(1500, "第一句"), (2000, "插队句"), (3000, "第二句")])
    c.eq("lrc active line", parsed.index_at(2100), 1)
    c.eq("lrc offset tag", [l.time_ms for l in lyrics.parse("[offset:500]\n[00:01.00]a").lines], [1500])
    plain = lyrics.parse("纯文本第一行\n纯文本第二行")
    c.ok("plain unsynced", (not plain.synced) and len(plain.lines) == 2 and plain.index_at(1000) == -1)
    c.ok("empty lyrics", lyrics.parse("").is_empty())


def test_library_and_playlists(c: Checker) -> None:
    fresh_data("core_lib")
    a, b, d = SRC / "a.wav", SRC / "b.mp3", SRC / "d.wav"

    sa = library.inspect_source(a)
    c.eq("inspect wav", (sa.display_title, sa.format), ("a", "WAV"))
    sa.display_title, sa.song_title, sa.artist = "独自行走在他乡", "独自行走在他乡", "李昕融"
    sb = library.inspect_source(b)
    c.eq("inspect mp3 tags", (sb.display_title, sb.song_title, sb.artist), ("麻雀", "麻雀", "李荣浩"))
    sd = library.inspect_source(d)
    sd.display_title, sd.song_title, sd.artist = "宝贝宝贝", "宝贝宝贝", "李昕融"

    r = library.import_sources([sa, sb, sd])
    c.eq("import result", (r.imported, r.skipped, r.failed), (3, 0, 0))
    r2 = library.import_sources([sa, sb, sd])
    c.eq("re-import skip", (r2.imported, r2.skipped, r2.failed), (0, 3, 0))

    tracks = library.load_all()
    c.eq("track count", len(tracks), 3)
    ta = next(t for t in tracks if t.title == "独自行走在他乡")
    tb = next(t for t in tracks if t.title == "麻雀")
    td = next(t for t in tracks if t.title == "宝贝宝贝")
    c.eq("wav meta", (ta.song_title, ta.artist), ("独自行走在他乡", "李昕融"))
    c.ok("wav duration", 1500 <= ta.duration_ms <= 3000, ta.duration_ms)
    c.eq("mp3 artist", tb.artist, "李荣浩")
    info = tags.read_audio_info(ta.path)
    c.eq("wav file tags untouched (override lives in meta.json)", (info.title, info.artist), ("", ""))
    info_b = tags.read_audio_info(tb.path)
    c.eq("mp3 embedded tags", (info_b.title, info_b.artist), ("麻雀", "李荣浩"))

    # caches attached to 麻雀 before folder moves / rename
    lrc = "[00:00.00]麻雀\n[00:02.00]飞在天空"
    lyrics_repo.save_cache(tb, lyrics_repo.Cached(selected=0, offset_ms=750, candidates=[
        lyrics_repo.Candidate(id=1, name="麻雀", artist="李荣浩", lrc=lrc)]))
    covers.save(tb.path, b"\x89PNG\r\n\x1a\n" + b"x" * 200)
    old_tb_path = tb.path

    # playlists: favorites / recent / custom
    c.ok("toggle fav on", playlists.toggle_favorite(tb))
    c.ok("is fav", playlists.is_favorite(tb))
    pid = playlists.create("开车")
    c.ok("create playlist", bool(pid))
    c.eq("playlist dedupe", playlists.add_to_playlist(pid, [tb, tb, ta]), 2)
    c.eq("create duplicate rejected", playlists.create("开车"), None)
    infos = playlists.list_infos()
    c.eq("info order/names", [i.name for i in infos], ["我喜欢", "最近播放", "开车"])
    c.eq("info counts", [i.count for i in infos], [1, 0, 2])
    c.eq("fav flag", (infos[0].favorite, infos[1].recent), (True, True))
    c.ok("delete fixed playlist rejected", not playlists.delete(playlists.FAV_ID) and not playlists.delete(playlists.RECENT_ID))
    c.ok("rename playlist", playlists.rename(pid, "兜风"))
    c.eq("renamed playlist", playlists.name_of(pid), "兜风")

    # recent: newest first, dedupe, capped at 20
    for i in range(25):
        t = Track(path=str(library.music_dir() / ("recent_%02d.wav" % i)), title="R%d" % i)
        playlists.record_recent(t)
    playlists.record_recent(tb)
    raw = json.loads(paths.playlists_file().read_text(encoding="utf-8"))
    c.eq("recent cap", len(raw["recent"]), 20)
    c.eq("recent newest first", raw["recent"][0], library.rel_key(tb.path))
    c.eq("recent dedupe", len([x for x in raw["recent"] if x == library.rel_key(tb.path)]), 1)

    # folders + moving track + cache/meta migration
    library.create_folder("", "Rock")
    library.create_folder("Rock", "Live")
    folders = library.list_folders("")
    c.eq("folder counts", [(f.name, f.count, f.sub_count) for f in folders], [("Rock", 0, 1)])
    mv = library.move_tracks([tb], "Rock/Live")
    c.eq("move result", (mv.imported, mv.failed), (1, 0))
    moved = Path(tb.path)
    c.eq("moved path", library.rel_key(moved), "Rock/Live/b.mp3")
    c.ok("lyric cache moved", lyrics_repo.cache_file(moved).is_file() and not Path(old_tb_path).exists())
    c.eq("cover moved", len(covers.load(moved) or b""), 208)
    c.ok("favorite survived move", playlists.is_favorite(tb))
    tb = library.read_track(moved)
    c.eq("meta readable after move", (tb.title, tb.artist, tb.song_title), ("麻雀", "李荣浩", "麻雀"))

    # folder rename migrates tracks / caches / meta / playlists
    new_prefix = library.rename_folder("Rock", "Concert")
    c.eq("folder renamed", new_prefix, "Concert")
    moved2 = library.music_dir() / "Concert" / "Live" / "b.mp3"
    c.ok("file under new folder", moved2.is_file())
    c.ok("cache followed folder rename", lyrics_repo.cache_file(moved2).is_file())
    c.eq("cover followed folder rename", len(covers.load(moved2) or b""), 208)
    c.ok("favorite followed folder rename", playlists.is_favorite(Track(path=str(moved2), title="麻雀")))
    loaded = library.load("Concert/Live")
    c.eq("load after folder rename", [t.title for t in loaded], ["麻雀"])

    # track rename: file renamed, title/song/artist synced, caches migrated, offset kept
    tb = loaded[0]
    lyrics_repo.save_offset(tb, lyrics_repo.load_cache(tb), 750)
    library.rename(tb, "麻雀新版")
    c.eq("renamed file", tb.path, str(library.music_dir() / "Concert" / "Live" / "麻雀新版.mp3"))
    c.eq("rename keeps song title", (tb.title, tb.song_title, tb.artist), ("麻雀新版", "麻雀", "李荣浩"))
    c.eq("lyric cache after rename", lyrics_repo.load_cache(tb).offset_ms, 750)
    c.eq("cover after rename", len(covers.load(tb.path) or b""), 208)
    library.set_track_meta(tb.path, "麻雀新版", "麻雀新版", "新歌手")
    tb = library.read_track(tb.path)
    c.eq("meta override", (tb.title, tb.song_title, tb.artist), ("麻雀新版", "麻雀新版", "新歌手"))
    c.ok("favorite after track rename", playlists.is_favorite(tb))
    c.eq("folder non-empty delete refused", _raises_oserror(lambda: library.delete_folder("Concert/Live")), True)

    # delete removes file, cache, cover, meta and playlist records
    old_path = tb.path
    c.ok("delete ok", library.delete(tb))
    c.ok("file removed", not Path(old_path).exists())
    c.ok("lyric cache removed", not lyrics_repo.cache_file(old_path).exists())
    c.ok("cover removed", covers.load(old_path) is None)
    c.ok("meta removed", library.get_meta(library.rel_key(old_path)) == {})
    c.ok("favorites cleaned", not playlists.is_favorite(tb))
    c.eq("playlist cleaned", playlists.list_infos()[2].count, 1)

    # deleting an empty folder works; clear wipes library + caches + playlists
    library.delete_folder("Concert/Live")
    c.eq("folders after delete", library.list_folders("Concert"), [])
    library.clear()
    c.eq("clear tracks", library.load_all(), [])
    c.eq("clear playlists", [(i.name, i.count) for i in playlists.list_infos()],
         [("我喜欢", 0), ("最近播放", 0)])


def _raises_oserror(fn) -> bool:
    try:
        fn()
    except OSError:
        return True
    return False


def test_bili_link_import(c: Checker) -> None:
    fresh_data("core_bili")
    www = SRC / "www"
    if not www.is_dir():
        make_sources()

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), lambda *a, **k: Quiet(*a, directory=str(www), **k))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    orig_get_json = bili._get_json

    def fake_get_json(url, referer=bili.REFERER):
        if "web-interface/view" in url:
            return {"code": 0, "data": {
                "bvid": "BV1xx411c7mD", "aid": 123,
                "title": "【4K修复】麻雀-李荣浩【Hi-Res无损音质】",
                "pic": "http://127.0.0.1:%d/cover.png" % port,
                "pages": [{"cid": 111, "page": 1, "part": "", "duration": 2.0}],
            }}
        if "player/playurl" in url:
            return {"code": 0, "data": {"dash": {"audio": [{
                "id": 30280,
                "baseUrl": "http://127.0.0.1:%d/audio.m4s" % port,
                "backupUrl": [], "bandwidth": 192000,
                "codecs": "mp4a.40.2", "mimeType": "audio/mp4",
            }]}}}
        raise AssertionError("unexpected API url: " + url)

    try:
        bili._get_json = fake_get_json
        c.eq("split links", bili.split_links(
            "看看这个 https://www.bilibili.com/video/BV1xx411c7mD 不错\n"
            "https://www.bilibili.com/video/BV1xx411c7mD"),
            ["https://www.bilibili.com/video/BV1xx411c7mD"])

        plan = bili.prepare("https://www.bilibili.com/video/BV1xx411c7mD", False)
        c.eq("prepare items/errors", (len(plan.items), plan.failed, plan.errors), (1, 0, []))
        it = plan.items[0]
        c.eq("prepared meta", (it.bvid, it.cid, it.song_title, it.artist),
             ("BV1xx411c7mD", 111, "麻雀", "李荣浩"))
        c.eq("prepared duration", it.duration_ms, 2000)

        library.create_folder("", "下载")
        it.raw_name, it.song_title, it.artist = "麻雀", "麻雀", "李荣浩"
        msgs: list[str] = []
        res = bili.execute(plan, "下载", progress=msgs.append, fmt="wav")
        c.eq("wav import result", (res.imported, res.failed, res.errors), (1, 0, []))
        c.ok("progress reported", any("转换 WAV" in m for m in msgs), msgs[-3:])
        ts = library.load("下载")
        c.eq("wav zip track", [(t.title, t.song_title, t.artist) for t in ts],
             [("麻雀", "麻雀", "李荣浩")])
        info = tags.read_audio_info(ts[0].path)
        c.eq("wav file tags", (info.title, info.artist), ("麻雀", "李荣浩"))
        c.ok("wav cover saved", len(covers.load(ts[0].path) or b"") > 100)
        c.ok("tmp job cleaned", not (paths.data_dir() / "tmp" / "link_import").exists())

        plan2 = bili.prepare("https://www.bilibili.com/video/BV1xx411c7mD", False)
        it2 = plan2.items[0]
        it2.raw_name, it2.song_title, it2.artist = "麻雀MP3", "麻雀", "李荣浩"
        res2 = bili.execute(plan2, "", fmt="mp3")
        c.eq("mp3 import result", (res2.imported, res2.failed, res2.errors), (1, 0, []))
        mp3 = library.music_dir() / "麻雀MP3.mp3"
        c.ok("mp3 created", mp3.is_file() and mp3.stat().st_size > 1000)
        info_mp3 = tags.read_audio_info(mp3)
        c.eq("mp3 tags", (info_mp3.title, info_mp3.artist), ("麻雀", "李荣浩"))
        raw = library.read_track(mp3)
        c.eq("mp3 meta override", (raw.title, raw.song_title, raw.artist), ("麻雀MP3", "麻雀", "李荣浩"))
        c.ok("mp3 cover saved", len(covers.load(mp3) or b"") > 100)
    finally:
        bili._get_json = orig_get_json
        srv.shutdown()
        srv.server_close()


def test_lyrics_search(c: Checker) -> None:
    fresh_data("core_lyrics")
    a = SRC / "a.wav"
    sa = library.inspect_source(a)
    sa.display_title = sa.song_title = "宝贝宝贝"
    sa.artist = "李昕融"
    library.import_sources([sa])
    t = library.load("")[0]

    calls: list[str] = []

    def fake_http(url, deadline, cancel):
        calls.append(url)
        if "/api/search/get/web" in url:
            q = urllib.parse.unquote(url.split("s=")[1].split("&")[0])
            if q == "宝贝宝贝 李昕融":
                return json.dumps({"code": 200, "result": {"songs": [
                    {"id": 101, "name": "宝贝宝贝", "duration": 2000,
                     "artists": [{"name": "李昕融"}], "album": {"name": "儿歌"}},
                    {"id": 102, "name": "宝贝宝贝 (伴奏)", "duration": 2000,
                     "artists": [{"name": "李昕融"}], "album": {"name": "儿歌"}},
                    {"id": 103, "name": "完全无关", "duration": 200000,
                     "artists": [{"name": "别人"}], "album": {"name": ""}},
                ]}}, ensure_ascii=False)
            return json.dumps({"code": 200, "result": {"songs": []}})
        if "/api/song/lyric" in url:
            sid = url.split("id=")[1].split("&")[0]
            if sid == "101":
                return json.dumps({"code": 200, "lrc": {
                    "lyric": "[00:00.00]宝贝宝贝\n[00:02.00]两只老虎爱跳舞"}}, ensure_ascii=False)
            if sid == "102":
                return json.dumps({"code": 200, "lrc": {"lyric": "纯伴奏无歌词"}}, ensure_ascii=False)
            return json.dumps({"code": 200, "lrc": {"lyric": ""}})
        return None

    orig_http, orig_online = lyrics_repo._http_get, lyrics_repo.is_online
    try:
        lyrics_repo._http_get = fake_http
        lyrics_repo.is_online = lambda: True
        cached = lyrics_repo.search_and_cache(t, 5000, None)
        c.ok("search returns cache", cached is not None)
        c.eq("selected synced candidate", (cached.selected, cached.offset_ms), (0, 0))
        c.eq("candidate names", [x.name for x in cached.candidates], ["宝贝宝贝", "宝贝宝贝 (伴奏)"])
        c.eq("lrc fetched", cached.candidates[0].lrc.splitlines()[0], "[00:00.00]宝贝宝贝")
        c.eq("cache file json", json.loads(lyrics_repo.cache_file(t.path).read_text(encoding="utf-8"))["offsetMs"], 0)
        c.eq("cached reload", (lyrics_repo.load_cache(t).selected, len(lyrics_repo.load_cache(t).candidates)), (0, 2))

        # offset persists, selected candidate switch persists
        c.ok("save offset", lyrics_repo.save_offset(t, cached, 750))
        c.eq("offset persisted", lyrics_repo.load_cache(t).offset_ms, 750)
        updated = lyrics_repo.select_candidate(t, cached, 1, 3000, None)
        c.ok("switch candidate", updated is not None and updated.selected == 1)
        c.eq("switch persisted", lyrics_repo.load_cache(t).selected, 1)
        c.eq("switch kept offset", lyrics_repo.load_cache(t).offset_ms, 750)

        # offline: no new search, empty candidate cannot load
        lyrics_repo.is_online = lambda: False
        c.eq("offline search skipped", lyrics_repo.search_and_cache(t, 2000, None), None)
        empty = lyrics_repo.Cached(selected=0, offset_ms=0, candidates=[
            lyrics_repo.Candidate(id=9, name="x", lrc="")])
        c.eq("offline empty lrc rejected", lyrics_repo.select_candidate(t, empty, 0, 1000, None), None)
        c.eq("offline cached lyrics still readable", lyrics_repo.load_cache(t).selected, 1)

        # rename migrates cache + offset; delete removes the cache file
        old = t.path
        library.rename(t, "宝贝改名")
        c.eq("cache migrated with rename", lyrics_repo.load_cache(t).offset_ms, 750)
        c.ok("old cache gone", not lyrics_repo.cache_file(old).exists())
        library.delete(t)
        c.ok("cache removed with delete", not lyrics_repo.cache_file(t.path).exists())
    finally:
        lyrics_repo._http_get, lyrics_repo.is_online = orig_http, orig_online


# ------------------------------------------------------------------ UI test

def test_ui_end_to_end(c: Checker) -> None:
    fresh_data("ui_data")
    make_sources()

    from PySide6.QtCore import QEvent, QEventLoop, QPointF, QSize, Qt, QTimer
    from PySide6.QtGui import QFont, QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton, QLineEdit

    from app import dialogs
    from app.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(13)
    app.setFont(font)
    theme.set_current("light")
    theme.apply_palette(app)
    app.setStyleSheet(theme.build_qss())

    def pump(ms: int = 80) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def wait_until(pred, timeout: float = 8.0) -> bool:
        loop = QEventLoop()
        t0 = time.monotonic()

        def check():
            try:
                ok = bool(pred())
            except Exception:
                ok = False
            if ok or time.monotonic() - t0 > timeout:
                loop.quit()

        tm = QTimer()
        tm.timeout.connect(check)
        tm.start(25)
        QTimer.singleShot(int(timeout * 1000) + 100, loop.quit)
        loop.exec()
        tm.stop()
        try:
            return bool(pred())
        except Exception:
            return False

    def auto_modal(expected, cb, timeout: float = 6.0) -> dict:
        """Run cb once the next active modal dialog matches expected type."""
        state = {"hit": False, "error": ""}

        def poll():
            dlg = QApplication.activeModalWidget()
            if dlg is not None and isinstance(dlg, expected):
                state["hit"] = True
                try:
                    cb(dlg)
                except Exception as exc:  # noqa: BLE001
                    state["error"] = repr(exc)
                    try:
                        dlg.reject()
                    except Exception:
                        pass
            elif time.monotonic() < deadline:
                QTimer.singleShot(25, poll)

        deadline = time.monotonic() + timeout
        QTimer.singleShot(25, poll)
        return state

    def drag(widget, x: float, y0: float, y1: float) -> None:
        p0, p1 = QPointF(x, y0), QPointF(x, y1)
        press = QMouseEvent(QEvent.Type.MouseButtonPress, p0, p0, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(widget, press)
        move = QMouseEvent(QEvent.Type.MouseMove, p1, p0, Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(widget, move)
        release = QMouseEvent(QEvent.Type.MouseButtonRelease, p1, p1, Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(widget, release)

    w = MainWindow(initial_folder="", restore_state=False)
    w.show()
    pump(300)

    # ---- top navigation (menus on top, not bottom) & empty state
    c.ok("top bar at top", w.top_bar.geometry().top() == 0 and w.top_bar.geometry().height() == 64,
         w.top_bar.geometry())
    c.eq("tab names", [w.tab_buttons[k].text() for k in ("home", "player", "playlists")],
         ["主页", "播放", "歌单"])
    c.ok("tabs inside top bar", all(w.tab_buttons[k].parent() is w.top_bar for k in w.tab_buttons))
    root_layout = w.centralWidget().layout()
    c.eq("layout order top bar / pages / mini",
         (root_layout.indexOf(w.top_bar), root_layout.indexOf(w.stack), root_layout.indexOf(w.mini)), (0, 1, 2))
    c.eq("empty home page", w.home.stack.currentIndex(), 1)
    c.eq("current tab", w.current_tab, "home")
    c.ok("nothing playing initially", w.player.get_track() is None)

    # ---- settings import: local files with 3 editable fields
    def fill_import(dlg):
        e0 = dlg._edits[0]
        e0[0].setText("独自行走在他乡")
        e0[1].setText("独自行走在他乡")
        e0[2].setText("李昕融")
        # second row (mp3 with tags) keeps parsed values; third row edits artist only
        e2 = dlg._edits[2]
        e2[2].setText("儿歌歌手")
        dlg.accept()

    st = auto_modal(dialogs.ImportConfirmDialog, fill_import)
    w.start_local_import([str(SRC / "a.wav"), str(SRC / "b.mp3"), str(SRC / "c.wav")])
    c.ok("import dialog shown", wait_until(lambda: st["hit"], 5) and not st["error"], st)
    c.ok("import finished", wait_until(lambda: not w.importing and len(w.home._all_tracks) == 3, 10))
    pump(120)
    titles = sorted(t.title for t in w.home._all_tracks)
    c.eq("imported titles", titles, ["c", "独自行走在他乡", "麻雀"])
    t_edit = next(t for t in w.home._all_tracks if t.title == "独自行走在他乡")
    c.eq("import fields applied", (t_edit.song_title, t_edit.artist), ("独自行走在他乡", "李昕融"))
    c.eq("parsed mp3 tags kept", next(t for t in w.home._all_tracks if t.title == "麻雀").artist, "李荣浩")
    c.eq("artist-only edit", next(t for t in w.home._all_tracks if t.title == "c").artist, "儿歌歌手")
    c.eq("home shows cards", w.home.stack.currentIndex(), 0)
    c.eq("home list rows", w.home.list.count(), 3)

    # ---- folder import (recursive) into library
    def fill_folder_import(dlg):
        e0 = dlg._edits[0]
        e0[0].setText("文件夹歌曲")
        e0[1].setText("文件夹歌曲")
        e0[2].setText("歌手D")
        dlg.accept()

    st = auto_modal(dialogs.ImportConfirmDialog, fill_folder_import)
    w.start_folder_import(str(SRC / "folder"))
    c.ok("folder import dialog", wait_until(lambda: st["hit"], 5) and not st["error"], st)
    c.ok("folder import finished", wait_until(lambda: not w.importing and len(w.home._all_tracks) == 4, 10))
    pump(100)
    c.ok("folder track imported", any(t.title == "文件夹歌曲" for t in w.home._all_tracks))

    # ---- search / sort
    w.home.search.setText("麻雀")
    pump(60)
    c.eq("search filters", [t.title for t in w.home.visible_tracks()], ["麻雀"])
    w.home.search.setText("没有这个")
    pump(60)
    c.eq("search empty page", w.home.stack.currentIndex(), 1)
    w.home.search.setText("")
    pump(60)
    c.eq("search cleared", len(w.home.visible_tracks()), 4)
    w.home._set_sort(1)
    pump(60)
    c.eq("sort by title", [t.title for t in w.home.visible_tracks()],
         sorted([t.title for t in w.home._all_tracks], key=str.casefold))
    w.home._set_sort(0)

    # ---- home page is flat: songs in subfolders still appear, no folder rows
    library.create_folder("", "Rock")
    library.create_folder("Rock", "Live")
    t_d = next(t for t in w.home._all_tracks if t.title == "文件夹歌曲")
    library.move_tracks([t_d], "Rock/Live")
    w.load_home()
    c.ok("flat home includes nested song",
         wait_until(lambda: "文件夹歌曲" in [t.title for t in w.home.visible_tracks()], 5))
    c.eq("no folder navigation", w.home.title_btn.text(), "主页")
    c.eq("all rows are tracks", {r["type"] for r in w.home.list.rows()}, {"track"})

    # ---- play from home: queue = home list, recent recorded, state saved
    wait_until(lambda: len(w.home.visible_tracks()) == 4, 5)
    first = w.home.visible_tracks()[0]
    w.on_home_track_activated(first)
    c.ok("home track starts playing", wait_until(lambda: w.player.is_playing(), 5))
    c.ok("position advances", wait_until(lambda: w.player.get_position() > 250, 5))
    c.eq("queue owner", w.queue_owner, "home")
    c.eq("queue size = home list", w.player.size(), 4)
    c.ok("mini bar visible", w.mini.isVisible())
    c.eq("recent recorded", [t.path for t in playlists.load_tracks(playlists.RECENT_ID)][:1],
         [w.player.get_track().path])
    c.eq("state saved path", store.load_state().get("path"), w.player.get_track().path)
    c.ok("mini title matches", first.title in w.mini.title.full_text(), w.mini.title.full_text())

    # ---- favorite toggle from the player page heart
    w.toggle_fav_current()
    pump(60)
    cur = w.player.get_track()
    c.ok("favorite on", playlists.is_favorite(cur) and w.player_page.btn_fav.isChecked())
    c.eq("favorites count", playlists.list_infos()[0].count, 1)
    w.toggle_fav_current()
    pump(60)
    c.ok("favorite off", not playlists.is_favorite(cur) and not w.player_page.btn_fav.isChecked())
    w.toggle_fav_current()
    pump(60)

    # ---- player page: lyrics panel + manual offset (+/- 0.25s, cached)
    w.switch_tab("player")
    pump(120)
    c.eq("player tab active", w.current_tab, "player")
    c.ok("mini hidden on player tab", not w.mini.isVisible())
    c.ok("lyrics hidden without cache", not w.player_page.lyrics_row.isVisible())
    cur = w.player.get_track()
    lrc = "[00:00.00]第一句\n[00:02.00]第二句\n[00:04.00]第三句"
    lyrics_repo.save_cache(cur, lyrics_repo.Cached(selected=0, offset_ms=0, candidates=[
        lyrics_repo.Candidate(id=1, name="测试", artist="歌手", lrc=lrc)]))
    w._load_lyrics_for(cur)
    pump(120)
    c.ok("lyrics visible from cache", w.player_page.lyrics_row.isVisible())
    c.eq("offset initial", w.player_page.offset_value.text(), "0.00s")
    c.eq("offset widgets order", [w.player_page.offset_col.layout().itemAt(i).widget()
                                  for i in (1, 2, 3)],
         [w.player_page.btn_plus, w.player_page.offset_value, w.player_page.btn_minus])
    c.eq("plus icon", w.player_page.btn_plus._kind, "plus")
    c.eq("minus icon", w.player_page.btn_minus._kind, "minus")
    w.player_page.btn_plus.click()
    w.player_page.btn_plus.click()
    pump(60)
    c.eq("offset +0.50s label", w.player_page.offset_value.text(), "+0.50s")
    c.eq("offset +0.50s cached", lyrics_repo.load_cache(cur).offset_ms, 500)
    c.eq("offset +0.50s cached value", json.loads(lyrics_repo.cache_file(cur.path).read_text(encoding="utf-8"))["offsetMs"], 500)
    w.player_page.btn_minus.click()
    pump(60)
    c.eq("offset +0.25s label", w.player_page.offset_value.text(), "+0.25s")
    c.eq("offset +0.25s cached", lyrics_repo.load_cache(cur).offset_ms, 250)

    # offset is restored when coming back to the track; other track hides lyrics
    other = next(t for t in w.player.queue if t.path != cur.path)
    w.player.play_at(w.player.queue.index(other))
    c.ok("switched to other track", wait_until(lambda: w.player.get_track().path == other.path, 5))
    pump(200)
    c.ok("other track has no lyrics", not w.player_page.lyrics_row.isVisible())
    w.player.play_at(w.player.queue.index(cur))
    c.ok("back to cached track", wait_until(lambda: w.player.get_track().path == cur.path, 5))
    pump(250)
    c.ok("lyrics restored", w.player_page.lyrics_row.isVisible())
    c.eq("offset restored", w.player_page.offset_value.text(), "+0.25s")

    # ---- rename current track: rename dialog has song name + artist, syncs both names
    st = auto_modal(dialogs.RenameTrackDialog, lambda dlg: (
        dlg.name_edit.setText("新歌名"), dlg.artist_edit.setText("新歌手"), dlg._on_ok()))
    old_path = cur.path
    w.rename_track(cur)
    c.ok("rename dialog handled", wait_until(lambda: any(t.title == "新歌名" for t in w.home._all_tracks), 6), st)
    pump(600)
    cur2 = w.player.get_track()
    c.eq("renamed player title/artist", (cur2.title, cur2.artist), ("新歌名", "新歌手"))
    c.eq("renamed file", Path(cur2.path).name, "新歌名.wav")
    c.ok("old file gone", not Path(old_path).exists())
    c.ok("player still on renamed track", wait_until(lambda: w.player.is_playing(), 4))
    c.eq("player labels updated", (w.player_page.title_label.full_text(),
                                   w.player_page.artist_label.full_text()), ("新歌名", "新歌手"))
    c.eq("song_title synced", cur2.song_title, "新歌名")
    c.eq("info meta synced", (library.get_meta(library.rel_key(cur2.path)).get("display"),
                              library.get_meta(library.rel_key(cur2.path)).get("songTitle"),
                              library.get_meta(library.rel_key(cur2.path)).get("artist")),
         ("新歌名", "新歌名", "新歌手"))
    c.eq("lyrics cache migrated with rename", lyrics_repo.load_cache(cur2).offset_ms, 250)
    c.eq("offset label kept after rename", w.player_page.offset_value.text(), "+0.25s")

    # ---- playlists: create / list order / add from home (strictly excludes existing) / remove
    w.switch_tab("playlists")
    pump(100)
    c.eq("playlists page list", [i.name for i in playlists.list_infos()], ["我喜欢", "最近播放"])
    st = auto_modal(dialogs.TextInputDialog, lambda dlg: (dlg.edit.setText("开车"), dlg._on_ok()))
    w.create_playlist()
    c.ok("create playlist dialog", wait_until(lambda: len(playlists.list_infos()) == 3, 4), st)
    infos = playlists.list_infos()
    drive = next(i for i in infos if i.name == "开车")
    c.eq("playlist order fixed-first", [i.name for i in infos], ["我喜欢", "最近播放", "开车"])
    w.open_playlist(drive.id)
    pump(120)
    c.eq("playlist detail empty", w.playlists_page.detail_tracks(), [])
    c.ok("recent detail hides add", not w.playlists_page.add_btn.isVisible() if w.current_playlist == playlists.RECENT_ID else True)

    def add_first_two(dlg):
        c.eq("add candidates exclude existing", len(dlg._checks), 4)
        dlg._checks[0].setChecked(True)
        dlg._checks[1].setChecked(True)
        dlg.accept()

    st = auto_modal(dialogs.AddFromHomeDialog, add_first_two)
    w.add_tracks_to_current_playlist()
    c.ok("add dialog", st["hit"] and not st["error"], st)
    pump(150)
    c.eq("detail has two tracks", len(w.playlists_page.detail_tracks()), 2)
    c.eq("playlist count", next(i for i in playlists.list_infos() if i.name == "开车").count, 2)

    def add_remaining(dlg):
        c.eq("remaining candidates", len(dlg._checks), 2)
        for cb in dlg._checks:
            cb.setChecked(True)
        dlg.accept()

    st = auto_modal(dialogs.AddFromHomeDialog, add_remaining)
    w.add_tracks_to_current_playlist()
    c.ok("add remaining dialog", st["hit"] and not st["error"], st)
    pump(150)
    c.eq("detail has all four", len(w.playlists_page.detail_tracks()), 4)

    # remove one (hover delete button invokes same handler)
    victim = w.playlists_page.detail_tracks()[1]
    w.remove_track_from_current_playlist(victim)
    pump(120)
    c.eq("removed from playlist", len(w.playlists_page.detail_tracks()), 3)

    # play from playlist -> queue stays inside playlist (loop within playlist)
    w.on_playlist_track_activated(w.playlists_page.detail_tracks()[0])
    c.ok("playlist playback starts", wait_until(lambda: w.player.is_playing(), 5))
    c.eq("playlist queue owner", w.queue_owner, "playlist:" + drive.id)
    c.eq("playlist queue size", w.player.size(), 3)

    # recent detail: tracks listed newest first, no add button
    w.open_playlist(playlists.RECENT_ID)
    pump(120)
    c.ok("recent detail lists plays", len(w.playlists_page.detail_tracks()) >= 2)
    c.ok("recent detail hides add", not w.playlists_page.add_btn.isVisible())

    # playlist menu actions via handlers: rename then delete (with confirm dialog)
    st = auto_modal(dialogs.TextInputDialog, lambda dlg: (dlg.edit.setText("兜风"), dlg._on_ok()))
    w._rename_playlist(next(i for i in playlists.list_infos() if i.name == "开车"))
    c.ok("playlist renamed", wait_until(lambda: any(i.name == "兜风" for i in playlists.list_infos()), 4), st)

    st = auto_modal(dialogs.BaseDialog, lambda dlg: dlg.accept())
    w._delete_playlist(next(i for i in playlists.list_infos() if i.name == "兜风"))
    c.ok("playlist deleted", wait_until(lambda: all(i.name != "兜风" for i in playlists.list_infos()), 4), st)

    # ---- swipe up/down on the player page switches tracks
    w.switch_tab("home")
    pump(100)
    w.on_home_track_activated(w.home.visible_tracks()[0])
    wait_until(lambda: w.player.is_playing(), 5)
    pump(200)
    w.player.set_mode(0)
    w.switch_tab("player")
    pump(150)
    start_idx = w.player.get_index()
    c.ok("queue index valid", 0 <= start_idx < w.player.size())
    drag(w.player_page, 380, 560, 380)
    c.ok("swipe up -> next", wait_until(lambda: w.player.get_index() == start_idx + 1, 4),
         "idx=%s size=%s" % (w.player.get_index(), w.player.size()))
    pump(120)
    drag(w.player_page, 380, 380, 560)
    c.ok("swipe down -> prev", wait_until(lambda: w.player.get_index() == start_idx, 4),
         "idx=%s" % (w.player.get_index()))
    pump(120)

    # ---- delete the playing track: file + cache + playlists cleaned, player stops
    cur = w.player.get_track()
    cur_path = cur.path
    cur_title = cur.title
    st = auto_modal(dialogs.BaseDialog, lambda dlg: dlg.accept())
    w.confirm_delete_track(cur)
    c.ok("delete confirm handled", st["hit"] and not st["error"], st)
    c.ok("playing track cleared", wait_until(lambda: w.player.get_track() is None, 5))
    c.ok("deleted file gone", not Path(cur_path).exists())
    c.ok("deleted cache gone", not lyrics_repo.cache_file(cur_path).exists())
    c.ok("deleted from favorites/recent",
         all(t.title != cur_title for t in playlists.load_tracks(playlists.FAV_ID)) and
         all(t.path != cur_path for t in playlists.load_tracks(playlists.RECENT_ID)))
    c.ok("home after delete", wait_until(lambda: len(w.home._all_tracks) == 3, 5))

    # ---- theme toggle (light default / dark / back to light)
    c.eq("default theme", store.get_setting("theme"), "light")
    w.apply_theme("dark")
    pump(80)
    c.eq("dark applied", (store.get_setting("theme"), theme.current()), ("dark", "dark"))
    c.ok("dark stylesheet", theme.color("bg").name().lower() in app.styleSheet().lower())
    w.apply_theme("light")
    pump(80)
    c.eq("light restored", theme.current(), "light")

    # ---- clear library via settings handler (confirm) wipes everything
    st = auto_modal(dialogs.BaseDialog, lambda dlg: dlg.accept())
    w.confirm_clear_library()
    c.ok("clear confirm handled", st["hit"] and not st["error"], st)
    c.ok("library cleared", wait_until(lambda: len(w.home._all_tracks) == 0, 5))
    c.eq("home empty page again", w.home.stack.currentIndex(), 1)
    c.eq("player cleared", w.player.get_track(), None)
    c.eq("settings kept", store.get_setting("theme"), "light")

    # ---- close while playing (real event loop is started in run_ui below for one extra pass)
    w.close()
    pump(120)
    c.ok("window closed cleanly", not w.isVisible())


def test_ui_restore_and_close(c: Checker) -> None:
    """Restart restore path (last track restored paused) + clean exit while playing."""
    fresh_data("ui_restore")
    make_sources()
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from app import dialogs
    from app.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(13)
    app.setFont(font)
    theme.set_current("light")
    theme.apply_palette(app)
    app.setStyleSheet(theme.build_qss())

    def pump(ms: int = 80) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def wait_until(pred, timeout: float = 8.0) -> bool:
        loop = QEventLoop()
        t0 = time.monotonic()

        def check():
            try:
                ok = bool(pred())
            except Exception:
                ok = False
            if ok or time.monotonic() - t0 > timeout:
                loop.quit()

        tm = QTimer()
        tm.timeout.connect(check)
        tm.start(25)
        QTimer.singleShot(int(timeout * 1000) + 100, loop.quit)
        loop.exec()
        tm.stop()
        try:
            return bool(pred())
        except Exception:
            return False

    def auto_modal(expected, cb, timeout: float = 6.0) -> dict:
        state = {"hit": False}

        def poll():
            dlg = QApplication.activeModalWidget()
            if dlg is not None and isinstance(dlg, expected):
                state["hit"] = True
                cb(dlg)
            elif time.monotonic() < deadline:
                QTimer.singleShot(25, poll)

        deadline = time.monotonic() + timeout
        QTimer.singleShot(25, poll)
        return state

    w = MainWindow(initial_folder="", restore_state=False)
    w.show()
    pump(300)
    auto_modal(dialogs.ImportConfirmDialog, lambda dlg: dlg.accept())
    w.start_local_import([str(SRC / "a.wav"), str(SRC / "b.mp3")])
    c.ok("restore: imports", wait_until(lambda: not w.importing and len(w.home._all_tracks) == 2, 10))
    pump(200)
    w.on_home_track_activated(w.home.visible_tracks()[1])
    c.ok("restore: playing", wait_until(lambda: w.player.is_playing(), 5))
    c.ok("restore: position", wait_until(lambda: w.player.get_position() > 600, 5))
    w.player.seek(1100)
    pump(300)
    saved = (w.player.get_track().path, w.player.get_position())
    w.close()
    pump(150)
    c.ok("restore: saved state written", store.load_state().get("path") == saved[0], store.load_state())

    w2 = MainWindow(initial_folder=None, restore_state=True)
    w2.show()
    c.ok("restore: track restored", wait_until(lambda: w2.player.get_track() is not None, 8))
    c.ok("restore: media loaded", wait_until(lambda: w2.player.get_duration() > 0, 6))
    pump(400)
    t2 = w2.player.get_track()
    c.eq("restore: same track", t2.path if t2 else None, saved[0])
    c.eq("restore: paused", w2.player.is_playing(), False)
    c.ok("restore: position near saved", abs(w2.player.get_position() - saved[1]) < 800,
         (w2.player.get_position(), saved[1]))
    c.ok("restore: player page shows track", w2.player_page.title_label.full_text() == t2.title)
    # play from restored state, then close while playing
    w2.player.toggle()
    c.ok("restore: resumes playing", wait_until(lambda: w2.player.is_playing(), 5))
    pump(200)
    w2.close()
    pump(150)
    c.ok("restore: closed while playing", not w2.isVisible())


# ------------------------------------------------------------------ entry

def main(argv: list[str]) -> int:
    only_core = "--core-only" in argv
    only_ui = "--ui-only" in argv
    paths.set_data_dir(TMP / "core_lib")
    make_sources()

    print("temp: %s" % TMP, flush=True)
    results: list[Checker] = []

    if not only_ui:
        for fn in (test_title_and_lrc, test_library_and_playlists, test_bili_link_import,
                   test_lyrics_search):
            c = Checker(fn.__name__.replace("test_", ""))
            try:
                fn(c)
            except Exception as exc:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                c.ok("no exception", False, repr(exc))
            results.append(c)
            print("[%s] %s (%d checks)" % ("PASS" if c.failed == 0 else "FAIL", c.title, c.passed + c.failed),
                  flush=True)

    if not only_core:
        if only_ui or "--core-only" not in argv:
            from PySide6.QtWidgets import QApplication
            _app = QApplication.instance() or QApplication([])
            for fn in (test_ui_end_to_end, test_ui_restore_and_close):
                c = Checker(fn.__name__.replace("test_", ""))
                try:
                    fn(c)
                except Exception as exc:  # noqa: BLE001
                    import traceback
                    traceback.print_exc()
                    c.ok("no exception", False, repr(exc))
                results.append(c)
                print("[%s] %s (%d checks)" % ("PASS" if c.failed == 0 else "FAIL", c.title,
                                               c.passed + c.failed), flush=True)

    passed = sum(c.passed for c in results)
    failed = sum(c.failed for c in results)
    print("\nRESULT: %d passed, %d failed" % (passed, failed), flush=True)
    if failed:
        for c in results:
            for f in c.failures:
                print("  FAILED: " + f, flush=True)
    try:
        shutil.rmtree(TMP, ignore_errors=True)
    except Exception:
        pass
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
