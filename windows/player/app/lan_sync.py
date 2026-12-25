"""LAN music sync for the Windows desktop player.

Single-file, standard-library-only implementation (no third-party DLL / pip
dependency): device identity + self-signed X.509 certificate, SQLite storage,
mDNS / DNS-SD discovery, TLS HTTP/WebSocket server + client, pairing with a
user confirmation code, 30 s heartbeat and 5 minute business-idle timeout, and
the Windows <-> Android / Android <-> Android platform matrix (Windows <->
Windows is rejected everywhere with UNSUPPORTED_PEER_PLATFORM).

Manual sync (phase 2 MVP): discovery, pairing, connection, heartbeat, idle timeout
and user-triggered music-file sync (manifest exchange + streamed HTTP transfer with
token auth, path-safety checks, .part temp files and SHA-256 verification). Nothing
is synced automatically; transfers start only when the user clicks the sync button.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import select
import socket
import sqlite3
import ssl
import struct
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote

# ------------------------------------------------------------------ constants

APP_VERSION = "1.0.1"
PROTOCOL_VERSION = 1
SERVICE_TYPE = "_music-sync._tcp"
DEFAULT_PORT = 18080
HEARTBEAT_INTERVAL = 30.0
IDLE_TIMEOUT = 300.0
REQUEST_TIMEOUT = 8.0
PAIR_TIMEOUT = 90.0
MAX_HTTP_HEAD = 16 * 1024
SYNC_EXTENSIONS = (".mp3", ".wav", ".flac")
MAX_MANIFEST_ENTRIES = 5000
SYNC_ACCEPT_TIMEOUT = 120.0
SYNC_IO_TIMEOUT = 120.0
SYNC_MAX_FILE_BYTES = 4 * 1024 * 1024 * 1024

PLATFORM_WINDOWS = "windows"
PLATFORM_ANDROID = "android"
PLATFORMS = (PLATFORM_WINDOWS, PLATFORM_ANDROID)

# error codes (shared with the Android implementation, see docs/protocol.md)
OK = "OK"
ERR_UNSUPPORTED_PLATFORM = "UNSUPPORTED_PEER_PLATFORM"
ERR_PROTOCOL = "PROTOCOL_VERSION_UNSUPPORTED"
ERR_IDENTITY = "IDENTITY_MISMATCH"
ERR_UNAUTHORIZED = "UNAUTHORIZED"
ERR_BUSY = "BUSY"
ERR_SINGLE_CONNECTION = "SINGLE_CONNECTION_ONLY"
ERR_USER_REJECTED = "USER_REJECTED"
ERR_IDLE_TIMEOUT = "IDLE_TIMEOUT"
ERR_HEARTBEAT_TIMEOUT = "HEARTBEAT_TIMEOUT"
ERR_PAIR_MISMATCH = "PAIR_CODE_MISMATCH"
ERR_TIMEOUT = "TIMEOUT"
ERR_UNKNOWN_MESSAGE = "UNKNOWN_MESSAGE"
ERR_INVALID_MESSAGE = "INVALID_MESSAGE"
ERR_NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
ERR_SYNC_FAILED = "SYNC_FAILED"
ERR_FILE_CHANGED = "FILE_CHANGED"
ERR_SYNC_CANCELLED = "SYNC_CANCELLED"
ERR_CONNECTION_FAILED = "CONNECTION_FAILED"
ERR_NOT_DISCOVERABLE = "NOT_DISCOVERABLE"
ERR_USER_DISCONNECTED = "USER_DISCONNECTED"
ERR_CONNECTION_CLOSED = "CONNECTION_CLOSED"
ERR_INTERNAL = "INTERNAL_ERROR"

CONN_DISCONNECTED = "DISCONNECTED"
CONN_CONNECTING = "CONNECTING"
CONN_AUTHENTICATING = "AUTHENTICATING"
CONN_CONNECTED = "CONNECTED"
CONN_CLOSING = "CLOSING"

NOTICE_TEXT = {
    ERR_UNSUPPORTED_PLATFORM: "不支持 Windows ↔ Windows 连接（只支持 Windows ↔ Android、Android ↔ Android）",
    ERR_PROTOCOL: "协议版本不兼容",
    ERR_IDENTITY: "对端身份校验失败",
    ERR_USER_REJECTED: "对方拒绝了配对",
    ERR_IDLE_TIMEOUT: "连接空闲 5 分钟，已自动断开",
    ERR_HEARTBEAT_TIMEOUT: "心跳超时，连接已断开",
    ERR_PAIR_MISMATCH: "配对确认码不一致",
    ERR_TIMEOUT: "请求超时",
    ERR_UNKNOWN_MESSAGE: "收到未知消息类型",
    ERR_INVALID_MESSAGE: "收到无效消息",
    ERR_NOT_IMPLEMENTED: "该功能未实现",
    ERR_SYNC_FAILED: "同步失败",
    ERR_FILE_CHANGED: "文件在同步期间发生变化",
    ERR_SYNC_CANCELLED: "同步已取消",
    ERR_BUSY: "正在同步中，请等待当前同步完成",
    ERR_SINGLE_CONNECTION: "一次只允许连接一个设备，请先断开当前连接",
    ERR_CONNECTION_FAILED: "无法连接到设备",
    ERR_NOT_DISCOVERABLE: "探索已关闭，拒绝新的连接请求",
    ERR_USER_DISCONNECTED: "已断开连接",
    ERR_CONNECTION_CLOSED: "连接已关闭",
    ERR_INTERNAL: "内部错误",
}


def pair_supported(local_platform: str, peer_platform: str) -> bool:
    """Supported pairs: Windows<->Android and Android<->Android only."""
    if local_platform not in PLATFORMS or peer_platform not in PLATFORMS:
        return False
    return not (local_platform == PLATFORM_WINDOWS and peer_platform == PLATFORM_WINDOWS)


def notice_for(code: str, message: str = "") -> str:
    base = NOTICE_TEXT.get(code, code or ERR_INTERNAL)
    if code == ERR_UNSUPPORTED_PLATFORM:
        return base + "（" + code + "）"
    if message:
        return base + "：" + message + "（" + code + "）"
    return base + "（" + code + "）"


class SyncError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
        self.message = message or NOTICE_TEXT.get(code, code)


# ------------------------------------------------------------------ sync helpers

_SYNC_BAD_CHARS = re.compile(r'[\x00-\x1f\x7f<>:"|?*]')
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def safe_sync_rel(rel: Any) -> str | None:
    """Return a normalized safe relative path for a supported audio file, else None."""
    if not isinstance(rel, str):
        return None
    if not rel or len(rel) > 1024 or rel != rel.strip():
        return None
    if "\\" in rel or rel.startswith("/"):
        return None
    parts = rel.split("/")
    for part in parts:
        if part in ("", ".", "..") or part.startswith("."):
            return None
        if part.endswith(" ") or part.endswith("."):
            return None
        if _SYNC_BAD_CHARS.search(part):
            return None
    if not parts[-1].lower().endswith(SYNC_EXTENSIONS):
        return None
    return rel


def resolve_music_path(root: Path, rel: str) -> Path:
    """Resolve a validated relative path below root; raises SyncError on escape."""
    root_res = root.resolve()
    target = (root_res / Path(*rel.split("/"))).resolve()
    if target == root_res or root_res not in target.parents:
        raise SyncError(ERR_INVALID_MESSAGE, "path escapes music root")
    return target


def scan_music_manifest(root: Path) -> list[dict[str, Any]]:
    """Scan supported audio files under root and return manifest entries (fresh SHA-256)."""
    root.mkdir(parents=True, exist_ok=True)
    root_res = root.resolve()
    entries: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root_res, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d)))
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            full = Path(dirpath) / name
            try:
                if full.is_symlink() or not full.is_file():
                    continue
                rel = full.relative_to(root_res).as_posix()
            except Exception:
                continue
            if safe_sync_rel(rel) is None:
                continue
            try:
                st = full.stat()
                if st.st_size < 0 or st.st_size > SYNC_MAX_FILE_BYTES:
                    continue
                h = hashlib.sha256()
                with open(full, "rb") as f:
                    while True:
                        chunk = f.read(262144)
                        if not chunk:
                            break
                        h.update(chunk)
                st2 = full.stat()
            except OSError:
                continue
            # Skip files modified while hashing; they are picked up by the next sync.
            if st2.st_size != st.st_size or int(st2.st_mtime) != int(st.st_mtime):
                continue
            if len(entries) >= MAX_MANIFEST_ENTRIES:
                raise SyncError(ERR_SYNC_FAILED, "音乐文件超过 %d 个，无法同步" % MAX_MANIFEST_ENTRIES)
            entries.append({"path": rel, "size": int(st.st_size), "mtime": int(st.st_mtime),
                            "sha256": h.hexdigest()})
    entries.sort(key=lambda e: e["path"].lower())
    return entries


def validate_manifest(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise SyncError(ERR_INVALID_MESSAGE, "manifest must be a list")
    if len(value) > MAX_MANIFEST_ENTRIES:
        raise SyncError(ERR_INVALID_MESSAGE, "manifest too large")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            raise SyncError(ERR_INVALID_MESSAGE, "manifest entry must be an object")
        rel = safe_sync_rel(item.get("path"))
        if rel is None:
            raise SyncError(ERR_INVALID_MESSAGE, "invalid manifest path")
        try:
            size = int(item.get("size"))
            mtime = int(item.get("mtime") or 0)
        except Exception:
            raise SyncError(ERR_INVALID_MESSAGE, "invalid manifest size")
        sha = str(item.get("sha256") or "").lower()
        if size < 0 or size > SYNC_MAX_FILE_BYTES or not _SHA256_RE.match(sha):
            raise SyncError(ERR_INVALID_MESSAGE, "invalid manifest entry")
        key = rel.lower()
        if key in seen:
            raise SyncError(ERR_INVALID_MESSAGE, "duplicate manifest path")
        seen.add(key)
        out.append({"path": rel, "size": size, "mtime": mtime, "sha256": sha})
    return out


def conflict_rel_path(rel: str, from_name: str, sha: str, taken_lower: set[str]) -> str:
    """Deterministic conflict name: `stem (from-<src>).ext` (+ short hash / index)."""
    folder, fname = (rel.rsplit("/", 1) if "/" in rel else ("", rel))
    stem, ext = os.path.splitext(fname)
    safe_from = re.sub(r"[^0-9A-Za-z_-]", "", from_name or "")[:16] or "peer"
    prefix = (folder + "/") if folder else ""

    def mk(suffix: str) -> str:
        return prefix + stem + suffix + ext

    cand = mk(" (from-%s)" % safe_from)
    if cand.lower() in taken_lower:
        cand = mk(" (from-%s-%s)" % (safe_from, sha[:6]))
    idx = 2
    while cand.lower() in taken_lower:
        cand = mk(" (from-%s-%s-%d)" % (safe_from, sha[:6], idx))
        idx += 1
    return cand


def _recv_until_extra(sock: socket.socket, marker: bytes, limit: int = MAX_HTTP_HEAD) -> tuple[bytes, bytes]:
    data = bytearray()
    while marker not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("connection closed during http head")
        data.extend(chunk)
        if len(data) > limit:
            raise ValueError("http head too large")
    idx = data.index(marker) + len(marker)
    return bytes(data[:idx]), bytes(data[idx:])


def _parse_http_response_head(raw: bytes) -> tuple[int, dict[str, str]]:
    text = raw.split(b"\r\n\r\n", 1)[0].decode("latin-1")
    lines = text.split("\r\n")
    parts = lines[0].split(" ", 2)
    if len(parts) < 2:
        raise ValueError("bad http response line")
    status = int(parts[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status, headers


def _read_http_body(sock: socket.socket, headers: dict[str, str], leftover: bytes = b"") -> bytes:
    try:
        clen = int(headers.get("content-length") or 0)
    except Exception:
        clen = 0
    clen = max(0, min(clen, 1024 * 1024))
    data = bytearray(leftover[:clen])
    while len(data) < clen:
        chunk = sock.recv(min(65536, clen - len(data)))
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data[:clen])


def _http_error_text(status: int, body: bytes) -> str:
    try:
        obj = json.loads(body.decode("utf-8"))
        if isinstance(obj, dict):
            return "%s（HTTP %d）" % (str(obj.get("message") or obj.get("error") or "error"), status)
    except Exception:
        pass
    return "HTTP %d" % status


# ------------------------------------------------------------------ crypto

def _is_probable_prime(n: int, rounds: int = 24) -> bool:
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53):
        if n == p:
            return True
        if n % p == 0:
            return False
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = (x * x) % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _gen_prime(bits: int) -> int:
    while True:
        cand = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_probable_prime(cand):
            return cand


def _rsa_generate(bits: int = 2048) -> dict[str, int]:
    e = 65537
    while True:
        p = _gen_prime(bits // 2)
        q = _gen_prime(bits // 2)
        if p == q:
            continue
        n = p * q
        if n.bit_length() != bits:
            continue
        phi = (p - 1) * (q - 1)
        if __import__("math").gcd(e, phi) == 1:
            break
    d = pow(e, -1, phi)
    return {"n": n, "e": e, "d": d, "p": p, "q": q}


def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(body)) + body


def _der_int(v: int) -> bytes:
    b = v.to_bytes((v.bit_length() + 7) // 8 or 1, "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return _tlv(0x02, b)


def _der_seq(*parts: bytes) -> bytes:
    return _tlv(0x30, b"".join(parts))


def _der_oid(oid: str) -> bytes:
    nums = [int(x) for x in oid.split(".")]
    body = bytearray([40 * nums[0] + nums[1]])
    for v in nums[2:]:
        enc = [v & 0x7F]
        v >>= 7
        while v:
            enc.append(0x80 | (v & 0x7F))
            v >>= 7
        body.extend(reversed(enc))
    return _tlv(0x06, bytes(body))


def _der_alg(oid: str) -> bytes:
    return _der_seq(_der_oid(oid), _tlv(0x05, b""))


def _der_utf8(s: str) -> bytes:
    return _tlv(0x0C, s.encode("utf-8"))


def _der_utctime(epoch: int) -> bytes:
    return _tlv(0x17, time.strftime("%y%m%d%H%M%SZ", time.gmtime(epoch)).encode())


def _der_bits(b: bytes) -> bytes:
    return _tlv(0x03, b"\x00" + b)


def _der_name(cn: str) -> bytes:
    return _der_seq(_tlv(0x31, _der_seq(_der_oid("2.5.4.3"), _der_utf8(cn))))


def _pkcs1_em_sha256(data: bytes, key_bits: int) -> bytes:
    h = hashlib.sha256(data).digest()
    prefix = bytes.fromhex("3031300d060960864801650304020105000420")
    k = (key_bits + 7) // 8
    return b"\x00\x01" + b"\xff" * (k - 3 - len(prefix) - len(h)) + b"\x00" + prefix + h


def rsa_sign_sha256(key: dict[str, int], data: bytes) -> bytes:
    k = (key["n"].bit_length() + 7) // 8
    em = _pkcs1_em_sha256(data, key["n"].bit_length())
    return pow(int.from_bytes(em, "big"), key["d"], key["n"]).to_bytes(k, "big")


def _der_read(buf: bytes, off: int = 0) -> tuple[int, bytes, int]:
    tag = buf[off]
    l = buf[off + 1]
    hdr = 2
    if l & 0x80:
        n = l & 0x7F
        l = int.from_bytes(buf[off + 2:off + 2 + n], "big")
        hdr = 2 + n
    end = off + hdr + l
    return tag, buf[off + hdr:end], end


def _der_children(body: bytes) -> list[tuple[int, bytes]]:
    out: list[tuple[int, bytes]] = []
    off = 0
    while off < len(body):
        tag, value, off = _der_read(body, off)
        out.append((tag, value))
    return out


def rsa_pubkey_from_cert(cert_der: bytes) -> tuple[int, int]:
    """Extract (n, e) from the SubjectPublicKeyInfo of our self-signed cert."""
    _, cert_body, _ = _der_read(cert_der, 0)
    _, tbs, _ = _der_read(cert_body, 0)
    kids = _der_children(tbs)
    spki = next(v for tag, v in kids if tag == 0x30 and _der_children(v) and _der_children(v)[0][0] == 0x30
                and _der_children(v)[-1][0] == 0x03 and len(_der_children(v)) == 2)
    spki_kids = _der_children(spki)
    bitstr = spki_kids[1][1]
    if bitstr[0] != 0:
        raise ValueError("unexpected bit string padding")
    _, rsa_pub, _ = _der_read(bitstr[1:], 0)
    n_b, e_b = [v for _tag, v in _der_children(rsa_pub)][:2]
    return int.from_bytes(n_b, "big"), int.from_bytes(e_b, "big")


def rsa_verify_sha256(n: int, e: int, data: bytes, signature: bytes) -> bool:
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    m = pow(int.from_bytes(signature, "big"), e, n)
    return m.to_bytes(k, "big") == _pkcs1_em_sha256(data, n.bit_length())


def build_self_signed_cert(key: dict[str, int], cn: str, days: int = 3650) -> bytes:
    now = int(time.time())
    spki = _der_seq(_der_alg("1.2.840.113549.1.1.1"),
                    _der_bits(_der_seq(_der_int(key["n"]), _der_int(key["e"]))))
    tbs = _der_seq(
        _tlv(0xA0, _der_int(2)),
        _der_int(secrets.randbits(63) | 1),
        _der_alg("1.2.840.113549.1.1.11"),
        _der_name(cn),
        _der_seq(_der_utctime(now - 300), _der_utctime(now + days * 86400)),
        _der_name(cn),
        spki,
    )
    sig = rsa_sign_sha256(key, tbs)
    return _der_seq(tbs, _der_alg("1.2.840.113549.1.1.11"), _der_bits(sig))


def _pem(der: bytes, label: str) -> str:
    b = base64.b64encode(der).decode("ascii")
    lines = "\n".join(b[i:i + 64] for i in range(0, len(b), 64))
    return "-----BEGIN %s-----\n%s\n-----END %s-----\n" % (label, lines, label)


def _rsa_priv_der(key: dict[str, int]) -> bytes:
    return _der_seq(
        _der_int(0), _der_int(key["n"]), _der_int(key["e"]), _der_int(key["d"]),
        _der_int(key["p"]), _der_int(key["q"]),
        _der_int(key["d"] % (key["p"] - 1)), _der_int(key["d"] % (key["q"] - 1)),
        _der_int(pow(key["q"], -1, key["p"])),
    )


def _rsa_priv_from_pem(pem_text: str) -> dict[str, int]:
    body = "".join(line.strip() for line in pem_text.splitlines() if "-----" not in line)
    der = base64.b64decode(body)
    _, content, _ = _der_read(der, 0)
    vals = [int.from_bytes(v, "big") for tag, v in _der_children(content) if tag == 0x02]
    # version, n, e, d, p, q, dp, dq, qinv
    return {"n": vals[1], "e": vals[2], "d": vals[3], "p": vals[4], "q": vals[5]}


class Identity:
    def __init__(self, device_uuid: str, name: str, platform: str, cert_der: bytes,
                 key: dict[str, int], cert_pem: str, key_pem: str):
        self.uuid = device_uuid
        self.name = name
        self.platform = platform
        self.cert_der = cert_der
        self.key = key
        self.cert_pem = cert_pem
        self.key_pem = key_pem
        self.fingerprint = hashlib.sha256(cert_der).hexdigest()

    @property
    def key_pem_rsa(self) -> str:
        return self.key_pem

    def info(self, port: int) -> dict[str, Any]:
        return {
            "uuid": self.uuid,
            "name": self.name,
            "platform": self.platform,
            "version": APP_VERSION,
            "protocol": PROTOCOL_VERSION,
            "port": int(port),
            "cert": base64.b64encode(self.cert_der).decode("ascii"),
        }

    def sign(self, data: bytes) -> bytes:
        return rsa_sign_sha256(self.key, data)


def load_or_create_identity(data_dir: Path, platform: str = PLATFORM_WINDOWS) -> Identity:
    sync_dir = Path(data_dir) / "sync"
    sync_dir.mkdir(parents=True, exist_ok=True)
    path = sync_dir / "identity.json"
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            key = _rsa_priv_from_pem(raw["key_pem"])
            cert_der = bytes.fromhex(raw["cert_der_hex"])
            return Identity(raw["uuid"], raw["name"], platform, cert_der, key,
                            raw["cert_pem"], raw["key_pem"])
        except Exception:
            # Corrupt identity file -> rebuild as a new device (needs re-pairing).
            pass
    key = _rsa_generate(2048)
    device_uuid = str(uuid.uuid4())
    name = "%06d" % (100000 + secrets.randbelow(900000))
    cert_der = build_self_signed_cert(key, "music-sync:" + device_uuid)
    cert_pem = _pem(cert_der, "CERTIFICATE")
    key_pem = _pem(_rsa_priv_der(key), "RSA PRIVATE KEY")
    raw = {
        "uuid": device_uuid,
        "name": name,
        "cert_der_hex": cert_der.hex(),
        "cert_pem": cert_pem,
        "key_pem": key_pem,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return Identity(device_uuid, name, platform, cert_der, key, cert_pem, key_pem)


# ------------------------------------------------------------------ SQLite

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    name TEXT,
    platform TEXT,
    last_ip TEXT,
    last_port INTEGER,
    paired INTEGER DEFAULT 0,
    identity_fingerprint TEXT,
    last_seen INTEGER DEFAULT 0,
    created_at INTEGER,
    updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS libraries (
    id TEXT PRIMARY KEY,
    name TEXT,
    created_at INTEGER,
    updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS library_roots (
    id TEXT PRIMARY KEY,
    library_id TEXT,
    platform TEXT,
    root_uri TEXT,
    display_name TEXT,
    permission_state TEXT,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS music_contents (
    sha256 TEXT PRIMARY KEY,
    size INTEGER,
    verified_at INTEGER
);
CREATE TABLE IF NOT EXISTS music_entries (
    id TEXT PRIMARY KEY,
    library_id TEXT,
    content_sha256 TEXT,
    relative_path TEXT,
    size INTEGER,
    modified_time INTEGER,
    source_uri TEXT,
    scan_state TEXT,
    scanned_at INTEGER
);
CREATE TABLE IF NOT EXISTS sync_sessions (
    id TEXT PRIMARY KEY,
    device_id TEXT,
    library_id TEXT,
    status TEXT,
    plan_id TEXT,
    total_files INTEGER DEFAULT 0,
    completed_files INTEGER DEFAULT 0,
    total_bytes INTEGER DEFAULT 0,
    transferred_bytes INTEGER DEFAULT 0,
    created_at INTEGER,
    updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS sync_session_files (
    id TEXT PRIMARY KEY,
    session_id TEXT,
    content_sha256 TEXT,
    direction TEXT,
    source_path TEXT,
    target_path TEXT,
    size INTEGER,
    transferred_bytes INTEGER DEFAULT 0,
    status TEXT,
    error_code TEXT,
    updated_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_entries_lib_path ON music_entries(library_id, relative_path);
CREATE INDEX IF NOT EXISTS idx_entries_sha ON music_entries(content_sha256);
CREATE INDEX IF NOT EXISTS idx_session_files_session ON sync_session_files(session_id);
"""


class SyncStore:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # ---- kv
    def kv_get(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
            return row["v"] if row else default

    def kv_set(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                               (key, value))
            self._conn.commit()

    # ---- devices
    def get_device(self, device_uuid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM devices WHERE id=?", (device_uuid,)).fetchone()
            return dict(row) if row else None

    def upsert_device(self, info: dict[str, Any], *, ip: str, port: int, paired: bool | None = None,
                      fingerprint: str | None = None) -> None:
        now = int(time.time())
        with self._lock:
            old = self._conn.execute("SELECT * FROM devices WHERE id=?", (info["uuid"],)).fetchone()
            if old is None:
                self._conn.execute(
                    "INSERT INTO devices(id,name,platform,last_ip,last_port,paired,identity_fingerprint,"
                    "last_seen,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (info["uuid"], info["name"], info["platform"], ip, int(port),
                     1 if paired else 0, fingerprint or "", now, now, now))
            else:
                self._conn.execute(
                    "UPDATE devices SET name=?,platform=?,last_ip=?,last_port=?,paired=?,"
                    "identity_fingerprint=?,last_seen=?,updated_at=? WHERE id=?",
                    (info["name"], info["platform"], ip, int(port),
                     1 if (old["paired"] if paired is None else paired) else 0,
                     fingerprint if fingerprint is not None else old["identity_fingerprint"],
                     now, now, info["uuid"]))
            self._conn.commit()

    def touch_device(self, device_uuid: str, ip: str, port: int) -> None:
        now = int(time.time())
        with self._lock:
            self._conn.execute("UPDATE devices SET last_ip=?,last_port=?,last_seen=?,updated_at=? WHERE id=?",
                               (ip, int(port), now, now, device_uuid))
            self._conn.commit()

    def pair_device(self, info: dict[str, Any], *, ip: str, port: int, fingerprint: str) -> None:
        now = int(time.time())
        with self._lock:
            old = self._conn.execute("SELECT id FROM devices WHERE id=?", (info["uuid"],)).fetchone()
            if old is None:
                self._conn.execute(
                    "INSERT INTO devices(id,name,platform,last_ip,last_port,paired,identity_fingerprint,"
                    "last_seen,created_at,updated_at) VALUES(?,?,?,?,?,1,?,?,?,?)",
                    (info["uuid"], info["name"], info["platform"], ip, int(port), fingerprint, now, now, now))
            else:
                self._conn.execute(
                    "UPDATE devices SET name=?,platform=?,last_ip=?,last_port=?,paired=1,"
                    "identity_fingerprint=?,last_seen=?,updated_at=? WHERE id=?",
                    (info["name"], info["platform"], ip, int(port), fingerprint, now, now, info["uuid"]))
            self._conn.commit()

    def remove_device(self, device_uuid: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM devices WHERE id=?", (device_uuid,))
            self._conn.commit()

    def list_devices(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM devices ORDER BY last_seen DESC").fetchall()
            return [dict(r) for r in rows]


# ------------------------------------------------------------------ mDNS codec

MDNS_GROUP = "224.0.0.251"
MDNS_PORT = 5353
TYPE_A = 1
TYPE_PTR = 12
TYPE_TXT = 16
TYPE_SRV = 33
CLASS_IN = 1


def _enc_name(name: str) -> bytes:
    out = bytearray()
    for label in name.strip(".").split("."):
        if not label:
            continue
        b = label.encode("utf-8")
        if len(b) > 63:
            raise ValueError("dns label too long")
        out.append(len(b))
        out.extend(b)
    out.append(0)
    return bytes(out)


def _dec_name(buf: bytes, off: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    end_off = off
    hops = 0
    while True:
        if off >= len(buf):
            raise ValueError("dns name out of range")
        length = buf[off]
        if length == 0:
            off += 1
            if not jumped:
                end_off = off
            break
        if length & 0xC0 == 0xC0:
            ptr = ((length & 0x3F) << 8) | buf[off + 1]
            if not jumped:
                end_off = off + 2
                jumped = True
            off = ptr
            hops += 1
            if hops > 32:
                raise ValueError("dns pointer loop")
            continue
        if length & 0xC0:
            raise ValueError("bad dns label")
        off += 1
        labels.append(buf[off:off + length].decode("utf-8", "replace"))
        off += length
        if not jumped:
            end_off = off
    return ".".join(labels), end_off


def _rr(name: str, rtype: int, ttl: int, rdata: bytes) -> bytes:
    return _enc_name(name) + struct.pack("!HHIH", rtype, CLASS_IN, ttl, len(rdata)) + rdata


def _build_mdns_message(records: list[bytes], *, qid: int = 0, flags: int = 0x8400,
                        questions: list[tuple[str, int]] | None = None) -> bytes:
    qs = questions or []
    header = struct.pack("!HHHHHH", qid, flags, len(qs), len(records), 0, 0)
    body = b"".join(_enc_name(n) + struct.pack("!HH", t, CLASS_IN) for n, t in qs)
    return header + body + b"".join(records)


def _parse_mdns_message(buf: bytes) -> dict[str, Any]:
    if len(buf) < 12:
        raise ValueError("short dns packet")
    qid, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", buf[:12])
    off = 12
    questions: list[tuple[str, int]] = []
    for _ in range(qd):
        name, off = _dec_name(buf, off)
        if off + 4 > len(buf):
            raise ValueError("short question")
        qtype, qclass = struct.unpack("!HH", buf[off:off + 4])
        off += 4
        questions.append((name, qtype))
    records: list[dict[str, Any]] = []
    for _ in range(an + ns + ar):
        name, off = _dec_name(buf, off)
        if off + 10 > len(buf):
            raise ValueError("short rr")
        rtype, rclass, ttl, rdlen = struct.unpack("!HHIH", buf[off:off + 10])
        off += 10
        rdata_off = off
        rdata_end = off + rdlen
        if rdata_end > len(buf):
            raise ValueError("short rdata")
        rec: dict[str, Any] = {"name": name, "type": rtype, "ttl": ttl}
        try:
            if rtype == TYPE_PTR:
                rec["target"], _ = _dec_name(buf, rdata_off)
            elif rtype == TYPE_SRV:
                prio, weight, port = struct.unpack("!HHH", buf[rdata_off:rdata_off + 6])
                rec["priority"], rec["weight"], rec["port"] = prio, weight, port
                rec["target"], _ = _dec_name(buf, rdata_off + 6)
            elif rtype == TYPE_TXT:
                items: list[str] = []
                p = rdata_off
                while p < rdata_end:
                    ln = buf[p]
                    p += 1
                    items.append(buf[p:p + ln].decode("utf-8", "replace"))
                    p += ln
                rec["txt"] = items
            elif rtype == TYPE_A and rdlen == 4:
                rec["ip"] = socket.inet_ntoa(buf[rdata_off:rdata_off + 4])
        except Exception:
            pass
        records.append(rec)
        off = rdata_end
    return {"id": qid, "flags": flags, "questions": questions, "records": records}


def _txt_record(name: str, attrs: dict[str, str]) -> bytes:
    rdata = b"".join(bytes([len(kv)]) + kv for kv in
                     (("%s=%s" % (k, v)).encode("utf-8") for k, v in attrs.items()))
    return _rr(name, TYPE_TXT, 120, rdata)


def _local_ipv4s() -> list[str]:
    ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    for probe in (("192.168.137.1", 9), ("10.0.0.1", 9), ("8.8.8.8", 53)):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(probe)
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127.") and ip not in ips:
                    ips.append(ip)
            finally:
                s.close()
        except Exception:
            pass
    return ips


def _local_ip_for(peer_ip: str) -> str | None:
    """Local IPv4 used to reach peer_ip (picks the interface on the same subnet)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((peer_ip, 9))
            ip = s.getsockname()[0]
            return None if ip.startswith("127.") else ip
        finally:
            s.close()
    except Exception:
        return None


class MdnsService:
    """Minimal DNS-SD responder + browser for `_music-sync._tcp` on the LAN."""

    def __init__(self, identity: Identity, port: int, on_change: Callable[[], None]):
        self.identity = identity
        self.port = port
        self.on_change = on_change
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._running = threading.Event()
        self._local_ips = _local_ipv4s()
        self._last_query = 0.0
        self._last_announce = 0.0
        self.devices: dict[str, dict[str, Any]] = {}
        self.instance = self.identity.name
        self.instance_fqdn = "%s.%s.local" % (self.instance, SERVICE_TYPE)
        self.type_fqdn = "%s.local" % SERVICE_TYPE
        self.host_fqdn = "music-sync-%s.local" % self.identity.name

    # ---- lifecycle
    def start(self) -> None:
        if self._running.is_set():
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", MDNS_PORT))
        except OSError:
            sock.close()
            raise
        joined = 0
        for ip in self._local_ips:
            try:
                mreq = socket.inet_aton(MDNS_GROUP) + socket.inet_aton(ip)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                joined += 1
            except OSError:
                pass
        if joined == 0:
            try:
                mreq = socket.inet_aton(MDNS_GROUP) + socket.inet_aton("0.0.0.0")
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            except OSError:
                pass
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        sock.setblocking(False)
        self._sock = sock
        self._running.set()
        self._thread = threading.Thread(target=self._loop, name="lan-sync-mdns", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running.clear()
        sock = self._sock
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
        self._sock = None

    # ---- records
    def _service_records(self, ips: list[str] | None = None) -> list[bytes]:
        txt = _txt_record(self.instance_fqdn, {
            "uuid": self.identity.uuid,
            "name": self.identity.name,
            "platform": self.identity.platform,
            "version": APP_VERSION,
            "protocol": str(PROTOCOL_VERSION),
            "port": str(self.port),
        })
        srv = _rr(self.instance_fqdn, TYPE_SRV, 120,
                  struct.pack("!HHH", 0, 0, self.port) + _enc_name(self.host_fqdn))
        ptr = _rr(self.type_fqdn, TYPE_PTR, 120, _enc_name(self.instance_fqdn))
        a_recs = [_rr(self.host_fqdn, TYPE_A, 120, socket.inet_aton(ip))
                  for ip in (ips if ips is not None else self._local_ips)]
        return [ptr, srv, txt] + a_recs

    def _announce(self, ips: list[str] | None = None,
                  questions: list[tuple[str, int]] | None = None) -> bytes:
        recs = self._service_records(ips)
        return _build_mdns_message(recs, questions=questions)

    # ---- network
    def _send(self, data: bytes, *, dest: tuple[str, int] | None = None,
              dst_ip: str | None = None, iface_ips: list[str] | None = None) -> None:
        sock = self._sock
        if sock is None:
            return
        if dest is not None:
            try:
                sock.sendto(data, dest)
            except OSError:
                pass
            return
        for ip in (iface_ips if iface_ips is not None else (self._local_ips or [None])):
            try:
                if ip:
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                    socket.inet_aton(ip))
                sock.sendto(data, (dst_ip or MDNS_GROUP, MDNS_PORT))
            except OSError:
                pass

    def _loop(self) -> None:
        sock = self._sock
        assert sock is not None
        while self._running.is_set():
            now = time.monotonic()
            if now - self._last_query >= 2.0:
                self._last_query = now
                q = _build_mdns_message([], flags=0, questions=[(self.type_fqdn, TYPE_PTR)])
                self._send(q)
            if now - self._last_announce >= 20.0:
                self._last_announce = now
                for ip in (self._local_ips or [None]):
                    # Per-interface announcement: only advertise the IP of that interface,
                    # otherwise peers on a multi-homed host may pick an unreachable address.
                    self._send(self._announce([ip] if ip else None), iface_ips=[ip] if ip else None)
            try:
                r, _, _ = select.select([sock], [], [], 0.2)
            except (OSError, ValueError):
                break
            if not r:
                self._expire()
                continue
            for _ in range(16):
                try:
                    data, addr = sock.recvfrom(9000)
                except (BlockingIOError, InterruptedError):
                    break
                except OSError:
                    return
                try:
                    self._handle_packet(data, addr)
                except Exception:
                    pass
            self._expire()

    def _expire(self) -> None:
        now = time.monotonic()
        changed = False
        with self._lock:
            for dev in self.devices.values():
                if dev.get("online") and now - dev.get("_seen", 0) > 15.0:
                    dev["online"] = False
                    changed = True
        if changed:
            self.on_change()

    def _handle_packet(self, data: bytes, addr: tuple[str, int]) -> None:
        pkt = _parse_mdns_message(data)
        is_query = (pkt["flags"] & 0x8000) == 0 and pkt["questions"]
        if is_query:
            self._answer_queries(pkt, addr)
            return
        self._ingest_records(pkt["records"], addr)

    def _answer_queries(self, pkt: dict[str, Any], addr: tuple[str, int]) -> None:
        wanted: set[int] = set()
        for qname, qtype in pkt["questions"]:
            n = qname.rstrip(".").lower()
            if n in (self.type_fqdn.lower(), self.instance_fqdn.lower(), self.host_fqdn.lower()):
                if n == self.type_fqdn.lower() and qtype in (TYPE_PTR, 255):
                    wanted.update({TYPE_PTR, TYPE_SRV, TYPE_TXT, TYPE_A})
                elif n == self.instance_fqdn.lower() and qtype in (TYPE_SRV, TYPE_TXT, 255):
                    wanted.update({TYPE_SRV, TYPE_TXT, TYPE_A})
                elif n == self.host_fqdn.lower() and qtype in (TYPE_A, 255):
                    wanted.add(TYPE_A)
        if not wanted:
            return
        # Reply with the local IP of the interface facing the querier (multi-homed hosts).
        local_ip = _local_ip_for(addr[0])
        ips = [local_ip] if local_ip else None
        all_recs = self._service_records(ips)
        # order: PTR(12), SRV(33), TXT(16), A(1)
        order = {TYPE_PTR: 0, TYPE_SRV: 1, TYPE_TXT: 2, TYPE_A: 3}
        recs = [r for r in all_recs if self._rr_type(r) in wanted]
        recs.sort(key=lambda r: order.get(self._rr_type(r), 9))
        msg = _build_mdns_message(recs, flags=0x8400)
        if addr[1] != MDNS_PORT:
            self._send(msg, dest=addr)
        else:
            self._send(msg, iface_ips=ips)
            # Also unicast for robustness on AP/hotspot networks that drop multicast.
            if addr[0] not in self._local_ips:
                self._send(msg, dest=addr)

    @staticmethod
    def _rr_type(rec: bytes) -> int:
        try:
            _, off = _dec_name(rec, 0)
            return struct.unpack("!H", rec[off:off + 2])[0]
        except Exception:
            return -1

    def _ingest_records(self, records: list[dict[str, Any]], addr: tuple[str, int]) -> None:
        now = time.monotonic()
        by_inst: dict[str, dict[str, Any]] = {}
        a_map: dict[str, list[str]] = {}
        ptrs: list[str] = []
        for rec in records:
            name = rec["name"].rstrip(".").lower()
            if rec["type"] == TYPE_PTR and name == self.type_fqdn.lower():
                tgt = rec.get("target", "").rstrip(".").lower()
                if tgt:
                    ptrs.append(tgt)
            elif rec["type"] == TYPE_SRV:
                e = by_inst.setdefault(name, {})
                e["srv_target"] = rec.get("target", "")
                e["srv_port"] = rec.get("port", 0)
            elif rec["type"] == TYPE_TXT:
                e = by_inst.setdefault(name, {})
                attrs: dict[str, str] = {}
                for item in rec.get("txt", []):
                    if "=" in item:
                        k, v = item.split("=", 1)
                        attrs[k.strip()] = v.strip()
                e["attrs"] = attrs
            elif rec["type"] == TYPE_A and rec.get("ip"):
                a_map.setdefault(name, []).append(rec["ip"])
        for inst, e in by_inst.items():
            attrs = e.get("attrs")
            if not attrs or "uuid" not in attrs:
                continue
            dev_uuid = attrs.get("uuid", "")
            if not dev_uuid or dev_uuid == self.identity.uuid:
                continue
            platform = attrs.get("platform", "")
            if platform not in PLATFORMS:
                continue
            port = 0
            try:
                port = int(attrs.get("port") or e.get("srv_port") or 0)
            except ValueError:
                port = e.get("srv_port", 0) or 0
            host = (e.get("srv_target") or "").rstrip(".").lower()
            ips = a_map.get(host) or []
            ip = ips[0] if ips else addr[0]
            dev = {
                "uuid": dev_uuid,
                "name": attrs.get("name", ""),
                "platform": platform,
                "ip": ip,
                "port": port,
                "version": attrs.get("version", ""),
                "protocol": int(attrs.get("protocol", "1") or 1),
                "online": True,
                "last_seen": int(time.time()),
            }
            changed = False
            with self._lock:
                old = self.devices.get(dev_uuid)
                for k, v in dev.items():
                    if old is None or old.get(k) != v or k == "online":
                        changed = True
                dev["_seen"] = now
                self.devices[dev_uuid] = dev
            if changed:
                self.on_change()
        for inst in ptrs:
            if inst in by_inst:
                continue
            # PTR without TXT/SRV (some responders split answers): ask for details.
            try:
                self._send(_build_mdns_message([], flags=0, questions=[(inst, 255)]))
            except Exception:
                pass


# ------------------------------------------------------------------ WebSocket

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA


def ws_accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")


def ws_encode_frame(payload: bytes, opcode: int = OP_TEXT, mask: bool = False) -> bytes:
    head = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    mbit = 0x80 if mask else 0
    if n < 126:
        head.append(mbit | n)
    elif n < 65536:
        head.append(mbit | 126)
        head.extend(struct.pack("!H", n))
    else:
        head.append(mbit | 127)
        head.extend(struct.pack("!Q", n))
    if mask:
        key = secrets.token_bytes(4)
        head.extend(key)
        payload = bytes(b ^ key[i & 3] for i, b in enumerate(payload))
    return bytes(head) + payload


class WSStream:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self._send_lock = threading.Lock()
        self._buf = bytearray()

    def send(self, payload: bytes, opcode: int = OP_TEXT) -> None:
        frame = ws_encode_frame(payload, opcode)
        with self._send_lock:
            self.sock.sendall(frame)

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("connection closed")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def recv(self) -> tuple[int, bytes]:
        while True:
            b1, b2 = self._read_exact(2)
            fin = b1 & 0x80
            opcode = b1 & 0x0F
            masked = b2 & 0x80
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read_exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read_exact(8))[0]
            if n > 8 * 1024 * 1024:
                raise ValueError("websocket frame too large")
            key = self._read_exact(4) if masked else b""
            payload = self._read_exact(n) if n else b""
            if masked:
                payload = bytes(b ^ key[i & 3] for i, b in enumerate(payload))
            if opcode == OP_PING:
                try:
                    self.send(payload, OP_PONG)
                except Exception:
                    pass
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CLOSE:
                return opcode, payload
            if not fin:
                # Our peers never fragment; treat a fragment as protocol error.
                raise ValueError("fragmented websocket frame unsupported")
            return opcode, payload


def _recv_until(sock: socket.socket, marker: bytes, limit: int = MAX_HTTP_HEAD) -> bytes:
    data = bytearray()
    while marker not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("connection closed during handshake")
        data.extend(chunk)
        if len(data) > limit:
            raise ValueError("http head too large")
    idx = data.index(marker) + len(marker)
    return bytes(data[:idx])


def _parse_http_head(raw: bytes) -> tuple[str, str, dict[str, str]]:
    text = raw.split(b"\r\n\r\n", 1)[0].decode("latin-1")
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) < 2:
        raise ValueError("bad http request line")
    method, path = parts[0], parts[1]
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return method, path, headers


def _ws_server_handshake(sock: socket.socket) -> bool:
    raw = _recv_until(sock, b"\r\n\r\n")
    method, path, headers = _parse_http_head(raw)
    key = headers.get("sec-websocket-key", "")
    if path.split("?")[0] != "/ws" or headers.get("upgrade", "").lower() != "websocket" or not key:
        sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        return False
    resp = ("HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Accept: %s\r\n\r\n" % ws_accept_key(key))
    sock.sendall(resp.encode("ascii"))
    return True


def _ws_client_handshake(sock: socket.socket, host: str, port: int) -> None:
    key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
    req = ("GET /ws HTTP/1.1\r\n"
           "Host: %s:%d\r\n"
           "Upgrade: websocket\r\n"
           "Connection: Upgrade\r\n"
           "Sec-WebSocket-Key: %s\r\n"
           "Sec-WebSocket-Version: 13\r\n\r\n" % (host, port, key))
    sock.sendall(req.encode("ascii"))
    raw = _recv_until(sock, b"\r\n\r\n")
    status_line = raw.split(b"\r\n", 1)[0].decode("latin-1")
    parts = status_line.split(" ")
    if len(parts) < 2 or parts[1] != "101":
        raise ConnectionError("websocket upgrade rejected: " + status_line)
    _, _, headers = _parse_http_head(raw)
    if headers.get("sec-websocket-accept", "") != ws_accept_key(key):
        raise ConnectionError("bad websocket accept key")


def _http_response(sock: socket.socket, status: int, reason: str, obj: dict[str, Any]) -> None:
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    head = ("HTTP/1.1 %d %s\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Content-Length: %d\r\n"
            "Connection: close\r\n\r\n" % (status, reason, len(body))).encode("ascii")
    sock.sendall(head + body)


# ------------------------------------------------------------------ listener / connections

class SyncListener:
    """Callbacks fired from worker threads (UI layer must marshal to its thread)."""

    def on_devices_changed(self) -> None:
        pass

    def on_connection_event(self, event: dict[str, Any]) -> None:
        pass

    def on_notice(self, text: str) -> None:
        pass


class PairPrompt:
    """A pending user confirmation (initiator side or responder side)."""

    def __init__(self, conn_id: str, peer: dict[str, Any], code: str, changed: bool, incoming: bool):
        self.conn_id = conn_id
        self.peer = peer
        self.code = code
        self.changed = changed
        self.incoming = incoming
        self.created = time.time()


class PeerConnection:
    def __init__(self, node: "SyncNode", sock: ssl.SSLSocket, ws: WSStream, *, initiator: bool,
                 peer_ip: str, peer_port: int, peer_tls_fp: str | None):
        self.node = node
        self.sock = sock
        self.ws = ws
        self.initiator = initiator
        self.conn_id = secrets.token_hex(8)
        self.peer_ip = peer_ip
        self.peer_port = peer_port
        self.peer_tls_fp = peer_tls_fp
        self.state = CONN_CONNECTING
        self.peer: dict[str, Any] | None = None
        self.peer_fp: str = peer_tls_fp or ""
        self.error_code: str = ""
        self.error_message: str = ""
        self.created_at = time.time()
        self.connected_at: float | None = None
        self.last_business = time.monotonic()
        self.sync_active = False
        self._closed = threading.Event()
        self._close_lock = threading.Lock()
        self._closing_notified = False
        self._pending: dict[str, queue.Queue] = {}
        self._pending_lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._heartbeat: threading.Thread | None = None
        self._idle: threading.Thread | None = None
        self._pair_wait: queue.Queue | None = None
        self._close_after_reply = False
        self._pending_local_close: tuple[str, str] | None = None
        self._peer_ready = threading.Event()

    # ---- helpers
    @property
    def node_(self) -> "SyncNode":
        return self.node

    def snapshot(self) -> dict[str, Any]:
        peer = None
        if self.peer:
            peer = {k: self.peer.get(k) for k in ("uuid", "name", "platform", "version", "port", "fingerprint")}
        return {
            "conn_id": self.conn_id,
            "state": self.state,
            "initiator": self.initiator,
            "peer": peer,
            "peer_ip": self.peer_ip,
            "peer_port": self.peer_port,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "connected_at": self.connected_at,
            "last_business": self.last_business,
            "sync_active": self.sync_active,
        }

    def touch_business(self) -> None:
        self.last_business = time.monotonic()

    def _emit_event(self, event: str) -> None:
        try:
            self.node.listener.on_connection_event({
                "event": event,
                "conn_id": self.conn_id,
                "peer": (self.peer or {}).get("name") if self.peer else None,
                "snapshot": self.snapshot(),
            })
        except Exception:
            pass

    def _notice(self, text: str) -> None:
        try:
            self.node.listener.on_notice(text)
        except Exception:
            pass

    # ---- low level send / request
    def send_message(self, mtype: str, data: dict[str, Any], request_id: str | None = None) -> str:
        rid = request_id or str(uuid.uuid4())
        env = {
            "protocol_version": PROTOCOL_VERSION,
            "type": mtype,
            "request_id": rid,
            "timestamp": int(time.time()),
            "data": data,
        }
        self.ws.send(json.dumps(env, ensure_ascii=False).encode("utf-8"), OP_TEXT)
        return rid

    def request(self, mtype: str, data: dict[str, Any], timeout: float = REQUEST_TIMEOUT) -> tuple[str, dict[str, Any]]:
        rid = str(uuid.uuid4())
        q: queue.Queue = queue.Queue(maxsize=1)
        with self._pending_lock:
            self._pending[rid] = q
        try:
            self.send_message(mtype, data, rid)
            if self._closed.is_set():
                raise SyncError(ERR_CONNECTION_CLOSED)
            try:
                item = q.get(timeout=timeout)
            except queue.Empty:
                raise SyncError(ERR_TIMEOUT, "等待 %s 响应超时" % mtype)
        finally:
            with self._pending_lock:
                self._pending.pop(rid, None)
        if isinstance(item, SyncError):
            raise item
        return item  # (type, data)

    def _resolve_pending(self, rid: str, item: Any) -> bool:
        with self._pending_lock:
            q = self._pending.get(rid)
        if q is None:
            return False
        try:
            q.put_nowait(item)
        except queue.Full:
            pass
        return True

    # ---- main flow
    def start(self) -> None:
        self._reader = threading.Thread(target=self._reader_wrap, name="lan-sync-read-" + self.conn_id,
                                        daemon=True)
        self._reader.start()
        threading.Thread(target=self._run, name="lan-sync-conn-" + self.conn_id, daemon=True).start()

    def _reader_wrap(self) -> None:
        try:
            self._reader_loop()
        except (ConnectionError, OSError):
            code, msg = self._pending_local_close or (ERR_CONNECTION_CLOSED, "连接中断")
            self.close(code, msg)
        except Exception as exc:  # noqa: BLE001
            self.close(ERR_INTERNAL, repr(exc))

    def _set_state(self, state: str) -> None:
        self.state = state
        self._emit_event(state)

    def _run(self) -> None:
        try:
            self._set_state(CONN_AUTHENTICATING)
            local = self.node.identity.info(self.node.port)
            rtype, rdata = self.request("device_info", local, timeout=self.node.request_timeout)
            if rtype != "device_info":
                raise SyncError(ERR_INVALID_MESSAGE, "expected device_info")
            peer = self._validate_peer(rdata)
            self.peer = peer
            self.peer_fp = peer["fingerprint"]
            if self.peer_port <= 0 and peer.get("port"):
                self.peer_port = int(peer["port"])
            self._peer_ready.set()
            if not pair_supported(self.node.platform, peer["platform"]):
                try:
                    self.send_message("error", {"code": ERR_UNSUPPORTED_PLATFORM,
                                                "message": "peer platform=%s" % peer["platform"]})
                except Exception:
                    pass
                raise SyncError(ERR_UNSUPPORTED_PLATFORM, "peer platform=%s" % peer["platform"])
            self._verify_peer_identity()
            dev = self.node.store.get_device(peer["uuid"])
            already = bool(dev and dev.get("paired") and dev.get("identity_fingerprint") == self.peer_fp)
            if already:
                self.node.store.touch_device(peer["uuid"], self.peer_ip, self.peer_port)
                self._mark_connected()
            else:
                if not self.initiator:
                    # Responder waits for the initiator's pair_request.
                    return
                self._pair_as_initiator(changed=bool(dev and dev.get("identity_fingerprint")
                                                     and dev.get("identity_fingerprint") != self.peer_fp))
        except SyncError as exc:
            self.close(exc.code, exc.message)
        except (ConnectionError, OSError) as exc:
            self.close(ERR_CONNECTION_CLOSED, str(exc))
        except Exception as exc:  # noqa: BLE001
            self.close(ERR_INTERNAL, repr(exc))

    def _validate_peer(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise SyncError(ERR_INVALID_MESSAGE, "device_info must be an object")
        for key in ("uuid", "name", "platform", "version", "protocol", "port", "cert"):
            if key not in data:
                raise SyncError(ERR_INVALID_MESSAGE, "device_info missing " + key)
        try:
            cert_der = base64.b64decode(str(data["cert"]))
        except Exception:
            raise SyncError(ERR_INVALID_MESSAGE, "bad cert")
        fp = hashlib.sha256(cert_der).hexdigest()
        if self.peer_tls_fp and fp != self.peer_tls_fp:
            raise SyncError(ERR_IDENTITY, "证书指纹与 TLS 对端不一致")
        try:
            n, e = rsa_pubkey_from_cert(cert_der)
        except Exception:
            raise SyncError(ERR_IDENTITY, "无法解析对端证书公钥")
        proto = data.get("protocol")
        if proto != PROTOCOL_VERSION:
            raise SyncError(ERR_PROTOCOL, "protocol=%r" % (proto,))
        if data.get("platform") not in PLATFORMS:
            raise SyncError(ERR_UNSUPPORTED_PLATFORM, "platform=%r" % (data.get("platform"),))
        try:
            port = int(data.get("port") or 0)
        except Exception:
            port = 0
        return {
            "uuid": str(data["uuid"]),
            "name": str(data["name"]),
            "platform": str(data["platform"]),
            "version": str(data.get("version") or ""),
            "protocol": PROTOCOL_VERSION,
            "port": port,
            "cert_der": cert_der,
            "fingerprint": fp,
            "pub_n": n,
            "pub_e": e,
        }

    def _verify_peer_identity(self) -> None:
        nonce = secrets.token_hex(16)
        rtype, rdata = self.request("verify_identity", {"nonce": nonce}, timeout=self.node.request_timeout)
        if rtype != "verify_identity" or not isinstance(rdata, dict):
            raise SyncError(ERR_INVALID_MESSAGE, "expected verify_identity")
        try:
            sig = base64.b64decode(str(rdata.get("signature") or ""))
        except Exception:
            raise SyncError(ERR_IDENTITY, "bad signature encoding")
        if not rsa_verify_sha256(self.peer["pub_n"], self.peer["pub_e"], nonce.encode("ascii"), sig):
            raise SyncError(ERR_IDENTITY, "对端未能证明私钥持有")

    def _pair_as_initiator(self, changed: bool) -> None:
        peer = self.peer
        assert peer is not None
        nonce = secrets.token_hex(8)
        a, b = sorted([self.node.identity.fingerprint, self.peer_fp])
        digest = hashlib.sha256(("music-sync-pair|v1|%s|%s|%s" % (nonce, a, b)).encode("ascii")).digest()
        code = "%06d" % (int.from_bytes(digest[:4], "big") % 1000000)
        if not self.node.confirm_pair(self._pair_view(), code, changed):
            try:
                self.send_message("pair_reject", {"code": ERR_USER_REJECTED, "message": "发起方取消配对"})
            except Exception:
                pass
            raise SyncError(ERR_USER_REJECTED, "已取消配对")
        try:
            rtype, rdata = self.request("pair_request", {
                "nonce": nonce,
                "confirm_code": code,
                "device": self.node.identity.info(self.node.port),
            }, timeout=self.node.pair_timeout)
        except SyncError as exc:
            if exc.code == ERR_TIMEOUT:
                raise SyncError(ERR_USER_REJECTED, "对方未在限定时间内确认配对")
            raise
        if rtype == "pair_reject":
            code_ = str((rdata or {}).get("code") or ERR_USER_REJECTED)
            msg_ = str((rdata or {}).get("message") or "")
            raise SyncError(code_, msg_)
        if rtype != "pair_accept":
            raise SyncError(ERR_INVALID_MESSAGE, "expected pair_accept")
        if rdata.get("nonce") != nonce or rdata.get("confirm_code") != code:
            raise SyncError(ERR_PAIR_MISMATCH, "pair_accept 校验失败")
        self.node.store.pair_device(peer, ip=self.peer_ip, port=self.peer_port, fingerprint=self.peer_fp)
        self.node._notify_devices()
        self._mark_connected()

    def _pair_view(self) -> dict[str, Any]:
        p = self.peer or {}
        return {
            "uuid": p.get("uuid", ""),
            "name": p.get("name", ""),
            "platform": p.get("platform", ""),
            "ip": self.peer_ip,
            "port": self.peer_port,
            "fingerprint": self.peer_fp,
        }

    def handle_pair_request(self, data: Any) -> tuple[str, dict[str, Any]]:
        if not isinstance(data, dict):
            return "pair_reject", {"code": ERR_INVALID_MESSAGE, "message": "bad pair_request"}
        if not self._peer_ready.wait(self.node.request_timeout):
            return "pair_reject", {"code": ERR_INVALID_MESSAGE, "message": "device info not exchanged"}
        peer = self.peer
        if peer is None:
            return "pair_reject", {"code": ERR_INVALID_MESSAGE, "message": "device info not exchanged"}
        nonce = str(data.get("nonce") or "")
        code = str(data.get("confirm_code") or "")
        a, b = sorted([self.node.identity.fingerprint, self.peer_fp])
        digest = hashlib.sha256(("music-sync-pair|v1|%s|%s|%s" % (nonce, a, b)).encode("ascii")).digest()
        expected = "%06d" % (int.from_bytes(digest[:4], "big") % 1000000)
        if not nonce or code != expected:
            return "pair_reject", {"code": ERR_PAIR_MISMATCH, "message": "确认码不一致"}
        dev = self.node.store.get_device(peer["uuid"])
        changed = bool(dev and dev.get("identity_fingerprint") and dev.get("identity_fingerprint") != self.peer_fp)
        if not self.node.confirm_pair(self._pair_view(), expected, changed):
            self._pending_local_close = (ERR_USER_REJECTED, "接收方拒绝配对")
            self._close_after_reply = True
            return "pair_reject", {"code": ERR_USER_REJECTED, "message": "接收方拒绝配对"}
        self.node.store.pair_device(peer, ip=self.peer_ip, port=self.peer_port, fingerprint=self.peer_fp)
        self.node._notify_devices()
        self._mark_connected()
        return "pair_accept", {"nonce": nonce, "confirm_code": expected}

    def _mark_connected(self) -> None:
        self.connected_at = time.time()
        self.last_business = time.monotonic()
        self.state = CONN_CONNECTED
        self._emit_event(CONN_CONNECTED)
        self._heartbeat = threading.Thread(target=self._heartbeat_loop, name="lan-sync-hb-" + self.conn_id,
                                           daemon=True)
        self._heartbeat.start()
        self._idle = threading.Thread(target=self._idle_loop, name="lan-sync-idle-" + self.conn_id, daemon=True)
        self._idle.start()

    # ---- reader loop
    def _reader_loop(self) -> None:
        while not self._closed.is_set():
            op, payload = self.ws.recv()
            if op == OP_CLOSE:
                code, msg = self._pending_local_close or (ERR_CONNECTION_CLOSED, "对端关闭了连接")
                self.close(code, msg, send_close=False)
                return
            if op != OP_TEXT:
                continue
            try:
                msg = json.loads(payload.decode("utf-8"))
            except Exception:
                self.send_message("error", {"code": ERR_INVALID_MESSAGE, "message": "invalid json"})
                continue
            if not isinstance(msg, dict):
                self.send_message("error", {"code": ERR_INVALID_MESSAGE, "message": "envelope must be an object"})
                continue
            mtype = msg.get("type")
            rid = msg.get("request_id")
            if msg.get("protocol_version") != PROTOCOL_VERSION:
                try:
                    self.send_message("error", {"code": ERR_PROTOCOL, "message": "protocol_version unsupported"},
                                      request_id=rid if isinstance(rid, str) else None)
                except Exception:
                    pass
                self.close(ERR_PROTOCOL, "协议版本不兼容")
                return
            if not isinstance(mtype, str) or not isinstance(rid, str) or not isinstance(msg.get("data", {}), dict):
                continue
            data = msg.get("data") or {}
            # pong / ping: liveness only, never touches business idle timer
            if mtype == "ping":
                try:
                    self.send_message("pong", {"echo": data.get("seq")}, request_id=rid)
                except Exception:
                    return
                continue
            if mtype == "pong":
                self._resolve_pending(rid, ("pong", data))
                continue
            # responses to our own pending requests
            if self._resolve_pending(rid, (mtype, data)):
                if mtype not in ("device_info", "verify_identity"):
                    self.touch_business()
                continue
            if mtype == "error":
                self.close(str(data.get("code") or ERR_INTERNAL), str(data.get("message") or ""),
                           send_close=True)
                return
            if mtype == "pair_reject":
                self.close(ERR_USER_REJECTED, str(data.get("message") or "对方取消了配对"),
                           send_close=True)
                return
            # incoming requests
            reply = self.node.handle_message(self, mtype, data)
            if reply is not None:
                rtype, rdata = reply
                try:
                    self.send_message(rtype, rdata, request_id=rid)
                except Exception:
                    return
            if mtype not in ("device_info", "verify_identity", "pair_accept", "pair_reject", "error"):
                self.touch_business()
            elif mtype in ("pair_request", "sync_request"):
                self.touch_business()
            if self._close_after_reply:
                # Let the peer read the rejection reply first; the peer normally closes the
                # socket, which is mapped back to our local reason via _pending_local_close.
                self._close_after_reply = False
                code_, msg_ = self._pending_local_close or (ERR_USER_REJECTED, "接收方拒绝配对")
                timer = threading.Timer(0.4, lambda: self.close(code_, msg_, send_close=True))
                timer.daemon = True
                timer.start()

    # ---- heartbeat / idle
    def _heartbeat_loop(self) -> None:
        interval = float(self.node.heartbeat_interval)
        if interval <= 0:
            return
        misses = 0
        while not self._closed.wait(interval):
            if self.state != CONN_CONNECTED:
                return
            seq = secrets.token_hex(4)
            try:
                rtype, _ = self.request("ping", {"seq": seq}, timeout=max(1.0, min(10.0, interval)))
                if rtype == "pong":
                    misses = 0
                else:
                    misses += 1
            except SyncError as exc:
                if exc.code == ERR_TIMEOUT:
                    misses += 1
                else:
                    return
            except Exception:
                return
            if misses >= 2:
                self.close(ERR_HEARTBEAT_TIMEOUT, "心跳超时")
                return

    def _idle_loop(self) -> None:
        idle_limit = float(self.node.idle_timeout)
        if idle_limit <= 0:
            return
        tick = max(0.02, min(1.0, idle_limit / 10.0))
        while not self._closed.wait(tick):
            if self.state != CONN_CONNECTED:
                return
            if self.sync_active:
                self.last_business = time.monotonic()
                continue
            if time.monotonic() - self.last_business >= idle_limit:
                self.close(ERR_IDLE_TIMEOUT, "空闲超时")
                return

    # ---- close
    def close(self, code: str = ERR_CONNECTION_CLOSED, message: str = "", send_close: bool = True) -> None:
        with self._close_lock:
            if self._closed.is_set():
                return
            self.state = CONN_CLOSING
            self.error_code = code
            self.error_message = message
            self._closed.set()
        if send_close:
            try:
                with self.ws._send_lock:
                    self.sock.sendall(ws_encode_frame(b"", OP_CLOSE))
            except Exception:
                pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
        with self._pending_lock:
            items = list(self._pending.values())
        for q in items:
            try:
                q.put_nowait(SyncError(code, message))
            except queue.Full:
                pass
        self.state = CONN_DISCONNECTED
        self._peer_ready.set()
        self.node._conn_closed(self, code, message)


# ------------------------------------------------------------------ node

class SyncNode:
    def __init__(self, data_dir: str | Path, *, port: int = DEFAULT_PORT,
                 platform: str = PLATFORM_WINDOWS, heartbeat_interval: float = HEARTBEAT_INTERVAL,
                 idle_timeout: float = IDLE_TIMEOUT, request_timeout: float = REQUEST_TIMEOUT,
                 pair_timeout: float = PAIR_TIMEOUT, confirm_pair: Callable[..., bool] | None = None,
                 listener: SyncListener | None = None, enable_mdns: bool = True,
                 bind_host: str = "0.0.0.0", probe_port: int = 0,
                 music_dir: str | Path | None = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.music_root = Path(music_dir) if music_dir else (self.data_dir / "music")
        self.platform = platform
        self.specified_port = int(port)
        self.port = int(port)
        self.heartbeat_interval = float(heartbeat_interval)
        self.idle_timeout = float(idle_timeout)
        self.request_timeout = float(request_timeout)
        self.pair_timeout = float(pair_timeout)
        self.confirm_pair: Callable[..., bool] = confirm_pair or (lambda peer, code, changed: False)
        self.listener = listener or SyncListener()
        self.enable_mdns = enable_mdns
        self.bind_host = bind_host
        self.probe_port = probe_port

        self.store = SyncStore(self.data_dir / "sync.db")
        self.identity = load_or_create_identity(self.data_dir, platform)
        self.mdns: MdnsService | None = None
        self._lock = threading.RLock()
        self._conns: dict[str, PeerConnection] = {}
        self._server: socket.socket | None = None
        self._server_thread: threading.Thread | None = None
        self._started = threading.Event()
        self._stopping = threading.Event()
        self._explore = (self.store.kv_get("explore", "1") or "1") == "1"
        self._last_error: dict[str, Any] | None = None
        self._ssl_server: ssl.SSLContext | None = None
        self._ssl_client: ssl.SSLContext | None = None
        self._preparing_identity: threading.Event | None = None
        # Manual sync state (one active sync per node; never started automatically).
        self._sync_lock = threading.RLock()
        self._sync_out: dict[str, Any] | None = None
        self._sync_in: dict[str, Any] | None = None
        self._sync_ui: dict[str, Any] = {
            "active": False, "role": "", "phase": "idle", "peer": "", "peer_uuid": "",
            "done": 0, "total": 0, "current": "", "received": 0, "sent": 0, "skipped": 0,
            "failed": 0, "message": "点击「同步」后将已连接 Android 设备的音乐增量同步到本机", "errors": [],
        }
        self._sync_library_dirty = False

    # ---- properties
    @property
    def explore(self) -> bool:
        return self._explore

    @property
    def started(self) -> bool:
        return self._started.is_set()

    def local_device_info(self) -> dict[str, Any]:
        return self.identity.info(self.port)

    # ---- lifecycle
    def start(self) -> None:
        if self.started:
            return
        if self.enable_mdns:
            self._ensure_ssl()
        else:
            self._ensure_ssl()
        self._bind_server()
        self._stopping.clear()
        self._started.set()
        self._server_thread = threading.Thread(target=self._accept_loop, name="lan-sync-server", daemon=True)
        self._server_thread.start()
        if self.enable_mdns:
            self._start_mdns_if_needed()

    def _ensure_ssl(self) -> None:
        if self._ssl_server is not None:
            return
        import tempfile
        # load_cert_chain needs files; use a private temp PEM bundle removed after loading.
        bundle = _pem(self.identity.cert_der, "CERTIFICATE") + self.identity.key_pem
        tmp_dir = self.data_dir / "sync"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        # Cert/key are loaded into OpenSSL memory; the bundle file is overwritten/removed right away.
        cert_file = tmp_dir / "identity.pem"
        cert_file.write_text(bundle, encoding="utf-8")
        try:
            sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            sctx.load_cert_chain(str(cert_file))
            self._ssl_server = sctx
        finally:
            try:
                cert_file.unlink()
            except Exception:
                pass
        cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        cctx.check_hostname = False
        cctx.verify_mode = ssl.CERT_NONE
        self._ssl_client = cctx

    def _bind_server(self) -> None:
        if self._server is not None:
            return
        port = self.specified_port
        for attempt in range(5):
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                srv.bind((self.bind_host, port))
                srv.listen(16)
                self._server = srv
                self.port = srv.getsockname()[1]
                return
            except OSError:
                srv.close()
                if port == 0:
                    continue
                # Try next port if the default one is taken.
                port += 1
                if attempt >= 4:
                    raise

    def _start_mdns_if_needed(self) -> None:
        if not self.enable_mdns:
            return
        with self._lock:
            if self.mdns is None:
                self.mdns = MdnsService(self.identity, self.port, self._notify_devices)
        self.mdns.port = self.port
        if self._explore:
            try:
                self.mdns.start()
            except OSError:
                # mDNS unavailable (port in use); manual IP connect still works.
                pass

    def stop(self) -> None:
        if not self.started:
            return
        self._stopping.set()
        self._started.clear()
        try:
            if self.mdns is not None:
                self.mdns.stop()
        except Exception:
            pass
        srv = self._server
        self._server = None
        if srv is not None:
            try:
                srv.close()
            except Exception:
                pass
        with self._lock:
            conns = list(self._conns.values())
        for c in conns:
            c.close(ERR_USER_DISCONNECTED, "节点已停止", send_close=True)
        try:
            self.store.close()
        except Exception:
            pass

    # ---- explore switch
    def set_explore(self, on: bool) -> None:
        on = bool(on)
        self._explore = on
        self.store.kv_set("explore", "1" if on else "0")
        if self.mdns is not None:
            if on:
                try:
                    self.mdns.start()
                except OSError:
                    pass
            else:
                self.mdns.stop()
                with self.mdns._lock:
                    self.mdns.devices.clear()
        self._notify_devices()
        self.listener.on_connection_event({"event": "explore", "explore": on})

    # ---- accept loop / HTTP API
    def _accept_loop(self) -> None:
        srv = self._server
        if srv is None:
            return
        while not self._stopping.is_set():
            try:
                srv.settimeout(0.5)
                sock, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if self._stopping.is_set():
                try:
                    sock.close()
                except Exception:
                    pass
                continue
            threading.Thread(target=self._serve_socket, args=(sock, addr), name="lan-sync-accept",
                             daemon=True).start()

    def _has_connection(self) -> bool:
        with self._lock:
            return any(c.state != CONN_DISCONNECTED for c in self._conns.values())

    def _serve_socket(self, sock: socket.socket, addr: tuple[str, int]) -> None:
        raw = sock
        try:
            sock.settimeout(8.0)
            assert self._ssl_server is not None
            tls = self._ssl_server.wrap_socket(sock, server_side=True)
            tls.settimeout(8.0)
            head, leftover = _recv_until_extra(tls, b"\r\n\r\n")
            method, path, headers = _parse_http_head(head)
            path_only, _, query = path.partition("?")
            if path_only == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                if not self._explore or self._has_connection():
                    # Exploration off or another device already connected: reject new peer sockets.
                    tls.close()
                    return
                key = headers.get("sec-websocket-key", "")
                if not key:
                    tls.close()
                    return
                resp = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                        "Connection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % ws_accept_key(key))
                tls.sendall(resp.encode("ascii"))
                tls.settimeout(None)
                self._start_peer_connection(tls, WSStream(tls), initiator=False, peer_ip=addr[0],
                                            peer_port=0, peer_tls_fp=None)
            elif path_only == "/api/sync/file":
                # Token-authenticated transfer endpoints stay available even with exploration off.
                self._handle_http(tls, method, path_only, query, headers, addr, leftover)
            else:
                if not self._explore:
                    tls.close()
                    return
                self._handle_http(tls, method, path_only, query, headers, addr, leftover)
        except Exception:
            try:
                raw.close()
            except Exception:
                pass

    def _handle_http(self, tls: ssl.SSLSocket, method: str, path: str, query: str,
                     headers: dict[str, str], addr: tuple[str, int], leftover: bytes = b"") -> None:
        try:
            if path == "/api/device/info":
                _http_response(tls, 200, "OK", {"protocol_version": PROTOCOL_VERSION,
                                                "device": self.local_device_info()})
                return
            if path == "/api/sync/file":
                tls.settimeout(SYNC_IO_TIMEOUT)
                self._handle_sync_http(tls, method, query, headers, leftover)
                return
            # Everything else requires an authenticated (paired + fingerprint matching) peer.
            peer_fp = None
            try:
                peer_cert = tls.getpeercert(binary_form=True)
                if peer_cert:
                    peer_fp = hashlib.sha256(peer_cert).hexdigest()
            except Exception:
                peer_fp = None
            authorized = False
            if peer_fp:
                for dev in self.store.list_devices():
                    if dev.get("paired") and dev.get("identity_fingerprint") == peer_fp:
                        authorized = True
                        self.touch_activity(dev["id"])
                        break
            if not authorized:
                _http_response(tls, 401, "Unauthorized", {"error": ERR_UNAUTHORIZED,
                                                          "message": "device is not paired"})
                return
            if path in ("/api/manifest", "/api/sync/session", "/api/sync/plan", "/api/sync/cancel"):
                _http_response(tls, 501, "Not Implemented",
                               {"error": ERR_NOT_IMPLEMENTED, "message": "file sync is phase 2"})
                return
            _http_response(tls, 404, "Not Found", {"error": "NOT_FOUND"})
        except Exception:
            pass
        finally:
            try:
                tls.close()
            except Exception:
                pass

    # ---- manual sync (user-triggered only)
    def _handle_sync_http(self, tls: ssl.SSLSocket, method: str, query: str,
                          headers: dict[str, str], leftover: bytes) -> None:
        qs = parse_qs(query, keep_blank_values=True)

        def param(name: str) -> str:
            vals = qs.get(name)
            return vals[0] if vals else ""

        session_id = param("session")
        token = param("token")
        with self._sync_lock:
            si = self._sync_in
        if si is None or not si.get("token") or session_id != si.get("session_id") \
                or not hmac.compare_digest(str(si.get("token") or ""), token):
            _http_response(tls, 401, "Unauthorized", {"error": ERR_UNAUTHORIZED, "message": "invalid sync session"})
            return
        conn = si["conn"]
        conn.touch_business()
        rel = safe_sync_rel(param("path"))
        if rel is None:
            _http_response(tls, 400, "Bad Request", {"error": ERR_INVALID_MESSAGE, "message": "invalid path"})
            return
        try:
            if method == "GET":
                entry = si.get("own_by_path", {}).get(rel)
                if entry is None:
                    _http_response(tls, 404, "Not Found", {"error": "NOT_FOUND", "message": "file not in manifest"})
                    return
                src = resolve_music_path(self.music_root, rel)
                if not src.is_file() or src.is_symlink():
                    _http_response(tls, 404, "Not Found", {"error": "NOT_FOUND", "message": "file missing"})
                    return
                st = src.stat()
                if int(st.st_size) != int(entry["size"]):
                    _http_response(tls, 409, "Conflict", {"error": ERR_FILE_CHANGED,
                                                          "message": "file changed since scan"})
                    return
                head = ("HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n"
                        "Content-Length: %d\r\nX-Content-Sha256: %s\r\nConnection: close\r\n\r\n"
                        % (int(entry["size"]), entry["sha256"]))
                tls.sendall(head.encode("ascii"))
                with open(src, "rb") as f:
                    while True:
                        chunk = f.read(262144)
                        if not chunk:
                            break
                        tls.sendall(chunk)
                return
            if method == "PUT":
                try:
                    size = int(param("size"))
                    clen = int(headers.get("content-length") or "-1")
                except Exception:
                    raise SyncError(ERR_INVALID_MESSAGE, "bad size")
                sha = param("sha256").lower()
                if clen != size or size < 0 or size > SYNC_MAX_FILE_BYTES or not _SHA256_RE.match(sha):
                    raise SyncError(ERR_INVALID_MESSAGE, "bad upload metadata")
                dest = resolve_music_path(self.music_root, rel)
                if dest.exists():
                    _http_response(tls, 409, "Conflict", {"error": "FILE_EXISTS", "message": "target exists"})
                    return
                dest.parent.mkdir(parents=True, exist_ok=True)
                # Re-check after directory creation to reject symlinked parents.
                dest = resolve_music_path(self.music_root, rel)
                if dest.exists():
                    _http_response(tls, 409, "Conflict", {"error": "FILE_EXISTS", "message": "target exists"})
                    return
                tmp = dest.parent / (".sync-%s.part" % uuid.uuid4().hex)
                h = hashlib.sha256()
                got = 0
                try:
                    with open(tmp, "wb") as f:
                        buf = leftover[:size]
                        if buf:
                            f.write(buf)
                            h.update(buf)
                            got += len(buf)
                        while got < size:
                            chunk = tls.recv(min(262144, size - got))
                            if not chunk:
                                raise SyncError(ERR_SYNC_FAILED, "上传中断")
                            f.write(chunk)
                            h.update(chunk)
                            got += len(chunk)
                        f.flush()
                        os.fsync(f.fileno())
                    if got != size or h.hexdigest() != sha:
                        raise SyncError(ERR_FILE_CHANGED, "文件校验失败")
                    if dest.exists():
                        _http_response(tls, 409, "Conflict", {"error": "FILE_EXISTS", "message": "target exists"})
                        return
                    os.replace(tmp, dest)
                    tmp = None  # type: ignore[assignment]
                finally:
                    if tmp is not None:
                        try:
                            tmp.unlink()
                        except Exception:
                            pass
                conn.touch_business()
                _http_response(tls, 200, "OK", {"ok": True, "path": rel, "size": size, "sha256": sha})
                return
            _http_response(tls, 405, "Method Not Allowed", {"error": "METHOD_NOT_ALLOWED"})
        except SyncError as exc:
            status = 400 if exc.code == ERR_INVALID_MESSAGE else 422
            _http_response(tls, status, "Bad Request" if status == 400 else "Unprocessable Entity",
                           {"error": exc.code, "message": exc.message})
        except Exception as exc:  # noqa: BLE001
            try:
                _http_response(tls, 500, "Internal Server Error", {"error": ERR_INTERNAL, "message": str(exc)})
            except Exception:
                pass

    def sync_state(self) -> dict[str, Any]:
        with self._sync_lock:
            st = dict(self._sync_ui)
            st["errors"] = list(st.get("errors") or [])
        return st

    def consume_library_dirty(self) -> bool:
        if self._sync_library_dirty:
            self._sync_library_dirty = False
            return True
        return False

    def _update_sync_ui(self, **fields: Any) -> None:
        with self._sync_lock:
            self._sync_ui.update(fields)
        self._notify_devices()

    def start_sync(self, conn_id: str | None = None, peer_uuid: str | None = None) -> str:
        """Start a manual sync with a connected paired peer. Returns '' on start, else an error text."""
        with self._lock:
            conns = [c for c in self._conns.values() if c.state == CONN_CONNECTED]
        target = None
        for c in conns:
            if conn_id and c.conn_id == conn_id:
                target = c
                break
            if peer_uuid and c.peer and c.peer.get("uuid") == peer_uuid:
                target = c
                break
        if target is None and not conn_id and not peer_uuid and conns:
            target = conns[0]
        if target is None:
            return "该设备尚未连接" if (conn_id or peer_uuid) else "未连接设备，请先连接已配对设备"
        if self.platform == PLATFORM_WINDOWS:
            peer_plat = str((target.peer or {}).get("platform") or "")
            if not target.initiator or peer_plat != PLATFORM_ANDROID:
                return "PC 端仅支持从主动连接的 Android 设备拉取音乐"
        with self._sync_lock:
            if self._sync_out is not None or self._sync_in is not None:
                peer = str(self._sync_ui.get("peer") or "")
                return ("正在与「%s」同步，请稍候" % peer) if peer else "正在同步中，请稍候"
            out = {"session_id": "", "conn": target, "accept": threading.Event(), "token": "",
                   "peer_manifest": None, "reject": None, "aborted": None}
            self._sync_out = out
        peer = target.peer or {}
        self._update_sync_ui(active=True, role="out", phase="scanning", peer=str(peer.get("name") or ""),
                             peer_uuid=str(peer.get("uuid") or ""), done=0, total=0, current="",
                             received=0, sent=0, skipped=0, failed=0, errors=[],
                             message="正在扫描本机音乐库…")
        threading.Thread(target=self._run_sync_out, args=(target, out), name="lan-sync-out",
                         daemon=True).start()
        return ""

    def _handle_sync_request(self, conn: PeerConnection, data: Any):
        if self.platform == PLATFORM_WINDOWS:
            # The PC tool only pulls from an Android device it connected to; never serves sync.
            sid = data.get("session_id") if isinstance(data, dict) else ""
            return "sync_reject", {"session_id": str(sid) if isinstance(sid, str) else "",
                                   "code": ERR_UNSUPPORTED_PLATFORM,
                                   "message": "PC 端不支持被同步，请由 PC 点击同步拉取"}
        if conn.state != CONN_CONNECTED or not conn.peer:
            return "sync_reject", {"session_id": "", "code": ERR_INVALID_MESSAGE, "message": "连接尚未就绪"}
        dev = self.store.get_device(conn.peer["uuid"])
        if not (dev and dev.get("paired") and dev.get("identity_fingerprint") == conn.peer_fp):
            return "sync_reject", {"session_id": "", "code": ERR_UNAUTHORIZED, "message": "device is not paired"}
        if not isinstance(data, dict):
            return "sync_reject", {"session_id": "", "code": ERR_INVALID_MESSAGE, "message": "bad sync_request"}
        session_id = data.get("session_id")
        if not isinstance(session_id, str) or not re.fullmatch(r"[0-9a-f]{8,64}", session_id):
            return "sync_reject", {"session_id": "", "code": ERR_INVALID_MESSAGE, "message": "bad session_id"}
        try:
            manifest = validate_manifest(data.get("manifest"))
        except SyncError as exc:
            return "sync_reject", {"session_id": session_id, "code": exc.code, "message": exc.message}
        conn.touch_business()
        with self._sync_lock:
            if self._sync_in is not None or self._sync_out is not None:
                return "sync_reject", {"session_id": session_id, "code": ERR_BUSY,
                                       "message": "对端正忙，请稍后重试"}
            si = {"session_id": session_id, "conn": conn, "peer_manifest": manifest, "token": "",
                  "own_by_path": {}, "active": True, "created": time.monotonic()}
            self._sync_in = si
            conn.sync_active = True
        peer = conn.peer or {}
        self._update_sync_ui(active=True, role="in", phase="scanning", peer=str(peer.get("name") or ""),
                             peer_uuid=str(peer.get("uuid") or ""), done=0, total=0, current="",
                             received=0, sent=0, skipped=0, failed=0, errors=[],
                             message="正在扫描本机音乐库…")
        threading.Thread(target=self._run_sync_in_scan, args=(si,), name="lan-sync-in-scan",
                         daemon=True).start()
        return None

    def _run_sync_in_scan(self, si: dict[str, Any]) -> None:
        conn: PeerConnection = si["conn"]
        try:
            own = scan_music_manifest(self.music_root)
            token = secrets.token_hex(16)
            with self._sync_lock:
                if self._sync_in is not si or not si.get("active"):
                    return
                si["token"] = token
                si["own_by_path"] = {e["path"]: e for e in own}
            conn.send_message("sync_accept", {"session_id": si["session_id"], "token": token, "manifest": own})
            conn.touch_business()
            peer = conn.peer or {}
            self._update_sync_ui(phase="waiting", message="正在与「%s」同步…" % (peer.get("name") or ""))
        except Exception as exc:  # noqa: BLE001
            text = exc.message if isinstance(exc, SyncError) else str(exc)
            with self._sync_lock:
                still = self._sync_in is si
            if still:
                try:
                    conn.send_message("sync_reject", {"session_id": si["session_id"],
                                                      "code": ERR_SYNC_FAILED, "message": text})
                except Exception:
                    pass
                self._finish_in_sync(si, message="同步失败：" + text, phase="error")

    def _finish_in_sync(self, si: dict[str, Any], *, message: str, phase: str = "done",
                        done: int = 0, total: int = 0, received: int = 0, sent: int = 0,
                        skipped: int = 0, failed: int = 0, errors: list[str] | None = None) -> None:
        with self._sync_lock:
            if self._sync_in is si:
                self._sync_in = None
            else:
                return
            si["active"] = False
        conn: PeerConnection = si["conn"]
        conn.sync_active = False
        try:
            conn.touch_business()
        except Exception:
            pass
        self._update_sync_ui(active=False, phase=phase, done=done, total=total, current="",
                             received=received, sent=sent, skipped=skipped, failed=failed,
                             errors=list(errors or []), message=message)

    def _on_sync_accept(self, conn: PeerConnection, data: Any) -> None:
        if not isinstance(data, dict):
            return
        session_id = str(data.get("session_id") or "")
        with self._sync_lock:
            out = self._sync_out
        if not out or out["conn"] is not conn or out.get("session_id") != session_id:
            return
        try:
            manifest = validate_manifest(data.get("manifest"))
        except SyncError as exc:
            out["reject"] = (exc.code, exc.message)
            out["accept"].set()
            return
        token = data.get("token")
        if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{16,128}", token):
            out["reject"] = (ERR_INVALID_MESSAGE, "bad sync token")
            out["accept"].set()
            return
        out["token"] = token
        out["peer_manifest"] = manifest
        out["accept"].set()

    def _on_sync_reject(self, conn: PeerConnection, data: Any) -> None:
        if not isinstance(data, dict):
            return
        session_id = str(data.get("session_id") or "")
        with self._sync_lock:
            out = self._sync_out
        if not out or out["conn"] is not conn or out.get("session_id") != session_id:
            return
        out["reject"] = (str(data.get("code") or ERR_SYNC_FAILED), str(data.get("message") or ""))
        out["accept"].set()

    def _on_sync_progress(self, conn: PeerConnection, data: Any) -> None:
        if not isinstance(data, dict):
            return
        session_id = str(data.get("session_id") or "")
        with self._sync_lock:
            si = self._sync_in
        if not si or si["conn"] is not conn or si["session_id"] != session_id or not si.get("active"):
            return
        try:
            done = max(0, int(data.get("done") or 0))
            total = max(0, int(data.get("total") or 0))
        except Exception:
            done = total = 0
        text = str(data.get("text") or "正在同步…")
        self._update_sync_ui(phase="transferring", done=done, total=total,
                             current=str(data.get("current") or ""), message=text)

    def _on_sync_complete(self, conn: PeerConnection, data: Any) -> None:
        if not isinstance(data, dict):
            return
        session_id = str(data.get("session_id") or "")
        with self._sync_lock:
            si = self._sync_in
        if not si or si["conn"] is not conn or si["session_id"] != session_id or not si.get("active"):
            return
        try:
            received = max(0, int(data.get("sent") or 0))
            sent = max(0, int(data.get("received") or 0))
            skipped = max(0, int(data.get("skipped") or 0))
            failed = max(0, int(data.get("failed") or 0))
            done = max(0, int(data.get("sent") or 0)) + max(0, int(data.get("received") or 0)) + failed
        except Exception:
            received = sent = skipped = failed = done = 0
        errors = data.get("errors") if isinstance(data.get("errors"), list) else []
        errors = [str(e) for e in errors[:5]]
        if received or sent:
            self._sync_library_dirty = True
        msg = "同步完成：接收 %d · 同路径一致 %d · 失败 %d" % (received, skipped, failed)
        self._finish_in_sync(si, message=msg, phase=("done" if failed == 0 else "error"),
                             done=done, total=done, received=received, sent=sent,
                             skipped=skipped, failed=failed, errors=errors)

    def _on_sync_cancel(self, conn: PeerConnection, data: Any) -> None:
        if not isinstance(data, dict):
            return
        session_id = str(data.get("session_id") or "")
        with self._sync_lock:
            si = self._sync_in
        if not si or si["conn"] is not conn or si["session_id"] != session_id or not si.get("active"):
            return
        reason = str(data.get("reason") or "").strip()
        self._finish_in_sync(si, message="同步已取消" + ("：" + reason if reason else ""), phase="error")

    def _abort_sync_for_conn(self, conn: PeerConnection) -> None:
        with self._sync_lock:
            out = self._sync_out
            if out and out["conn"] is conn:
                out["aborted"] = (ERR_CONNECTION_CLOSED, "连接已断开")
                out["accept"].set()
            si = self._sync_in if (self._sync_in and self._sync_in["conn"] is conn) else None
        if si is not None:
            self._finish_in_sync(si, message="同步中断：连接已断开", phase="error")
        conn.sync_active = False

    def _run_sync_out(self, conn: PeerConnection, out: dict[str, Any]) -> None:
        session_id = uuid.uuid4().hex
        own_manifest: list[dict[str, Any]] = []
        total = done = received = sent = skipped = failed = 0
        errors: list[str] = []
        try:
            conn.sync_active = True
            conn.touch_business()
            own_manifest = scan_music_manifest(self.music_root)
            with self._sync_lock:
                if self._sync_out is not out:
                    return
                out["session_id"] = session_id
            head = {"session_id": session_id, "manifest": own_manifest}
            conn.send_message("sync_request", head)
            if not out["accept"].wait(SYNC_ACCEPT_TIMEOUT):
                raise SyncError(ERR_TIMEOUT, "等待对方接受同步超时")
            if out["aborted"]:
                raise SyncError(*out["aborted"])
            if out["reject"]:
                raise SyncError(*out["reject"])
            token = out["token"]
            peer_manifest = validate_manifest(out["peer_manifest"])
            peer_name = str((conn.peer or {}).get("name") or "")
            # PC tool only pulls incremental music from the connected Android device:
            # same content (sha256) is skipped; same path with different content is
            # stored as a conflict copy so existing local files are never overwritten.
            own_by_path = {e["path"].lower(): e for e in own_manifest}
            own_hashes = {e["sha256"] for e in own_manifest}
            own_taken = set(own_by_path)
            pulls: list[dict[str, Any]] = []
            for b in peer_manifest:
                if b["sha256"] in own_hashes:
                    continue
                if b["path"].lower() not in own_by_path:
                    target = b["path"]
                else:
                    target = conflict_rel_path(b["path"], peer_name, b["sha256"], own_taken)
                own_taken.add(target.lower())
                pulls.append({"src": b, "target": target})
            skipped = sum(1 for b in peer_manifest
                          if (own_by_path.get(b["path"].lower()) or {}).get("sha256") == b["sha256"])
            jobs = pulls
            total = len(jobs)
            self._update_sync_ui(phase="transferring", total=total, done=0, current="",
                                 received=0, sent=0, skipped=skipped,
                                 message="开始增量同步（Android → 本机）：接收 %d 个，同路径一致 %d 个" % (
                                     len(pulls), skipped))
            for idx, job in enumerate(jobs):
                if conn.state != CONN_CONNECTED:
                    raise SyncError(ERR_CONNECTION_CLOSED, "连接已断开")
                src = job["src"]
                target = job["target"]
                text = "正在同步 %d/%d：接收 %s" % (idx + 1, total, target)
                self._update_sync_ui(current=target, message=text)
                try:
                    conn.send_message("sync_progress", {
                        "session_id": session_id, "phase": "transferring", "done": idx, "total": total,
                        "current": target, "received": received, "sent": 0, "text": text})
                except Exception:
                    pass
                try:
                    self._http_download(conn, token, session_id, src["path"], target,
                                        src["sha256"], int(src["size"]))
                    received += 1
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    detail = exc.message if isinstance(exc, SyncError) else str(exc)
                    if len(errors) < 5:
                        errors.append("%s：%s" % (target, detail))
                done = idx + 1
                conn.touch_business()
                self._update_sync_ui(done=done, received=received, sent=0, failed=failed, current=target)
                if conn.state != CONN_CONNECTED and done < total:
                    remaining = total - done
                    failed += remaining
                    done = total
                    if len(errors) < 5:
                        errors.append("连接已断开（%d 个文件未完成）" % remaining)
                    break
            if received:
                self._sync_library_dirty = True
            msg = "同步完成：接收 %d · 同路径一致 %d · 失败 %d" % (received, skipped, failed)
            try:
                conn.send_message("sync_complete", {
                    "session_id": session_id, "received": received, "sent": sent,
                    "skipped": skipped, "failed": failed, "errors": errors, "message": msg})
            except Exception:
                pass
            self._update_sync_ui(active=False, phase=("done" if failed == 0 else "error"), done=total,
                                 total=total, current="", received=received, sent=sent, skipped=skipped,
                                 failed=failed, errors=errors, message=msg)
        except Exception as exc:  # noqa: BLE001
            code = exc.code if isinstance(exc, SyncError) else ERR_SYNC_FAILED
            detail = exc.message if isinstance(exc, SyncError) else str(exc)
            if out.get("session_id") and conn.state == CONN_CONNECTED:
                try:
                    conn.send_message("sync_cancel", {"session_id": out["session_id"], "reason": detail})
                except Exception:
                    pass
            self._update_sync_ui(active=False, phase="error", done=done, total=total, current="",
                                 received=received, sent=sent, skipped=skipped, failed=max(failed, 1),
                                 errors=errors, message="同步失败：" + detail)
        finally:
            conn.sync_active = False
            with self._sync_lock:
                if self._sync_out is out:
                    self._sync_out = None
            try:
                conn.touch_business()
            except Exception:
                pass

    # ---- sync HTTP client (initiator pulls from / pushes to the responder)
    def _open_sync_socket(self, conn: PeerConnection) -> ssl.SSLSocket:
        host, port = conn.peer_ip, int(conn.peer_port or 0)
        if not host or port <= 0:
            raise SyncError(ERR_CONNECTION_FAILED, "对端地址不可用")
        raw: socket.socket | None = None
        try:
            raw = socket.create_connection((host, port), timeout=10.0)
            raw.settimeout(15.0)
            assert self._ssl_client is not None
            tls = self._ssl_client.wrap_socket(raw, server_hostname="music-sync")
            cert = tls.getpeercert(binary_form=True)
            fp = hashlib.sha256(cert).hexdigest() if cert else ""
            if not conn.peer_fp or fp != conn.peer_fp:
                tls.close()
                raise SyncError(ERR_IDENTITY, "对端证书指纹不一致")
            tls.settimeout(SYNC_IO_TIMEOUT)
            return tls
        except SyncError:
            raise
        except Exception as exc:  # noqa: BLE001
            if raw is not None:
                try:
                    raw.close()
                except Exception:
                    pass
            raise SyncError(ERR_SYNC_FAILED, "无法连接对端传输端口：%s" % exc)

    def _http_download(self, conn: PeerConnection, token: str, session_id: str, source_path: str,
                       target_rel: str, sha: str, size: int) -> None:
        if safe_sync_rel(source_path) is None or safe_sync_rel(target_rel) is None:
            raise SyncError(ERR_INVALID_MESSAGE, "invalid transfer path")
        dest = resolve_music_path(self.music_root, target_rel)
        if dest.exists():
            raise SyncError("FILE_EXISTS", "目标文件已存在")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.parent / (".sync-%s.part" % uuid.uuid4().hex)
        q = "session=%s&token=%s&path=%s" % (quote(session_id, safe=""), quote(token, safe=""),
                                              quote(source_path, safe=""))
        tls = self._open_sync_socket(conn)
        ok = False
        try:
            req = ("GET /api/sync/file?%s HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\n\r\n"
                   % (q, conn.peer_ip, int(conn.peer_port or 0)))
            tls.sendall(req.encode("ascii"))
            raw, leftover = _recv_until_extra(tls, b"\r\n\r\n")
            status, headers = _parse_http_response_head(raw)
            if status != 200:
                body = _read_http_body(tls, headers, leftover)
                raise SyncError(ERR_SYNC_FAILED, _http_error_text(status, body))
            try:
                clen = int(headers.get("content-length") or -1)
            except Exception:
                clen = -1
            if clen != int(size):
                raise SyncError(ERR_FILE_CHANGED, "对端文件大小与清单不一致")
            h = hashlib.sha256()
            got = 0
            with open(tmp, "wb") as f:
                buf = leftover[:size]
                if buf:
                    f.write(buf)
                    h.update(buf)
                    got += len(buf)
                while got < size:
                    chunk = tls.recv(min(262144, size - got))
                    if not chunk:
                        raise SyncError(ERR_SYNC_FAILED, "传输中断")
                    f.write(chunk)
                    h.update(chunk)
                    got += len(chunk)
                f.flush()
                os.fsync(f.fileno())
            if got != size or h.hexdigest() != sha:
                raise SyncError(ERR_FILE_CHANGED, "文件校验失败")
            if dest.exists():
                raise SyncError("FILE_EXISTS", "目标文件已存在")
            os.replace(tmp, dest)
            ok = True
        finally:
            try:
                tls.close()
            except Exception:
                pass
            if not ok:
                try:
                    tmp.unlink()
                except Exception:
                    pass

    def _http_upload(self, conn: PeerConnection, token: str, session_id: str, source_path: str,
                     target_rel: str, sha: str, size: int) -> None:
        if safe_sync_rel(source_path) is None or safe_sync_rel(target_rel) is None:
            raise SyncError(ERR_INVALID_MESSAGE, "invalid transfer path")
        src = resolve_music_path(self.music_root, source_path)
        if not src.is_file() or src.is_symlink():
            raise SyncError(ERR_FILE_CHANGED, "源文件不存在")
        st = src.stat()
        if int(st.st_size) != int(size):
            raise SyncError(ERR_FILE_CHANGED, "源文件大小已变化")
        q = "session=%s&token=%s&path=%s&sha256=%s&size=%d" % (
            quote(session_id, safe=""), quote(token, safe=""), quote(target_rel, safe=""),
            quote(sha, safe=""), int(size))
        tls = self._open_sync_socket(conn)
        try:
            req = ("PUT /api/sync/file?%s HTTP/1.1\r\nHost: %s:%d\r\n"
                   "Content-Type: application/octet-stream\r\nContent-Length: %d\r\n"
                   "Connection: close\r\n\r\n" % (q, conn.peer_ip, int(conn.peer_port or 0), int(size)))
            tls.sendall(req.encode("ascii"))
            h = hashlib.sha256()
            total = 0
            with open(src, "rb") as f:
                while True:
                    chunk = f.read(262144)
                    if not chunk:
                        break
                    tls.sendall(chunk)
                    h.update(chunk)
                    total += len(chunk)
            if total != int(size) or h.hexdigest() != sha:
                raise SyncError(ERR_FILE_CHANGED, "源文件在同步期间发生变化")
            raw, leftover = _recv_until_extra(tls, b"\r\n\r\n")
            status, headers = _parse_http_response_head(raw)
            body = _read_http_body(tls, headers, leftover)
            if status != 200:
                raise SyncError(ERR_SYNC_FAILED, _http_error_text(status, body))
        finally:
            try:
                tls.close()
            except Exception:
                pass

    # ---- outbound connection
    def connect(self, host: str, port: int | None = None) -> None:
        """Connect to a peer asynchronously (events are delivered via the listener)."""
        if self._has_connection():
            self._last_error = {"code": ERR_SINGLE_CONNECTION, "message": "", "peer": host}
            try:
                self.listener.on_connection_event({"event": "error", "code": ERR_SINGLE_CONNECTION,
                                                   "message": "", "peer": host})
                self.listener.on_notice(notice_for(ERR_SINGLE_CONNECTION))
            except Exception:
                pass
            return
        if not self.started:
            self.start()
        dest_port = int(port or self.specified_port or self.port)
        threading.Thread(target=self._dial, args=(host, dest_port), name="lan-sync-dial", daemon=True).start()

    def _dial(self, host: str, port: int) -> None:
        sock: socket.socket | None = None
        try:
            sock = socket.create_connection((host, port), timeout=6.0)
            sock.settimeout(8.0)
            assert self._ssl_client is not None
            tls = self._ssl_client.wrap_socket(sock, server_hostname="music-sync")
            sock = tls
            cert = tls.getpeercert(binary_form=True)
            peer_fp = hashlib.sha256(cert).hexdigest() if cert else ""
            _ws_client_handshake(tls, host, port)
            tls.settimeout(None)
            if self._has_connection():
                raise SyncError(ERR_SINGLE_CONNECTION, notice_for(ERR_SINGLE_CONNECTION))
            self._start_peer_connection(tls, WSStream(tls), initiator=True, peer_ip=host, peer_port=port,
                                        peer_tls_fp=peer_fp or None)
        except Exception as exc:
            try:
                if sock is not None:
                    sock.close()
            except Exception:
                pass
            code = exc.code if isinstance(exc, SyncError) else ERR_CONNECTION_FAILED
            self._last_error = {"code": code, "message": str(exc), "peer": "%s:%d" % (host, port)}
            try:
                self.listener.on_connection_event({"event": "error", "code": code, "message": str(exc),
                                                   "peer": "%s:%d" % (host, port)})
                self.listener.on_notice("无法连接到 %s:%d：%s（%s）" % (host, port, exc, code))
            except Exception:
                pass

    def _start_peer_connection(self, tls: ssl.SSLSocket, ws: WSStream, *, initiator: bool, peer_ip: str,
                               peer_port: int, peer_tls_fp: str | None) -> PeerConnection:
        conn = PeerConnection(self, tls, ws, initiator=initiator, peer_ip=peer_ip, peer_port=peer_port,
                              peer_tls_fp=peer_tls_fp)
        with self._lock:
            if any(c.state != CONN_DISCONNECTED for c in self._conns.values()):
                try:
                    ws.close()
                except Exception:
                    pass
                raise SyncError(ERR_SINGLE_CONNECTION, notice_for(ERR_SINGLE_CONNECTION))
            self._conns[conn.conn_id] = conn
        conn.start()
        return conn

    def _conn_closed(self, conn: PeerConnection, code: str, message: str) -> None:
        with self._lock:
            self._conns.pop(conn.conn_id, None)
        self._abort_sync_for_conn(conn)
        self._last_error = {"code": code, "message": message, "peer": (conn.peer or {}).get("name", "")} \
            if code not in (ERR_USER_DISCONNECTED, ERR_CONNECTION_CLOSED) else self._last_error
        try:
            self.listener.on_connection_event({
                "event": "closed", "conn_id": conn.conn_id, "code": code, "message": message,
                "peer": (conn.peer or {}).get("name") if conn.peer else None,
                "snapshot": conn.snapshot(),
            })
            if code not in (ERR_USER_DISCONNECTED, ERR_CONNECTION_CLOSED, "", None):
                self.listener.on_notice(notice_for(code, message))
        except Exception:
            pass

    def disconnect(self, conn_id: str) -> None:
        with self._lock:
            conn = self._conns.get(conn_id)
        if conn is not None:
            conn.close(ERR_USER_DISCONNECTED, "用户断开连接")

    def disconnect_all(self) -> None:
        with self._lock:
            conns = list(self._conns.values())
        for c in conns:
            c.close(ERR_USER_DISCONNECTED, "用户断开连接")

    def remove_pairing(self, device_uuid: str) -> None:
        self.store.remove_device(device_uuid)
        self._notify_devices()

    # ---- message dispatch
    def handle_message(self, conn: PeerConnection, mtype: str, data: dict[str, Any]):
        if mtype == "device_info":
            return "device_info", self.local_device_info()
        if mtype == "verify_identity":
            nonce = str(data.get("nonce") or "")
            if not nonce:
                return "error", {"code": ERR_INVALID_MESSAGE, "message": "missing nonce"}
            sig = self.identity.sign(nonce.encode("ascii"))
            return "verify_identity", {"signature": base64.b64encode(sig).decode("ascii")}
        if mtype == "pair_request":
            return conn.handle_pair_request(data)
        if mtype == "sync_request":
            return self._handle_sync_request(conn, data)
        if mtype == "sync_accept":
            self._on_sync_accept(conn, data)
            return None
        if mtype == "sync_reject":
            self._on_sync_reject(conn, data)
            return None
        if mtype == "sync_progress":
            self._on_sync_progress(conn, data)
            return None
        if mtype == "sync_complete":
            self._on_sync_complete(conn, data)
            return None
        if mtype == "sync_cancel":
            self._on_sync_cancel(conn, data)
            return None
        if mtype in ("pair_reject", "pair_accept"):
            return None
        return "error", {"code": ERR_UNKNOWN_MESSAGE, "message": "unknown message type: " + mtype}

    # ---- activity / snapshots
    def touch_activity(self, peer_uuid: str | None = None) -> None:
        now = time.monotonic()
        with self._lock:
            conns = list(self._conns.values())
        for c in conns:
            if c.state != CONN_CONNECTED:
                continue
            if peer_uuid is None or (c.peer and c.peer.get("uuid") == peer_uuid):
                c.last_business = now

    def set_sync_active(self, active: bool) -> None:
        with self._lock:
            for c in self._conns.values():
                c.sync_active = bool(active)

    def _notify_devices(self) -> None:
        try:
            self.listener.on_devices_changed()
        except Exception:
            pass

    def discovered_devices(self, visible_only: bool = True) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if self.mdns is not None:
            with self.mdns._lock:
                for dev in self.mdns.devices.values():
                    item = {k: v for k, v in dev.items() if not k.startswith("_")}
                    out.append(item)
        out.sort(key=lambda d: (not d.get("online"), d.get("name", "")))
        if visible_only:
            # PC tool only lists Android peers.
            out = [d for d in out if d.get("platform", "") == PLATFORM_ANDROID]
        return out

    def paired_devices(self) -> list[dict[str, Any]]:
        discovered = {d["uuid"]: d for d in self.discovered_devices(visible_only=False)}
        out = []
        for dev in self.store.list_devices():
            if not dev.get("paired"):
                continue
            d = dict(dev)
            disc = discovered.get(dev["id"])
            d["online"] = bool(disc and disc.get("online"))
            d["current_ip"] = disc.get("ip") if disc else dev.get("last_ip")
            d["current_port"] = disc.get("port") if disc else dev.get("last_port")
            out.append(d)
        return out

    def active_connections(self) -> list[dict[str, Any]]:
        with self._lock:
            conns = list(self._conns.values())
        return [c.snapshot() for c in conns if c.state not in (CONN_DISCONNECTED,)]


# ------------------------------------------------------------------ Qt UI (desktop)

def _platform_label(p: str) -> str:
    return {"windows": "Windows", "android": "Android"}.get(p, p or "未知")


try:
    from PySide6.QtCore import QObject, Qt, QTimer, Signal
    from PySide6.QtGui import QCursor
    from PySide6.QtWidgets import (
        QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
    )
    from . import theme
    from .dialogs import BaseDialog, confirm

    _HAS_QT = True
except Exception:  # pragma: no cover - core can run without Qt
    _HAS_QT = False


if _HAS_QT:

    class PairConfirmDialog(BaseDialog):
        """Shows peer identity + 6-digit confirmation code; user accepts or rejects."""

        def __init__(self, parent, peer: dict[str, Any], code: str, changed: bool):
            super().__init__(parent, "配对确认", 420)
            self.accepted_result: bool | None = None
            title = QLabel("「%s」请求与您配对" % (peer.get("name") or "未知设备"), self.card)
            title.setStyleSheet("font-size: 15px; font-weight: 700;")
            self.body.addWidget(title)
            panel = QFrame(self.card)
            panel.setObjectName("softPanel")
            pl = QVBoxLayout(panel)
            pl.setContentsMargins(14, 10, 14, 10)
            pl.setSpacing(4)
            rows = [
                ("设备名称", str(peer.get("name") or "")),
                ("平台", _platform_label(str(peer.get("platform") or ""))),
                ("IP 地址", str(peer.get("ip") or "")),
                ("设备 UUID", str(peer.get("uuid") or "")),
            ]
            for k, v in rows:
                line = QLabel("%s：%s" % (k, v), panel)
                line.setStyleSheet("font-size: 12.5px;")
                line.setWordWrap(True)
                pl.addWidget(line)
            self.body.addWidget(panel)
            if changed:
                warn = QLabel("注意：该设备的身份证书已变化，请确认是您自己的设备后再接受。", self.card)
                warn.setObjectName("errorText")
                warn.setWordWrap(True)
                self.body.addWidget(warn)
            cap = QLabel("请核对两端显示的 6 位确认码是否一致", self.card)
            cap.setObjectName("muted")
            cap.setStyleSheet("font-size: 12px;")
            cap.setAlignment(Qt.AlignCenter)
            self.body.addWidget(cap)
            code_label = QLabel(code, self.card)
            code_label.setAlignment(Qt.AlignCenter)
            code_label.setStyleSheet(
                "font-family: Consolas, 'Courier New', monospace; font-size: 34px; font-weight: 700;"
                " letter-spacing: 8px; padding: 6px 0;")
            self.body.addWidget(code_label)
            self.reject_btn = self.add_button("拒绝", "secondary", lambda: self._finish(False))
            self.accept_btn = self.add_button("接受配对", "primary", lambda: self._finish(True), default=True)

        def _finish(self, ok: bool) -> None:
            self.accepted_result = ok
            self.accept() if ok else self.reject()

        def reject(self) -> None:
            if self.accepted_result is None:
                self.accepted_result = False
            super().reject()

    class _QtListener(SyncListener):
        def __init__(self, bridge: "QtSyncBridge"):
            self.bridge = bridge

        def on_devices_changed(self) -> None:
            self.bridge.devicesChanged.emit()

        def on_connection_event(self, event: dict[str, Any]) -> None:
            self.bridge.connectionEvent.emit(event)

        def on_notice(self, text: str) -> None:
            self.bridge.notice.emit(text)

    class QtSyncBridge(QObject):
        """Marshals worker-thread listener callbacks and pair prompts onto the Qt main thread."""

        notice = Signal(str)
        devicesChanged = Signal()
        connectionEvent = Signal(object)
        pairRequested = Signal(object, str, bool, object)

        def __init__(self, parent_widget: QWidget | None = None):
            super().__init__(parent_widget)
            self._parent_widget = parent_widget
            self.listener = _QtListener(self)
            self.pairRequested.connect(self._show_pair, Qt.QueuedConnection)

        def confirm_pair(self, peer: dict[str, Any], code: str, changed: bool) -> bool:
            ev = threading.Event()
            box: dict[str, Any] = {}
            try:
                self.pairRequested.emit(dict(peer), str(code), bool(changed), (ev, box))
            except Exception:
                return False
            ev.wait(PAIR_TIMEOUT + 5.0)
            return bool(box.get("ok"))

        def _show_pair(self, peer: dict[str, Any], code: str, changed: bool, ctx: Any) -> None:
            ev, box = ctx
            ok = False
            try:
                dlg = PairConfirmDialog(self._parent_widget, peer, code, changed)
                dlg.exec()
                ok = dlg.accepted_result is True
            finally:
                box["ok"] = ok
                ev.set()

    class SyncDialog(BaseDialog):
        """LAN sync panel: local identity, explore switch, discovered / paired devices, manual IP."""

        def __init__(self, parent, node: SyncNode):
            super().__init__(parent, "局域网同步", 560)
            self.node = node
            self._rows_key: Any = None
            self._status = ""
            self._build_ui()
            self._timer = QTimer(self)
            self._timer.setInterval(400)
            self._timer.timeout.connect(self.refresh)
            self._timer.start()
            self.refresh()

        # ---------------- construction
        def _build_ui(self) -> None:
            ident = self.node.identity
            card = QFrame(self.card)
            card.setObjectName("softPanel")
            cl = QHBoxLayout(card)
            cl.setContentsMargins(14, 10, 14, 10)
            cl.setSpacing(10)
            left = QVBoxLayout()
            left.setSpacing(2)
            cap = QLabel("本机设备", card)
            cap.setObjectName("fieldLabel")
            self.name_label = QLabel("%s  ·  %s" % (ident.name, _platform_label(ident.platform)), card)
            self.name_label.setStyleSheet("font-size: 17px; font-weight: 700;")
            self.uuid_label = QLabel("UUID %s" % ident.uuid, card)
            self.uuid_label.setObjectName("muted")
            self.uuid_label.setStyleSheet("font-family: Consolas, 'Courier New', monospace; font-size: 11px;")
            left.addWidget(cap)
            left.addWidget(self.name_label)
            left.addWidget(self.uuid_label)
            self.port_label = QLabel("", card)
            self.port_label.setObjectName("muted")
            self.port_label.setStyleSheet("font-size: 11.5px;")
            left.addWidget(self.port_label)
            cl.addLayout(left, 1)
            self.explore_btn = QPushButton("", card)
            self.explore_btn.setObjectName("pill")
            self.explore_btn.setCheckable(True)
            self.explore_btn.setCursor(QCursor(Qt.PointingHandCursor))
            self.explore_btn.clicked.connect(self._toggle_explore)
            cl.addWidget(self.explore_btn, 0, Qt.AlignVCenter)
            self.body.addWidget(card)

            # discovered + paired lists inside a scroll area
            scroll = QScrollArea(self.card)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            holder = QWidget()
            holder.setStyleSheet("background: transparent;")
            box = QVBoxLayout(holder)
            box.setContentsMargins(0, 0, 6, 0)
            box.setSpacing(6)
            self.disc_head = QLabel("发现的设备", holder)
            self.disc_head.setObjectName("sectionTitle")
            box.addWidget(self.disc_head)
            self.disc_hint = QLabel("", holder)
            self.disc_hint.setObjectName("muted")
            self.disc_hint.setStyleSheet("font-size: 12px;")
            self.disc_hint.setWordWrap(True)
            box.addWidget(self.disc_hint)
            self.disc_box = QVBoxLayout()
            self.disc_box.setSpacing(6)
            box.addLayout(self.disc_box)
            self.pair_head = QLabel("已配对设备", holder)
            self.pair_head.setObjectName("sectionTitle")
            box.addSpacing(4)
            box.addWidget(self.pair_head)
            self.pair_box = QVBoxLayout()
            self.pair_box.setSpacing(6)
            box.addLayout(self.pair_box)
            box.addStretch(1)
            scroll.setWidget(holder)
            scroll.setMinimumHeight(250)
            scroll.setMaximumHeight(320)
            self.body.addWidget(scroll)

            manual = QFrame(self.card)
            manual.setObjectName("softPanel")
            ml = QHBoxLayout(manual)
            ml.setContentsMargins(12, 8, 10, 8)
            ml.setSpacing(8)
            ml.addWidget(QLabel("手动连接", manual))
            self.ip_edit = QLineEdit(manual)
            self.ip_edit.setPlaceholderText("对端 IP，如 192.168.137.96")
            self.port_edit = QLineEdit(manual)
            self.port_edit.setFixedWidth(78)
            self.port_edit.setPlaceholderText("端口")
            self.port_edit.setText(str(self.node.specified_port or self.node.port or DEFAULT_PORT))
            self.manual_btn = QPushButton("连接", manual)
            self.manual_btn.setObjectName("secondary")
            self.manual_btn.setCursor(QCursor(Qt.PointingHandCursor))
            self.manual_btn.clicked.connect(self._manual_connect)
            self.ip_edit.returnPressed.connect(self._manual_connect)
            self.port_edit.returnPressed.connect(self._manual_connect)
            ml.addWidget(self.ip_edit, 1)
            ml.addWidget(self.port_edit)
            ml.addWidget(self.manual_btn)
            self.body.addWidget(manual)

            self.status_label = QLabel("", self.card)
            self.status_label.setObjectName("secondary")
            self.status_label.setStyleSheet("font-size: 12.5px;")
            self.status_label.setWordWrap(True)
            self.body.addWidget(self.status_label)
            self.sync_label = QLabel("", self.card)
            self.sync_label.setObjectName("muted")
            self.sync_label.setStyleSheet("font-size: 12px;")
            self.sync_label.setWordWrap(True)
            self.body.addWidget(self.sync_label)
            self.sync_btn = self.add_button("同步", "primary", self._start_sync)
            self.add_button("关闭", "secondary", self.reject)

        # ---------------- helpers
        def _clear(self, layout: QVBoxLayout) -> None:
            while layout.count():
                it = layout.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.hide()
                    w.deleteLater()

        def _row(self, parent: QWidget, title: str, subtitle: str, badge: str, badge_obj: str,
                 buttons: list[tuple[str, str, Any]]) -> QFrame:
            row = QFrame(parent)
            row.setObjectName("itemCard")
            h = QHBoxLayout(row)
            h.setContentsMargins(12, 8, 10, 8)
            h.setSpacing(8)
            left = QVBoxLayout()
            left.setSpacing(1)
            t = QLabel(title, row)
            t.setStyleSheet("font-weight: 600;")
            t.setMinimumWidth(0)
            t.setWordWrap(True)
            s = QLabel(subtitle, row)
            s.setObjectName("muted")
            s.setStyleSheet("font-size: 11.5px;")
            s.setMinimumWidth(0)
            s.setWordWrap(True)
            left.addWidget(t)
            left.addWidget(s)
            h.addLayout(left, 1)
            if badge:
                b = QLabel(badge, row)
                b.setObjectName(badge_obj)
                if badge in ("已连接", "未连接"):
                    from . import theme
                    color = theme.color("success" if badge == "已连接" else "danger")
                    bg = ("rgba(76, 195, 138, 0.16)" if badge == "已连接"
                          else "rgba(255, 107, 107, 0.16)")
                    b.setStyleSheet("color: %s; background: %s; border-radius: 8px; "
                                    "padding: 2px 8px; font-size: 11px; font-weight: 600;" % (color, bg))
                h.addWidget(b, 0, Qt.AlignVCenter)
            for text, obj, cb in buttons:
                btn = QPushButton(text, row)
                btn.setObjectName(obj)
                btn.setCursor(QCursor(Qt.PointingHandCursor))
                if cb is None:
                    btn.setEnabled(False)
                else:
                    btn.clicked.connect(cb)
                h.addWidget(btn, 0, Qt.AlignVCenter)
            return row

        # ---------------- actions
        def _toggle_explore(self) -> None:
            self.node.set_explore(self.explore_btn.isChecked())
            self.refresh()

        def _manual_connect(self) -> None:
            host = self.ip_edit.text().strip()
            if not host:
                self.status_label.setText("请输入对端 IP 地址")
                return
            try:
                port = int(self.port_edit.text().strip() or DEFAULT_PORT)
            except ValueError:
                self.status_label.setText("端口必须是数字")
                return
            if not (1 <= port <= 65535):
                self.status_label.setText("端口范围无效（1-65535）")
                return
            self.node.connect(host, port)
            self.status_label.setText("正在连接 %s:%d …" % (host, port))

        def _connect_device(self, uuid: str, ip: str, port: int) -> None:
            if not ip or not port:
                self.status_label.setText("该设备没有可用的 IP / 端口，请等待重新发现或手动连接")
                return
            self.node.connect(ip, int(port))
            self.status_label.setText("正在连接 %s:%d …" % (ip, int(port)))

        def _start_sync(self, peer_uuid: str | None = None) -> None:
            err = self.node.start_sync(peer_uuid=peer_uuid)
            if err:
                self.sync_label.setText(err)
            self.refresh()

        def _remove_pair(self, uuid: str, name: str) -> None:
            if confirm(self, "解除配对", "将删除与「%s」的配对记录（不会删除任何音乐文件），确定吗？" % name,
                       "解除配对", danger=True):
                self.node.remove_pairing(uuid)
                self.refresh()

        # ---------------- refresh
        def _build_key(self, disc: list, paired: list, conns: list, sync_st: dict) -> Any:
            return (
                tuple((d["uuid"], d["online"], d["ip"], d["port"], d["name"], d["platform"]) for d in disc),
                tuple((d["id"], d["online"], d.get("current_ip"), d.get("current_port"), d.get("name"),
                       d.get("platform")) for d in paired),
                tuple((c["conn_id"], c["state"], (c["peer"] or {}).get("uuid")) for c in conns),
                bool(sync_st.get("active")), str(sync_st.get("phase") or ""),
            )

        def refresh(self) -> None:
            node = self.node
            disc = node.discovered_devices(visible_only=True)
            paired = node.paired_devices()
            conns = node.active_connections()
            sync_st = node.sync_state()
            sync_active = bool(sync_st.get("active"))
            connected = {(c["peer"] or {}).get("uuid"): c for c in conns if c["state"] == CONN_CONNECTED}
            busy = {(c["peer"] or {}).get("uuid"): c for c in conns
                    if c["state"] in (CONN_CONNECTING, CONN_AUTHENTICATING, CONN_CLOSING)}
            occupied = bool(connected or busy)
            self.sync_btn.setEnabled(bool(connected) and not sync_active)
            self.sync_btn.setText("同步中…" if sync_active else "同步")
            self.manual_btn.setEnabled(not occupied)
            self.manual_btn.setText("连接中…" if busy and not connected else "连接")
            sync_msg = str(sync_st.get("message") or "")
            if sync_st.get("errors"):
                sync_msg += "\n" + "\n".join(str(e) for e in sync_st.get("errors")[:3])
            self.sync_label.setText(sync_msg)
            self.explore_btn.setChecked(node.explore)
            self.explore_btn.setText("设备探索：开" if node.explore else "设备探索：关")
            self.port_label.setText("TCP 端口 %d · 服务与发现%s" % (
                node.port, "运行中" if node.explore else "已关闭（现有连接保留）"))
            self.disc_hint.setText(
                "同一局域网内自动发现（mDNS `_music-sync._tcp`）· 仅显示 Android 设备\n"
                "点击「同步」将已连接 Android 设备的音乐增量拉取到本机")
            key = self._build_key(disc, paired, conns, sync_st)
            if key != self._rows_key:
                self._rows_key = key
                self._clear(self.disc_box)
                if not disc:
                    ph = QLabel("正在搜索局域网设备…（也可在下方手动输入 IP 连接）", self.card)
                    ph.setObjectName("muted")
                    ph.setStyleSheet("font-size: 12px; padding: 4px 2px;")
                    self.disc_box.addWidget(ph)
                for d in disc:
                    u = d["uuid"]
                    badge = "已连接" if u in connected else "未连接"
                    sub = "%s:%d · %s" % (d["ip"], int(d["port"] or 0), _platform_label(d["platform"]))
                    if u in connected:
                        sync_cb = None if sync_active else (
                            lambda _c=False, uu=u: self._start_sync(uu))
                        btns = [("同步中…" if sync_active else "同步", "primary", sync_cb),
                                ("断开", "secondary",
                                 lambda _c=False, cid=connected[u]["conn_id"]: self.node.disconnect(cid))]
                    elif u in busy:
                        btns = [("连接中…", "secondary", lambda _c=False: None)]
                    else:
                        btns = [("连接", "secondary", None if occupied else
                                 (lambda _c=False, uu=u, ip=d["ip"], pt=int(d["port"] or 0):
                                  self._connect_device(uu, ip, pt)))]
                    self.disc_box.addWidget(self._row(self.card, "%s（%s）" % (d["name"], _platform_label(d["platform"])),
                                                      sub, badge, "badgeState", btns))
                self._clear(self.pair_box)
                if not paired:
                    ph2 = QLabel("还没有已配对设备。点击发现的设备或在下方手动输入 IP 发起首次配对。", self.card)
                    ph2.setObjectName("muted")
                    ph2.setStyleSheet("font-size: 12px; padding: 4px 2px;")
                    self.pair_box.addWidget(ph2)
                for d in paired:
                    u = d["id"]
                    ip = d.get("current_ip") or d.get("last_ip") or ""
                    pt = int(d.get("current_port") or d.get("last_port") or 0)
                    sub = "%s:%d · UUID %s…" % (ip, pt, u[:8])
                    btn_list: list[tuple[str, str, Any]] = []
                    if u in connected:
                        sync_cb = None if sync_active else (
                            lambda _c=False, uu=u: self._start_sync(uu))
                        btn_list.append(("同步中…" if sync_active else "同步", "primary", sync_cb))
                        btn_list.append(("断开", "secondary",
                                         lambda _c=False, cid=connected[u]["conn_id"]: self.node.disconnect(cid)))
                    elif u in busy:
                        btn_list.append(("连接中…", "secondary", lambda _c=False: None))
                    else:
                        btn_list.append(("连接", "secondary", None if occupied else
                                         (lambda _c=False, uu=u, ip=ip, pt=pt: self._connect_device(uu, ip, pt))))
                    btn_list.append(("解除配对", "dangerSoft",
                                     lambda _c=False, uu=u, nm=str(d.get("name") or ""): self._remove_pair(uu, nm)))
                    self.pair_box.addWidget(self._row(
                        self.card, "%s（%s）" % (d.get("name") or "", _platform_label(d.get("platform") or "")),
                        sub, "已连接" if u in connected else "未连接", "badgeState", btn_list))
            # ---- status line
            if connected:
                c = next(iter(connected.values()))
                peer = c["peer"] or {}
                text = "已连接：%s（%s）· 心跳 %ds · 业务空闲 %ds 自动断开" % (
                    peer.get("name", ""), _platform_label(peer.get("platform", "")),
                    int(round(node.heartbeat_interval)), int(round(node.idle_timeout)))
            elif busy:
                c = next(iter(busy.values()))
                peer = c["peer"] or {}
                text = "连接中：%s（%s）· 状态 %s" % (peer.get("name", "") or "对端",
                                                 _platform_label(peer.get("platform", "")), c["state"])
            else:
                text = "未连接"
                err = node._last_error
                if err:
                    text += " · 最近事件：" + notice_for(str(err.get("code") or ""), str(err.get("message") or ""))
            if text != self._status:
                self._status = text
                self.status_label.setText(text)

        def closeEvent(self, event) -> None:
            try:
                self._timer.stop()
            except Exception:
                pass
            super().closeEvent(event)

        def reject(self) -> None:
            try:
                self._timer.stop()
            except Exception:
                pass
            super().reject()
