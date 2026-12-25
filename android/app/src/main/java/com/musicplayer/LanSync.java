package com.musicplayer;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.math.BigInteger;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.SecureRandom;
import java.security.Signature;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.PKCS8EncodedKeySpec;
import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Date;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TimeZone;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLServerSocket;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * LAN music sync (phase 1: discovery / pairing / TLS WebSocket connection / heartbeat /
 * 5-minute business-idle timeout / platform-combination rules). Single-file, Android
 * platform APIs only (SQLite, NsdManager, JCA). Protocol mirrors windows/player/app/lan_sync.py.
 *
 * User-triggered manual music-file sync: manifest exchange over WebSocket plus token-authenticated
 * streamed HTTP GET/PUT with .part temp files, SHA-256 verification and conflict-safe names.
 * Nothing is synced automatically; sync starts only when the user taps the sync button.
 * HTTP /api/sync/file uses the same TLS port and requires a signed-in paired WebSocket peer.
 */
public class LanSync {
    private static final String TAG = "MusicSync";

    public static final int PROTOCOL_VERSION = 1;
    public static final String APP_VERSION = "1.0.1";
    public static final String SERVICE_TYPE = "_music-sync._tcp";
    public static final int DEFAULT_PORT = 18080;
    public static final long HEARTBEAT_MS = 30000L;
    public static final long IDLE_TIMEOUT_MS = 300000L;
    public static final long REQUEST_TIMEOUT_MS = 8000L;
    public static final long PAIR_TIMEOUT_MS = 90000L;
    public static final int MAX_MANIFEST_ENTRIES = 5000;
    public static final long SYNC_ACCEPT_TIMEOUT_MS = 120000L;
    public static final long SYNC_IO_TIMEOUT_MS = 120000L;
    public static final long SYNC_MAX_FILE_BYTES = 4L * 1024L * 1024L * 1024L;

    public static final String PLATFORM_ANDROID = "android";
    public static final String PLATFORM_WINDOWS = "windows";

    public static final String OK = "OK";
    public static final String ERR_UNSUPPORTED_PLATFORM = "UNSUPPORTED_PEER_PLATFORM";
    public static final String ERR_PROTOCOL = "PROTOCOL_VERSION_UNSUPPORTED";
    public static final String ERR_IDENTITY = "IDENTITY_MISMATCH";
    public static final String ERR_UNAUTHORIZED = "UNAUTHORIZED";
    public static final String ERR_USER_REJECTED = "USER_REJECTED";
    public static final String ERR_IDLE_TIMEOUT = "IDLE_TIMEOUT";
    public static final String ERR_HEARTBEAT_TIMEOUT = "HEARTBEAT_TIMEOUT";
    public static final String ERR_PAIR_MISMATCH = "PAIR_CODE_MISMATCH";
    public static final String ERR_TIMEOUT = "TIMEOUT";
    public static final String ERR_UNKNOWN_MESSAGE = "UNKNOWN_MESSAGE";
    public static final String ERR_INVALID_MESSAGE = "INVALID_MESSAGE";
    public static final String ERR_NOT_IMPLEMENTED = "NOT_IMPLEMENTED";
    public static final String ERR_SYNC_FAILED = "SYNC_FAILED";
    public static final String ERR_FILE_CHANGED = "FILE_CHANGED";
    public static final String ERR_SYNC_CANCELLED = "SYNC_CANCELLED";
    public static final String ERR_BUSY = "BUSY";
    public static final String ERR_SINGLE_CONNECTION = "SINGLE_CONNECTION_ONLY";
    public static final String ERR_CONNECTION_FAILED = "CONNECTION_FAILED";
    public static final String ERR_USER_DISCONNECTED = "USER_DISCONNECTED";
    public static final String ERR_CONNECTION_CLOSED = "CONNECTION_CLOSED";
    public static final String ERR_INTERNAL = "INTERNAL_ERROR";

    public static final String CONN_DISCONNECTED = "DISCONNECTED";
    public static final String CONN_CONNECTING = "CONNECTING";
    public static final String CONN_AUTHENTICATING = "AUTHENTICATING";
    public static final String CONN_CONNECTED = "CONNECTED";
    public static final String CONN_CLOSING = "CLOSING";

    // ------------------------------------------------------------------ model

    public static final class DeviceInfo {
        public String uuid = "";
        public String name = "";
        public String platform = "";
        public String host = "";
        public int port;
        public boolean online;
        public long lastSeen;
        public String serviceName = "";
    }

    public static final class DeviceRow {
        public String id = "";
        public String name = "";
        public String platform = "";
        public String lastIp = "";
        public int lastPort;
        public boolean paired;
        public String fingerprint = "";
        public long lastSeen;
        public boolean online;
        public String currentIp = "";
        public int currentPort;
    }

    public static final class SyncException extends Exception {
        public final String code;

        public SyncException(String code, String message) {
            super(message == null || message.isEmpty() ? code : message);
            this.code = code;
        }
    }

    public static final class Resp {
        public final String type;
        public final JSONObject data;

        public Resp(String type, JSONObject data) {
            this.type = type;
            this.data = data == null ? new JSONObject() : data;
        }
    }

    private static final class SyncFile {
        final String path;
        final long size;
        final long mtime;
        final String sha256;

        SyncFile(String path, long size, long mtime, String sha256) {
            this.path = path;
            this.size = size;
            this.mtime = mtime;
            this.sha256 = sha256;
        }
    }

    private static final class SyncJob {
        final SyncFile src;
        final String target;
        final boolean pull;

        SyncJob(SyncFile src, String target, boolean pull) {
            this.src = src;
            this.target = target;
            this.pull = pull;
        }
    }

    private static final class SyncIn {
        final String sessionId;
        final PeerConnection conn;
        volatile String token = "";
        volatile Map<String, SyncFile> ownByPath = new LinkedHashMap<>();
        volatile boolean active = true;

        SyncIn(String sessionId, PeerConnection conn) {
            this.sessionId = sessionId;
            this.conn = conn;
        }
    }

    private static final class SyncOut {
        final String sessionId;
        final PeerConnection conn;
        final CountDownLatch accepted = new CountDownLatch(1);
        volatile String token = "";
        volatile List<SyncFile> peerManifest;
        volatile String rejectCode;
        volatile String rejectMsg = "";
        volatile boolean aborted;
        volatile String abortMsg = "";

        SyncOut(String sessionId, PeerConnection conn) {
            this.sessionId = sessionId;
            this.conn = conn;
        }
    }

    private static final class HttpRespInfo {
        final int status;
        final Map<String, String> headers;

        HttpRespInfo(int status, Map<String, String> headers) {
            this.status = status;
            this.headers = headers;
        }
    }

    /** Pending user confirmation for pairing (either side). */
    public static final class PairPrompt {
        public final String connId;
        public final String peerName;
        public final String peerPlatform;
        public final String peerIp;
        public final String peerUuid;
        public final String code;
        public final boolean changed;
        public final boolean incoming;
        private final CountDownLatch latch = new CountDownLatch(1);
        private volatile boolean accepted;

        PairPrompt(String connId, String peerName, String peerPlatform, String peerIp, String peerUuid,
                   String code, boolean changed, boolean incoming) {
            this.connId = connId;
            this.peerName = peerName;
            this.peerPlatform = peerPlatform;
            this.peerIp = peerIp;
            this.peerUuid = peerUuid;
            this.code = code;
            this.changed = changed;
            this.incoming = incoming;
        }

        public void respond(boolean ok) {
            accepted = ok;
            latch.countDown();
        }

        boolean await(long ms) {
            try {
                return latch.await(ms, TimeUnit.MILLISECONDS) && accepted;
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
    }

    public interface Listener {
        /** Devices / connections changed; refresh UI. Called on the main thread. */
        default void onSyncChanged() {
        }

        /** Human-readable status / error notice. Called on the main thread. */
        default void onSyncNotice(String text) {
        }

        /** Show the pairing confirmation dialog and call prompt.respond(...). Main thread. */
        default void onPairRequest(PairPrompt prompt) {
            prompt.respond(false);
        }
    }

    // ------------------------------------------------------------------ helpers

    public static String noticeFor(String code, String message) {
        String base;
        switch (code == null ? "" : code) {
            case ERR_UNSUPPORTED_PLATFORM:
                base = "不支持 Windows ↔ Windows 连接（只支持 Windows ↔ Android、Android ↔ Android）";
                return base + "（" + code + "）";
            case ERR_PROTOCOL: base = "协议版本不兼容"; break;
            case ERR_IDENTITY: base = "对端身份校验失败"; break;
            case ERR_USER_REJECTED: base = "对方拒绝了配对"; break;
            case ERR_IDLE_TIMEOUT: base = "连接空闲 5 分钟，已自动断开"; break;
            case ERR_HEARTBEAT_TIMEOUT: base = "心跳超时，连接已断开"; break;
            case ERR_PAIR_MISMATCH: base = "配对确认码不一致"; break;
            case ERR_TIMEOUT: base = "请求超时"; break;
            case ERR_UNKNOWN_MESSAGE: base = "收到未知消息类型"; break;
            case ERR_INVALID_MESSAGE: base = "收到无效消息"; break;
            case ERR_NOT_IMPLEMENTED: base = "该功能未实现"; break;
            case ERR_SYNC_FAILED: base = "同步失败"; break;
            case ERR_FILE_CHANGED: base = "文件在同步期间发生变化"; break;
            case ERR_SYNC_CANCELLED: base = "同步已取消"; break;
            case ERR_BUSY: base = "正在同步中，请等待当前同步完成"; break;
            case ERR_SINGLE_CONNECTION: base = "一次只允许连接一个设备，请先断开当前连接"; break;
            case ERR_CONNECTION_FAILED: base = "无法连接到设备"; break;
            case ERR_USER_DISCONNECTED: base = "已断开连接"; break;
            case ERR_CONNECTION_CLOSED: base = "连接已关闭"; break;
            default: base = code == null || code.isEmpty() ? "内部错误" : code; break;
        }
        if (message != null && !message.isEmpty()) return base + "：" + message + "（" + code + "）";
        return base + "（" + code + "）";
    }

    public static boolean pairSupported(String local, String peer) {
        if (!PLATFORM_ANDROID.equals(local) && !PLATFORM_WINDOWS.equals(local)) return false;
        if (!PLATFORM_ANDROID.equals(peer) && !PLATFORM_WINDOWS.equals(peer)) return false;
        return !(PLATFORM_WINDOWS.equals(local) && PLATFORM_WINDOWS.equals(peer));
    }

    public static String platformLabel(String p) {
        if (PLATFORM_ANDROID.equals(p)) return "Android";
        if (PLATFORM_WINDOWS.equals(p)) return "Windows";
        return p == null || p.isEmpty() ? "未知" : p;
    }

    static String hex(byte[] data) {
        StringBuilder sb = new StringBuilder(data.length * 2);
        for (byte b : data) sb.append(String.format(Locale.US, "%02x", b & 0xff));
        return sb.toString();
    }

    static byte[] sha256(byte[] data) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(data);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    static String b64e(byte[] data) {
        return Base64.encodeToString(data, Base64.NO_WRAP);
    }

    static byte[] b64d(String s) {
        return Base64.decode(s, Base64.NO_WRAP);
    }

    static JSONObject json(Object... kv) {
        JSONObject o = new JSONObject();
        try {
            for (int i = 0; i + 1 < kv.length; i += 2) o.put(String.valueOf(kv[i]), kv[i + 1]);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
        return o;
    }

    static String randomHex(int bytes) {
        byte[] b = new byte[bytes];
        new SecureRandom().nextBytes(b);
        return hex(b);
    }

    // ------------------------------------------------------------------ DER / X.509

    private static byte[] derLen(int n) {
        if (n < 0x80) return new byte[]{(byte) n};
        int bytes = (32 - Integer.numberOfLeadingZeros(n) + 7) / 8;
        byte[] out = new byte[1 + bytes];
        out[0] = (byte) (0x80 | bytes);
        for (int i = 0; i < bytes; i++) out[1 + i] = (byte) (n >>> (8 * (bytes - 1 - i)));
        return out;
    }

    private static byte[] tlv(int tag, byte[]... parts) {
        int len = 0;
        for (byte[] p : parts) len += p.length;
        ByteArrayOutputStream out = new ByteArrayOutputStream(len + 6);
        out.write(tag);
        byte[] l = derLen(len);
        out.write(l, 0, l.length);
        for (byte[] p : parts) out.write(p, 0, p.length);
        return out.toByteArray();
    }

    private static byte[] derInt(BigInteger v) {
        return tlv(0x02, v.toByteArray());
    }

    private static byte[] derOid(String oid) {
        String[] parts = oid.split("\\.");
        ByteArrayOutputStream body = new ByteArrayOutputStream();
        body.write(40 * Integer.parseInt(parts[0]) + Integer.parseInt(parts[1]));
        for (int i = 2; i < parts.length; i++) {
            int v = Integer.parseInt(parts[i]);
            byte[] tmp = new byte[6];
            int n = 0;
            tmp[n++] = (byte) (v & 0x7f);
            v >>>= 7;
            while (v > 0) {
                tmp[n++] = (byte) (0x80 | (v & 0x7f));
                v >>>= 7;
            }
            for (int j = n - 1; j >= 0; j--) body.write(tmp[j]);
        }
        return tlv(0x06, body.toByteArray());
    }

    private static byte[] derAlg(String oid) {
        return tlv(0x30, derOid(oid), tlv(0x05));
    }

    private static byte[] derUtf8(String s) {
        return tlv(0x0c, s.getBytes(StandardCharsets.UTF_8));
    }

    private static byte[] derUtc(long epochSec) {
        SimpleDateFormat f = new SimpleDateFormat("yyMMddHHmmss'Z'", Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("UTC"));
        return tlv(0x17, f.format(new Date(epochSec * 1000L)).getBytes(StandardCharsets.US_ASCII));
    }

    private static byte[] derBits(byte[] data) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        out.write(0);
        out.write(data, 0, data.length);
        return tlv(0x03, out.toByteArray());
    }

    private static byte[] derName(String cn) {
        return tlv(0x30, tlv(0x31, tlv(0x30, derOid("2.5.4.3"), derUtf8(cn))));
    }

    private static byte[] buildSelfSignedCert(KeyPair kp, String cn) throws Exception {
        RSAPublicKey pub = (RSAPublicKey) kp.getPublic();
        byte[] spki = tlv(0x30, derAlg("1.2.840.113549.1.1.1"),
                derBits(tlv(0x30, derInt(pub.getModulus()), derInt(pub.getPublicExponent()))));
        long now = System.currentTimeMillis() / 1000L;
        BigInteger serial = new BigInteger(63, new SecureRandom()).setBit(0);
        byte[] tbs = tlv(0x30,
                tlv(0xA0, derInt(BigInteger.valueOf(2))),
                derInt(serial),
                derAlg("1.2.840.113549.1.1.11"),
                derName(cn),
                tlv(0x30, derUtc(now - 300), derUtc(now + 3650L * 86400L)),
                derName(cn),
                spki);
        Signature sig = Signature.getInstance("SHA256withRSA");
        sig.initSign(kp.getPrivate());
        sig.update(tbs);
        return tlv(0x30, tbs, derAlg("1.2.840.113549.1.1.11"), derBits(sig.sign()));
    }

    // ------------------------------------------------------------------ identity

    private static final class Identity {
        String uuid;
        String name;
        PrivateKey privateKey;
        X509Certificate cert;
        byte[] certDer;
        String fingerprint;
    }

    private Identity loadOrCreateIdentity() throws Exception {
        String uuid = kvGet("device_uuid");
        String name = kvGet("device_name");
        String keyB64 = kvGet("key_pkcs8");
        String certB64 = kvGet("cert_der");
        if (uuid != null && !uuid.isEmpty() && name != null && !name.isEmpty()
                && keyB64 != null && certB64 != null) {
            try {
                return buildIdentity(uuid, name, b64d(keyB64), b64d(certB64));
            } catch (Exception e) {
                Log.w(TAG, "stored identity unreadable, regenerating", e);
            }
        }
        KeyPairGenerator gen = KeyPairGenerator.getInstance("RSA");
        gen.initialize(2048, new SecureRandom());
        KeyPair kp = gen.generateKeyPair();
        uuid = UUID.randomUUID().toString();
        name = String.format(Locale.US, "%06d", 100000 + new SecureRandom().nextInt(900000));
        byte[] certDer = buildSelfSignedCert(kp, "music-sync:" + uuid);
        Identity id = buildIdentity(uuid, name, kp.getPrivate().getEncoded(), certDer);
        kvSet("device_uuid", uuid);
        kvSet("device_name", name);
        kvSet("key_pkcs8", b64e(kp.getPrivate().getEncoded()));
        kvSet("cert_der", b64e(certDer));
        return id;
    }

    private static Identity buildIdentity(String uuid, String name, byte[] pkcs8, byte[] certDer)
            throws Exception {
        KeyFactory kf = KeyFactory.getInstance("RSA");
        PrivateKey priv = kf.generatePrivate(new PKCS8EncodedKeySpec(pkcs8));
        CertificateFactory cf = CertificateFactory.getInstance("X.509");
        X509Certificate cert = (X509Certificate) cf.generateCertificate(new ByteArrayInputStream(certDer));
        Identity id = new Identity();
        id.uuid = uuid;
        id.name = name;
        id.privateKey = priv;
        id.cert = cert;
        id.certDer = certDer;
        id.fingerprint = hex(sha256(certDer));
        return id;
    }

    private byte[] sign(byte[] data) throws Exception {
        Signature sig = Signature.getInstance("SHA256withRSA");
        sig.initSign(identity.privateKey);
        sig.update(data);
        return sig.sign();
    }

    // ------------------------------------------------------------------ singleton & state

    private static LanSync sInstance;

    public static synchronized LanSync get(Context ctx) {
        if (sInstance == null) sInstance = new LanSync(ctx.getApplicationContext());
        return sInstance;
    }

    public static synchronized LanSync peek() {
        return sInstance;
    }

    private final Context appCtx;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Object dbLock = new Object();
    private SQLiteDatabase db;
    private Identity identity;
    private volatile Listener listener;

    private volatile long heartbeatMs = HEARTBEAT_MS;
    private volatile long idleTimeoutMs = IDLE_TIMEOUT_MS;
    private volatile long requestTimeoutMs = REQUEST_TIMEOUT_MS;
    private volatile long pairTimeoutMs = PAIR_TIMEOUT_MS;

    private SSLContext sslServerCtx;
    private SSLContext sslClientCtx;
    private volatile int port = DEFAULT_PORT;
    private volatile boolean started;
    private volatile boolean explore = true;
    private volatile boolean stopping;
    private SSLServerSocket serverSocket;
    private Thread acceptThread;
    private final ExecutorService pool = Executors.newCachedThreadPool();
    private final ConcurrentHashMap<String, PeerConnection> connections = new ConcurrentHashMap<>();
    private final Map<String, DeviceInfo> discovered = new LinkedHashMap<>();
    private final Object discLock = new Object();
    private String lastErrorCode = "";
    private String lastErrorMsg = "";

    // NsdManager discovery
    private NsdManager nsdManager;
    private NsdManager.RegistrationListener regListener;
    private NsdManager.DiscoveryListener discListener;
    private static volatile boolean libraryDirty;

    private final Object syncLock = new Object();
    private SyncOut outSync;
    private SyncIn inSync;
    private volatile JSONObject syncUi = buildSyncUi(false, "", "idle", "", "",
            0, 0, "", 0, 0, 0, 0, null, "点击「同步」后将本机音乐发送到已连接 Android 设备");
    private final ArrayDeque<NsdServiceInfo> resolveQueue = new ArrayDeque<>();
    private boolean resolving;
    private NsdManager.ResolveListener resolveListener;

    private LanSync(Context ctx) {
        this.appCtx = ctx;
        try {
            db = appCtx.openOrCreateDatabase("sync.db", Context.MODE_PRIVATE, null);
            createSchema();
            String ex = kvGet("explore");
            explore = ex == null || "1".equals(ex);
            identity = loadOrCreateIdentity();
        } catch (Exception e) {
            Log.e(TAG, "init failed", e);
            throw new RuntimeException("局域网同步初始化失败", e);
        }
    }

    public void setListener(Listener l) {
        this.listener = l;
    }

    // For tests / diagnostics.
    public void setTimings(long heartbeatMs, long idleTimeoutMs) {
        this.heartbeatMs = heartbeatMs;
        this.idleTimeoutMs = idleTimeoutMs;
    }

    public String localName() {
        return identity.name;
    }

    public String localUuid() {
        return identity.uuid;
    }

    public String localFingerprint() {
        return identity.fingerprint;
    }

    public int port() {
        return port;
    }

    public boolean isStarted() {
        return started;
    }

    public boolean isExplore() {
        return explore;
    }

    public String lastErrorText() {
        String c = lastErrorCode;
        return c == null || c.isEmpty() ? "" : noticeFor(c, lastErrorMsg);
    }

    // ------------------------------------------------------------------ schema / kv / devices

    private void createSchema() {
        synchronized (dbLock) {
            db.execSQL("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)");
            db.execSQL("CREATE TABLE IF NOT EXISTS devices ("
                    + "id TEXT PRIMARY KEY, name TEXT, platform TEXT, last_ip TEXT, last_port INTEGER, "
                    + "paired INTEGER DEFAULT 0, identity_fingerprint TEXT, last_seen INTEGER DEFAULT 0, "
                    + "created_at INTEGER, updated_at INTEGER)");
            db.execSQL("CREATE TABLE IF NOT EXISTS libraries (id TEXT PRIMARY KEY, name TEXT, "
                    + "created_at INTEGER, updated_at INTEGER)");
            db.execSQL("CREATE TABLE IF NOT EXISTS library_roots (id TEXT PRIMARY KEY, library_id TEXT, "
                    + "platform TEXT, root_uri TEXT, display_name TEXT, permission_state TEXT, created_at INTEGER)");
            db.execSQL("CREATE TABLE IF NOT EXISTS music_contents (sha256 TEXT PRIMARY KEY, size INTEGER, "
                    + "verified_at INTEGER)");
            db.execSQL("CREATE TABLE IF NOT EXISTS music_entries (id TEXT PRIMARY KEY, library_id TEXT, "
                    + "content_sha256 TEXT, relative_path TEXT, size INTEGER, modified_time INTEGER, "
                    + "source_uri TEXT, scan_state TEXT, scanned_at INTEGER)");
            db.execSQL("CREATE TABLE IF NOT EXISTS sync_sessions (id TEXT PRIMARY KEY, device_id TEXT, "
                    + "library_id TEXT, status TEXT, plan_id TEXT, total_files INTEGER DEFAULT 0, "
                    + "completed_files INTEGER DEFAULT 0, total_bytes INTEGER DEFAULT 0, "
                    + "transferred_bytes INTEGER DEFAULT 0, created_at INTEGER, updated_at INTEGER)");
            db.execSQL("CREATE TABLE IF NOT EXISTS sync_session_files (id TEXT PRIMARY KEY, session_id TEXT, "
                    + "content_sha256 TEXT, direction TEXT, source_path TEXT, target_path TEXT, size INTEGER, "
                    + "transferred_bytes INTEGER DEFAULT 0, status TEXT, error_code TEXT, updated_at INTEGER)");
            db.execSQL("CREATE INDEX IF NOT EXISTS idx_entries_lib_path ON music_entries(library_id, relative_path)");
            db.execSQL("CREATE INDEX IF NOT EXISTS idx_entries_sha ON music_entries(content_sha256)");
            db.execSQL("CREATE INDEX IF NOT EXISTS idx_session_files_session ON sync_session_files(session_id)");
        }
    }

    private String kvGet(String key) {
        synchronized (dbLock) {
            Cursor c = db.rawQuery("SELECT v FROM kv WHERE k=?", new String[]{key});
            try {
                return c.moveToFirst() ? c.getString(0) : null;
            } finally {
                c.close();
            }
        }
    }

    private void kvSet(String key, String value) {
        synchronized (dbLock) {
            db.execSQL("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)", new Object[]{key, value});
        }
    }

    private DeviceRow rowFromCursor(Cursor c) {
        DeviceRow r = new DeviceRow();
        r.id = c.getString(c.getColumnIndexOrThrow("id"));
        r.name = c.getString(c.getColumnIndexOrThrow("name"));
        r.platform = c.getString(c.getColumnIndexOrThrow("platform"));
        r.lastIp = c.getString(c.getColumnIndexOrThrow("last_ip"));
        r.lastPort = c.getInt(c.getColumnIndexOrThrow("last_port"));
        r.paired = c.getInt(c.getColumnIndexOrThrow("paired")) != 0;
        r.fingerprint = c.getString(c.getColumnIndexOrThrow("identity_fingerprint"));
        r.lastSeen = c.getLong(c.getColumnIndexOrThrow("last_seen"));
        if (r.lastIp == null) r.lastIp = "";
        if (r.fingerprint == null) r.fingerprint = "";
        if (r.name == null) r.name = "";
        if (r.platform == null) r.platform = "";
        return r;
    }

    public DeviceRow dbDeviceGet(String uuid) {
        synchronized (dbLock) {
            Cursor c = db.rawQuery("SELECT * FROM devices WHERE id=?", new String[]{uuid});
            try {
                return c.moveToFirst() ? rowFromCursor(c) : null;
            } finally {
                c.close();
            }
        }
    }

    void dbTouch(String uuid, String ip, int p) {
        long now = System.currentTimeMillis() / 1000L;
        synchronized (dbLock) {
            db.execSQL("UPDATE devices SET last_ip=?,last_port=?,last_seen=?,updated_at=? WHERE id=?",
                    new Object[]{ip == null ? "" : ip, p, now, now, uuid});
        }
    }

    void dbPair(JSONObject peer, String ip, int p, String fingerprint) {
        long now = System.currentTimeMillis() / 1000L;
        String uuid = peer.optString("uuid");
        String name = peer.optString("name");
        String platform = peer.optString("platform");
        synchronized (dbLock) {
            DeviceRow old = dbDeviceGet(uuid);
            if (old == null) {
                db.execSQL("INSERT INTO devices(id,name,platform,last_ip,last_port,paired,"
                                + "identity_fingerprint,last_seen,created_at,updated_at) VALUES(?,?,?,?,?,1,?,?,?,?)",
                        new Object[]{uuid, name, platform, ip == null ? "" : ip, p, fingerprint, now, now, now});
            } else {
                db.execSQL("UPDATE devices SET name=?,platform=?,last_ip=?,last_port=?,paired=1,"
                                + "identity_fingerprint=?,last_seen=?,updated_at=? WHERE id=?",
                        new Object[]{name, platform, ip == null ? "" : ip, p, fingerprint, now, now, uuid});
            }
        }
    }

    public void removePairing(String uuid) {
        synchronized (dbLock) {
            db.execSQL("DELETE FROM devices WHERE id=?", new Object[]{uuid});
        }
        notifyChanged();
    }

    public List<DeviceRow> pairedDevices() {
        List<DeviceRow> out = new ArrayList<>();
        synchronized (dbLock) {
            Cursor c = db.rawQuery("SELECT * FROM devices WHERE paired=1 ORDER BY last_seen DESC", null);
            try {
                while (c.moveToNext()) out.add(rowFromCursor(c));
            } finally {
                c.close();
            }
        }
        synchronized (discLock) {
            for (DeviceRow r : out) {
                DeviceInfo d = discovered.get(r.id);
                r.online = d != null && d.online;
                r.currentIp = d != null && d.host != null && !d.host.isEmpty() ? d.host : r.lastIp;
                r.currentPort = d != null && d.port > 0 ? d.port : r.lastPort;
            }
        }
        return out;
    }

    // ------------------------------------------------------------------ TLS setup

    private void initSsl() throws Exception {
        if (sslServerCtx != null) return;
        KeyStore ks = KeyStore.getInstance("PKCS12");
        ks.load(null, null);
        char[] pw = "music-sync".toCharArray();
        ks.setKeyEntry("id", identity.privateKey, pw, new Certificate[]{identity.cert});
        KeyManagerFactory kmf = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        kmf.init(ks, pw);
        SSLContext sctx = SSLContext.getInstance("TLS");
        sctx.init(kmf.getKeyManagers(), null, new SecureRandom());
        SSLContext cctx = SSLContext.getInstance("TLS");
        cctx.init(null, new TrustManager[]{new X509TrustManager() {
            @Override
            public void checkClientTrusted(X509Certificate[] chain, String authType) {
            }

            @Override
            public void checkServerTrusted(X509Certificate[] chain, String authType) {
            }

            @Override
            public X509Certificate[] getAcceptedIssuers() {
                return new X509Certificate[0];
            }
        }}, new SecureRandom());
        sslServerCtx = sctx;
        sslClientCtx = cctx;
    }

    // ------------------------------------------------------------------ lifecycle

    /** Start the TCP service + mDNS discovery (idempotent). Call from the UI thread. */
    public synchronized void start() {
        if (started) return;
        try {
            initSsl();
            SSLServerSocket srv = null;
            int chosen = DEFAULT_PORT;
            for (int i = 0; i < 5; i++) {
                try {
                    SSLServerSocket s = (SSLServerSocket) sslServerCtx.getServerSocketFactory().createServerSocket();
                    s.setReuseAddress(true);
                    s.bind(new InetSocketAddress("0.0.0.0", DEFAULT_PORT + i), 16);
                    srv = s;
                    chosen = DEFAULT_PORT + i;
                    break;
                } catch (IOException e) {
                    Log.w(TAG, "port " + (DEFAULT_PORT + i) + " unavailable: " + e.getMessage());
                }
            }
            if (srv == null) throw new IOException("没有可用的监听端口（18080-18084）");
            serverSocket = srv;
            port = chosen;
            stopping = false;
            started = true;
            final SSLServerSocket server = srv;
            acceptThread = new Thread(() -> acceptLoop(server), "lan-sync-accept");
            acceptThread.start();
            if (explore) startNsd();
            notifyChanged();
        } catch (Exception e) {
            Log.e(TAG, "start failed", e);
            throw new RuntimeException("局域网同步启动失败：" + e.getMessage(), e);
        }
    }

    public synchronized void stop() {
        if (!started) return;
        stopping = true;
        started = false;
        stopNsd();
        try {
            if (serverSocket != null) serverSocket.close();
        } catch (Exception ignored) {
        }
        serverSocket = null;
        for (PeerConnection c : new ArrayList<>(connections.values())) {
            c.close(ERR_USER_DISCONNECTED, "节点已停止", true);
        }
        connections.clear();
    }

    /** Exploration switch: broadcast/scan + accept new connections; existing conns stay. */
    public void setExplore(boolean on) {
        if (explore == on) return;
        explore = on;
        kvSet("explore", on ? "1" : "0");
        if (on) {
            if (started) startNsd();
        } else {
            stopNsd();
            synchronized (discLock) {
                discovered.clear();
            }
        }
        notifyChanged();
    }

    private void notifyChanged() {
        final Listener l = listener;
        if (l == null) return;
        mainHandler.post(l::onSyncChanged);
    }

    private void notifyNotice(String text) {
        final Listener l = listener;
        if (l == null) return;
        mainHandler.post(() -> l.onSyncNotice(text));
    }

    // ------------------------------------------------------------------ accept / HTTP / WS server

    private void acceptLoop(SSLServerSocket server) {
        while (!stopping) {
            Socket s;
            try {
                s = server.accept();
            } catch (IOException e) {
                if (stopping) return;
                continue;
            }
            pool.execute(() -> serveSocket(s));
        }
    }

    private void serveSocket(Socket raw) {
        SSLSocket sock = (SSLSocket) raw;
        try {
            sock.setSoTimeout(8000);
            sock.startHandshake();
            InputStream in = sock.getInputStream();
            OutputStream out = sock.getOutputStream();
            String head = readHttpHead(in);
            String[] lines = head.split("\r\n");
            String[] first = lines[0].split(" ");
            if (first.length < 2) {
                closeQuietly(sock);
                return;
            }
            String method = first[0];
            String rawPath = first[1];
            String path = rawPath;
            String query = "";
            int q = rawPath.indexOf('?');
            if (q >= 0) {
                path = rawPath.substring(0, q);
                query = rawPath.substring(q + 1);
            }
            Map<String, String> headers = new LinkedHashMap<>();
            for (int i = 1; i < lines.length; i++) {
                int c = lines[i].indexOf(':');
                if (c > 0) headers.put(lines[i].substring(0, c).trim().toLowerCase(Locale.US),
                        lines[i].substring(c + 1).trim());
            }
            if ("/ws".equals(path) && "websocket".equalsIgnoreCase(headers.getOrDefault("upgrade", ""))) {
                if (!explore || hasConnection()) {
                    closeQuietly(sock);
                    return;
                }
                String key = headers.getOrDefault("sec-websocket-key", "");
                if (key.isEmpty()) {
                    closeQuietly(sock);
                    return;
                }
                String accept = b64e(sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")
                        .getBytes(StandardCharsets.US_ASCII)));
                String resp = "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                        + "Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + "\r\n\r\n";
                out.write(resp.getBytes(StandardCharsets.US_ASCII));
                out.flush();
                sock.setSoTimeout(0);
                String ip = sock.getInetAddress() != null ? sock.getInetAddress().getHostAddress() : "";
                PeerConnection conn = new PeerConnection(sock, false, ip, 0, null);
                registerConnection(conn);
                conn.start();
                return;
            }
            if (!explore && !"/api/sync/file".equals(path)) {
                // Exploration off: only token-authenticated sync transfers stay reachable.
                closeQuietly(sock);
                return;
            }
            handleHttp(sock, in, out, method, path, query, headers);
        } catch (Exception e) {
            closeQuietly(sock);
        }
    }

    private void handleHttp(SSLSocket sock, InputStream in, OutputStream out, String method,
                            String path, String query, Map<String, String> headers) {
        try {
            if ("/api/device/info".equals(path)) {
                writeHttp(out, 200, "OK", json("protocol_version", PROTOCOL_VERSION, "device", localInfo()));
            } else if ("/api/sync/file".equals(path)) {
                handleSyncHttp(sock, in, out, method, query, headers);
            } else {
                // Other business endpoints stay closed: only paired, token-authenticated
                // sync transfers are exposed in this version.
                writeHttp(out, 401, "Unauthorized",
                        json("error", ERR_UNAUTHORIZED, "message", "device is not paired"));
            }
        } catch (Exception ignored) {
        } finally {
            closeQuietly(sock);
        }
    }

    private static void writeHttp(OutputStream out, int status, String reason, JSONObject body) throws IOException {
        byte[] b = body.toString().getBytes(StandardCharsets.UTF_8);
        String head = "HTTP/1.1 " + status + " " + reason + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + b.length + "\r\nConnection: close\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.US_ASCII));
        out.write(b);
        out.flush();
    }

    static byte[] sha1(byte[] data) {
        try {
            return MessageDigest.getInstance("SHA-1").digest(data);
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    static String readHttpHead(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        int state = 0;
        while (buf.size() < 16384) {
            int b = in.read();
            if (b < 0) throw new EOFException("http head: eof");
            buf.write(b);
            // detect CRLFCRLF
            switch (state) {
                case 0: state = b == '\r' ? 1 : 0; break;
                case 1: state = b == '\n' ? 2 : (b == '\r' ? 1 : 0); break;
                case 2: state = b == '\r' ? 3 : 0; break;
                case 3: state = b == '\n' ? 4 : 0; break;
                default: break;
            }
            if (state == 4) break;
        }
        if (state != 4) throw new IOException("http head too large");
        return buf.toString("ISO-8859-1");
    }

    // ------------------------------------------------------------------ outbound dial

    public JSONObject localInfo() {
        return json("uuid", identity.uuid, "name", identity.name, "platform", PLATFORM_ANDROID,
                "version", APP_VERSION, "protocol", PROTOCOL_VERSION, "port", port,
                "cert", b64e(identity.certDer));
    }

    /** Whether any peer connection is active or being established (single connection at a time). */
    public boolean hasConnection() {
        for (PeerConnection c : connections.values()) {
            if (!CONN_DISCONNECTED.equals(c.state)) return true;
        }
        return false;
    }

    /** Connect to a peer asynchronously; results arrive through Listener callbacks. */
    public void connect(final String host, final int destPort) {
        if (hasConnection()) {
            lastErrorCode = ERR_SINGLE_CONNECTION;
            lastErrorMsg = "";
            notifyChanged();
            notifyNotice(noticeFor(ERR_SINGLE_CONNECTION, ""));
            return;
        }
        if (!started) start();
        Thread t = new Thread(() -> dial(host, destPort), "lan-sync-dial");
        t.start();
    }

    private void dial(String host, int destPort) {
        SSLSocket sock = null;
        try {
            initSsl();
            sock = (SSLSocket) sslClientCtx.getSocketFactory().createSocket();
            sock.connect(new InetSocketAddress(host, destPort), 6000);
            sock.setSoTimeout(8000);
            sock.startHandshake();
            String peerFp = null;
            try {
                Certificate[] chain = sock.getSession().getPeerCertificates();
                if (chain != null && chain.length > 0) peerFp = hex(sha256(chain[0].getEncoded()));
            } catch (Exception ignored) {
            }
            byte[] keyBytes = new byte[16];
            new SecureRandom().nextBytes(keyBytes);
            String key = b64e(keyBytes);
            String req = "GET /ws HTTP/1.1\r\nHost: " + host + ":" + destPort + "\r\n"
                    + "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                    + "Sec-WebSocket-Key: " + key + "\r\nSec-WebSocket-Version: 13\r\n\r\n";
            OutputStream out = sock.getOutputStream();
            out.write(req.getBytes(StandardCharsets.US_ASCII));
            out.flush();
            String head = readHttpHead(sock.getInputStream());
            String[] lines = head.split("\r\n");
            if (lines[0].split(" ").length < 2 || !"101".equals(lines[0].split(" ")[1])) {
                throw new IOException("websocket upgrade rejected: " + lines[0]);
            }
            String acceptHdr = "";
            for (int i = 1; i < lines.length; i++) {
                int c = lines[i].indexOf(':');
                if (c > 0 && "sec-websocket-accept".equalsIgnoreCase(lines[i].substring(0, c).trim())) {
                    acceptHdr = lines[i].substring(c + 1).trim();
                }
            }
            String expect = b64e(sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")
                    .getBytes(StandardCharsets.US_ASCII)));
            if (!expect.equals(acceptHdr)) throw new IOException("bad websocket accept");
            sock.setSoTimeout(0);
            if (hasConnection()) {
                throw new SyncException(ERR_SINGLE_CONNECTION, noticeFor(ERR_SINGLE_CONNECTION, ""));
            }
            PeerConnection conn = new PeerConnection(sock, true, host, destPort, peerFp);
            registerConnection(conn);
            conn.start();
        } catch (Exception e) {
            closeQuietly(sock);
            boolean single = e instanceof SyncException && ERR_SINGLE_CONNECTION.equals(((SyncException) e).code);
            lastErrorCode = single ? ERR_SINGLE_CONNECTION : ERR_CONNECTION_FAILED;
            lastErrorMsg = String.valueOf(e.getMessage());
            notifyChanged();
            notifyNotice(single ? noticeFor(ERR_SINGLE_CONNECTION, "")
                    : "无法连接到 " + host + ":" + destPort + "：" + e.getMessage()
                    + "（" + ERR_CONNECTION_FAILED + "）");
        }
    }

    private void registerConnection(PeerConnection conn) {
        synchronized (connections) {
            for (PeerConnection c : connections.values()) {
                if (!CONN_DISCONNECTED.equals(c.state)) {
                    closeQuietly(conn.sock);
                    throw new IllegalStateException(ERR_SINGLE_CONNECTION);
                }
            }
            connections.put(conn.connId, conn);
        }
        notifyChanged();
    }

    // ------------------------------------------------------------------ manual sync helpers

    private static JSONObject buildSyncUi(boolean active, String role, String phase, String peer,
                                          String peerUuid, int done, int total, String current,
                                          int received, int sent, int skipped, int failed,
                                          List<String> errors, String message) {
        JSONObject o = new JSONObject();
        try {
            JSONArray ea = new JSONArray();
            if (errors != null) {
                for (int i = 0; i < errors.size() && i < 5; i++) ea.put(errors.get(i));
            }
            o.put("active", active);
            o.put("role", role);
            o.put("phase", phase);
            o.put("peer", peer == null ? "" : peer);
            o.put("peer_uuid", peerUuid == null ? "" : peerUuid);
            o.put("done", done);
            o.put("total", total);
            o.put("current", current == null ? "" : current);
            o.put("received", received);
            o.put("sent", sent);
            o.put("skipped", skipped);
            o.put("failed", failed);
            o.put("errors", ea);
            o.put("message", message == null ? "" : message);
        } catch (Exception ignored) {
        }
        return o;
    }

    private void publishSyncUi(boolean active, String role, String phase, String peer, String peerUuid,
                               int done, int total, String current, int received, int sent,
                               int skipped, int failed, List<String> errors, String message) {
        // The PC tool pulls music on its own; the phone never shows a PC sync panel.
        for (PeerConnection c : connections.values()) {
            if (peerUuid != null && peerUuid.equals(c.peerUuid())
                    && PLATFORM_WINDOWS.equals(c.peerPlatform())) {
                syncUi = buildSyncUi(false, "", "idle", "", "", 0, 0, "", 0, 0, 0, 0, null,
                        "点击「同步」后将本机音乐发送到已连接 Android 设备");
                notifyChanged();
                return;
            }
        }
        syncUi = buildSyncUi(active, role, phase, peer, peerUuid, done, total, current,
                received, sent, skipped, failed, errors, message);
        notifyChanged();
    }

    /** Snapshot of the manual sync state (used by SyncActivity / tests). */
    public JSONObject syncState() {
        return syncUi;
    }

    public static synchronized boolean consumeLibraryDirty() {
        if (!libraryDirty) return false;
        libraryDirty = false;
        return true;
    }

    /** Start manual sync with the connected peer. Returns "" when started, else an error message. */
    public String startSync() {
        PeerConnection conn = null;
        String selfUuid = identity.uuid;
        for (PeerConnection c : connections.values()) {
            if (!CONN_CONNECTED.equals(c.state) || c.peer == null) continue;
            if (selfUuid.equals(c.peer.optString("uuid"))) continue; // ignore accidental self-pairing
            if (conn == null || c.connectedAt >= conn.connectedAt) conn = c;
        }
        if (conn == null) return "未连接设备，请先连接已配对设备";
        if (PLATFORM_WINDOWS.equals(conn.peerPlatform())) {
            return "PC 工具端不支持由手机发起同步，请由 PC 点击同步拉取";
        }
        SyncOut so = new SyncOut(UUID.randomUUID().toString().replace("-", ""), conn);
        synchronized (syncLock) {
            if (inSync != null || outSync != null) {
                String peer = syncUi.optString("peer", "");
                return peer.isEmpty() ? "正在同步中，请稍候" : "正在与「" + peer + "」同步，请稍候";
            }
            outSync = so;
            conn.syncActive = true;
        }
        publishSyncUi(true, "out", "scanning", conn.peerName(), conn.peerUuid(), 0, 0, "",
                0, 0, 0, 0, null, "正在扫描本机音乐库…");
        new Thread(() -> runOutgoingSync(so), "ls-out").start();
        return "";
    }

    private File musicRoot() {
        return MusicLibrary.musicDir(appCtx);
    }

    private static String safeSyncRel(String rel) {
        if (rel == null) return null;
        if (rel.isEmpty() || rel.length() > 1024 || !rel.equals(rel.trim())) return null;
        if (rel.indexOf('\\') >= 0 || rel.startsWith("/")) return null;
        String[] parts = rel.split("/", -1);
        for (String part : parts) {
            if (part.isEmpty() || ".".equals(part) || "..".equals(part) || part.startsWith(".")) return null;
            if (part.endsWith(" ") || part.endsWith(".")) return null;
            for (int i = 0; i < part.length(); i++) {
                char ch = part.charAt(i);
                if (ch < 32 || ch == 127 || ch == '<' || ch == '>' || ch == ':' || ch == '"'
                        || ch == '|' || ch == '?' || ch == '*') return null;
            }
        }
        if (!MusicLibrary.isSupported(parts[parts.length - 1])) return null;
        return rel;
    }

    private File resolveMusicPath(String rel) throws SyncException {
        if (safeSyncRel(rel) == null) throw new SyncException(ERR_INVALID_MESSAGE, "invalid path");
        try {
            File root = musicRoot().getCanonicalFile();
            File target = new File(root, rel.replace('/', File.separatorChar)).getCanonicalFile();
            if (!target.getPath().startsWith(root.getPath() + File.separator)) {
                throw new SyncException(ERR_INVALID_MESSAGE, "path escapes music root");
            }
            return target;
        } catch (IOException e) {
            throw new SyncException(ERR_SYNC_FAILED, "路径解析失败");
        }
    }

    private List<SyncFile> scanManifest() throws SyncException {
        File root;
        String rootPath;
        try {
            root = musicRoot().getCanonicalFile();
            rootPath = root.getPath();
        } catch (IOException e) {
            throw new SyncException(ERR_SYNC_FAILED, "无法读取音乐目录");
        }
        List<SyncFile> out = new ArrayList<>();
        scanDir(root, rootPath, out);
        out.sort((a, b) -> a.path.compareToIgnoreCase(b.path));
        return out;
    }

    private void scanDir(File dir, String rootPath, List<SyncFile> out) throws SyncException {
        File[] children = dir.listFiles();
        if (children == null) return;
        Arrays.sort(children, (a, b) -> a.getName().compareToIgnoreCase(b.getName()));
        for (File f : children) {
            String name = f.getName();
            if (name.startsWith(".")) continue;
            if (f.isDirectory()) {
                scanDir(f, rootPath, out);
                continue;
            }
            if (!f.isFile() || !MusicLibrary.isSupported(name)) continue;
            String rel;
            try {
                String cp = f.getCanonicalPath();
                if (!cp.startsWith(rootPath + File.separator)) continue;
                rel = cp.substring(rootPath.length() + 1).replace(File.separatorChar, '/');
            } catch (IOException e) {
                continue;
            }
            if (safeSyncRel(rel) == null) continue;
            long size = f.length();
            long mtime = f.lastModified() / 1000L;
            if (size < 0 || size > SYNC_MAX_FILE_BYTES) continue;
            String sha;
            try {
                sha = sha256File(f);
            } catch (IOException e) {
                continue;
            }
            if (f.length() != size || f.lastModified() / 1000L != mtime) continue;
            if (out.size() >= MAX_MANIFEST_ENTRIES) {
                throw new SyncException(ERR_SYNC_FAILED, "音乐文件超过 " + MAX_MANIFEST_ENTRIES + " 个，无法同步");
            }
            out.add(new SyncFile(rel, size, mtime, sha));
        }
    }

    private static String sha256File(File f) throws IOException {
        MessageDigest md;
        try {
            md = MessageDigest.getInstance("SHA-256");
        } catch (Exception e) {
            throw new IOException("SHA-256 unavailable");
        }
        FileInputStream fis = new FileInputStream(f);
        try {
            byte[] buf = new byte[262144];
            int r;
            while ((r = fis.read(buf)) > 0) md.update(buf, 0, r);
        } finally {
            fis.close();
        }
        return hex(md.digest());
    }

    private static List<SyncFile> validateManifest(JSONArray arr) throws SyncException {
        if (arr == null) throw new SyncException(ERR_INVALID_MESSAGE, "manifest missing");
        if (arr.length() > MAX_MANIFEST_ENTRIES) throw new SyncException(ERR_INVALID_MESSAGE, "manifest too large");
        List<SyncFile> out = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (int i = 0; i < arr.length(); i++) {
            JSONObject o = arr.optJSONObject(i);
            if (o == null) throw new SyncException(ERR_INVALID_MESSAGE, "manifest entry must be an object");
            if (!o.has("path") || !o.has("size")) throw new SyncException(ERR_INVALID_MESSAGE, "bad manifest entry");
            String rel = safeSyncRel(o.optString("path", ""));
            long size = o.optLong("size", -1);
            long mtime = o.optLong("mtime", 0);
            String sha = o.optString("sha256", "").toLowerCase(Locale.US);
            if (rel == null || size < 0 || size > SYNC_MAX_FILE_BYTES || !sha.matches("[0-9a-f]{64}")) {
                throw new SyncException(ERR_INVALID_MESSAGE, "invalid manifest entry");
            }
            if (!seen.add(rel.toLowerCase(Locale.US))) {
                throw new SyncException(ERR_INVALID_MESSAGE, "duplicate manifest path");
            }
            out.add(new SyncFile(rel, size, mtime, sha));
        }
        return out;
    }

    private static JSONArray manifestToJson(List<SyncFile> list) {
        JSONArray arr = new JSONArray();
        for (SyncFile f : list) {
            try {
                JSONObject o = new JSONObject();
                o.put("path", f.path);
                o.put("size", f.size);
                o.put("mtime", f.mtime);
                o.put("sha256", f.sha256);
                arr.put(o);
            } catch (Exception ignored) {
            }
        }
        return arr;
    }

    private static String conflictRelPath(String rel, String fromName, String sha, Set<String> takenLower) {
        int slash = rel.lastIndexOf('/');
        String folder = slash >= 0 ? rel.substring(0, slash) : "";
        String fname = slash >= 0 ? rel.substring(slash + 1) : rel;
        int dot = fname.lastIndexOf('.');
        String stem = dot > 0 ? fname.substring(0, dot) : fname;
        String ext = dot > 0 ? fname.substring(dot) : "";
        String sf = fromName == null ? "" : fromName.replaceAll("[^0-9A-Za-z_-]", "");
        if (sf.length() > 16) sf = sf.substring(0, 16);
        if (sf.isEmpty()) sf = "peer";
        String prefix = folder.isEmpty() ? "" : folder + "/";
        String cand = prefix + stem + " (from-" + sf + ")" + ext;
        if (takenLower.contains(cand.toLowerCase(Locale.US))) {
            cand = prefix + stem + " (from-" + sf + "-" + sha.substring(0, 6) + ")" + ext;
        }
        int idx = 2;
        while (takenLower.contains(cand.toLowerCase(Locale.US))) {
            cand = prefix + stem + " (from-" + sf + "-" + sha.substring(0, 6) + "-" + idx + ")" + ext;
            idx++;
        }
        return cand;
    }

    private static String percentEncode(String s) {
        byte[] bytes = (s == null ? "" : s).getBytes(StandardCharsets.UTF_8);
        StringBuilder sb = new StringBuilder();
        for (byte b : bytes) {
            int c = b & 0xff;
            if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')
                    || c == '-' || c == '_' || c == '.' || c == '~') {
                sb.append((char) c);
            } else {
                sb.append(String.format(Locale.US, "%%%02X", c));
            }
        }
        return sb.toString();
    }

    private static String percentDecode(String s) {
        if (s == null) return "";
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '%' && i + 2 < s.length()) {
                try {
                    buf.write(Integer.parseInt(s.substring(i + 1, i + 3), 16));
                    i += 2;
                    continue;
                } catch (Exception ignored) {
                }
            }
            if (c < 0x80) {
                buf.write((byte) c);
            } else {
                byte[] bs = String.valueOf(c).getBytes(StandardCharsets.UTF_8);
                buf.write(bs, 0, bs.length);
            }
        }
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }

    private static Map<String, String> parseQuery(String query) {
        Map<String, String> out = new LinkedHashMap<>();
        if (query == null || query.isEmpty()) return out;
        for (String pair : query.split("&")) {
            if (pair.isEmpty()) continue;
            int eq = pair.indexOf('=');
            String k = eq >= 0 ? pair.substring(0, eq) : pair;
            String v = eq >= 0 ? pair.substring(eq + 1) : "";
            out.put(percentDecode(k), percentDecode(v));
        }
        return out;
    }

    private static boolean constantTimeEquals(String a, String b) {
        if (a == null || b == null) return false;
        byte[] x = a.getBytes(StandardCharsets.UTF_8);
        byte[] y = b.getBytes(StandardCharsets.UTF_8);
        if (x.length != y.length) return false;
        int diff = 0;
        for (int i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
        return diff == 0;
    }

    private static long parseLongOr(String s, long def) {
        try {
            return Long.parseLong(s);
        } catch (Exception e) {
            return def;
        }
    }

    private static HttpRespInfo parseHttpResp(String head) throws IOException {
        String[] lines = head.split("\r\n");
        String[] first = lines[0].split(" ");
        if (first.length < 2) throw new IOException("bad http response");
        int status;
        try {
            status = Integer.parseInt(first[1]);
        } catch (Exception e) {
            throw new IOException("bad http status");
        }
        Map<String, String> headers = new LinkedHashMap<>();
        for (int i = 1; i < lines.length; i++) {
            int c = lines[i].indexOf(':');
            if (c > 0) headers.put(lines[i].substring(0, c).trim().toLowerCase(Locale.US),
                    lines[i].substring(c + 1).trim());
        }
        return new HttpRespInfo(status, headers);
    }

    private static byte[] readHttpBody(InputStream in, Map<String, String> headers) throws IOException {
        long len = parseLongOr(headers.get("content-length"), -1);
        if (len < 0) len = 1024 * 1024;
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] tmp = new byte[8192];
        long got = 0;
        while (got < len) {
            int r = in.read(tmp, 0, (int) Math.min(tmp.length, len - got));
            if (r < 0) break;
            buf.write(tmp, 0, r);
            got += r;
        }
        return buf.toByteArray();
    }

    private static String httpErrorText(int status, byte[] body) {
        try {
            JSONObject o = new JSONObject(new String(body, StandardCharsets.UTF_8));
            String m = o.optString("message", o.optString("error", ""));
            if (!m.isEmpty()) return m + "（HTTP " + status + "）";
        } catch (Exception ignored) {
        }
        return "HTTP " + status;
    }

    private void handleSyncHttp(SSLSocket sock, InputStream in, OutputStream out, String method,
                                String query, Map<String, String> headers) throws Exception {
        Map<String, String> q = parseQuery(query);
        String sid = q.getOrDefault("session", "");
        String token = q.getOrDefault("token", "");
        SyncIn si;
        synchronized (syncLock) {
            si = inSync;
        }
        if (si == null || !si.active || !sid.equals(si.sessionId)
                || !constantTimeEquals(si.token, token)) {
            writeHttp(out, 401, "Unauthorized", json("error", ERR_UNAUTHORIZED, "message", "invalid sync session"));
            return;
        }
        si.conn.touchBusiness();
        String rel = safeSyncRel(q.get("path"));
        if (rel == null) {
            writeHttp(out, 400, "Bad Request", json("error", ERR_INVALID_MESSAGE, "message", "invalid path"));
            return;
        }
        try {
            if ("GET".equals(method)) {
                SyncFile f;
                synchronized (syncLock) {
                    f = si.ownByPath.get(rel);
                }
                if (f == null) {
                    writeHttp(out, 404, "Not Found", json("error", "NOT_FOUND", "message", "file not in manifest"));
                    return;
                }
                File src = resolveMusicPath(rel);
                if (!src.isFile() || src.length() != f.size) {
                    writeHttp(out, 409, "Conflict", json("error", ERR_FILE_CHANGED, "message", "file changed since scan"));
                    return;
                }
                sock.setSoTimeout((int) SYNC_IO_TIMEOUT_MS);
                String head = "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n"
                        + "Content-Length: " + f.size + "\r\nX-Content-Sha256: " + f.sha256
                        + "\r\nConnection: close\r\n\r\n";
                out.write(head.getBytes(StandardCharsets.US_ASCII));
                out.flush();
                FileInputStream fis = new FileInputStream(src);
                try {
                    byte[] buf = new byte[262144];
                    int r;
                    while ((r = fis.read(buf)) > 0) out.write(buf, 0, r);
                    out.flush();
                } finally {
                    fis.close();
                }
                return;
            }
            if ("PUT".equals(method)) {
                long size = parseLongOr(q.get("size"), -1);
                long clen = parseLongOr(headers.get("content-length"), -1);
                String sha = q.getOrDefault("sha256", "").toLowerCase(Locale.US);
                if (clen != size || size < 0 || size > SYNC_MAX_FILE_BYTES || !sha.matches("[0-9a-f]{64}")) {
                    writeHttp(out, 400, "Bad Request", json("error", ERR_INVALID_MESSAGE, "message", "bad upload metadata"));
                    return;
                }
                File dest = resolveMusicPath(rel);
                if (dest.exists()) {
                    writeHttp(out, 409, "Conflict", json("error", "FILE_EXISTS", "message", "target exists"));
                    return;
                }
                File parent = dest.getParentFile();
                if (parent != null && !parent.exists() && !parent.mkdirs()) throw new IOException("无法创建目标目录");
                dest = resolveMusicPath(rel);
                if (dest.exists()) {
                    writeHttp(out, 409, "Conflict", json("error", "FILE_EXISTS", "message", "target exists"));
                    return;
                }
                File tmp = new File(parent, ".sync-" + UUID.randomUUID().toString().replace("-", "") + ".part");
                boolean ok = false;
                sock.setSoTimeout((int) SYNC_IO_TIMEOUT_MS);
                try {
                    MessageDigest md = MessageDigest.getInstance("SHA-256");
                    long got = 0;
                    FileOutputStream fos = new FileOutputStream(tmp);
                    try {
                        byte[] buf = new byte[262144];
                        while (got < size) {
                            int want = (int) Math.min(buf.length, size - got);
                            int r = in.read(buf, 0, want);
                            if (r < 0) throw new SyncException(ERR_SYNC_FAILED, "上传中断");
                            fos.write(buf, 0, r);
                            md.update(buf, 0, r);
                            got += r;
                        }
                        fos.flush();
                        fos.getFD().sync();
                    } finally {
                        fos.close();
                    }
                    if (got != size || !hex(md.digest()).equals(sha)) {
                        throw new SyncException(ERR_FILE_CHANGED, "文件校验失败");
                    }
                    if (dest.exists()) {
                        writeHttp(out, 409, "Conflict", json("error", "FILE_EXISTS", "message", "target exists"));
                        return;
                    }
                    if (!tmp.renameTo(dest)) throw new IOException("无法提交目标文件");
                    ok = true;
                    si.conn.touchBusiness();
                    writeHttp(out, 200, "OK", json("ok", true, "path", rel, "size", size, "sha256", sha));
                } catch (SyncException e) {
                    writeHttp(out, 422, "Unprocessable Entity", json("error", e.code, "message", e.getMessage()));
                } finally {
                    if (!ok) {
                        //noinspection ResultOfMethodCallIgnored
                        tmp.delete();
                    }
                }
                return;
            }
            writeHttp(out, 405, "Method Not Allowed", json("error", "METHOD_NOT_ALLOWED"));
        } catch (SyncException e) {
            writeHttp(out, 400, "Bad Request", json("error", e.code, "message", e.getMessage()));
        }
    }

    private SSLSocket openSyncSocket(PeerConnection conn) throws Exception {
        String host = conn.peerIp;
        int p = conn.peerPort;
        if (host == null || host.isEmpty() || p <= 0) {
            throw new SyncException(ERR_SYNC_FAILED, "对端地址不可用");
        }
        Socket raw = new Socket();
        SSLSocket ssl = null;
        try {
            raw.connect(new InetSocketAddress(host, p), 10000);
            raw.setSoTimeout(15000);
            if (sslClientCtx == null) throw new IOException("TLS not initialized");
            ssl = (SSLSocket) sslClientCtx.getSocketFactory().createSocket(raw, "music-sync", p, true);
            ssl.startHandshake();
            Certificate[] chain = ssl.getSession().getPeerCertificates();
            String fp = (chain != null && chain.length > 0) ? hex(sha256(chain[0].getEncoded())) : "";
            if (conn.peerFp == null || !conn.peerFp.equals(fp)) {
                throw new SyncException(ERR_IDENTITY, "对端证书指纹不一致");
            }
            ssl.setSoTimeout((int) SYNC_IO_TIMEOUT_MS);
            return ssl;
        } catch (Exception e) {
            closeQuietly(ssl != null ? ssl : raw);
            if (e instanceof SyncException) throw e;
            throw new SyncException(ERR_SYNC_FAILED, "无法连接对端传输端口：" + e.getMessage());
        }
    }

    private void downloadFile(PeerConnection conn, String token, String sessionId, String sourcePath,
                              String targetRel, String sha, long size) throws Exception {
        File dest = resolveMusicPath(targetRel);
        if (dest.exists()) throw new SyncException("FILE_EXISTS", "目标文件已存在");
        File parent = dest.getParentFile();
        if (parent != null && !parent.exists() && !parent.mkdirs()) throw new IOException("无法创建目录");
        File tmp = new File(parent, ".sync-" + UUID.randomUUID().toString().replace("-", "") + ".part");
        SSLSocket ssl = openSyncSocket(conn);
        boolean ok = false;
        try {
            String q = "session=" + percentEncode(sessionId) + "&token=" + percentEncode(token)
                    + "&path=" + percentEncode(sourcePath);
            String req = "GET /api/sync/file?" + q + " HTTP/1.1\r\nHost: " + conn.peerIp + ":" + conn.peerPort
                    + "\r\nConnection: close\r\n\r\n";
            OutputStream out = ssl.getOutputStream();
            out.write(req.getBytes(StandardCharsets.US_ASCII));
            out.flush();
            InputStream in = ssl.getInputStream();
            String head = readHttpHead(in);
            HttpRespInfo resp = parseHttpResp(head);
            if (resp.status != 200) {
                byte[] body = readHttpBody(in, resp.headers);
                throw new SyncException(ERR_SYNC_FAILED, httpErrorText(resp.status, body));
            }
            long clen = parseLongOr(resp.headers.get("content-length"), -1);
            if (clen != size) throw new SyncException(ERR_FILE_CHANGED, "对端文件大小与清单不一致");
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            long got = 0;
            FileOutputStream fos = new FileOutputStream(tmp);
            try {
                byte[] buf = new byte[262144];
                while (got < size) {
                    int want = (int) Math.min(buf.length, size - got);
                    int r = in.read(buf, 0, want);
                    if (r < 0) throw new SyncException(ERR_SYNC_FAILED, "传输中断");
                    fos.write(buf, 0, r);
                    md.update(buf, 0, r);
                    got += r;
                }
                fos.flush();
                fos.getFD().sync();
            } finally {
                fos.close();
            }
            if (got != size || !hex(md.digest()).equals(sha)) {
                throw new SyncException(ERR_FILE_CHANGED, "文件校验失败");
            }
            if (dest.exists()) throw new SyncException("FILE_EXISTS", "目标文件已存在");
            if (!tmp.renameTo(dest)) throw new IOException("无法写入目标文件");
            ok = true;
        } finally {
            closeQuietly(ssl);
            if (!ok) {
                //noinspection ResultOfMethodCallIgnored
                tmp.delete();
            }
        }
    }

    private void uploadFile(PeerConnection conn, String token, String sessionId, String sourcePath,
                            String targetRel, String sha, long size) throws Exception {
        File src = resolveMusicPath(sourcePath);
        if (!src.isFile() || src.length() != size) throw new SyncException(ERR_FILE_CHANGED, "源文件已变化");
        String q = "session=" + percentEncode(sessionId) + "&token=" + percentEncode(token)
                + "&path=" + percentEncode(targetRel) + "&sha256=" + percentEncode(sha) + "&size=" + size;
        SSLSocket ssl = openSyncSocket(conn);
        try {
            OutputStream out = ssl.getOutputStream();
            String req = "PUT /api/sync/file?" + q + " HTTP/1.1\r\nHost: " + conn.peerIp + ":" + conn.peerPort
                    + "\r\nContent-Type: application/octet-stream\r\nContent-Length: " + size
                    + "\r\nConnection: close\r\n\r\n";
            out.write(req.getBytes(StandardCharsets.US_ASCII));
            out.flush();
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            long total = 0;
            FileInputStream fis = new FileInputStream(src);
            try {
                byte[] buf = new byte[262144];
                int r;
                while ((r = fis.read(buf)) > 0) {
                    out.write(buf, 0, r);
                    md.update(buf, 0, r);
                    total += r;
                }
                out.flush();
            } finally {
                fis.close();
            }
            if (total != size || !hex(md.digest()).equals(sha)) {
                throw new SyncException(ERR_FILE_CHANGED, "源文件在同步期间发生变化");
            }
            InputStream in = ssl.getInputStream();
            String head = readHttpHead(in);
            HttpRespInfo resp = parseHttpResp(head);
            byte[] body = readHttpBody(in, resp.headers);
            if (resp.status != 200) throw new SyncException(ERR_SYNC_FAILED, httpErrorText(resp.status, body));
        } finally {
            closeQuietly(ssl);
        }
    }

    private Resp handleSyncRequest(PeerConnection conn, JSONObject data) {
        String sid = data.optString("session_id", "");
        if (!CONN_CONNECTED.equals(conn.state) || conn.peer == null) {
            return new Resp("sync_reject", json("session_id", sid, "code", ERR_INVALID_MESSAGE,
                    "message", "连接尚未就绪"));
        }
        String pu = conn.peer.optString("uuid", "");
        DeviceRow dev = dbDeviceGet(pu);
        if (dev == null || !dev.paired || conn.peerFp == null || !conn.peerFp.equals(dev.fingerprint)) {
            return new Resp("sync_reject", json("session_id", sid, "code", ERR_UNAUTHORIZED,
                    "message", "device is not paired"));
        }
        if (!sid.matches("[0-9a-f]{8,64}")) {
            return new Resp("sync_reject", json("session_id", sid, "code", ERR_INVALID_MESSAGE,
                    "message", "bad session_id"));
        }
        try {
            validateManifest(data.optJSONArray("manifest"));
        } catch (SyncException e) {
            return new Resp("sync_reject", json("session_id", sid, "code", e.code, "message", e.getMessage()));
        }
        conn.touchBusiness();
        SyncIn si = new SyncIn(sid, conn);
        synchronized (syncLock) {
            if (inSync != null || outSync != null) {
                return new Resp("sync_reject", json("session_id", sid, "code", ERR_BUSY,
                        "message", "对端正忙，请稍后重试"));
            }
            inSync = si;
            conn.syncActive = true;
        }
        publishSyncUi(true, "in", "scanning", conn.peerName(), conn.peerUuid(), 0, 0, "",
                0, 0, 0, 0, null, "正在扫描本机音乐库…");
        new Thread(() -> runIncomingScan(si), "ls-in-scan").start();
        return null;
    }

    private void runIncomingScan(SyncIn si) {
        PeerConnection conn = si.conn;
        try {
            List<SyncFile> own = scanManifest();
            Map<String, SyncFile> map = new LinkedHashMap<>();
            for (SyncFile f : own) map.put(f.path, f);
            String token = randomHex(16);
            synchronized (syncLock) {
                if (inSync != si || !si.active) return;
                si.token = token;
                si.ownByPath = map;
            }
            conn.sendMessage("sync_accept", json("session_id", si.sessionId, "token", token,
                    "manifest", manifestToJson(own)), null);
            conn.touchBusiness();
            publishSyncUi(true, "in", "waiting", conn.peerName(), conn.peerUuid(), 0, 0, "",
                    0, 0, 0, 0, null, "正在与「" + conn.peerName() + "」同步…");
        } catch (Exception e) {
            boolean still;
            synchronized (syncLock) {
                still = inSync == si;
            }
            if (still) {
                try {
                    conn.sendMessage("sync_reject", json("session_id", si.sessionId, "code", ERR_SYNC_FAILED,
                            "message", String.valueOf(e.getMessage())), null);
                } catch (Exception ignored) {
                }
                finishInSync(si, "error", "同步失败：" + e.getMessage(), 0, 0, 0, 0, 0, 0, null);
            }
        }
    }

    private void finishInSync(SyncIn si, String phase, String message, int done, int total,
                              int received, int sent, int skipped, int failed, List<String> errors) {
        synchronized (syncLock) {
            if (inSync != si) return;
            inSync = null;
            si.active = false;
        }
        si.conn.syncActive = false;
        si.conn.touchBusiness();
        if (PLATFORM_WINDOWS.equals(si.conn.peerPlatform())) return;
        publishSyncUi(false, "in", phase, si.conn.peerName(), si.conn.peerUuid(), done, total, "",
                received, sent, skipped, failed, errors, message);
    }

    private void handleSyncAccept(PeerConnection conn, JSONObject data) {
        String sid = data.optString("session_id", "");
        SyncOut so;
        synchronized (syncLock) {
            so = outSync;
        }
        if (so == null || so.conn != conn || !so.sessionId.equals(sid)) return;
        try {
            List<SyncFile> pm = validateManifest(data.optJSONArray("manifest"));
            String token = data.optString("token", "");
            if (!token.matches("[0-9a-f]{16,128}")) throw new SyncException(ERR_INVALID_MESSAGE, "bad sync token");
            so.peerManifest = pm;
            so.token = token;
        } catch (SyncException e) {
            so.rejectCode = e.code;
            so.rejectMsg = e.getMessage();
        }
        so.accepted.countDown();
    }

    private void handleSyncReject(PeerConnection conn, JSONObject data) {
        String sid = data.optString("session_id", "");
        SyncOut so;
        synchronized (syncLock) {
            so = outSync;
        }
        if (so == null || so.conn != conn || !so.sessionId.equals(sid)) return;
        so.rejectCode = data.optString("code", ERR_SYNC_FAILED);
        so.rejectMsg = data.optString("message", "");
        so.accepted.countDown();
    }

    private void handleSyncProgress(PeerConnection conn, JSONObject data) {
        String sid = data.optString("session_id", "");
        SyncIn si;
        synchronized (syncLock) {
            si = inSync;
        }
        if (si == null || si.conn != conn || !si.sessionId.equals(sid) || !si.active) return;
        conn.touchBusiness();
        int done = Math.max(0, data.optInt("done", 0));
        int total = Math.max(0, data.optInt("total", 0));
        String text = data.optString("text", "正在同步…");
        publishSyncUi(true, "in", "transferring", conn.peerName(), conn.peerUuid(), done, total,
                data.optString("current", ""), 0, 0, 0, 0, null, text);
    }

    private void handleSyncComplete(PeerConnection conn, JSONObject data) {
        String sid = data.optString("session_id", "");
        SyncIn si;
        synchronized (syncLock) {
            si = inSync;
        }
        if (si == null || si.conn != conn || !si.sessionId.equals(sid) || !si.active) return;
        int received = Math.max(0, data.optInt("sent", 0));
        int sent = Math.max(0, data.optInt("received", 0));
        int skipped = Math.max(0, data.optInt("skipped", 0));
        int failed = Math.max(0, data.optInt("failed", 0));
        List<String> errors = new ArrayList<>();
        JSONArray ea = data.optJSONArray("errors");
        if (ea != null) {
            for (int i = 0; i < ea.length() && i < 5; i++) errors.add(ea.optString(i, ""));
        }
        if (received + sent > 0) libraryDirty = true;
        int done = received + sent + failed;
        String msg = "同步完成：接收 " + received + " · 同路径一致 " + skipped
                    + " · 失败 " + failed;
        finishInSync(si, failed == 0 ? "done" : "error", msg, done, done, received, sent,
                skipped, failed, errors);
    }

    private void handleSyncCancel(PeerConnection conn, JSONObject data) {
        String sid = data.optString("session_id", "");
        SyncIn si;
        synchronized (syncLock) {
            si = inSync;
        }
        if (si == null || si.conn != conn || !si.sessionId.equals(sid) || !si.active) return;
        String reason = data.optString("reason", "");
        finishInSync(si, "error", "同步已取消" + (reason.isEmpty() ? "" : "：" + reason),
                0, 0, 0, 0, 0, 0, null);
    }

    private void abortSyncForConn(PeerConnection conn) {
        SyncOut so;
        SyncIn si;
        synchronized (syncLock) {
            so = outSync;
            if (so != null && so.conn == conn) {
                so.aborted = true;
                so.abortMsg = "连接已断开";
            }
            si = inSync;
        }
        if (so != null && so.conn == conn) so.accepted.countDown();
        if (si != null && si.conn == conn) {
            finishInSync(si, "error", "同步中断：连接已断开", 0, 0, 0, 0, 0, 0, null);
        }
        conn.syncActive = false;
    }

    private void runOutgoingSync(SyncOut so) {
        PeerConnection conn = so.conn;
        String peerName = conn.peerName();
        String peerUuid = conn.peerUuid();
        int total = 0, done = 0, received = 0, sent = 0, skipped = 0, failed = 0;
        List<String> errors = new ArrayList<>();
        try {
            conn.touchBusiness();
            List<SyncFile> own = scanManifest();
            conn.sendMessage("sync_request", json("session_id", so.sessionId, "manifest", manifestToJson(own)), null);
            boolean accepted = so.accepted.await(SYNC_ACCEPT_TIMEOUT_MS, TimeUnit.MILLISECONDS);
            if (!accepted) throw new SyncException(ERR_TIMEOUT, "等待对方接受同步超时");
            if (so.aborted) throw new SyncException(ERR_CONNECTION_CLOSED,
                    so.abortMsg.isEmpty() ? "连接已断开" : so.abortMsg);
            if (so.rejectCode != null) throw new SyncException(so.rejectCode, so.rejectMsg);
            List<SyncFile> peerManifest = so.peerManifest;
            if (peerManifest == null) throw new SyncException(ERR_INVALID_MESSAGE, "missing manifest");
            // One-way sync: only push local files to the connected peer; never pull.
            Map<String, SyncFile> peerByPath = new LinkedHashMap<>();
            Set<String> peerHashes = new HashSet<>();
            for (SyncFile f : peerManifest) {
                peerByPath.put(f.path.toLowerCase(Locale.US), f);
                peerHashes.add(f.sha256);
            }
            Set<String> peerTaken = new HashSet<>(peerByPath.keySet());
            List<SyncJob> pushes = new ArrayList<>();
            for (SyncFile a : own) {
                if (peerHashes.contains(a.sha256)) continue;
                String target;
                if (!peerByPath.containsKey(a.path.toLowerCase(Locale.US))) {
                    target = a.path;
                } else {
                    target = conflictRelPath(a.path, identity.name, a.sha256, peerTaken);
                }
                peerTaken.add(target.toLowerCase(Locale.US));
                pushes.add(new SyncJob(a, target, false));
            }
            for (SyncFile a : own) {
                SyncFile pb = peerByPath.get(a.path.toLowerCase(Locale.US));
                if (pb != null && pb.sha256.equals(a.sha256)) skipped++;
            }
            List<SyncJob> jobs = pushes;
            total = jobs.size();
            publishSyncUi(true, "out", "transferring", peerName, peerUuid, 0, total, "",
                    0, 0, skipped, 0, null,
                    "开始单向同步（本机 → 对端）：发送 " + pushes.size() + " 个，同路径一致 " + skipped + " 个");
            for (int idx = 0; idx < jobs.size(); idx++) {
                if (!CONN_CONNECTED.equals(conn.state)) throw new SyncException(ERR_CONNECTION_CLOSED, "连接已断开");
                SyncJob job = jobs.get(idx);
                String text = "正在同步 " + (idx + 1) + "/" + total + "：发送 " + job.target;
                publishSyncUi(true, "out", "transferring", peerName, peerUuid, idx, total, job.target,
                        received, sent, skipped, failed, null, text);
                try {
                    conn.sendMessage("sync_progress", json("session_id", so.sessionId,
                            "phase", "transferring", "done", idx, "total", total, "current", job.target,
                            "received", 0, "sent", sent, "text", text), null);
                } catch (Exception ignored) {
                }
                try {
                    uploadFile(conn, so.token, so.sessionId, job.src.path, job.target,
                            job.src.sha256, job.src.size);
                    sent++;
                } catch (Exception e) {
                    failed++;
                    if (errors.size() < 5) errors.add(job.target + "：" + e.getMessage());
                }
                done = idx + 1;
                conn.touchBusiness();
                publishSyncUi(true, "out", "transferring", peerName, peerUuid, done, total, job.target,
                        0, sent, skipped, failed, null, text);
                if (!CONN_CONNECTED.equals(conn.state) && done < total) {
                    int rem = total - done;
                    failed += rem;
                    done = total;
                    if (errors.size() < 5) errors.add("连接已断开（" + rem + " 个文件未完成）");
                    break;
                }
            }
            if (sent > 0) libraryDirty = true;
            String msg = "同步完成：发送 " + sent + " · 同路径一致 " + skipped + " · 失败 " + failed;
            try {
                conn.sendMessage("sync_complete", json("session_id", so.sessionId,
                        "received", received, "sent", sent, "skipped", skipped, "failed", failed,
                        "errors", jsonArray(errors), "message", msg), null);
            } catch (Exception ignored) {
            }
            publishSyncUi(false, "out", failed == 0 ? "done" : "error", peerName, peerUuid, done, total,
                    "", received, sent, skipped, failed, errors, msg);
        } catch (Exception e) {
            String detail = e.getMessage() == null ? String.valueOf(e) : e.getMessage();
            if (CONN_CONNECTED.equals(conn.state)) {
                try {
                    conn.sendMessage("sync_cancel", json("session_id", so.sessionId, "reason", detail), null);
                } catch (Exception ignored) {
                }
            }
            publishSyncUi(false, "out", "error", peerName, peerUuid, done, total, "",
                    received, sent, skipped, Math.max(failed, 1), errors, "同步失败：" + detail);
        } finally {
            conn.syncActive = false;
            synchronized (syncLock) {
                if (outSync == so) outSync = null;
            }
            conn.touchBusiness();
        }
    }

    private static JSONArray jsonArray(List<String> list) {
        JSONArray arr = new JSONArray();
        if (list != null) {
            for (int i = 0; i < list.size() && i < 5; i++) arr.put(list.get(i));
        }
        return arr;
    }

    // ------------------------------------------------------------------ message dispatch

    Resp handleMessage(PeerConnection conn, String type, JSONObject data) {
        switch (type) {
            case "device_info":
                return new Resp("device_info", localInfo());
            case "verify_identity": {
                String nonce = data.optString("nonce");
                if (nonce.isEmpty()) return new Resp("error", json("code", ERR_INVALID_MESSAGE, "message", "missing nonce"));
                try {
                    byte[] sig = sign(nonce.getBytes(StandardCharsets.US_ASCII));
                    return new Resp("verify_identity", json("signature", b64e(sig)));
                } catch (Exception e) {
                    return new Resp("error", json("code", ERR_INTERNAL, "message", String.valueOf(e.getMessage())));
                }
            }
            case "pair_request":
                return conn.handlePairRequest(data);
            case "sync_request":
                return handleSyncRequest(conn, data);
            case "sync_accept":
                handleSyncAccept(conn, data);
                return null;
            case "sync_reject":
                handleSyncReject(conn, data);
                return null;
            case "sync_progress":
                handleSyncProgress(conn, data);
                return null;
            case "sync_complete":
                handleSyncComplete(conn, data);
                return null;
            case "sync_cancel":
                handleSyncCancel(conn, data);
                return null;
            case "pair_accept":
            case "pair_reject":
                return null;
            default:
                return new Resp("error", json("code", ERR_UNKNOWN_MESSAGE, "message", "unknown message type: " + type));
        }
    }

    void notifyConnClosed(PeerConnection conn, String code, String message) {
        connections.remove(conn.connId);
        abortSyncForConn(conn);
        if (code != null && !code.isEmpty() && !ERR_USER_DISCONNECTED.equals(code)
                && !ERR_CONNECTION_CLOSED.equals(code)) {
            lastErrorCode = code;
            lastErrorMsg = message == null ? "" : message;
            notifyNotice(noticeFor(code, message));
        }
        notifyChanged();
    }

    // ------------------------------------------------------------------ public API for UI

    public List<DeviceInfo> discoveredDevices(boolean visibleOnly) {
        List<DeviceInfo> out = new ArrayList<>();
        synchronized (discLock) {
            for (DeviceInfo d : discovered.values()) {
                if (visibleOnly && !PLATFORM_ANDROID.equals(d.platform)) continue;
                DeviceInfo c = new DeviceInfo();
                c.uuid = d.uuid;
                c.name = d.name;
                c.platform = d.platform;
                c.host = d.host;
                c.port = d.port;
                c.online = d.online;
                c.lastSeen = d.lastSeen;
                out.add(c);
            }
        }
        return out;
    }

    public List<PeerConnection> connections() {
        return new ArrayList<>(connections.values());
    }

    public PeerConnection connectedTo(String uuid) {
        for (PeerConnection c : connections.values()) {
            if (CONN_CONNECTED.equals(c.state) && c.peer != null && uuid.equals(c.peer.optString("uuid"))) {
                return c;
            }
        }
        return null;
    }

    public PeerConnection activeFor(String uuid) {
        for (PeerConnection c : connections.values()) {
            if (c.peer != null && uuid.equals(c.peer.optString("uuid"))
                    && !CONN_DISCONNECTED.equals(c.state)) {
                return c;
            }
        }
        return null;
    }

    public void disconnect(String connId) {
        PeerConnection c = connections.get(connId);
        if (c != null) c.close(ERR_USER_DISCONNECTED, "用户断开连接", true);
    }

    // ------------------------------------------------------------------ NsdManager

    private synchronized void startNsd() {
        if (nsdManager == null) {
            nsdManager = (NsdManager) appCtx.getSystemService(Context.NSD_SERVICE);
        }
        if (nsdManager == null) return;
        try {
            NsdServiceInfo si = new NsdServiceInfo();
            si.setServiceName(identity.name);
            si.setServiceType(SERVICE_TYPE);
            si.setPort(port);
            si.setAttribute("uuid", identity.uuid);
            si.setAttribute("name", identity.name);
            si.setAttribute("platform", PLATFORM_ANDROID);
            si.setAttribute("version", APP_VERSION);
            si.setAttribute("protocol", String.valueOf(PROTOCOL_VERSION));
            si.setAttribute("port", String.valueOf(port));
            regListener = new NsdManager.RegistrationListener() {
                @Override
                public void onServiceRegistered(NsdServiceInfo info) {
                    Log.i(TAG, "nsd registered " + info.getServiceName());
                }

                @Override
                public void onRegistrationFailed(NsdServiceInfo info, int errorCode) {
                    Log.w(TAG, "nsd registration failed: " + errorCode);
                }

                @Override
                public void onServiceUnregistered(NsdServiceInfo info) {
                }

                @Override
                public void onUnregistrationFailed(NsdServiceInfo info, int errorCode) {
                }
            };
            nsdManager.registerService(si, NsdManager.PROTOCOL_DNS_SD, regListener);
        } catch (Exception e) {
            Log.w(TAG, "nsd register error: " + e.getMessage());
        }
        try {
            synchronized (resolveQueue) {
                resolveQueue.clear();
                resolving = false;
            }
            resolveListener = new NsdManager.ResolveListener() {
                @Override
                public void onResolveFailed(NsdServiceInfo info, int errorCode) {
                    Log.w(TAG, "nsd resolve failed " + info.getServiceName() + ": " + errorCode);
                    synchronized (resolveQueue) {
                        resolving = false;
                    }
                    pumpResolve();
                }

                @Override
                public void onServiceResolved(NsdServiceInfo info) {
                    onNsdResolved(info);
                    synchronized (resolveQueue) {
                        resolving = false;
                    }
                    pumpResolve();
                }
            };
            discListener = new NsdManager.DiscoveryListener() {
                @Override
                public void onDiscoveryStarted(String regType) {
                }

                @Override
                public void onServiceFound(NsdServiceInfo info) {
                    if (info == null) return;
                    if (identity.name.equals(info.getServiceName())) return;
                    synchronized (resolveQueue) {
                        for (NsdServiceInfo q : resolveQueue) {
                            if (q.getServiceName() != null && q.getServiceName().equals(info.getServiceName())) {
                                return;
                            }
                        }
                        resolveQueue.add(info);
                    }
                    pumpResolve();
                }

                @Override
                public void onServiceLost(NsdServiceInfo info) {
                    if (info == null) return;
                    boolean changed = false;
                    synchronized (discLock) {
                        for (String k : new ArrayList<>(discovered.keySet())) {
                            DeviceInfo d = discovered.get(k);
                            if (d != null && info.getServiceName() != null
                                    && info.getServiceName().equals(d.serviceName)) {
                                discovered.remove(k);
                                changed = true;
                            }
                        }
                    }
                    if (changed) notifyChanged();
                }

                @Override
                public void onDiscoveryStopped(String regType) {
                }

                @Override
                public void onStartDiscoveryFailed(String regType, int errorCode) {
                    Log.w(TAG, "nsd discovery start failed: " + errorCode);
                }

                @Override
                public void onStopDiscoveryFailed(String regType, int errorCode) {
                }
            };
            nsdManager.discoverServices(SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, discListener);
        } catch (Exception e) {
            Log.w(TAG, "nsd discover error: " + e.getMessage());
        }
    }

    private void stopNsd() {
        if (nsdManager != null) {
            if (discListener != null) {
                try {
                    nsdManager.stopServiceDiscovery(discListener);
                } catch (Exception ignored) {
                }
            }
            if (regListener != null) {
                try {
                    nsdManager.unregisterService(regListener);
                } catch (Exception ignored) {
                }
            }
        }
        discListener = null;
        regListener = null;
        synchronized (resolveQueue) {
            resolveQueue.clear();
            resolving = false;
        }
        synchronized (discLock) {
            discovered.clear();
        }
    }

    private void pumpResolve() {
        final NsdServiceInfo next;
        synchronized (resolveQueue) {
            if (resolving || resolveQueue.isEmpty()) return;
            next = resolveQueue.pollFirst();
            resolving = true;
        }
        try {
            nsdManager.resolveService(next, resolveListener);
        } catch (Exception e) {
            Log.w(TAG, "resolveService error: " + e.getMessage());
            synchronized (resolveQueue) {
                resolving = false;
            }
            mainHandler.post(this::pumpResolve);
        }
    }

    private static String nsdAttr(NsdServiceInfo info, String key) {
        try {
            java.util.Map<String, byte[]> attrs = info.getAttributes();
            byte[] b = attrs == null ? null : attrs.get(key);
            return b == null ? "" : new String(b, StandardCharsets.UTF_8);
        } catch (Exception e) {
            return "";
        }
    }

    private void onNsdResolved(NsdServiceInfo info) {
        String uuid = nsdAttr(info, "uuid");
        if (uuid.isEmpty() || identity.uuid.equals(uuid)) return;
        String platform = nsdAttr(info, "platform");
        if (!PLATFORM_ANDROID.equals(platform)) return;
        String name = nsdAttr(info, "name");
        if (name.isEmpty()) name = info.getServiceName() == null ? "" : info.getServiceName();
        int p = 0;
        try {
            String ps = nsdAttr(info, "port");
            p = ps.isEmpty() ? info.getPort() : Integer.parseInt(ps);
        } catch (Exception e) {
            p = info.getPort();
        }
        InetAddress host = info.getHost();
        String ip = host != null ? host.getHostAddress() : "";
        DeviceInfo d = new DeviceInfo();
        d.uuid = uuid;
        d.name = name;
        d.platform = platform;
        d.host = ip;
        d.port = p;
        d.online = true;
        d.lastSeen = System.currentTimeMillis() / 1000L;
        d.serviceName = info.getServiceName() == null ? "" : info.getServiceName();
        synchronized (discLock) {
            discovered.put(uuid, d);
        }
        notifyChanged();
    }

    // ================================================================== PeerConnection

    public final class PeerConnection {
        public final String connId = UUID.randomUUID().toString().substring(0, 16);
        public volatile String state = CONN_CONNECTING;
        public volatile JSONObject peer;
        public volatile String peerIp;
        public volatile int peerPort;
        public volatile String errorCode = "";
        public volatile String errorMessage = "";
        public volatile long lastBusiness = System.nanoTime();
        public volatile boolean syncActive;
        public volatile long connectedAt;
        public final boolean initiator;

        private final SSLSocket sock;
        private final InputStream in;
        private final OutputStream out;
        private final Object sendLock = new Object();
        private final AtomicBoolean closed = new AtomicBoolean(false);
        private final ConcurrentHashMap<String, Pending> pending = new ConcurrentHashMap<>();
        private final CountDownLatch peerReady = new CountDownLatch(1);
        private volatile String peerFp;
        private volatile boolean closeAfterReply;
        private volatile String pendingLocalCode;
        private volatile String pendingLocalMsg;
        private volatile String certFingerprint;

        PeerConnection(SSLSocket sock, boolean initiator, String peerIp, int peerPort, String tlsPeerFp) {
            this.sock = sock;
            this.initiator = initiator;
            this.peerIp = peerIp;
            this.peerPort = peerPort;
            this.peerFp = tlsPeerFp;
            InputStream i = null;
            OutputStream o = null;
            try {
                i = sock.getInputStream();
                o = sock.getOutputStream();
            } catch (IOException e) {
                Log.w(TAG, "streams unavailable", e);
            }
            this.in = i;
            this.out = o;
            this.certFingerprint = identity.fingerprint;
        }

        public String peerName() {
            JSONObject p = peer;
            return p == null ? "" : p.optString("name");
        }

        public String peerPlatform() {
            JSONObject p = peer;
            return p == null ? "" : p.optString("platform");
        }

        public String peerUuid() {
            JSONObject p = peer;
            return p == null ? "" : p.optString("uuid");
        }

        public JSONObject snapshot() {
            JSONObject o = new JSONObject();
            JSONObject p = peer;
            try {
                o.put("conn_id", connId);
                o.put("state", state);
                o.put("initiator", initiator);
                o.put("peer", p == null ? JSONObject.NULL : json("uuid", p.optString("uuid"),
                        "name", p.optString("name"), "platform", p.optString("platform")));
                o.put("peer_ip", peerIp == null ? "" : peerIp);
                o.put("peer_port", peerPort);
                o.put("error_code", errorCode == null ? "" : errorCode);
                o.put("error_message", errorMessage == null ? "" : errorMessage);
                o.put("sync_active", syncActive);
            } catch (Exception ignored) {
            }
            return o;
        }

        void touchBusiness() {
            lastBusiness = System.nanoTime();
        }

        void start() {
            Thread reader = new Thread(this::readerLoop, "ls-read-" + connId);
            reader.start();
            Thread hs = new Thread(this::handshakeLoop, "ls-hs-" + connId);
            hs.start();
        }

        // ---------------- framing
        private void sendFrame(int opcode, byte[] payload) throws IOException {
            if (out == null) throw new IOException("no output stream");
            synchronized (sendLock) {
                ByteArrayOutputStream frame = new ByteArrayOutputStream(payload.length + 14);
                frame.write(0x80 | (opcode & 0x0f));
                int n = payload.length;
                int maskBit = initiator ? 0x80 : 0;
                if (n < 126) {
                    frame.write(maskBit | n);
                } else if (n < 65536) {
                    frame.write(maskBit | 126);
                    frame.write((n >>> 8) & 0xff);
                    frame.write(n & 0xff);
                } else {
                    frame.write(maskBit | 127);
                    for (int i = 7; i >= 0; i--) frame.write((int) (((long) n >>> (8 * i)) & 0xff));
                }
                if (initiator) {
                    byte[] mask = new byte[4];
                    new SecureRandom().nextBytes(mask);
                    frame.write(mask, 0, 4);
                    for (int i = 0; i < n; i++) frame.write(payload[i] ^ mask[i & 3]);
                } else {
                    frame.write(payload, 0, n);
                }
                out.write(frame.toByteArray());
                out.flush();
            }
        }

        private void sendText(String text) throws IOException {
            sendFrame(0x1, text.getBytes(StandardCharsets.UTF_8));
        }

        private void sendMessage(String type, JSONObject data, String requestId) throws IOException {
            String rid = requestId != null ? requestId : UUID.randomUUID().toString();
            JSONObject env = json("protocol_version", PROTOCOL_VERSION, "type", type, "request_id", rid,
                    "timestamp", System.currentTimeMillis() / 1000L,
                    "data", data == null ? new JSONObject() : data);
            sendText(env.toString());
        }

        private byte[] readN(int n) throws IOException {
            byte[] b = new byte[n];
            int off = 0;
            while (off < n) {
                int r = in.read(b, off, n - off);
                if (r < 0) throw new EOFException("eof");
                off += r;
            }
            return b;
        }

        private void readerLoop() {
            try {
                while (!closed.get()) {
                    int b1 = in.read();
                    if (b1 < 0) throw new EOFException("eof");
                    int b2 = in.read();
                    if (b2 < 0) throw new EOFException("eof");
                    int opcode = b1 & 0x0f;
                    boolean masked = (b2 & 0x80) != 0;
                    long len = b2 & 0x7f;
                    if (len == 126) {
                        byte[] l = readN(2);
                        len = ((l[0] & 0xff) << 8) | (l[1] & 0xff);
                    } else if (len == 127) {
                        byte[] l = readN(8);
                        len = 0;
                        for (int i = 0; i < 8; i++) len = (len << 8) | (l[i] & 0xffL);
                    }
                    if (len > 8L * 1024 * 1024) throw new IOException("frame too large");
                    byte[] mask = masked ? readN(4) : null;
                    byte[] payload = len > 0 ? readN((int) len) : new byte[0];
                    if (masked) for (int i = 0; i < payload.length; i++) payload[i] ^= mask[i & 3];
                    if (opcode == 0x9) { // ping
                        try {
                            sendFrame(0xA, payload);
                        } catch (Exception ignored) {
                        }
                        continue;
                    }
                    if (opcode == 0xA) continue;
                    if (opcode == 0x8) {
                        close(pendingLocalCode != null ? pendingLocalCode : ERR_CONNECTION_CLOSED,
                                pendingLocalMsg != null ? pendingLocalMsg : "对端关闭了连接", false);
                        return;
                    }
                    if (opcode != 0x1) continue;
                    handleIncoming(new String(payload, StandardCharsets.UTF_8));
                }
            } catch (Exception e) {
                if (!closed.get()) {
                    Log.w(TAG, "reader error " + connId + ": " + e, e);
                }
                close(pendingLocalCode != null ? pendingLocalCode : ERR_CONNECTION_CLOSED,
                        pendingLocalMsg != null ? pendingLocalMsg : "连接中断", false);
            }
        }

        private void handleIncoming(String text) {
            JSONObject msg;
            try {
                msg = new JSONObject(text);
            } catch (Exception e) {
                try {
                    sendMessage("error", json("code", ERR_INVALID_MESSAGE, "message", "invalid json"), null);
                } catch (Exception ignored) {
                }
                return;
            }
            String mtype = msg.optString("type");
            String rid = msg.optString("request_id");
            if (msg.optInt("protocol_version", -1) != PROTOCOL_VERSION) {
                try {
                    sendMessage("error", json("code", ERR_PROTOCOL, "message", "protocol_version unsupported"),
                            rid.isEmpty() ? null : rid);
                } catch (Exception ignored) {
                }
                close(ERR_PROTOCOL, "协议版本不兼容", true);
                return;
            }
            JSONObject data = msg.optJSONObject("data");
            if (data == null) data = new JSONObject();
            if ("ping".equals(mtype)) {
                try {
                    sendMessage("pong", json("echo", data.optString("seq")), rid);
                } catch (Exception ignored) {
                }
                return;
            }
            if ("pong".equals(mtype)) {
                resolvePending(rid, new Resp("pong", data));
                return;
            }
            if (resolvePending(rid, new Resp(mtype, data))) {
                if (!"device_info".equals(mtype) && !"verify_identity".equals(mtype)) touchBusiness();
                return;
            }
            if ("error".equals(mtype)) {
                close(data.optString("code", ERR_INTERNAL), data.optString("message", ""), true);
                return;
            }
            if ("pair_reject".equals(mtype)) {
                close(ERR_USER_REJECTED, data.optString("message", "对方取消了配对"), true);
                return;
            }
            Resp reply = LanSync.this.handleMessage(this, mtype, data);
            if (reply != null) {
                try {
                    sendMessage(reply.type, reply.data, rid);
                } catch (Exception e) {
                    close(ERR_CONNECTION_CLOSED, "连接中断", false);
                    return;
                }
            }
            if (!"device_info".equals(mtype) && !"verify_identity".equals(mtype)
                    && !"pair_accept".equals(mtype) && !"pair_reject".equals(mtype) && !"error".equals(mtype)) {
                touchBusiness();
            }
            if (closeAfterReply) {
                closeAfterReply = false;
                final String c = pendingLocalCode != null ? pendingLocalCode : ERR_USER_REJECTED;
                final String m = pendingLocalMsg != null ? pendingLocalMsg : "接收方拒绝配对";
                Thread t = new Thread(() -> {
                    try {
                        Thread.sleep(400);
                    } catch (InterruptedException ignored) {
                    }
                    close(c, m, true);
                }, "ls-delayed-close");
                t.start();
            }
        }

        // ---------------- pending requests
        private boolean resolvePending(String rid, Resp r) {
            if (rid == null || rid.isEmpty()) return false;
            Pending p = pending.get(rid);
            if (p == null) return false;
            p.resolve(r);
            return true;
        }

        private Resp request(String type, JSONObject data, long timeoutMs) throws SyncException {
            String rid = UUID.randomUUID().toString();
            Pending p = new Pending();
            pending.put(rid, p);
            try {
                try {
                    sendMessage(type, data, rid);
                } catch (Exception e) {
                    throw new SyncException(ERR_CONNECTION_CLOSED, String.valueOf(e.getMessage()));
                }
                if (closed.get()) throw new SyncException(ERR_CONNECTION_CLOSED, "连接已关闭");
                boolean ok;
                try {
                    ok = p.latch.await(timeoutMs, TimeUnit.MILLISECONDS);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new SyncException(ERR_INTERNAL, "interrupted");
                }
                if (!ok) throw new SyncException(ERR_TIMEOUT, "等待 " + type + " 响应超时");
                if (p.error != null) throw p.error;
                if (p.resp == null) throw new SyncException(ERR_CONNECTION_CLOSED, "连接已关闭");
                return p.resp;
            } finally {
                pending.remove(rid);
            }
        }

        // ---------------- handshake
        private void setState(String st) {
            state = st;
            notifyChanged();
        }

        private void handshakeLoop() {
            try {
                setState(CONN_AUTHENTICATING);
                Resp r = request("device_info", localInfo(), requestTimeoutMs);
                if (!"device_info".equals(r.type)) throw new SyncException(ERR_INVALID_MESSAGE, "expected device_info");
                JSONObject p = validatePeer(r.data);
                peer = p;
                peerFp = p.optString("fingerprint");
                if (peerPort <= 0) peerPort = p.optInt("port", 0);
                peerReady.countDown();
                if (!pairSupported(PLATFORM_ANDROID, p.optString("platform"))) {
                    try {
                        sendMessage("error", json("code", ERR_UNSUPPORTED_PLATFORM,
                                "message", "peer platform=" + p.optString("platform")), null);
                    } catch (Exception ignored) {
                    }
                    throw new SyncException(ERR_UNSUPPORTED_PLATFORM, "peer platform=" + p.optString("platform"));
                }
                verifyPeerIdentity();
                DeviceRow dev = dbDeviceGet(p.optString("uuid"));
                boolean already = dev != null && dev.paired && peerFp.equals(dev.fingerprint);
                if (already) {
                    dbTouch(p.optString("uuid"), peerIp, peerPort);
                    markConnected();
                } else if (initiator) {
                    boolean changed = dev != null && dev.fingerprint != null && !dev.fingerprint.isEmpty()
                            && !dev.fingerprint.equals(peerFp);
                    pairAsInitiator(changed);
                }
                // responder (not initiator) waits for pair_request in handlePairRequest()
            } catch (SyncException e) {
                Log.w(TAG, "handshake rejected " + connId + ": " + e.code + " " + e.getMessage());
                close(e.code, e.getMessage(), true);
            } catch (Exception e) {
                Log.w(TAG, "handshake error " + connId, e);
                close(ERR_CONNECTION_CLOSED, String.valueOf(e.getMessage()), true);
            }
        }

        private JSONObject validatePeer(JSONObject data) throws SyncException {
            for (String k : new String[]{"uuid", "name", "platform", "version", "protocol", "port", "cert"}) {
                if (!data.has(k)) throw new SyncException(ERR_INVALID_MESSAGE, "device_info missing " + k);
            }
            byte[] certDer;
            X509Certificate cert;
            try {
                certDer = b64d(data.getString("cert"));
                CertificateFactory cf = CertificateFactory.getInstance("X.509");
                cert = (X509Certificate) cf.generateCertificate(new ByteArrayInputStream(certDer));
            } catch (Exception e) {
                throw new SyncException(ERR_INVALID_MESSAGE, "bad cert");
            }
            String fp = hex(sha256(certDer));
            if (peerFp != null && !peerFp.isEmpty() && !fp.equals(peerFp)) {
                throw new SyncException(ERR_IDENTITY, "证书指纹与 TLS 对端不一致");
            }
            if (data.optInt("protocol", -1) != PROTOCOL_VERSION) {
                throw new SyncException(ERR_PROTOCOL, "protocol=" + data.opt("protocol"));
            }
            String platform = data.optString("platform");
            if (!PLATFORM_ANDROID.equals(platform) && !PLATFORM_WINDOWS.equals(platform)) {
                throw new SyncException(ERR_UNSUPPORTED_PLATFORM, "platform=" + platform);
            }
            if (initiator && PLATFORM_WINDOWS.equals(platform)) {
                // The phone never initiates connections to the PC tool; PC always dials in.
                throw new SyncException(ERR_UNSUPPORTED_PLATFORM, "Windows 工具端仅支持由 PC 发起连接");
            }
            JSONObject p = new JSONObject();
            try {
                p.put("uuid", data.getString("uuid"));
                p.put("name", data.getString("name"));
                p.put("platform", platform);
                p.put("version", data.optString("version"));
                p.put("protocol", PROTOCOL_VERSION);
                p.put("port", data.optInt("port", 0));
                p.put("fingerprint", fp);
                p.put("cert_fp", fp);
            } catch (Exception e) {
                throw new SyncException(ERR_INVALID_MESSAGE, "bad device_info");
            }
            this.peerCert = cert;
            return p;
        }

        private volatile X509Certificate peerCert;

        private void verifyPeerIdentity() throws SyncException {
            String nonce = randomHex(16);
            Resp r = request("verify_identity", json("nonce", nonce), requestTimeoutMs);
            if (!"verify_identity".equals(r.type)) throw new SyncException(ERR_INVALID_MESSAGE, "expected verify_identity");
            try {
                byte[] sig = b64d(r.data.optString("signature"));
                Signature v = Signature.getInstance("SHA256withRSA");
                v.initVerify(peerCert.getPublicKey());
                v.update(nonce.getBytes(StandardCharsets.US_ASCII));
                if (!v.verify(sig)) throw new SyncException(ERR_IDENTITY, "对端未能证明私钥持有");
            } catch (SyncException e) {
                throw e;
            } catch (Exception e) {
                throw new SyncException(ERR_IDENTITY, "签名校验失败");
            }
        }

        private PLView pairView() {
            JSONObject p = peer;
            return new PLView(p == null ? "" : p.optString("name"), p == null ? "" : p.optString("platform"),
                    p == null ? "" : p.optString("uuid"), peerIp, peerPort);
        }

        private boolean askUser(String code, boolean changed, boolean incoming) {
            PLView v = pairView();
            PairPrompt prompt = new PairPrompt(connId, v.name, v.platform, v.ip, v.uuid, code, changed, incoming);
            final Listener l = listener;
            if (l == null) return false;
            mainHandler.post(() -> l.onPairRequest(prompt));
            return prompt.await(pairTimeoutMs);
        }

        private static String pairCode(String nonce, String fpA, String fpB) {
            String a = fpA.compareTo(fpB) <= 0 ? fpA : fpB;
            String b = fpA.compareTo(fpB) <= 0 ? fpB : fpA;
            String src = "music-sync-pair|v1|" + nonce + "|" + a + "|" + b;
            byte[] d = sha256(src.getBytes(StandardCharsets.US_ASCII));
            long v = ((d[0] & 0xffL) << 24) | ((d[1] & 0xffL) << 16) | ((d[2] & 0xffL) << 8) | (d[3] & 0xffL);
            return String.format(Locale.US, "%06d", v % 1000000L);
        }

        private void pairAsInitiator(boolean changed) throws SyncException {
            String nonce = randomHex(8);
            String code = pairCode(nonce, identity.fingerprint, peerFp);
            if (!askUser(code, changed, false)) {
                try {
                    sendMessage("pair_reject", json("code", ERR_USER_REJECTED, "message", "发起方取消配对"), null);
                } catch (Exception ignored) {
                }
                throw new SyncException(ERR_USER_REJECTED, "已取消配对");
            }
            Resp r;
            try {
                r = request("pair_request", json("nonce", nonce, "confirm_code", code, "device", localInfo()),
                        pairTimeoutMs);
            } catch (SyncException e) {
                if (ERR_TIMEOUT.equals(e.code)) {
                    throw new SyncException(ERR_USER_REJECTED, "对方未在限定时间内确认配对");
                }
                throw e;
            }
            if ("pair_reject".equals(r.type)) {
                throw new SyncException(r.data.optString("code", ERR_USER_REJECTED), r.data.optString("message", ""));
            }
            if (!"pair_accept".equals(r.type)) throw new SyncException(ERR_INVALID_MESSAGE, "expected pair_accept");
            if (!nonce.equals(r.data.optString("nonce")) || !code.equals(r.data.optString("confirm_code"))) {
                throw new SyncException(ERR_PAIR_MISMATCH, "pair_accept 校验失败");
            }
            dbPair(peer, peerIp, peerPort, peerFp);
            notifyChanged();
            markConnected();
        }

        Resp handlePairRequest(JSONObject data) {
            try {
                peerReady.await(requestTimeoutMs, TimeUnit.MILLISECONDS);
            } catch (InterruptedException ignored) {
            }
            JSONObject p = peer;
            if (p == null) {
                return new Resp("pair_reject", json("code", ERR_INVALID_MESSAGE, "message", "device info not exchanged"));
            }
            String nonce = data.optString("nonce");
            String code = data.optString("confirm_code");
            String expected = pairCode(nonce, identity.fingerprint, peerFp);
            if (nonce.isEmpty() || !expected.equals(code)) {
                return new Resp("pair_reject", json("code", ERR_PAIR_MISMATCH, "message", "确认码不一致"));
            }
            DeviceRow dev = dbDeviceGet(p.optString("uuid"));
            boolean changed = dev != null && dev.fingerprint != null && !dev.fingerprint.isEmpty()
                    && !dev.fingerprint.equals(peerFp);
            if (!askUser(expected, changed, true)) {
                pendingLocalCode = ERR_USER_REJECTED;
                pendingLocalMsg = "接收方拒绝配对";
                closeAfterReply = true;
                return new Resp("pair_reject", json("code", ERR_USER_REJECTED, "message", "接收方拒绝配对"));
            }
            dbPair(p, peerIp, peerPort, peerFp);
            notifyChanged();
            markConnected();
            return new Resp("pair_accept", json("nonce", nonce, "confirm_code", expected));
        }

        private void markConnected() {
            connectedAt = System.currentTimeMillis() / 1000L;
            lastBusiness = System.nanoTime();
            setState(CONN_CONNECTED);
            Thread hb = new Thread(this::heartbeatLoop, "ls-hb-" + connId);
            hb.start();
            Thread idle = new Thread(this::idleLoop, "ls-idle-" + connId);
            idle.start();
        }

        private void heartbeatLoop() {
            long interval = heartbeatMs;
            if (interval <= 0) return;
            int misses = 0;
            while (!closed.get()) {
                try {
                    Thread.sleep(interval);
                } catch (InterruptedException e) {
                    return;
                }
                if (closed.get() || !CONN_CONNECTED.equals(state)) return;
                try {
                    Resp r = request("ping", json("seq", randomHex(4)),
                            Math.max(1000L, Math.min(10000L, interval)));
                    if ("pong".equals(r.type)) misses = 0;
                    else misses++;
                } catch (SyncException e) {
                    if (ERR_TIMEOUT.equals(e.code)) misses++;
                    else return;
                }
                if (misses >= 2) {
                    close(ERR_HEARTBEAT_TIMEOUT, "心跳超时", true);
                    return;
                }
            }
        }

        private void idleLoop() {
            long idle = idleTimeoutMs;
            if (idle <= 0) return;
            long tick = Math.max(20L, Math.min(1000L, idle / 10));
            while (!closed.get()) {
                try {
                    Thread.sleep(tick);
                } catch (InterruptedException e) {
                    return;
                }
                if (closed.get() || !CONN_CONNECTED.equals(state)) return;
                if (syncActive) {
                    lastBusiness = System.nanoTime();
                    continue;
                }
                long elapsedMs = (System.nanoTime() - lastBusiness) / 1_000_000L;
                if (elapsedMs >= idle) {
                    close(ERR_IDLE_TIMEOUT, "空闲超时", true);
                    return;
                }
            }
        }

        void close(String code, String message, boolean sendClose) {
            if (!closed.compareAndSet(false, true)) return;
            Log.i(TAG, "close " + connId + " code=" + code + " msg=" + message + " sendClose=" + sendClose);
            state = CONN_CLOSING;
            errorCode = code == null ? "" : code;
            errorMessage = message == null ? "" : message;
            if (sendClose) {
                try {
                    sendFrame(0x8, new byte[0]);
                } catch (Exception ignored) {
                }
            }
            try {
                sock.close();
            } catch (Exception ignored) {
            }
            SyncException err = new SyncException(code == null ? ERR_CONNECTION_CLOSED : code, message);
            for (Pending p : pending.values()) p.fail(err);
            state = CONN_DISCONNECTED;
            LanSync.this.notifyConnClosed(this, errorCode, errorMessage);
        }
    }

    private static final class PLView {
        final String name, platform, uuid, ip;
        final int port;

        PLView(String name, String platform, String uuid, String ip, int port) {
            this.name = name;
            this.platform = platform;
            this.uuid = uuid;
            this.ip = ip;
            this.port = port;
        }
    }

    private static final class Pending {
        final CountDownLatch latch = new CountDownLatch(1);
        volatile Resp resp;
        volatile SyncException error;

        void resolve(Resp r) {
            resp = r;
            latch.countDown();
        }

        void fail(SyncException e) {
            error = e;
            latch.countDown();
        }
    }

    private static void closeQuietly(Socket s) {
        if (s == null) return;
        try {
            s.close();
        } catch (Exception ignored) {
        }
    }
}
