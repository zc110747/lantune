package com.musicplayer;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.SpannableString;
import android.text.Spanned;
import android.text.style.RelativeSizeSpan;
import android.text.style.StyleSpan;
import android.text.style.TypefaceSpan;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.List;

/**
 * LAN sync screen (phase 1): local identity, exploration switch, discovered / paired
 * devices, manual IP connect and current connection status.
 */
public class SyncActivity extends Activity implements LanSync.Listener {
    private LanSync sync;
    private LinearLayout discBox;
    private LinearLayout pairBox;
    private TextView localName;
    private TextView localMeta;
    private TextView localUuid;
    private TextView localPort;
    private TextView discHint;
    private TextView syncStateView;
    private TextView syncNowBtn;
    private TextView statusView;
    private Switch exploreSwitch;
    private EditText ipInput;
    private EditText portInput;
    private boolean suppressSwitch;
    private String lastKey = "";
    private String lastNotice = "";
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        setTheme(AppTheme.themeRes(this));
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_sync);

        sync = LanSync.get(this);
        discBox = findViewById(R.id.syncDiscBox);
        pairBox = findViewById(R.id.syncPairBox);
        localName = findViewById(R.id.syncLocalName);
        localMeta = findViewById(R.id.syncLocalMeta);
        localUuid = findViewById(R.id.syncLocalUuid);
        localPort = findViewById(R.id.syncLocalPort);
        discHint = findViewById(R.id.syncDiscHint);
        syncStateView = findViewById(R.id.syncSyncState);
        syncNowBtn = findViewById(R.id.syncNowBtn);
        statusView = findViewById(R.id.syncStatus);
        exploreSwitch = findViewById(R.id.syncExploreSwitch);
        ipInput = findViewById(R.id.syncIpInput);
        portInput = findViewById(R.id.syncPortInput);

        findViewById(R.id.btnSyncBack).setOnClickListener(v -> finish());
        exploreSwitch.setOnCheckedChangeListener((buttonView, isChecked) -> {
            if (suppressSwitch) return;
            sync.setExplore(isChecked);
            lastNotice = isChecked ? "已打开设备探索" : "已关闭设备探索（已有连接保留）";
            refresh(true);
        });
        findViewById(R.id.syncConnectBtn).setOnClickListener(v -> manualConnect());
        syncNowBtn.setOnClickListener(v -> startSyncNow());
        portInput.setText(String.valueOf(LanSync.DEFAULT_PORT));

        applyStaticInfo();
        sync.setListener(this);
        try {
            sync.start();
        } catch (RuntimeException e) {
            lastNotice = "启动失败：" + e.getMessage();
            toast(lastNotice);
        }
        refresh(true);
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (sync != null) {
            sync.setListener(this);
            refresh(true);
        }
    }

    @Override
    protected void onDestroy() {
        if (sync != null) sync.setListener(null);
        super.onDestroy();
    }

    private void applyStaticInfo() {
        localName.setText(sync.localName());
        localMeta.setText("Android · 协议 v" + LanSync.PROTOCOL_VERSION + " · 版本 " + LanSync.APP_VERSION);
        localUuid.setText("UUID " + sync.localUuid());
        discHint.setText("同一局域网自动发现（mDNS _music-sync._tcp）· 仅显示 Android 设备");
        suppressSwitch = true;
        exploreSwitch.setChecked(sync.isExplore());
        suppressSwitch = false;
    }

    // ------------------------------------------------------------------ callbacks (main thread)

    @Override
    public void onSyncChanged() {
        refresh(false);
    }

    @Override
    public void onSyncNotice(String text) {
        lastNotice = text;
        toast(text);
        refresh(false);
    }

    @Override
    public void onPairRequest(final LanSync.PairPrompt p) {
        String head = "「" + p.peerName + "」（" + LanSync.platformLabel(p.peerPlatform) + "）"
                + (p.incoming ? "请求与您配对" : "等待您确认配对");
        String msg = head + "\n\nIP 地址：" + (p.peerIp == null || p.peerIp.isEmpty() ? "未知" : p.peerIp)
                + "\n设备 UUID：" + p.peerUuid
                + (p.changed ? "\n\n注意：该设备的身份证书已变化，请确认是您自己的设备。" : "")
                + "\n\n确认码（两端应显示一致）：\n" + p.code
                + "\n\n请核对后选择「接受配对」或「拒绝」。";
        SpannableString ss = new SpannableString(msg);
        int idx = msg.lastIndexOf(p.code);
        if (idx >= 0) {
            ss.setSpan(new RelativeSizeSpan(2.4f), idx, idx + p.code.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            ss.setSpan(new StyleSpan(Typeface.BOLD), idx, idx + p.code.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            ss.setSpan(new TypefaceSpan("monospace"), idx, idx + p.code.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        }
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("配对确认")
                .setMessage(ss)
                .setPositiveButton("接受配对", (d, w) -> p.respond(true))
                .setNegativeButton("拒绝", (d, w) -> p.respond(false))
                .setOnCancelListener(d -> p.respond(false))
                .show();
    }

    // ------------------------------------------------------------------ manual connect

    private void startSyncNow() {
        String err = sync.startSync();
        if (err != null && !err.isEmpty()) {
            lastNotice = err;
            toast(err);
        }
        refresh(true);
    }

    private void manualConnect() {
        String host = ipInput.getText().toString().trim();
        if (host.isEmpty()) {
            toast("请输入对端 IP 地址");
            return;
        }
        int p;
        try {
            p = Integer.parseInt(portInput.getText().toString().trim());
        } catch (Exception e) {
            toast("端口必须是数字");
            return;
        }
        if (p < 1 || p > 65535) {
            toast("端口范围无效（1-65535）");
            return;
        }
        for (LanSync.DeviceRow r : sync.pairedDevices()) {
            if (LanSync.PLATFORM_WINDOWS.equals(r.platform)
                    && (host.equals(r.currentIp) || host.equals(r.lastIp))) {
                toast("PC 工具端仅支持由 PC 发起连接");
                return;
            }
        }
        if (!sync.isStarted()) {
            try {
                sync.start();
            } catch (RuntimeException e) {
                toast("启动失败：" + e.getMessage());
                return;
            }
        }
        lastNotice = "正在连接 " + host + ":" + p + " …";
        sync.connect(host, p);
        refresh(true);
    }

    // ------------------------------------------------------------------ refresh

    private void refresh(boolean force) {
        if (sync == null) return;
        suppressSwitch = true;
        if (exploreSwitch.isChecked() != sync.isExplore()) exploreSwitch.setChecked(sync.isExplore());
        suppressSwitch = false;
        localPort.setText("TCP 端口 " + sync.port() + " · 服务" + (sync.isStarted() ? "运行中" : "未启动")
                + " · 探索" + (sync.isExplore() ? "开" : "关"));

        List<LanSync.DeviceInfo> disc = sync.discoveredDevices(true);
        List<LanSync.DeviceRow> paired = sync.pairedDevices();
        List<LanSync.PeerConnection> conns = sync.connections();

        StringBuilder key = new StringBuilder();
        for (LanSync.DeviceInfo d : disc) {
            key.append(d.uuid).append('|').append(d.online).append('|').append(d.host).append('|')
                    .append(d.port).append('|').append(d.name).append(';');
        }
        key.append('#');
        for (LanSync.DeviceRow r : paired) {
            key.append(r.id).append('|').append(r.online).append('|').append(r.currentIp).append('|')
                    .append(r.currentPort).append('|').append(r.name).append(';');
        }
        key.append('#');
        for (LanSync.PeerConnection c : conns) {
            key.append(c.connId).append('|').append(c.state).append('|').append(c.peerUuid()).append(';');
        }
        if (force || !key.toString().equals(lastKey)) {
            lastKey = key.toString();
            rebuildLists(disc, paired);
        }

        LanSync.PeerConnection connected = null;
        LanSync.PeerConnection busy = null;
        for (LanSync.PeerConnection c : conns) {
            if (LanSync.CONN_CONNECTED.equals(c.state)) connected = c;
            else if (LanSync.CONN_CONNECTING.equals(c.state) || LanSync.CONN_AUTHENTICATING.equals(c.state)
                    || LanSync.CONN_CLOSING.equals(c.state)) busy = c;
        }
        String text;
        JSONObject syncSt = sync.syncState();
        boolean syncActive = syncSt.optBoolean("active", false);
        String syncMsg = syncSt.optString("message", "");
        boolean occupied = connected != null || busy != null;
        TextView manualBtn = findViewById(R.id.syncConnectBtn);
        manualBtn.setEnabled(!occupied);
        manualBtn.setClickable(!occupied);
        manualBtn.setAlpha(occupied ? 0.45f : 1f);
        manualBtn.setText(busy != null && connected == null ? "连接中…" : "连接");
        boolean pcLinked = connected != null && LanSync.PLATFORM_WINDOWS.equals(connected.peerPlatform());
        if (connected != null) {
            text = "已连接：" + connected.peerName() + "（" + LanSync.platformLabel(connected.peerPlatform())
                    + "）· 心跳 " + (LanSync.HEARTBEAT_MS / 1000) + "s · 业务空闲 "
                    + (LanSync.IDLE_TIMEOUT_MS / 60000) + " 分钟自动断开（"
                    + (pcLinked ? "PC 工具端将自行拉取本机音乐，手机端无需同步"
                                : "点击「同步」将本机音乐发送到该设备") + "）";
        } else if (busy != null) {
            String nm = busy.peerName();
            text = "连接中：" + (nm.isEmpty() ? busy.peerIp : nm) + " · 状态 " + busy.state;
        } else {
            text = "未连接";
            String detail = lastNotice.isEmpty() ? sync.lastErrorText() : lastNotice;
            if (!detail.isEmpty()) text += " · " + detail;
        }
        statusView.setText(text);
        syncStateView.setText(syncMsg);
        boolean canSync = connected != null && !pcLinked && !syncActive;
        syncNowBtn.setEnabled(canSync);
        syncNowBtn.setClickable(canSync);
        syncNowBtn.setAlpha(canSync ? 1f : 0.45f);
        syncNowBtn.setText(syncActive ? "同步中…" : "同步");
    }

    private void rebuildLists(List<LanSync.DeviceInfo> disc, List<LanSync.DeviceRow> paired) {
        discBox.removeAllViews();
        pairBox.removeAllViews();
        boolean occupied = sync.hasConnection();
        if (disc.isEmpty()) {
            discBox.addView(placeholder("正在搜索局域网设备…（也可在下方手动输入 IP 连接）"));
        }
        for (final LanSync.DeviceInfo d : disc) {
            String sub = d.host + ":" + d.port + " · " + (d.online ? "在线" : "离线")
                    + " · " + LanSync.platformLabel(d.platform);
            LanSync.PeerConnection c = sync.connectedTo(d.uuid);
            LanSync.PeerConnection active = sync.activeFor(d.uuid);
            String badge = c != null ? "已连接" : "未连接";
            View row;
            if (c != null) {
                row = makeRow(d.name + "（" + LanSync.platformLabel(d.platform) + "）", sub, badge,
                        "断开", () -> sync.disconnect(c.connId), null, null);
            } else if (active != null) {
                row = makeRow(d.name + "（" + LanSync.platformLabel(d.platform) + "）", sub, badge,
                        "连接中…", null, null, null);
            } else {
                row = makeRow(d.name + "（" + LanSync.platformLabel(d.platform) + "）", sub, badge,
                        "连接", occupied ? null : () -> connectTo(d.uuid, d.host, d.port), null, null);
            }
            discBox.addView(row);
        }
        if (paired.isEmpty()) {
            pairBox.addView(placeholder("还没有已配对设备。点击发现的设备，或手动输入 IP 发起首次配对。"));
        }
        for (final LanSync.DeviceRow r : paired) {
            String ip = r.currentIp == null || r.currentIp.isEmpty() ? r.lastIp : r.currentIp;
            if (ip == null) ip = "";
            int p = r.currentPort > 0 ? r.currentPort : r.lastPort;
            String sub = (ip.isEmpty() ? "尚无地址" : ip + ":" + p) + " · " + (r.online ? "在线" : "离线")
                    + " · UUID " + (r.id.length() > 8 ? r.id.substring(0, 8) : r.id) + "…";
            LanSync.PeerConnection c = sync.connectedTo(r.id);
            LanSync.PeerConnection active = sync.activeFor(r.id);
            String badge = c != null ? "已连接" : "未连接";
            String title = r.name + "（" + LanSync.platformLabel(r.platform) + "）";
            View row;
            if (LanSync.PLATFORM_WINDOWS.equals(r.platform)) {
                // Paired PC tools are managed only from the PC; no connect/disconnect/sync here.
                row = makeRow(title, sub, badge, null, null,
                        "解除配对", () -> confirmRemovePair(r.id, r.name));
            } else if (c != null) {
                row = makeRow(r.name + "（" + LanSync.platformLabel(r.platform) + "）", sub, badge,
                        "断开", () -> sync.disconnect(c.connId),
                        "解除配对", () -> confirmRemovePair(r.id, r.name));
            } else if (active != null) {
                row = makeRow(r.name + "（" + LanSync.platformLabel(r.platform) + "）", sub, badge,
                        "连接中…", null, "解除配对", () -> confirmRemovePair(r.id, r.name));
            } else {
                final String host = ip;
                final int port = p;
                row = makeRow(r.name + "（" + LanSync.platformLabel(r.platform) + "）", sub, badge,
                        "连接", occupied ? null : () -> connectTo(r.id, host, port),
                        "解除配对", () -> confirmRemovePair(r.id, r.name));
            }
            pairBox.addView(row);
        }
    }

    private void connectTo(String uuid, String host, int port) {
        if (host == null || host.isEmpty() || port <= 0) {
            toast("该设备暂无可用的 IP / 端口，请等待重新发现或手动连接");
            return;
        }
        lastNotice = "正在连接 " + host + ":" + port + " …";
        sync.connect(host, port);
        refresh(true);
    }

    private void confirmRemovePair(final String uuid, final String name) {
        new AlertDialog.Builder(this, AppTheme.dialogThemeRes(this))
                .setTitle("解除配对")
                .setMessage("将删除与「" + name + "」的配对记录（不会删除任何音乐文件），确定吗？")
                .setPositiveButton("解除配对", (d, w) -> {
                    sync.removePairing(uuid);
                    lastNotice = "已解除与「" + name + "」的配对";
                    refresh(true);
                })
                .setNegativeButton("取消", null)
                .show();
    }

    // ------------------------------------------------------------------ view helpers

    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private TextView placeholder(String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        t.setTextColor(AppTheme.color(this, R.attr.appMuted));
        t.setPadding(dp(2), dp(8), dp(2), dp(4));
        return t;
    }

    private TextView actionButton(String text, Runnable onClick) {
        TextView b = new TextView(this);
        b.setText(text);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        b.setTextColor(AppTheme.color(this, R.attr.appText));
        b.setBackgroundResource(R.drawable.bg_btn_pill);
        b.setPadding(dp(14), dp(7), dp(14), dp(7));
        b.setClickable(true);
        b.setFocusable(true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = dp(6);
        b.setLayoutParams(lp);
        if (onClick != null) {
            b.setOnClickListener(v -> onClick.run());
        } else {
            b.setAlpha(0.45f);
            b.setClickable(false);
            b.setFocusable(false);
        }
        return b;
    }

    private View makeRow(String title, String sub, String badge, String action1, Runnable r1,
                         String action2, Runnable r2) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setBackgroundResource(R.drawable.bg_card);
        row.setPadding(dp(12), dp(10), dp(10), dp(10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(8);
        row.setLayoutParams(lp);

        LinearLayout left = new LinearLayout(this);
        left.setOrientation(LinearLayout.VERTICAL);
        row.addView(left, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        TextView t = new TextView(this);
        t.setText(title);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setTextColor(AppTheme.color(this, R.attr.appText));
        left.addView(t);

        TextView s = new TextView(this);
        s.setText(sub);
        s.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        s.setTextColor(AppTheme.color(this, R.attr.appMuted));
        left.addView(s);

        if (badge != null && !badge.isEmpty()) {
            TextView b = new TextView(this);
            b.setText(badge);
            b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
            b.setPadding(dp(8), dp(3), dp(8), dp(3));
            if ("已连接".equals(badge) || "未连接".equals(badge)) {
                boolean on = "已连接".equals(badge);
                boolean dark = AppTheme.isDark(this);
                int fg = Color.parseColor(on ? (dark ? "#4CC38A" : "#1F9D61")
                        : (dark ? "#FF6B6B" : "#E5484D"));
                int bg = Color.parseColor(on ? (dark ? "#29453B" : "#E6F7EF")
                        : (dark ? "#4A2B2F" : "#FDECEC"));
                GradientDrawable gd = new GradientDrawable();
                gd.setColor(bg);
                gd.setCornerRadius(dp(8));
                b.setBackground(gd);
                b.setTextColor(fg);
                b.setTypeface(Typeface.DEFAULT_BOLD);
            } else {
                b.setTextColor(AppTheme.color(this, R.attr.appTextDim));
                b.setBackgroundResource(R.drawable.bg_btn_pill);
            }
            row.addView(b);
        }
        if (action1 != null) row.addView(actionButton(action1, r1));
        if (action2 != null) row.addView(actionButton(action2, r2));
        return row;
    }

    private void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }
}
