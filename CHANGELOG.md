# CHANGELOG · 协议演进与版本对齐

> 倒序（最新在上）。私有仓 tag 仅作版本对齐索引，不含任何私有内容。

## 设计定稿 · 未发布 · 2026-12-29

- 新增 `01_DESIGN/2026-12-29-qoder-memory-adapter-design.md`：Qoder 记忆适配器（PROTOCOL v1.2 草案）。平台事实取证到字节单位（25,000 **字节**注入切片 / 150 与 60 **字符**行限 / 超预算静默拒写）；新增三源全保真镜像、`SessionStart` + `Stop` 双 hook、ratchet 基线（存量债务只报告、恶化才阻断）、`REACH-BREAK` 与 `UNREGISTERED` 两项机检。
- **修正既有工具的单位错误**：`03_TOOLS/memory_health.py` 以字符数比字节预算（`n <= a.budget`，`--budget` 默认 4000），同一文件按字符读 61%、按字节读 92% ⇒ 尺子看不见被测变化。方案：加 `--unit {chars,bytes}`，默认 `chars` 保持既有调用方语义。
- 本机具体路径、体量、SQLite 67 表白名单与 `chat_session` 排除规则**只在私有仓** `04_governance/qoder-adapter-profile.md`，本仓零正文。
- **实现 `03_TOOLS/qoder_index_check.py`**（19 项测试，`test_qoder_index_check.py`）：根目录参数化 + 自动发现（user / 每个已绑定 project / app 三层）；硬阻断 = `OVER-BUDGET / DANGLING / REACH-BREAK / MISSING`，棘轮项 = `LONG-LINE / FAT-TITLE / MALFORMED / PARTIALLY-INJECTED / UNLISTED-SHARD / UNPAGEABLE / FAT-TARGET / UNREGISTERED`（首跑只记 DEBT，`--rebase` 冻结后才在恶化时阻断）；`--check-reach <快照>` 用于重构后证明旧索引每条路由仍能落地；`--no-stats` 为 hook 快速路径（不读目标正文）。
- **本机实测（2026-12-29）**：26 个热层、503 条索引、合计 102,717 B；一个 project 热层 **28,869 B = 预算 115%，99 条注入 / 24 条被静默丢弃**；用户层发现 1 个**无任何路由指向的记忆件**（`windows-host-query-hangs.md`，5,311 B，12-28 写入）——这正是机制要抓的丢失模式。三条 `UNPAGEABLE` 是真长行（1,450 / 1,297 / 4,568 字符）。
- **耗时闸（hook 预算 <1.5 s）**：`--no-stats` 双根 619 ms、含 stats 1,193 ms、全量发现 2,519 ms ⇒ SessionStart/Stop 只查「用户层 + 本会话 project 层」，全量发现留给同步轮。
- 版本升版与插件发布同轮进行（遵循本仓发布纪律：升版 → 测试 → commit → push → tag）。

## PROTOCOL v1.1 · 2026-12-23

- 新增 `02_COORDINATION/automation-pipeline.md`：三层自动热更新流水线（L1 全自动 / L2 白名单元数据默认 dry-run / L3 协议差异检测）、触发组合、护栏清单、验收测试。
- 新增 `03_TOOLS/sync_memory.py`：体检 fail-closed、内容 hash 幂等、本地无远端快照校验、私人仓元数据同步、L2 双白名单硬校验、L3 协议检测。
- 新增 skill `memory-sync`（用户级）：任何 agent 改完记忆自动调用；配套 Windows 用户级每日兜底定时任务。
- 更新 `00_PROTOCOL.md`、`README.md` 至 v1.1。
- **验收实测**：dry-run ok、超预算 `--budget 1000` fail-closed EXIT=1、真实 L1 推送 + L2 仅 dry-run、二次运行 hash 幂等跳过。
- **版本对齐：** 私人仓 `agent-memory-vault` tag `v2026.12.23-3` 声明遵循 PROTOCOL v1.1。

## PROTOCOL v1.0 · 2026-12-23

- 发布 `00_PROTOCOL.md`：契约总索引 + 驱动路由通用规范（C1/C2/C3 职责、驱动表准则、事实分级）。
- 发布 `01_DESIGN/{architecture,capacity-model,routing-contract}`（先落地 capacity-model 与 routing-contract）。
- 发布 `02_COORDINATION/{vault-sync,upgrade-checklist}`：双仓单向引用 / 双向脱敏反馈 / 人工门禁。
- 发布 `03_TOOLS/memory_health.py` 与 `04_CASES/tiering-case-2026.md`（脱敏量化曲线 547%→68%→176%→60%）。
- 发布 `05_ROADMAP.md`。
- **版本对齐：** 私人仓 `agent-memory-vault` tag `v2026.12.23` 声明遵循 PROTOCOL v1.0，热层 7037 → 2383 字符。

| PROTOCOL | 私人仓对应 tag | 生效日期 | 关键变化 |
|---|---|---|---|
| v1.0 | `v2026.12.23` | 2026-12-23 | 契约总索引 + 关键词触发驱动路由 |
| v1.0 | `v2026.12.23-2` | 2026-12-23 | 双仓协同落地 + 热层瘦身 7037→2383 字符（60%） |
