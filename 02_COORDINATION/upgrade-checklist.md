# 升级治理操作清单（可复用）

> 套用到任何"单文件自动注入"的记忆体系。配合 `00_PROTOCOL.md` 与 `03_TOOLS/memory_health.py`。

## 第一步：先量，别猜

```bash
python "<tools>/memory_health.py" --budget 4000
```
- 记录字符数 vs 预算、最大章节、断链、孤儿文件。
- **单位必须是字符数**（`len(text)`），不是字节数。

## 第二步：快照保底（永不丢字）

```bash
# 在被注入文件所在目录建无远端 git 仓库，或复用已有本地 git
cp MEMORY.md "<notes>/snapshots/MEMORY_<date>_before_slim.md"
git add -A && git commit -m "chore(memory): 压缩前全文快照"
```
确认 `git remote -v` 为空（本地兜底，不外泄）。

## 第三步：外迁与登记

- 长复盘 → 温层（一件事只一处权威全文）
- 可复用流程 → skill
- 逐日流水 → 冷层日志（append-only）
- 关键结论 / 记忆卫生 → 独立主题文件保存原文
- **同一轮**把所有新增/外迁主题登记进热层索引或路由表（新增未登记 = 丢失）

## 第四步：重写热层为契约总索引

- 顶部放最高优先级入口指针（确保落在截断线之前）
- 常驻铁律 ≤15% 预算
- 驱动路由表（命中信号 → 先做什么 + 权威全文）
- 目标 ≤50% 预算，留增长余量

## 第五步：体检与提交

```bash
python "<tools>/memory_health.py" --budget 4000   # 期望 EXIT=0
git add -A && git commit -m "docs(memory): 契约驱动升级 <date>"
```

## 第六步：修"记忆分裂脑"（极易忽略）

记忆目录由 cwd 决定；若某自动化的工作目录指向子目录，会生成第二套记忆。
- 检查：`find <repo> -path "*/.workbuddy/*" -name "*.md"`
- 抢救：把孤儿目录文件**原样 cp**（不移动/删除）进主库 `topics/rescued/`，再提交。
- 修复：把自动化的 `cwds` 改回主工作区。

## 第七步：双仓协同（如适用）

- 私人仓 CHANGELOG 记协议版本 + tag；
- 本仓 CHANGELOG 更新版本对齐表；
- 脱敏指标回流本仓 `04_CASES/`。
