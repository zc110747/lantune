"""Bilibili link import: prepare (parse metadata) -> execute (download audio + convert).

Port of the Android BiliLinkImporter. Prepare resolves b23.tv short links, reads
api.bilibili.com view info and collects display title / parsed song title / artist per
page. Execute downloads the best DASH AAC stream to a temp dir, transcodes to WAV
(16-bit PCM, LIST/INFO tags) or MP3 (320 kbps, ID3v2.3), stores the cover, and always
cleans intermediate files whether it succeeds or fails.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import covers, library, paths, tags, title_parser
from .models import LinkItem, LinkPlan, LinkResult

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
REFERER = "https://www.bilibili.com/"

URL_RE = re.compile(r"https?://[^\s<>\"'，。；、）)】]+", re.IGNORECASE)
BV_RE = re.compile(r"[Bb][Vv]([0-9A-Za-z]{10})")
AV_RE = re.compile(r"(?i)(?:^|[^0-9a-z])av(\d+)")
PAGE_LINK_RE = re.compile(
    r"https?://(?:www\.|m\.)?bilibili\.com/video/[Bb][Vv][0-9A-Za-z]{10}[^\"'<>\s\\]*"
)


class BiliError(Exception):
    pass


# -------------------------------------------------------------------- HTTP

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(req: urllib.request.Request, timeout: float = 20.0):
    opener = urllib.request.build_opener(_NoRedirect)
    return opener.open(req, timeout=timeout)


def _http_get(url: str, referer: str = REFERER, timeout: float = 20.0,
              max_hops: int = 5, max_bytes: int | None = None) -> bytes:
    cur = url
    for _ in range(max_hops):
        req = urllib.request.Request(cur, headers={
            "User-Agent": UA, "Referer": referer,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        try:
            resp = _open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400 and exc.headers.get("Location"):
                cur = urllib.parse.urljoin(cur, exc.headers["Location"])
                continue
            raise BiliError("请求失败：HTTP %d" % exc.code) from exc
        except Exception as exc:
            raise BiliError("网络请求失败：%s" % exc) from exc
        with resp:
            if 300 <= resp.status < 400 and resp.headers.get("Location"):
                cur = urllib.parse.urljoin(cur, resp.headers["Location"])
                continue
            if resp.status != 200:
                raise BiliError("请求失败：HTTP %d" % resp.status)
            if max_bytes is None:
                return resp.read()
            data = resp.read(max_bytes)
            return data
    raise BiliError("请求失败：重定向次数过多")


def _get_json(url: str, referer: str = REFERER) -> dict:
    raw = _http_get(url, referer=referer)
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as exc:
        raise BiliError("返回内容不是有效 JSON") from exc


# ----------------------------------------------------------- link parsing

def _strip_trailing(s: str) -> str:
    out = s
    while out:
        c = out[-1]
        if c in ".,;)]}>!":
            out = out[:-1]
        else:
            break
    return out


def split_links(raw: str | None) -> list[str]:
    out: list[str] = []
    for line in (raw or "").splitlines():
        t = line.strip()
        if not t:
            continue
        found = False
        for m in URL_RE.finditer(t):
            u = _strip_trailing(m.group(0))
            if u and u not in out:
                out.append(u)
                found = True
        if not found and t not in out:
            out.append(t)
    return out


def _extract_url(inp: str) -> str | None:
    m = URL_RE.search(inp)
    if m:
        return _strip_trailing(m.group(0))
    for tok in inp.split():
        t = tok.strip()
        low = t.lower()
        if "b23.tv" in low or "bilibili.com" in low:
            t = _strip_trailing(t)
            return t if t.lower().startswith("http") else "https://" + t
    return None


def _find_bv(text: str | None) -> str | None:
    if not text:
        return None
    m = BV_RE.search(text)
    return "BV" + m.group(1) if m else None


def _find_av(text: str | None) -> int:
    if not text:
        return 0
    m = AV_RE.search(text)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return 0
    return 0


def _parse_page(url: str) -> int:
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        vals = q.get("p")
        if vals:
            n = int(vals[0].strip())
            return n if n > 0 else 0
    except Exception:
        pass
    return 0


def _is_short_link(url: str) -> bool:
    low = url.lower()
    return "b23.tv" in low or "bili2233" in low or "biliurl" in low


def _resolve_short(url: str) -> str:
    cur = url
    for _ in range(6):
        req = urllib.request.Request(cur, headers={
            "User-Agent": UA, "Referer": REFERER,
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        })
        try:
            resp = _open(req, timeout=15)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400 and exc.headers.get("Location"):
                cur = urllib.parse.urljoin(cur, exc.headers["Location"])
                continue
            raise BiliError("短链解析失败：HTTP %d" % exc.code) from exc
        except Exception as exc:
            raise BiliError("短链解析失败：%s" % exc) from exc
        with resp:
            if 300 <= resp.status < 400 and resp.headers.get("Location"):
                cur = urllib.parse.urljoin(cur, resp.headers["Location"])
                continue
            body = resp.read().decode("utf-8", errors="replace")
            m = PAGE_LINK_RE.search(body)
            if m:
                return m.group(0)
            return cur
    return cur


class _Resolved:
    def __init__(self, bvid: str | None, aid: int, page: int):
        self.bvid = bvid
        self.aid = aid
        self.page = page


def _resolve(raw_input: str) -> _Resolved:
    inp = (raw_input or "").strip()
    if not inp:
        raise BiliError("请输入 B 站视频链接")
    cand = _extract_url(inp) or inp
    if _find_bv(cand) is None and _find_av(cand) == 0 and _is_short_link(cand):
        cand = _resolve_short(cand)
    bvid = _find_bv(cand)
    aid = 0 if bvid else _find_av(cand)
    if bvid is None and aid <= 0:
        raise BiliError("无法识别 B 站链接（需要 BV 号 / av 号 / b23.tv 短链）")
    return _Resolved(bvid, aid, _parse_page(cand))


class _View:
    bvid: str | None = None
    aid: int = 0
    title: str = ""
    pic: str = ""
    pages: list[dict]


def _fetch_view(r: _Resolved) -> _View:
    api = "https://api.bilibili.com/x/web-interface/view?" + (
        "bvid=" + r.bvid if r.bvid else "aid=%d" % r.aid)
    root = _get_json(api)
    code = int(root.get("code", -1))
    if code != 0:
        raise BiliError("获取视频信息失败：%s（%s）" % (root.get("message", "code %s" % code), code))
    data = root.get("data")
    if not isinstance(data, dict):
        raise BiliError("获取视频信息失败：返回数据为空")
    v = _View()
    v.bvid = data.get("bvid") or r.bvid
    v.aid = int(data.get("aid") or r.aid or 0)
    v.title = str(data.get("title") or "").strip()
    v.pic = str(data.get("pic") or "").strip()
    if not v.title:
        v.title = v.bvid or ("av%d" % v.aid)
    pages: list[dict] = []
    for i, o in enumerate(data.get("pages") or []):
        if not isinstance(o, dict):
            continue
        try:
            cid = int(o.get("cid") or 0)
        except Exception:
            cid = 0
        if cid <= 0:
            continue
        pages.append({
            "cid": cid, "page": int(o.get("page") or (i + 1)),
            "part": str(o.get("part") or "").strip(),
            "duration_ms": int(round(float(o.get("duration") or 0) * 1000.0)),
        })
    if not pages:
        try:
            cid = int(data.get("cid") or 0)
        except Exception:
            cid = 0
        if cid <= 0:
            raise BiliError("获取视频信息失败：缺少 cid")
        pages.append({
            "cid": cid, "page": 1, "part": v.title,
            "duration_ms": int(round(float(data.get("duration") or 0) * 1000.0)),
        })
    v.pages = pages
    return v


def _choose_pages(view: _View, page_no: int, all_pages: bool) -> list[dict]:
    if all_pages and len(view.pages) > 1:
        return list(view.pages)
    if page_no > 0:
        for p in view.pages:
            if p["page"] == page_no:
                return [p]
    return [view.pages[0]]


def _display_name(view: _View, pg: dict, total: int) -> str:
    if total > 1 and (pg.get("part") or ""):
        return pg["part"]
    return view.title


# --------------------------------------------------------------- prepare

def prepare(raw_input: str, all_pages: bool = False) -> LinkPlan:
    plan = LinkPlan()
    try:
        inputs = split_links(raw_input)
        if not inputs:
            plan.failed += 1
            plan.errors.append("请输入 B 站视频链接")
            return plan
        total_links = len(inputs)
        for li, one in enumerate(inputs):
            try:
                resolved = _resolve(one)
                view = _fetch_view(resolved)
                chosen = _choose_pages(view, resolved.page, all_pages)
                if not chosen:
                    raise BiliError("视频没有可导入的分 P")
                total = len(chosen)
                for i, pg in enumerate(chosen):
                    raw_name = _display_name(view, pg, total)
                    meta = title_parser.parse(raw_name)
                    plan.items.append(LinkItem(
                        bvid=view.bvid or "", aid=view.aid, title=view.title, pic=view.pic,
                        cid=pg["cid"], page=pg["page"], part=pg["part"],
                        duration_ms=pg["duration_ms"], raw_name=raw_name,
                        song_title=meta.title, artist=meta.artist,
                        link_no=li, link_count=total_links,
                        page_no=i, page_count=total,
                    ))
            except Exception as exc:  # noqa: BLE001
                plan.failed += 1
                prefix = "第 %d 条：" % (li + 1) if total_links > 1 else ""
                plan.errors.append(prefix + _message(exc))
    except Exception as exc:  # noqa: BLE001
        plan.failed += 1
        plan.errors.append(_message(exc))
    return plan


# --------------------------------------------------------------- execute

def _audio_urls(view_bvid: str | None, aid: int, cid: int) -> list[str]:
    referer = ("https://www.bilibili.com/video/%s/" % view_bvid) if view_bvid else REFERER
    api = "https://api.bilibili.com/x/player/playurl?" + (
        ("bvid=" + view_bvid) if view_bvid else ("aid=%d" % aid)) + \
        "&cid=%d&fnval=16&qn=64&fourk=0" % cid
    root = _get_json(api, referer=referer)
    code = int(root.get("code", -1))
    if code != 0:
        raise BiliError("获取音频地址失败：%s（%s）" % (root.get("message", "code %s" % code), code))
    data = root.get("data") or {}
    urls: list[str] = []

    def add(u) -> None:
        if isinstance(u, str) and u.strip() and u not in urls:
            urls.append(u.strip())

    dash = data.get("dash") or {}
    audios = dash.get("audio") or []
    best = None
    best_score = -1
    for a in audios:
        if not isinstance(a, dict):
            continue
        codecs = str(a.get("codecs") or "").lower()
        if "ec-3" in codecs or "ac-3" in codecs:
            continue
        bw = int(a.get("bandwidth") or 0)
        mime = str(a.get("mimeType") or "").lower()
        if codecs.startswith("mp4a.40.2"):
            score = 1_000_000_000 + bw
        elif codecs.startswith("mp4a.40"):
            score = 500_000_000 + bw
        elif mime.startswith("audio/"):
            score = bw
        else:
            continue
        if score > best_score:
            best_score = score
            best = a
    if best is not None:
        add(best.get("baseUrl") or best.get("base_url"))
        for u in (best.get("backupUrl") or best.get("backup_url") or []):
            add(u)
    if not urls:
        durl = data.get("durl") or []
        if durl and isinstance(durl[0], dict):
            add(durl[0].get("url"))
            for u in durl[0].get("backup_url") or []:
                add(u)
    if not urls:
        raise BiliError("没有可用的音频流地址")
    return urls


def _download_audio(urls: list[str], dest: Path, report) -> None:
    last_err: Exception | None = None
    for url in urls:
        try:
            _download_one(url, dest, report)
            return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
    raise BiliError(_message(last_err) if last_err else "下载失败：没有可用地址")


def _download_one(url: str, dest: Path, report) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cur = url
    for _ in range(6):
        req = urllib.request.Request(cur, headers={
            "User-Agent": UA, "Referer": REFERER, "Accept": "*/*",
        })
        try:
            resp = _open(req, timeout=25)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400 and exc.headers.get("Location"):
                cur = urllib.parse.urljoin(cur, exc.headers["Location"])
                continue
            raise BiliError("下载失败：HTTP %d" % exc.code) from exc
        except Exception as exc:
            raise BiliError("下载失败：%s" % exc) from exc
        with resp:
            if 300 <= resp.status < 400 and resp.headers.get("Location"):
                cur = urllib.parse.urljoin(cur, resp.headers["Location"])
                continue
            if resp.status != 200:
                raise BiliError("下载失败：HTTP %d" % resp.status)
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            last_pct = -1
            last_report = 0.0
            with open(dest, "wb") as fh:
                while True:
                    buf = resp.read(64 * 1024)
                    if not buf:
                        break
                    fh.write(buf)
                    done += len(buf)
                    if total > 0:
                        pct = min(100, done * 100 // total)
                        now = time.monotonic()
                        if pct != last_pct and (pct == 100 or now - last_report >= 0.2):
                            last_pct = pct
                            last_report = now
                            report(pct)
            if done < 4096:
                raise BiliError("下载失败：文件过小（%d 字节）" % done)
            if total > 0 and done < total:
                raise BiliError("下载中断（%d/%d）" % (done, total))
            report(100)
            return
    raise BiliError("下载失败：重定向次数过多")


def _download_cover(url: str | None) -> bytes | None:
    if not url or not url.strip():
        return None
    raw = url.strip()
    candidates: list[str] = []
    if raw.startswith("//"):
        candidates.extend(["https:" + raw, "http:" + raw])
    elif raw.startswith("http://"):
        candidates.extend(["https://" + raw[7:], raw])
    else:
        candidates.append(raw)
    for u in candidates:
        try:
            data = _http_get(u, referer=REFERER, timeout=20, max_bytes=6 * 1024 * 1024)
            if data and len(data) >= 128:
                return data
        except Exception:
            continue
    return None


def _transcode(src: Path, dest: Path, fmt: str, song_title: str, artist: str,
               duration_ms: int, report) -> None:
    ffmpeg = str(paths.ffmpeg())
    if fmt == "mp3":
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostats",
               "-i", str(src), "-vn", "-map", "0:a:0", "-map_metadata", "-1",
               "-acodec", "libmp3lame", "-b:a", "320k", "-id3v2_version", "3"]
        if song_title.strip():
            cmd += ["-metadata", "title=" + song_title.strip()]
        if artist.strip():
            cmd += ["-metadata", "artist=" + artist.strip()]
    else:
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostats",
               "-i", str(src), "-vn", "-map", "0:a:0", "-map_metadata", "-1",
               "-acodec", "pcm_s16le"]
    cmd += ["-progress", "pipe:1", str(dest)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", creationflags=flags)
    tail: list[str] = []
    last_report = 0.0
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("out_time_us="):
                raw = line.split("=", 1)[1].strip()
                if raw.lstrip("-").isdigit() and duration_ms > 0:
                    frac = max(0.0, min(1.0, (int(raw) / 1_000_000.0) / (duration_ms / 1000.0)))
                    now = time.monotonic()
                    if now - last_report >= 0.2 or frac >= 1.0:
                        last_report = now
                        report(int(frac * 100))
            elif line.startswith("progress=") and line.endswith("end"):
                report(100)
        code = proc.wait()
        err = (proc.stderr.read() if proc.stderr else "") or ""
    finally:
        if proc.poll() is None:
            proc.kill()
    if code != 0:
        detail = " ".join(err.strip().splitlines()[-2:]) or ("ffmpeg exit code %d" % code)
        raise BiliError("ffmpeg 转换失败：%s" % _short(detail))


def execute(plan: LinkPlan | None, target_folder: str, progress=None,
            fmt: str | None = None) -> LinkResult:
    """Download / convert every item in a prepared plan. Never raises."""
    res = LinkResult()
    if plan is None:
        res.failed += 1
        res.errors.append("没有可导入的链接")
        return res
    res.failed = plan.failed
    res.errors.extend(plan.errors)
    fmt = "mp3" if (fmt or "").lower() == "mp3" else "wav"
    tmp_root = paths.data_dir() / "tmp" / "link_import" / ("job_%d" % int(time.time() * 1000))
    try:
        dest_dir = library.folder_dir(target_folder)
        if not dest_dir.is_dir():
            if not target_folder:
                dest_dir.mkdir(parents=True, exist_ok=True)
            else:
                raise BiliError("目标目录不存在")
        tmp_root.mkdir(parents=True, exist_ok=True)
        cover_url: str | None = None
        cover_bytes: bytes | None = None
        total = len(plan.items)

        def report(text: str) -> None:
            if progress:
                try:
                    progress(text)
                except Exception:
                    pass

        for i, it in enumerate(plan.items):
            raw_name = it.raw_name
            song_title = (it.song_title or "").strip()
            artist = (it.artist or "").strip()
            link_prefix = ("第 %d/%d 条 · " % (it.link_no + 1, it.link_count)) if it.link_count > 1 else ""
            prefix = link_prefix + (("正在导入 %d/%d · " % (it.page_no + 1, it.page_count))
                                    if it.page_count > 1 else "正在导入 · ")
            short = _ellipsize(raw_name, 12)
            tmp_audio = tmp_root / ("audio_%d.m4s" % it.cid)
            tmp_conv = tmp_root / ("convert_%d.%s" % (it.cid, fmt))
            target: Path | None = None
            try:
                report(prefix + "获取音频地址…")
                urls = _audio_urls(it.bvid or None, it.aid, it.cid)
                report(prefix + "下载 0% · " + short)

                def dl_report(pct: int) -> None:
                    report(prefix + "下载 %d%% · %s" % (pct, short))

                _download_audio(urls, tmp_audio, dl_report)
                tmp_conv.unlink(missing_ok=True)
                if fmt == "mp3":
                    report(prefix + "转换 MP3 0% · " + short)
                    _transcode(tmp_audio, tmp_conv, "mp3", song_title, artist, it.duration_ms,
                               lambda p: report(prefix + "转换 MP3 %d%% · %s" % (p, short)))
                else:
                    report(prefix + "转换 WAV 0% · " + short)
                    _transcode(tmp_audio, tmp_conv, "wav", "", "", it.duration_ms,
                               lambda p: report(prefix + "转换 WAV %d%% · %s" % (p, short)))
                    tags.write_wav_info(tmp_conv, song_title, artist)
                tmp_audio.unlink(missing_ok=True)
                if not tmp_conv.is_file() or tmp_conv.stat().st_size <= 0:
                    raise BiliError("生成的音频文件为空")
                safe = library.sanitize(raw_name + "." + fmt)
                target = library.unique_target(dest_dir, safe)
                shutil.move(str(tmp_conv), str(target))
                library.set_track_meta(target, raw_name, song_title, artist)
                if it.pic and it.pic != cover_url:
                    cover_url = it.pic
                    cover_bytes = _download_cover(it.pic)
                if cover_bytes:
                    covers.save(target, cover_bytes)
                ts = time.time() + res.imported * 0.01
                os.utime(target, (ts, ts))
                res.imported += 1
                res.files.append(target.name)
            except Exception as exc:  # noqa: BLE001
                res.failed += 1
                res.errors.append("%s：%s" % (raw_name, _message(exc)))
                if target is not None:
                    try:
                        target.unlink(missing_ok=True)
                    except OSError:
                        pass
            finally:
                for f in (tmp_audio, tmp_conv):
                    try:
                        f.unlink(missing_ok=True)
                    except OSError:
                        pass
    except Exception as exc:  # noqa: BLE001
        res.failed += 1
        res.errors.append(_message(exc))
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
        parent = tmp_root.parent
        try:
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass
    return res


def _message(exc: Exception | None) -> str:
    if exc is None:
        return "未知错误"
    text = str(exc).strip() or exc.__class__.__name__
    return text


def _short(text: str, limit: int = 240) -> str:
    s = " ".join((text or "").split())
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _ellipsize(text: str, limit: int) -> str:
    s = text or ""
    return s if len(s) <= limit else s[:max(1, limit - 1)] + "…"
