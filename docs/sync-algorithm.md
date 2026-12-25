# 增量同步算法（已实现手动增量同步；双向合并为后续设计）

> 当前实现（v1.8.3）：**仅用户点击「同步」触发**。Android ↔ Android：向已连接对端单向增量推送本机音乐（PUT）；PC 工具端：从主动连接的 Android 设备增量拉取音乐到本地（GET）。Manifest 通过 `sync_request / sync_accept` 交换，文件通过 `GET/PUT /api/sync/file` 带会话令牌流式传输，`.part` + SHA-256 校验 + 原子提交；不自动同步、不覆盖不删除、不做双向合并。
> 下文 `library_id` / Manifest 分页 / SAF 授权 / 双向合并计划属于阶段 2–3 扩展设计，**已放弃，不实现、不测试**。

## 1. 同步语义

- 当前实现为**单向增量传输**：只传输对端没有的 SHA-256 内容；同路径不同内容在接收方生成 `xxx (from-设备名).ext` 副本，不覆盖、不删除、不传播删除、不做镜像。
- PC 拉取时以 PC 本地清单为基准，手机清单中 SHA-256 未在 PC 出现的才下载；同路径不同内容以 `(from-手机名)` 副本保存；全程 PC 出站连接，无需 Windows 防火墙入站放行。
- 删除语义：设备 A 删除文件后，B 保留；缺少某路径只能解释为"本端没有"，绝不解释为删除命令。扫描不完整（权限失效、目录不可用等）不得推断任何缺失。
- 内容身份与实例分离：`content_id = "sha256:" + SHA-256(bytes)`；同一内容可在同设备多路径、不同设备不同路径存在；`entry_id` 是本机文件实例 UUID，不作为跨设备内容身份。

## 2. 逻辑同步库与路径

- 每台设备可有多个本地根目录，每个根目录映射到某个 `library_id`（`libraries` / `library_roots`）；只有映射到同一 `library_id` 的目录才参与同步。
- Manifest 仅使用相对路径（`/` 分隔、禁止绝对路径、`..`、空路径与控制字符）；Windows 路径不区分大小写，路径冲突检测按跨平台安全策略（大小写折叠比较）执行。
- Android 端通过 SAF 授权 URI 读写，不能假设 URI 是普通路径；扫描/读写全部经 `FileSystemAdapter` 抽象（阶段 2 新增），算法层不直接调用文件 API。

## 3. 扫描与 Manifest 快照

1. 同步开始双方各自扫描已授权且映射到目标 `library_id` 的根目录，过滤支持的扩展名：`.mp3 .flac .wav .m4a .aac .ogg .opus .wma`，跳过临时文件（`.part`）与符号链接循环；只扫描用户授权目录，不扫描整盘/系统目录。
2. 每个文件计算 `size`、`modified_time`、`sha256`；可用 `(size, mtime, 文件系统标识)` 做哈希缓存，但缓存失效或无法确认未变化时必须重算；文件扫描期间被修改则标记不稳定并延后。
3. 每次同步生成快照：`snapshot_id`、起止时间、`complete` 标志、`library_id`。不完整快照不得用于推断缺失/删除，且本次同步中止或仅做安全的新增方向。
4. Manifest 记录：`library_id / entry_id / relative_path / file_name / size / modified_time / sha256 / content_id`，支持 HTTP 分页；阶段 2 通过新增协议消息（`manifest_request / manifest_response`）或 HTTP `/api/manifest?session=&page=` 交换。

## 4. 差异与计划

目标端对每个源端条目依次判断：

| 情形 | 处理 |
|---|---|
| 目标端已有同路径且 SHA-256 相同 | 无需传输 |
| 目标端已有相同 SHA-256 内容（任意路径） | 不重复传输内容；若需要保留源端路径结构，则本机复制/创建新实例（不依赖硬链接） |
| 目标端已有同路径但内容不同 | 路径冲突：**不覆盖**；生成确定性新文件名 `name (from-<源设备名>).ext`，仍冲突追加短哈希 `name (from-<源设备名>-<sha256 前 6>).ext`，再次冲突追加序号；名称规则两端一致并写入同步记录 |
| 目标端无同路径且无同内容 | 新增传输 |
| 源端路径不存在（对端有、本端无） | 反向方向按新增处理；本端缺失不触发删除任何文件 |

同步计划字段：`session_id / plan_id / library_id / 源设备 UUID / 目标设备 UUID / content_hash / 源相对路径 / 目标相对路径 / 文件大小 / 方向 / 状态`；一个会话可同时包含 A→B 与 B→A 两个方向，分别统计。

计划有效性：传输前复核源文件存在、可读、大小一致，必要时重新计算 SHA-256；任一项变化则取消该文件旧计划、重新扫描并更新计划。

## 5. 传输、校验与提交

1. 文件内容走 HTTP 流式接口（不把整文件读入内存）：缓冲区 256 KB–1 MB；每设备对最多 2 个并发文件；同一目标路径只允许一个写入任务（路径锁）。设备对互斥：同一对设备同时只允许一个活动同步会话，重复请求合并或返回 `BUSY` / 当前会话 ID；两端同时发起用会话 ID + 设备 UUID 排序确定性合并。
2. 接收流程：接收 → 写入同目录临时文件（`.part`，含 `transfer_id`，不进入 Manifest）→ 完成后计算 SHA-256 并校验大小/哈希 → 再次检查目标路径冲突 → 原子重命名或 SAF 可恢复提交（不支持原子操作时用保护性复制提交 + 提交状态记录）→ 事务写库标记完成。
3. 校验失败/取消：删除临时文件、不创建正式文件；取消时已校验提交的文件保留，停止新文件分配、取消在途请求、清理 `.part`，会话状态 `CANCELLED`。
4. 断线/异常退出：已提交文件保留；未完成临时文件启动时清理；重连后重新交换 Manifest，已存在且哈希一致的文件跳过，不实现字节级断点续传，不按旧进度数字跳过。
5. 状态机：会话 `PENDING → CONNECTING → SCANNING → EXCHANGING_MANIFEST → PLANNING → WAITING_CONFIRM → TRANSFERRING → VERIFYING → COMPLETED`，异常 `CANCELLED / FAILED / INTERRUPTED`；单文件 `PENDING → TRANSFERRING → VERIFYING → COMMITTING → COMPLETED`，异常 `FAILED / CANCELLED / SKIPPED`。`COMPLETED` 只在全部文件成功提交或明确跳过时进入；部分失败需分别显示成功/失败/跳过数量。

## 6. 安全边界（阶段 2 接入）

- 业务 HTTP 接口必须校验配对身份与会话权限（每个设备对配对时生成共享密钥或客户端证书，或每次同步会话下发一次性令牌）；未配对一律 `401`。
- 目标路径只在本地授权根目录内解析，禁止路径穿越；限制 Manifest 数量/单条长度/请求体大小/并发数。
- 传输活动调用 `touch_activity()` / `sync_active=true` 保持连接活跃，避免 5 分钟空闲断开误触发；传输结束恢复空闲计时。

## 7. 测试数据集（阶段 2 建立）

固定 `test_music/`：`Rock/song_a.mp3`、`Rock/song_b.flac`、`Pop/song_c.wav`、`Pop/song_d.m4a`、`Duplicate/song_a_copy.mp3`（与 song_a 内容相同）、`Conflict/same_name.mp3`（两端内容不同）、空目录、中文/空格/长文件名、至少一个 2 GB 文件、扫描中被修改/删除文件、权限不足与空间不足场景。每次算法变更在相同数据集上回归。
