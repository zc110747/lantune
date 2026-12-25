# 数据库设计（SQLite）

两端（桌面 `sync.db`、Android `sync.db`）表结构一致，由 `lan_sync.py` `SCHEMA` 与 `LanSync.java` `createSchema()` 创建。数据库只存身份、设备、索引与任务状态，不存音乐文件本体。

## 1. 阶段 1 已使用

### kv
| 字段 | 类型 | 说明 |
|---|---|---|
| k | TEXT PRIMARY KEY | 键 |
| v | TEXT | 值 |

当前键：
- `device_uuid` / `device_name`（Android；桌面端在 `sync/identity.json`）
- `key_pkcs8`、`cert_der`（Android：Base64 私钥 PKCS#8 与证书 DER；桌面端同样在 `sync/identity.json`）
- `explore`：`"1"` / `"0"`，探索开关持久化

### devices
| 字段 | 类型 | 说明 |
|---|---|---|
| id | TEXT PRIMARY KEY | 对端设备 UUID |
| name | TEXT | 显示名（6 位数字，仅展示） |
| platform | TEXT | `windows` / `android` |
| last_ip | TEXT | 最近连接 IP |
| last_port | INTEGER | 最近连接端口 |
| paired | INTEGER | 是否已配对（0/1） |
| identity_fingerprint | TEXT | 已配对的对端证书 SHA-256（hex） |
| last_seen | INTEGER | 最近成功连接时间（Unix 秒） |
| created_at / updated_at | INTEGER | 时间戳 |

说明：配对记录在删除歌曲、清空播放列表、解除配对以外的操作中均保留；设备离线只更新在线状态（内存发现表），不删除配对记录。

## 2. 阶段 2 预留表（已建表，尚未写入业务数据）

### libraries
`id TEXT PK, name TEXT, created_at INTEGER, updated_at INTEGER` — 逻辑同步库（UUID）。

### library_roots
`id TEXT PK, library_id TEXT, platform TEXT, root_uri TEXT, display_name TEXT, permission_state TEXT, created_at INTEGER` — 每台设备上逻辑库到本地根目录 / Android SAF URI 的映射。

### music_contents
`sha256 TEXT PK, size INTEGER, verified_at INTEGER` — 内容身份（不以 SHA-256 作为本地文件主键）。

### music_entries
`id TEXT PK, library_id TEXT, content_sha256 TEXT, relative_path TEXT, size INTEGER, modified_time INTEGER, source_uri TEXT, scan_state TEXT, scanned_at INTEGER` — 本地文件实例（同内容可多条实例）；索引 `(library_id, relative_path)` 与 `content_sha256`。

### sync_sessions
`id TEXT PK, device_id TEXT, library_id TEXT, status TEXT, plan_id TEXT, total_files INTEGER, completed_files INTEGER, total_bytes INTEGER, transferred_bytes INTEGER, created_at INTEGER, updated_at INTEGER` — 同步会话（每设备对最多一个活动会话）。

### sync_session_files
`id TEXT PK, session_id TEXT, content_sha256 TEXT, direction TEXT, source_path TEXT, target_path TEXT, size INTEGER, transferred_bytes INTEGER, status TEXT, error_code TEXT, updated_at INTEGER` — 单文件任务；索引 `session_id`。

## 3. 事务与一致性（阶段 2 要求）

- 状态更新使用事务；文件提交成功（校验通过 + 正式文件落盘/提交）后才在数据库中标记 `COMPLETED`。
- 启动 / 重连时检查未完成任务与遗留 `.part` 临时文件；临时文件不进入 Manifest。
- 删除配对记录只删 `devices` 行，不删除任何音乐文件或索引缓存（由后续版本按需处理）。
