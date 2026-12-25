"""Regression suite for the LAN sync feature: discovery / pairing / connection + manual sync.

Usage:
    py -3 tools/run_sync_tests.py

All data goes to a throw-away temp folder. mDNS sockets are disabled for the
Node tests (loopback TLS/WS is used); the Qt UI part runs offscreen.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import ssl
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import lan_sync as ls  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="mp_sync_tests_"))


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


def wait(pred, timeout: float = 8.0, step: float = 0.03):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            v = pred()
            if v:
                return v
        except Exception:
            pass
        time.sleep(step)
    return None


class Listener(ls.SyncListener):
    def __init__(self):
        self.events: list[dict] = []
        self.notices: list[str] = []
        self.device_changes = 0

    def on_connection_event(self, event):
        self.events.append(event)

    def on_notice(self, text):
        self.notices.append(text)

    def on_devices_changed(self):
        self.device_changes += 1

    def closed_code(self, conn_id: str | None = None):
        for e in self.events:
            if e.get("event") == "closed" and (conn_id is None or e.get("conn_id") == conn_id):
                return e.get("snapshot", {}).get("error_code")
        return None


def make_node(name: str, platform: str, confirm=None, listener=None, **kw):
    d = TMP / name
    if kw.pop("keep", False) is False and d.exists():
        shutil.rmtree(d, ignore_errors=True)
    lis = listener or Listener()
    node = ls.SyncNode(d, platform=platform, enable_mdns=kw.pop("enable_mdns", False), listener=lis,
                       confirm_pair=confirm or (lambda peer, code, changed: True), **kw)
    node.start()
    return node, lis


# ------------------------------------------------------------------ tests

def test_identity_and_crypto(c: Checker) -> None:
    d = TMP / "identity"
    ident = ls.load_or_create_identity(d, "windows")
    again = ls.load_or_create_identity(d, "windows")
    c.eq("uuid persists", again.uuid, ident.uuid)
    c.eq("fingerprint persists", again.fingerprint, ident.fingerprint)
    c.ok("6-digit device name", len(ident.name) == 6 and ident.name.isdigit(), ident.name)
    c.ok("cert fingerprint is sha256 hex", len(ident.fingerprint) == 64)
    n, e = ls.rsa_pubkey_from_cert(ident.cert_der)
    c.eq("cert pubkey matches identity", (n, e), (ident.key["n"], ident.key["e"]))
    sig = ident.sign(b"challenge-nonce")
    c.ok("signature verifies", ls.rsa_verify_sha256(n, e, b"challenge-nonce", sig))
    c.ok("tampered data rejected", not ls.rsa_verify_sha256(n, e, b"challenge-nonc3", sig))
    # TLS accepts the self-signed cert and exposes the same fingerprint
    import ssl as _ssl
    import socket as _socket
    ctx = _ssl.SSLContext(_ssl.PROTOCOL_TLS_SERVER)
    bundle = d / "sync" / "bundle.pem"
    bundle.write_text(ls._pem(ident.cert_der, "CERTIFICATE") + ident.key_pem, encoding="utf-8")
    ctx.load_cert_chain(str(bundle))
    bundle.unlink()
    srv = _socket.socket()
    srv.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    seen = {}
    done = threading.Event()

    def server():
        conn, _ = srv.accept()
        with ctx.wrap_socket(conn, server_side=True) as sc:
            seen["msg"] = sc.recv(16)
            done.set()

    th = threading.Thread(target=server)
    th.start()
    cctx = _ssl.SSLContext(_ssl.PROTOCOL_TLS_CLIENT)
    cctx.check_hostname = False
    cctx.verify_mode = _ssl.CERT_NONE
    with _socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with cctx.wrap_socket(raw, server_hostname="music-sync") as sc:
            seen["peer_fp"] = ls.hashlib.sha256(sc.getpeercert(binary_form=True)).hexdigest()
            sc.sendall(b"hello")
            done.wait(3)
    th.join(3)
    srv.close()
    c.eq("TLS peer cert matches identity", seen.get("peer_fp"), ident.fingerprint)
    c.eq("TLS carries data", seen.get("msg"), b"hello")


def test_mdns_codec(c: Checker) -> None:
    inst = "123456._music-sync._tcp.local"
    recs = [
        ls._rr("_music-sync._tcp.local", ls.TYPE_PTR, 120, ls._enc_name(inst)),
        ls._rr(inst, ls.TYPE_SRV, 120, b"\x00\x00\x00\x00\x1f\x90" + ls._enc_name("host.local")),
        ls._txt_record(inst, {"uuid": "u1", "name": "123456", "platform": "android",
                              "version": "1.0.1", "protocol": "1", "port": "18080"}),
        ls._rr("host.local", ls.TYPE_A, 120, bytes([192, 168, 137, 96])),
    ]
    msg = ls._build_mdns_message(recs, questions=[("_music-sync._tcp.local", ls.TYPE_PTR)])
    pkt = ls._parse_mdns_message(msg)
    c.eq("question roundtrip", pkt["questions"][0][0], "_music-sync._tcp.local")
    c.eq("PTR target", pkt["records"][0]["target"], inst)
    c.eq("SRV port/target", (pkt["records"][1]["port"], pkt["records"][1]["target"]), (8080, "host.local"))
    c.ok("TXT attributes", "uuid=u1" in pkt["records"][2]["txt"] and "port=18080" in pkt["records"][2]["txt"])
    c.eq("A record", pkt["records"][3]["ip"], "192.168.137.96")
    # compressed names (pointer) like NsdManager / mDNSResponder responses
    qname = ls._enc_name("_music-sync._tcp.local")
    comp = (b"\x00\x00\x84\x00\x00\x01\x00\x01\x00\x00\x00\x00" + qname + b"\x00\x0c\x00\x01"
            + b"\xc0\x0c" + b"\x00\x0c\x00\x01\x00\x00\x00\x78\x00\x06" + b"\x03abc\xc0\x0c")
    p2 = ls._parse_mdns_message(comp)
    c.eq("compressed PTR name", p2["records"][0]["name"], "_music-sync._tcp.local")
    c.eq("compressed target", p2["records"][0]["target"], "abc._music-sync._tcp.local")
    # per-interface A records
    ident = ls.load_or_create_identity(TMP / "mdns_ident", "windows")
    svc = ls.MdnsService(ident, 18080, lambda: None)
    recs1 = svc._service_records(["192.168.137.1"])
    a_recs = [r for r in recs1 if ls.MdnsService._rr_type(r) == ls.TYPE_A]
    c.eq("only chosen interface A", len(a_recs), 1)
    c.ok("chosen interface advertised", b"\xc0\xa8\x89\x01" in a_recs[0])
    # malformed packet never crashes the parser
    try:
        ls._parse_mdns_message(b"\x00" * 5)
        ok = False
    except Exception:
        ok = True
    c.ok("short packet rejected", ok)


def test_pair_connect_heartbeat_idle(c: Checker) -> None:
    pins: list[tuple] = []

    def pin(peer, code, changed):
        pins.append((peer.get("name"), code, changed))
        return True

    A, LA = make_node("pc", "windows", pin, port=0, heartbeat_interval=0.3, idle_timeout=2.2)
    B, LB = make_node("phone", "android", pin, port=0, heartbeat_interval=0.3, idle_timeout=30.0)
    A.connect("127.0.0.1", B.port)
    c.ok("initiator connected", wait(
        lambda: A.active_connections() and A.active_connections()[0]["state"] == "CONNECTED"), A.active_connections())
    c.ok("responder connected", wait(
        lambda: B.active_connections() and B.active_connections()[0]["state"] == "CONNECTED"), B.active_connections())
    c.eq("both users confirmed with same code", (len(pins), pins[0][1] if pins else None,
                                                 pins[1][1] if len(pins) > 1 else None),
         (2, pins[0][1] if pins else None, pins[0][1] if pins else None))
    c.ok("both persisted paired", A.store.list_devices()[0]["paired"] == 1
         and B.store.list_devices()[0]["paired"] == 1)
    c.ok("fingerprint stored", A.store.list_devices()[0]["identity_fingerprint"] == B.identity.fingerprint)
    c.ok("windows hides other windows devices",
         all(d["platform"] != "windows" for d in A.discovered_devices(visible_only=True)))
    connA = list(A._conns.values())[0]
    c.ok("no automatic sync after connect", A.sync_state().get("active") is False
         and A.sync_state().get("phase") == "idle", A.sync_state())
    rtype, rdata = connA.request("bogus_type", {})
    c.eq("unknown message -> error", (rtype, rdata.get("code")), ("error", ls.ERR_UNKNOWN_MESSAGE))
    c.ok("device_info request answered", connA.request("device_info", {})[0] == "device_info")
    # heartbeat must not reset the business idle timer -> connection closes at idle_timeout
    t0 = time.time()
    code = wait(lambda: LA.closed_code(connA.conn_id), 5.0)
    elapsed = time.time() - t0
    c.eq("idle close code", code, ls.ERR_IDLE_TIMEOUT)
    c.ok("idle close timing respects timeout", 1.6 < elapsed < 4.2, round(elapsed, 2))
    c.ok("idle notice text", any("空闲" in n for n in LA.notices), LA.notices)
    # paired reconnect must not ask again
    n_pins = len(pins)
    A.connect("127.0.0.1", B.port)
    c.ok("paired reconnect connected", wait(
        lambda: any(cc["state"] == "CONNECTED" and cc["conn_id"] != connA.conn_id
                    for cc in A.active_connections()), 5), A.active_connections())
    time.sleep(0.4)
    c.eq("paired reconnect no prompt", len(pins), n_pins)
    # business activity keeps the connection alive past the idle window
    conn2 = [cc for cc in A._conns.values() if cc.state == ls.CONN_CONNECTED][0]
    kept = True
    for _ in range(3):
        time.sleep(0.7)
        A.touch_activity()
        if conn2.conn_id not in A._conns:
            kept = False
            break
    c.ok("business activity keeps alive", kept)
    A.disconnect(conn2.conn_id)
    c.ok("manual disconnect removes conn", wait(lambda: conn2.conn_id not in A._conns, 3))
    A.stop()
    B.stop()


def test_platform_matrix(c: Checker) -> None:
    pins = []

    def pin(peer, code, changed):
        pins.append(peer)
        return True

    W1, L1 = make_node("w1", "windows", pin, port=0, heartbeat_interval=0.5, idle_timeout=20)
    W2, L2 = make_node("w2", "windows", pin, port=0, heartbeat_interval=0.5, idle_timeout=20)
    W1.connect("127.0.0.1", W2.port)
    c.eq("initiator rejects windows-windows", wait(lambda: L1.closed_code(), 5), ls.ERR_UNSUPPORTED_PLATFORM)
    c.eq("responder rejects windows-windows", wait(lambda: L2.closed_code(), 5), ls.ERR_UNSUPPORTED_PLATFORM)
    c.ok("no pairing prompt raised", not pins)
    c.ok("nothing paired", W1.store.list_devices() == [] and W2.store.list_devices() == [])
    c.ok("notice names the limitation", any("Windows" in n and "UNSUPPORTED_PEER_PLATFORM" in n for n in L1.notices),
         L1.notices)
    c.ok("rejected conn fully closed", wait(lambda: not W1.active_connections() and not W2.active_connections(), 3))
    c.ok("pair matrix helper", ls.pair_supported("windows", "android") and ls.pair_supported("android", "windows")
         and ls.pair_supported("android", "android") and not ls.pair_supported("windows", "windows")
         and not ls.pair_supported("windows", "ios"))
    W1.stop()
    W2.stop()


def test_pairing_reject_cancel_identity_change(c: Checker) -> None:
    # responder rejects
    A, LA = make_node("r_a", "windows", lambda p, c_, ch: True, port=0, heartbeat_interval=0.4, idle_timeout=20)
    B, LB = make_node("r_b", "android", lambda p, c_, ch: False, port=0, heartbeat_interval=0.4, idle_timeout=20)
    A.connect("127.0.0.1", B.port)
    c.eq("initiator sees USER_REJECTED", wait(lambda: LA.closed_code(), 5), ls.ERR_USER_REJECTED)
    c.eq("responder sees USER_REJECTED", wait(lambda: LB.closed_code(), 5), ls.ERR_USER_REJECTED)
    c.ok("rejected pairing not stored", A.store.list_devices() == [] and B.store.list_devices() == [])
    A.stop()
    B.stop()
    # initiator cancels locally
    C, LC = make_node("r_c", "windows", lambda p, c_, ch: False, port=0, heartbeat_interval=0.4, idle_timeout=20)
    D, LD = make_node("r_d", "android", lambda p, c_, ch: True, port=0, heartbeat_interval=0.4, idle_timeout=20)
    C.connect("127.0.0.1", D.port)
    c.eq("initiator cancel code", wait(lambda: LC.closed_code(), 5), ls.ERR_USER_REJECTED)
    c.ok("cancel does not pair", C.store.list_devices() == [] and D.store.list_devices() == [])
    C.stop()
    D.stop()
    # identity change requires re-confirmation with changed=True
    E, LE = make_node("r_e", "windows", lambda p, c_, ch: True, port=0, heartbeat_interval=0.4, idle_timeout=20)
    F, LF = make_node("r_f", "android", lambda p, c_, ch: True, port=0, heartbeat_interval=0.4, idle_timeout=20)
    E.connect("127.0.0.1", F.port)
    c.ok("first pairing connected", wait(lambda: E.active_connections() and
         E.active_connections()[0]["state"] == "CONNECTED", 5))
    E.disconnect_all()
    F.disconnect_all()
    time.sleep(0.3)
    old_fp = F.identity.fingerprint
    F.stop()
    # regenerate F's identity key/cert but keep the same UUID
    idpath = TMP / "r_f" / "sync" / "identity.json"
    raw = json.loads(idpath.read_text(encoding="utf-8"))
    key = ls._rsa_generate(2048)
    der = ls.build_self_signed_cert(key, "music-sync:" + raw["uuid"])
    raw.update({"cert_der_hex": der.hex(), "cert_pem": ls._pem(der, "CERTIFICATE"),
                "key_pem": ls._pem(ls._rsa_priv_der(key), "RSA PRIVATE KEY")})
    idpath.write_text(json.dumps(raw), encoding="utf-8")
    flags: list[bool] = []

    def pin_track(peer, code, changed):
        flags.append(changed)
        return True

    F2, LF2 = make_node("r_f", "android", pin_track, keep=True, port=0, heartbeat_interval=0.4, idle_timeout=20)
    c.ok("new fingerprint", F2.identity.fingerprint != old_fp and F2.identity.uuid == raw["uuid"])
    E2, LE2 = make_node("r_e", "windows", pin_track, keep=True, port=0, heartbeat_interval=0.4, idle_timeout=20)
    E2.connect("127.0.0.1", F2.port)
    c.ok("re-pair connected", wait(lambda: E2.active_connections() and
         E2.active_connections()[0]["state"] == "CONNECTED", 6), LE2.events)
    c.ok("changed=True shown to user", bool(flags) and flags[0] is True, flags)
    c.eq("pairing fingerprint updated", E2.store.get_device(F2.identity.uuid)["identity_fingerprint"],
         F2.identity.fingerprint)
    E.stop()
    F2.stop()
    E2.stop()


def test_http_explore_protocol(c: Checker) -> None:
    A, LA = make_node("h_a", "windows", port=0, heartbeat_interval=0.4, idle_timeout=20)
    B, LB = make_node("h_b", "android", port=0, heartbeat_interval=0.4, idle_timeout=20)
    A.connect("127.0.0.1", B.port)
    c.ok("connected", wait(lambda: A.active_connections() and
         A.active_connections()[0]["state"] == "CONNECTED", 5))
    cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    cctx.check_hostname = False
    cctx.verify_mode = ssl.CERT_NONE

    def http_get(path: str) -> bytes:
        s = socket.create_connection(("127.0.0.1", B.port), timeout=5)
        t = cctx.wrap_socket(s, server_hostname="music-sync")
        t.sendall(("GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n" % path).encode())
        data = b""
        while True:
            ch = t.recv(4096)
            if not ch:
                break
            data += ch
        t.close()
        return data

    r = http_get("/api/device/info")
    c.ok("device info 200", r.startswith(b"HTTP/1.1 200"), r[:60])
    info = json.loads(r.split(b"\r\n\r\n", 1)[1])
    c.eq("device info payload", (info["device"]["uuid"], info["device"]["platform"]),
         (B.identity.uuid, "android"))
    r = http_get("/api/manifest")
    c.ok("manifest unpaired 401", r.startswith(b"HTTP/1.1 401") and b"UNAUTHORIZED" in r, r[:80])
    r = http_get("/api/sync/file?session=abc&token=def&path=a.mp3")
    c.ok("sync file bad token 401", r.startswith(b"HTTP/1.1 401") and b"UNAUTHORIZED" in r, r[:80])
    # explore off rejects new connections but keeps existing one alive
    B.set_explore(False)
    time.sleep(0.2)
    c.ok("existing conn survives explore off", any(cc["state"] == "CONNECTED" for cc in A.active_connections()))
    E, LE = make_node("h_e", "windows", port=0)
    E.connect("127.0.0.1", B.port)
    c.ok("new dial fails when explore off", wait(lambda: any(e.get("event") == "error" for e in LE.events), 4),
         LE.events)
    B.set_explore(True)
    time.sleep(0.2)
    LE.events.clear()
    E.connect("127.0.0.1", B.port)
    c.ok("explore back on accepts", wait(lambda: any(e.get("event") == "CONNECTED" for e in LE.events), 6), LE.events)
    # protocol version mismatch over raw WebSocket -> error + close
    key = base64.b64encode(b"0123456789abcdef").decode()
    s = socket.create_connection(("127.0.0.1", B.port), timeout=5)
    t = cctx.wrap_socket(s, server_hostname="music-sync")
    t.sendall(("GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % key).encode())
    head = ls._recv_until(t, b"\r\n\r\n")
    c.ok("raw ws upgraded", b"101" in head.split(b"\r\n")[0], head[:40])
    bad = {"protocol_version": 2, "type": "device_info", "request_id": "r1", "timestamp": 0, "data": {}}
    t.sendall(ls.ws_encode_frame(json.dumps(bad).encode()))
    ws = ls.WSStream(t)
    op, payload = ws.recv()
    msg = json.loads(payload)
    c.eq("protocol mismatch error", (op, msg.get("type"), msg.get("data", {}).get("code")),
         (ls.OP_TEXT, "error", ls.ERR_PROTOCOL))
    t.close()
    A.stop()
    B.stop()
    E.stop()


def test_manual_sync(c: Checker) -> None:
    def put(root: Path, rel: str, data: bytes) -> str:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return ls.hashlib.sha256(data).hexdigest()

    A, LA = make_node("sync_a", "windows", port=0, heartbeat_interval=0.4, idle_timeout=30)
    B, LB = make_node("sync_b", "android", port=0, heartbeat_interval=0.4, idle_timeout=30)
    c.ok("start sync without connection rejected", "未连接" in A.start_sync(), A.start_sync())
    a_name, b_name = A.identity.name, B.identity.name

    h_a1 = put(A.music_root, "Rock/a.mp3", b"a" * 4096)
    h_big = put(A.music_root, "Big/大 文件+1.mp3", os.urandom(2 * 1024 * 1024 + 137))
    h_ac = put(A.music_root, "Rock/conflict.flac", b"from-A" * 200)
    h_dup = put(A.music_root, "Dup/copy.mp3", b"same-content" * 300)
    h_same = put(A.music_root, "Same/same.mp3", b"identical" * 100)
    h_b1 = put(B.music_root, "Pop/b.wav", b"b" * 6000)
    h_bc = put(B.music_root, "Rock/conflict.flac", b"from-B" * 200)
    put(B.music_root, "Other/dup.wav", b"same-content" * 300)
    put(B.music_root, "Same/same.mp3", b"identical" * 100)
    # metadata / unrelated files must never be synced automatically or by manual sync
    (B.music_root / "notes.txt").write_text("not audio", encoding="utf-8")

    A.connect("127.0.0.1", B.port)
    c.ok("sync pair connected", wait(lambda: A.active_connections() and B.active_connections()
         and A.active_connections()[0]["state"] == "CONNECTED"
         and B.active_connections()[0]["state"] == "CONNECTED", 6), A.active_connections())
    # no automatic sync: nothing changes until the button is clicked
    time.sleep(0.5)
    c.ok("no files moved automatically", not (B.music_root / "Rock/a.mp3").exists()
         and not (A.music_root / "Pop/b.wav").exists())
    c.ok("state remains idle before click", A.sync_state()["active"] is False
         and B.sync_state()["active"] is False)
    c.ok("first sync starts", A.start_sync() == "", A.sync_state())
    c.ok("second click while active rejected", "同步" in A.start_sync() and "稍候" in A.start_sync(),
         A.sync_state())

    def done():
        sa, sb = A.sync_state(), B.sync_state()
        return (not sa["active"]) and (not sb["active"]) and sa["phase"] in ("done", "error") \
            and sb["phase"] in ("done", "error")

    c.ok("first sync completes", wait(done, 30), (A.sync_state(), B.sync_state()))
    sa, sb = A.sync_state(), B.sync_state()
    c.eq("initiator summary", (sa["phase"], sa["received"], sa["sent"], sa["skipped"], sa["failed"]),
         ("done", 0, 3, 1, 0))
    c.eq("responder summary", (sb["phase"], sb["received"], sb["sent"], sb["skipped"], sb["failed"]),
         ("done", 3, 0, 1, 0))
    c.ok("both show completion message", "同步完成" in sa["message"] and "同步完成" in sb["message"],
         (sa["message"], sb["message"]))
    # one-way A -> B: receiver files are never pulled into A
    c.ok("no pull into A", not (A.music_root / "Pop/b.wav").exists())
    # A -> B pushes (large nested unicode/space/plus name + big file)
    c.ok("pushed A files", (B.music_root / "Rock/a.mp3").read_bytes() == b"a" * 4096
         and (B.music_root / "Big/大 文件+1.mp3").exists()
         and ls.hashlib.sha256((B.music_root / "Big/大 文件+1.mp3").read_bytes()).hexdigest() == h_big)
    # conflict: neither side overwrites; a renamed copy appears on the receiver only
    b_conflict_a = B.music_root / ("Rock/conflict (from-%s).flac" % a_name)
    c.ok("conflict originals preserved", ls.hashlib.sha256((A.music_root / "Rock/conflict.flac").read_bytes()).hexdigest()
         == h_ac and ls.hashlib.sha256((B.music_root / "Rock/conflict.flac").read_bytes()).hexdigest() == h_bc)
    c.ok("conflict copy on receiver", b_conflict_a.exists()
         and ls.hashlib.sha256(b_conflict_a.read_bytes()).hexdigest() == h_ac)
    # identical content at another path is not duplicated; identical same path counted as skipped
    c.ok("duplicate content not duplicated", not (B.music_root / "Dup/copy.mp3").exists()
         and not (A.music_root / "Other/dup.wav").exists())
    c.ok("non-audio files not synced", not (A.music_root / "notes.txt").exists())
    c.ok("library dirty flag set", A.consume_library_dirty() and B.consume_library_dirty())
    c.ok("library dirty flag cleared after consume", not A.consume_library_dirty())
    # second sync is incremental: nothing transferred
    c.ok("second sync starts", A.start_sync() == "")
    c.ok("second sync completes", wait(done, 20), (A.sync_state(), B.sync_state()))
    sa2, sb2 = A.sync_state(), B.sync_state()
    c.eq("second sync no transfers", (sa2["phase"], sa2["received"], sa2["sent"], sa2["failed"]),
         ("done", 0, 0, 0))
    c.eq("second sync responder no transfers", (sb2["phase"], sb2["received"], sb2["sent"], sb2["failed"]),
         ("done", 0, 0, 0))
    c.ok("second sync skipped unchanged", sa2["skipped"] >= 4 and sb2["skipped"] >= 4, (sa2, sb2))
    c.ok("no stale temp files", not list(A.music_root.rglob(".sync-*.part"))
         and not list(B.music_root.rglob(".sync-*.part")))

    # disconnect mid-sync should not leave busy state / connections wedged
    A.disconnect_all()
    c.ok("disconnect clears sync state", wait(lambda: not A.active_connections()
         and not A.sync_state()["active"], 5), A.sync_state())
    # reconnect (already paired) and sync again works
    A.connect("127.0.0.1", B.port)
    c.ok("reconnected after sync", wait(lambda: A.active_connections() and B.active_connections()
         and A.active_connections()[0]["state"] == "CONNECTED"
         and B.active_connections()[0]["state"] == "CONNECTED", 6))
    put(A.music_root, "Extra/new.mp3", b"new-after-reconnect")
    c.ok("sync after reconnect starts", A.start_sync() == "" and wait(done, 20), A.sync_state())
    c.ok("sync after reconnect pushed", (B.music_root / "Extra/new.mp3").exists()
         and A.sync_state()["sent"] == 1 and A.sync_state()["failed"] == 0, A.sync_state())
    # path helpers / traversal protection
    c.ok("path traversal rejected", ls.safe_sync_rel("../x.mp3") is None
         and ls.safe_sync_rel("/abs.mp3") is None and ls.safe_sync_rel("a/../b.mp3") is None
         and ls.safe_sync_rel("a\\b.mp3") is None and ls.safe_sync_rel("a.txt") is None
         and ls.safe_sync_rel(".hidden/a.mp3") is None)
    try:
        ls.resolve_music_path(A.music_root, "../escape.mp3")
        escaped = True
    except ls.SyncError:
        escaped = False
    c.ok("resolve under root rejects escapes", not escaped)
    A.stop()
    B.stop()


def test_qt_ui(c: Checker) -> None:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QTimer, QEventLoop
    from PySide6.QtGui import QFont
    from app import theme

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(13)
    app.setFont(f)
    theme.set_current("light")
    theme.apply_palette(app)
    app.setStyleSheet(theme.build_qss())

    def pump(ms=80):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    node, lis = make_node("ui_a", "windows", enable_mdns=True, port=0, heartbeat_interval=0.4, idle_timeout=20)

    class Win:
        pass

    win = Win()
    from PySide6.QtWidgets import QWidget
    win_widget = QWidget()
    bridge = ls.QtSyncBridge(win_widget)
    notices: list[str] = []
    bridge.notice.connect(notices.append)
    node.listener = bridge.listener
    node.confirm_pair = bridge.confirm_pair
    dlg = ls.SyncDialog(win_widget, node)
    dlg.show()
    pump(350)
    c.ok("dialog built", dlg.isVisible() and dlg.name_label.text().startswith(node.identity.name))
    c.ok("sync button present", hasattr(dlg, "sync_btn") and dlg.sync_btn.text() == "同步")
    c.ok("sync button disabled without peer", not dlg.sync_btn.isEnabled())
    c.ok("sync state hint visible", "同步" in dlg.sync_label.text(), dlg.sync_label.text())
    c.ok("local platform shown", "Windows" in dlg.name_label.text())
    c.ok("port shown", str(node.port) in dlg.port_label.text())
    c.eq("explore button reflects node", dlg.explore_btn.isChecked(), node.explore)
    dlg.explore_btn.click()
    pump(200)
    c.eq("explore toggled off", node.explore, False)
    dlg.explore_btn.click()
    pump(200)
    c.eq("explore toggled on", node.explore, True)
    # inject discovered android + paired row scenarios
    with node.mdns._lock:
        node.mdns.devices["uuid-android-1"] = {
            "uuid": "uuid-android-1", "name": "583921", "platform": "android", "ip": "192.168.137.96",
            "port": 18080, "version": "1.0.1", "protocol": 1, "online": True,
            "last_seen": int(time.time()), "_seen": time.monotonic()}
        node.mdns.devices["uuid-win-1"] = {
            "uuid": "uuid-win-1", "name": "111222", "platform": "windows", "ip": "192.168.1.9",
            "port": 18080, "version": "1.0.1", "protocol": 1, "online": True,
            "last_seen": int(time.time()), "_seen": time.monotonic()}
    node.mdns.on_change()
    pump(600)
    c.eq("discovered android row listed", dlg.disc_box.count(), 1)
    c.ok("windows peer hidden from list", "111222" not in dlg.disc_hint.text())
    # pair confirm dialog + bridge confirmation from a worker thread
    pcd = ls.PairConfirmDialog(win_widget, {"name": "583921", "platform": "android",
                                            "ip": "192.168.137.96", "uuid": "uuid-android-1"}, "482913", True)
    pcd.show()
    pump(150)
    c.ok("pair dialog visible", pcd.isVisible())
    pcd.close()
    pump(80)
    result: dict = {}

    def worker():
        result["ok"] = bridge.confirm_pair({"name": "583921", "platform": "android",
                                            "ip": "192.168.137.96", "uuid": "uuid-android-1"}, "123456", False)

    def auto_accept():
        w = QApplication.activeModalWidget()
        if isinstance(w, ls.PairConfirmDialog):
            w._finish(True)
        else:
            QTimer.singleShot(30, auto_accept)

    QTimer.singleShot(30, auto_accept)
    th = threading.Thread(target=worker)
    th.start()
    t0 = time.time()
    while th.is_alive() and time.time() - t0 < 5:
        pump(50)
    th.join(1)
    c.eq("bridge confirm accepted", result.get("ok"), True)
    # notice bridge delivers text
    node.listener.on_notice("测试提示")
    pump(120)
    c.ok("notice forwarded through bridge", "测试提示" in notices, notices)
    dlg.close()
    pump(120)
    bridge.deleteLater()
    win_widget.deleteLater()
    node.stop()


TESTS = [
    test_identity_and_crypto,
    test_mdns_codec,
    test_pair_connect_heartbeat_idle,
    test_platform_matrix,
    test_pairing_reject_cancel_identity_change,
    test_http_explore_protocol,
    test_manual_sync,
    test_qt_ui,
]


def main() -> int:
    results = []
    for fn in TESTS:
        c = Checker(fn.__name__.replace("test_", ""))
        try:
            fn(c)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            c.ok("no exception", False, repr(exc))
        results.append(c)
        print("[%s] %s (%d checks)" % ("PASS" if c.failed == 0 else "FAIL", c.title, c.passed + c.total
                                       if hasattr(c, "total") else c.passed + c.failed), flush=True)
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
    sys.exit(main())
