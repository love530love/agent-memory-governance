# Qoder 记忆适配器设计（PROTOCOL v1.2 · 2026-12-29）

> 状态：**设计已确认，待实现**。本文脱敏（公开仓），本机具体体量与表白名单见私有仓 `04_governance/qoder-adapter-profile.md`。
> 输入：用户要求「记忆件 git 化推远程形成本机/个人专属记忆」+「主记忆文件做成强制索引/目录，二三级分层承载细节，避免丢失细节」。
> 前置：PROTOCOL v1.1（`00_PROTOCOL.md`、`01_DESIGN/{architecture,capacity-model,routing-contract}.md`、`02_COORDINATION/{vault-sync,automation-pipeline}.md`）。本设计是**适配与补全**，不替换 v1.1 的四层模型。

---

## 1. 平台事实（一手取证，非推测）

| 事实 | 证据 | 后果 |
|---|---|---|
| 只有 `MEMORY.md` 被注入，且只取其**前 25,000 字节** | `D:\Programs\Qoder\resources\app.asar` 常量 `cu="MEMORY.md"`、`w0=25e3`；运行时告警原文 `WARNING: MEMORY.md is 113284 bytes (limit: 25000)` | 预算单位是**字节**，不是字符；CJK 每字 3 字节 |
| 索引行 ≤150 **字符**、标题 ≤60 **字符** | 同常量块 `bu=150`、`xu=60` | 行长判定用字符，整文件判定用字节——两把尺单位不同 |
| 超预算时**静默拒写新条目**（`index_budget_exceeded` + `unindexed`），不是尾部被隐藏 | 同文件内机制记录 | 超预算的代价是"记忆从此不存在"，且没有报错 |
| 非 `.md` 文件不被枚举注入（`.bak-*` 被跳过），其余 `.md` 皆可按需 Read | 实测目录枚举 | 分片/深度件机制成立 |
| Qoder **无预算/路径可调项**（`memory.sharingEnabled` 恒 false 且 agent 不可写） | 设置面探测 | 只能在"写什么"上治理，不能放宽"能写多少" |
| 插件 hook 形态：`.qoder-plugin/plugin.json` 指向 `hooks/qoderwork-hooks.json`，`${QODER_PLUGIN_ROOT}` 可用，`timeout` 单位=秒 | 已装插件实读 | SessionStart / UserPromptSubmit / **Stop** 三处皆可挂 |
| SessionStart 触发面含 `startup\|resume\|clear\|compact\|new` | 已装插件 matcher 原文 | compact 也触发 → hook 开销随会话长度重复计费 |

**既有工具的单位错误**：`03_TOOLS/memory_health.py` 用 `n, b = len(text), len(text.encode("utf-8"))` 后按 `n <= --budget`（默认 4000）判定，即**按字符比字节预算**。同一份文件按字符读 61%、按字节读 92% —— 尺子看不见被测变化，必须修。

## 2. 目标 / 非目标

目标：
1. 三层记忆源全保真镜像进私有仓，使"细节永不丢"由 git 历史保证，而非依赖注入切片侥幸存活。
2. 把 L1 从"逐条罗列深度件"改为"分片指针 + 关键词域"，关键词目录（TOC）下沉到 L2 分片头部。
3. 登记纪律的可执行化：开场注入契约与体检读数，收工前把登记缺口回投到上下文。
4. 修掉单位分歧，使健康闸门在 Qoder 上给出真数。

非目标：
- 不实现平台级硬门禁（不存在该开关）；强制性来源是"机检 + 缺口回投"。
- 不做自动分桶/自动重写索引标题（会引入语义失真）。
- 不改 Qoder 注入行为本身，不碰任何平台设置。
- 不把记忆正文搬运进公开仓（v1.1 人工门禁照旧）。

## 3. 架构

```
                 ┌── L1 热层  MEMORY.md（注入，25,000 B 硬切）
   写入侧        ├── L2 分片  MEMORY-*.md（按需读；头部 ## TOC 承载关键词目录）
   （agent）  ───┤── L3 深度  <topic>.md（按需读，不限）
                 └── 流程层  skills（"以后怎么做"）

   备份侧（本设计新增）
   ~/.qoder/memory/**            ┐
   ~/.qoder/projects/*/memory/** ├─(全保真复制)→ <PRIVATE_VAULT_REPO>/<mirror-subtree> → commit → push
   ~/.qoder/memories/**          ┘              （含 app 级库的一致快照，见 §7）

   强制侧（本设计新增）
   插件 agent-memory-governance ── SessionStart → 契约 + 体检读数（只读）
                                └─ Stop        → 登记闸门：缺口回投（只读 + 打印）
```

双仓分工不变：公开仓持有协议/方法/工具，私有仓持有真相源。**本设计让私有仓首次成为"记忆正文的异地副本"**，因此 §7 的安全前置是硬性而非可选。

## 4. 组件与接口

| 组件 | 位置 | 职责 | 依赖 |
|---|---|---|---|
| `qoder_index_check.py` | 公开仓 `03_TOOLS/` | Qoder 侧唯一权威尺。从本地既有检查器移植并去硬编码：roots 由参数/自动发现（`<HOME>/.qoder/memory` + 全部 `<HOME>/.qoder/projects/*/memory`）。检查项：OVER-BUDGET / LONG-LINE / MALFORMED / DANGLING / PARTIALLY-INJECTED / UNLISTED-SHARD / UNPAGEABLE / 新增 **UNREGISTERED** / **REACH-BREAK** / **DEBT**。exit 0=健康、1=需处理 | 仅 stdlib |
| `memory_health.py` | 公开仓 `03_TOOLS/` | 通用协议健康门（保留 workbuddy 语义）。新增 `--unit {chars,bytes}`，默认 `chars` 保持既有调用方不变 | 仅 stdlib |
| `sync_memory.py` | 公开仓 `03_TOOLS/` | 新增 `--preset qoder-app`：三源全保真镜像 + 库快照 + 幂等提交 + push + 回读校验。既有 `workbuddy-user` 预设零改动 | 仅 stdlib + `git`/`gh` |
| `plan_sharding.py` | 公开仓 `03_TOOLS/` | **只输出建议**：把 L1 直挂行按分片声明的关键词域分桶，打印待确认清单与每桶字节数，不写任何文件 | 仅 stdlib |
| 插件 hook | 公开仓 `hooks/` + `.qoder-plugin/plugin.json` | `SessionStart` 注入契约与读数；`Stop` 回投登记缺口。同一脚本双模式 | 仅 stdlib |
| 基线状态件 | 本机 `<governable-state-dir>/.gov/qoder-baseline.json`（**不放注入目录**） | 记录每根基线的字节数/违规计数，支撑 §6 的 ratchet | — |

## 5. 数据流

开场（SessionStart，目标 <500 ms，纯只读）：
1. 读 3 类 roots 的 `MEMORY.md` → 算 `bytes/25000`、字符行长、悬挂、分片登记；
2. 读基线 → 判定"较基线是否恶化"；
3. 打印：体检读数 + 驱动契约（登记纪律 + 分片关键词域一览）。异常时打印 `体检未运行：<原因>`，**绝不静默**。

收工（Stop，只读）：
1. 比对磁盘新增 `*.md` 与 L2 分片 TOC / L1 路由行；
2. 有缺口 → 回投点名缺哪些条与落到哪个分片的指令；
3. 永不阻断、永不自动改文件。

镜像（sync，显式触发或每日兜底）：
1. 安全前置校验（§7）→ 2. 健康闸门（存量债务不挡，见 §6 ratchet）→ 3. 复制到镜像子树 → 4. `git status --porcelain` 为空则跳过提交（幂等）→ 5. commit + push → 6. 回读 `git log --branches --not --remotes` 必须为空。

## 6. 分层契约与 ratchet

L2 分片头部 TOC 块格式（唯一新增约定）：

```markdown
## TOC
> 关键词域：<A>/<B>/<C>
- <原文标题> → `<target>.md`（<一句话状态>）
```

登记纪律的**登记对象变更**：新增深度件时，把 TOC 行写进所属分片（预算近乎无限），L1 仅在"新开分片域"时加一行。字节成本从 ~150 B/条降到 ~0。

Ratchet（关键设计，理由：存量债已存在，若闸门对历史债务每轮报警，报警会被忽略 = 机制失效）：
- 首次运行把各根当前指标写入基线；
- **DEBT**（存量违规）：只报告、不阻断；
- **OVER-BUDGET / LONG-LINE / DANGLING / UNREGISTERED / REACH-BREAK 相对基线恶化**：阻断 sync、Stop 回投；
- 基线只允许在人工确认后收紧（`qoder_index_check.py --rebase`），不允许自动放宽。

## 7. 安全与出网

| 门禁 | 判定 | 失败动作 |
|---|---|---|
| 目标仓可见性 | `gh repo view <PRIVATE_VAULT_REPO> --json isPrivate` 必须 `true` | **fail-closed**，零写入 |
| 远端身份 | `git remote get-url origin` 必须匹配预期私有仓 | 中止 |
| 库快照方式 | `sqlite3.Connection.backup()`（在线备份 API）；实测活库只读打开+备份 121 ms、`integrity_check=ok` | 跳过该分区并标 `db=SKIPPED` |
| 表级白名单 | 整库 `.dump` **不可行**：3 张 `vec0` 虚表在本机 stdlib 下报 `no such module: vec0`。故只推 `.db` 一致快照 + 逐表白名单导出 + `manifest.txt`（表名/行数/完整性，纯文本可 diff） | 非白名单表不导出 |
| 会话正文 | 应用级库真正敏感的是会话表，不是记忆表（记忆表实测 0 行）。**默认排除会话正文**；要推需用户逐次点名授权 | 默认跳过并在报告点名 |
| 凭据 | 任何口令/token 不进命令、脚本、日志、提交 | 见 v1.1 护栏 |
| 出网 | 仅 `git push` / `gh` 对自有仓；无遥测、无第三方端点 | — |

## 8. 存量重构（两阶段，先机制后存量）

阶段 1（本 spec 的实现轮）：机制上线 = 镜像 + 体检 + 闸门 + ratchet + 单位修正。**镜像先跑一次**，因为"细节永不丢"的根本保障来自 git，不来自分片；机制就位后存量债务不再增长。

阶段 2（独立轮次，逐根执行）：按 `plan_sharding.py` 建议清单人工确认 → 把直挂行原文逐字搬进分片 TOC → L1 收敛为路由行 → 跑 reachability 测试。

不自动分桶的依据（实测）：启发式"分片正文是否提到该 target"只覆盖 7/66 与 10/96 —— 绝大多数直挂行没有任何现存分片引用它，机械归属会造出错桶。

## 9. 验收测试（TDD：先写失败测试）

1. **单位可见性**：同一份 >25,000 B 文件，`memory_health.py --unit chars` PASS、`--unit bytes` FAIL —— 证明单位参数真在起作用（修量具必须在真件上闭环）。
2. **REACH-BREAK**：从分片 TOC 删一条 target → 检查器 FAIL 并点名该 target。
3. **UNREGISTERED**：新增一个未登记的 `.md` → Stop 模式输出该文件名；已登记 → 无输出。
4. **幂等**：sync 连跑两次，第二次报告"无变更跳过提交"。
5. **fail-closed**：把 remote 指向非私有仓 → 中止且工作区零改动（前后 `git status` 对比）。
6. **ratchet**：基线后新增一条 >150 字符行 → 报警；仅存量债务存在 → 不阻断。
7. **hook 时延**：连续 20 次 SessionStart，p100 < 1500 ms。
8. **零出网/零凭据**：hook 与检查器代码路径不含网络调用（静态断言 + 断网跑通）。

## 10. 裁定记录

| 待决 | 裁定 | 理由 |
|---|---|---|
| 含 live SQLite？ | 含库、**不含会话正文**（表白名单） | 用户要求"全都要"，但会话表隐私密度远高于记忆表；最稳妥是保住库结构与记忆侧，会话侧默认排除并可逐次放开 |
| 另一个热层红档仓（超预算 115%、48 行超字符限、0 分片）本轮重构？ | **阶段 1 只做镜像保住内容，重构放阶段 2** | 镜像一跑即永不丢；该仓需要新建分片体系，与机制验证混在一轮会让失败难以归因（A/B 只许动一个变量） |
| 已装的第三方本地记忆层（每轮 recall + 本地加密库）怎么办？ | **并存 + 划界**，不卸载 | 可移植真相源 = 文件层 + 私有仓；第三方层只作会话内召回加速，不作权威、不进 git、不反向决定登记。卸载他人插件属不可逆变更，归用户 |
| 两把尺谁权威？ | Qoder 侧权威 = `qoder_index_check.py`；`memory_health.py` 只加 `--unit` 供通用闸门调用，sync 调前者不重复实现 | 单一所有权；本地版已按字符/字节正确分工 |

## 11. 风险与未决

- 镜像含个人画像与会话线索 → 私有性是**唯一**防线；§7 前置校验必须真跑，不能只写在文档里。
- 阶段 2 的分桶质量决定 L1 路由命中率；关键词域命名若过宽会出现"哪条都像、哪条都不确定"，需要 `REACH-BREAK` 之外的抽查。
- Stop hook 的回投在超长会话里可能与其它插件的 Stop 输出叠加，实际效果需在实现轮观察一次真实会话。
- `vec0` 缺失使向量索引不可导出，跨机恢复只能靠 `.db` 快照 + 应用侧重建，这条限制应在私有仓 profile 里写明。
