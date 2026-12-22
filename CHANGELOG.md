# CHANGELOG · 协议演进与版本对齐

> 倒序（最新在上）。私有仓 tag 仅作版本对齐索引，不含任何私有内容。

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
