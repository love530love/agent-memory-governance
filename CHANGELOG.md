# CHANGELOG · 协议演进与版本对齐

> 倒序（最新在上）。私有仓 tag 仅作版本对齐索引，不含任何私有内容。

## 设计定稿 · 未发布 · 2026-12-29

- 新增 `01_DESIGN/2026-12-29-qoder-memory-adapter-design.md`：Qoder 记忆适配器（PROTOCOL v1.2 草案）。平台事实取证到字节单位（25,000 **字节**注入切片 / 150 与 60 **字符**行限 / 超预算静默拒写）；新增三源全保真镜像、`SessionStart` + `Stop` 双 hook、ratchet 基线（存量债务只报告、恶化才阻断）、`REACH-BREAK` 与 `UNREGISTERED` 两项机检。
- **修正既有工具的单位错误**：`03_TOOLS/memory_health.py` 以字符数比字节预算（`n <= a.budget`，`--budget` 默认 4000），同一文件按字符读 61%、按字节读 92% ⇒ 尺子看不见被测变化。方案：加 `--unit {chars,bytes}`，默认 `chars` 保持既有调用方语义。
- 本机具体路径、体量、SQLite 67 表白名单与 `chat_session` 排除规则**只在私有仓** `04_governance/qoder-adapter-profile.md`，本仓零正文。
- **实现 `03_TOOLS/qoder_index_check.py`**（`test_qoder_index_check.py`，首跑 19 项、现 27 项）：根目录参数化 + 自动发现（user / 每个已绑定 project / app 三层）；硬阻断 = `OVER-BUDGET / DANGLING / REACH-BREAK / MISSING`，棘轮项 = `LONG-LINE / FAT-TITLE / MALFORMED / PARTIALLY-INJECTED / UNLISTED-SHARD / UNPAGEABLE / FAT-TARGET / UNREGISTERED`（首跑只记 DEBT，`--rebase` 冻结后才在恶化时阻断）；`--check-reach <快照>` 用于重构后证明旧索引每条路由仍能落地；`--no-stats` 为 hook 快速路径（不读目标正文）。
- 本机实测明细见私有仓 `04_governance/qoder-adapter-profile.md` §量尺落地记录：热层数量、逐根字节、被静默丢弃的条数、无路由记忆件的文件名一律不进本仓。量级结论三条——至少一个 project 热层已超预算并在静默丢条目；`UNREGISTERED` 首跑即抓到真实丢失件；hook 快速路径双根 <700 ms、含正文扫描约 1.2 s、全量发现约 2.5 s ⇒ **SessionStart/Stop 只查「用户层 + 本会话 project 层」，全量发现留给同步轮**。
- **实现 `hooks/gate.py` + `hooks/run.sh` + `hooks/hooks.json`（可安装插件 `memory-index-gate` 0.1.0）**：`SessionStart` 打印注入契约与「用户层 + 本会话 project 层」读数，`Stop`（`async`）只报需要动手的项（`OVER-BUDGET / MISSING / DANGLING / UNREGISTERED` + 首次入债提示）。三条硬约束各带测试：一律 EXIT=0（阻断会话的闸门会被删掉，而丢条目是可恢复的）、零出网（读文件 + 一次 import，无 subprocess/网络模块）、**不复制尺子**——加载 `qoder_index_check.py` 读它的 `--json`，预算常量单源。权威尺为此补投影 `entries / hidden / shards / unregistered / unlisted / owing`，缺字段时 hook 报 0 而不是猜。
- **两处会静默杀死闸门的实测缺陷**：① project 层目录名由 cwd 逐字符替换得到，但平台把部分层写成小写；Windows 大小写不敏感使错误拼写照样查得到，于是基线键永不命中、已冻结的存量债务每轮被报成新债——改回按磁盘真名解析（`project_layer`）。② 仓 `core.autocrlf=true` 且无属性文件，checkout 把 `run.sh` 写成 CRLF，bash 把 CR 当命令一部分 ⇒ 新装的 hook 根本不运行且看起来像索引干净。补 `.gitattributes`（`*.sh/*.py/*.json eol=lf`）与断言。
- **`03_TOOLS/sync_memory.py` 两处收口**：`memory.db` 快照继承活库的 WAL 模式，`-wal`/`-shm` 侧文件能让未经快照的行（含刚被删掉的 `chat_session` 正文）在下次打开时重新长进出货产物 ⇒ 快照后 `PRAGMA journal_mode=DELETE` 落盘并删侧文件，`git add` 边界另加 `:(exclude)` 双保险；manifest 表行数列原来一格两义，改为恒定「快照内行数」并把来源行数挪进处置列。
- **镜像验收改为独立重推，且验收尺自身也要防失明**：每轮同步后不接受 `sync_memory.py`
  自写的 manifest 作为结论，而从 `~/.qoder` 重新发现热层、逐字节抽样比对、直接读镜像
  sqlite 证明隐私断言（工具落私有仓）。首跑 prose 普查整段为空、读起来正是「库里没有
  正文」——实为一条 SQL 一个占位符绑了两个参数，每张表抛异常被 `except` 吞掉。除纠错
  外把「读不了的表」升为返回字段：静默的尺子和干净的尺子输出一模一样，这跟索引超预算
  静默丢条目是同一类失败。
- **补文档：公开仓脱敏闸门此前只存在于代码里**。`02_COORDINATION/vault-sync.md` 新增
  「二·补」，写明 `--check-public` 扫什么、`# leak-fixture` 为何只豁免 `03_TOOLS/test_*`
  的行，以及它的已知边界——只管工作树与暂存区，管不了已 push 的历史；本轮据此登记一条
  已知偏差：某个公开 commit 的 CHANGELOG 里残留一个私有层文件名（含具体项目名），HEAD 已
  由后续 commit 移除，按 §四 不改写历史，仅在此点名 commit 位置 `6796418` 与修复点 `78f5912`。
- **出货件与 tag 的关系写实**：ZIP = `git archive` 去掉 `03_TOOLS/test_*` 四项（tag 树 25 文件，包内 21），
  测试只在仓内跑、不进插件包。这条差异是刻意的，此前口头记成「package == tag」并不准确；
  已按文件名逐条 diff 核对安装缓存与 tag 树，除这四项外完全一致（包 sha256 前缀 `b48a05fe`）。
- **机制首轮端到端跑通（真实热层，非夹具）**：一个 project 热层处于「已超预算 + 正在静默丢条目」状态，按「L1 只留分片路由、分片自带 TOC」拆完并补登记后，`hidden` 归零、拆分前快照的每条路由经 `--check-reach` 证明仍能落地、`unregistered` 归零。逐根字节、层名、被丢弃条数与无路由记忆件的文件名一律只记在私有仓 profile，本仓零正文。
- hook 快速路径实测：session-start ≈0.7 s、stop ≈0.6 s，单轮输出限 700 字符（开场读数每会话都占上下文）。
- **`--check-reach` 自身是一次静默尺子**：旧实现只在「有路由断裂」时打印，通过时一行都不输出——`EXIT=0` 与「reach 检查根本没跑」读起来完全一样，而这正是本轮要防的那类失败（和索引超预算静默丢条目同源）。先写两条 RED（`AssertionError: 'reach' not found`）再改：报告固定打印 `reach N/M routes land`，快照零路由时打印 `NOT VERIFIED (empty snapshot)` 而不是留白；`--json` 增 `reach` / `reach_broken` 两个字段（MISSING 根也带，值为 null）。
- 测试按模块实数（12-29 逐模块跑）：gate 26 · sync 45 · index 27 · health 7，`discover -s 03_TOOLS` 105 项 OK、EXIT=0。此前本节记「26 + 43 / 98」是提交时就已过期的一次计数——插件轮同时给索引尺补了 2 项、给同步尺补了 2 项，写数字的那一行没跟着改。**跑法本身要写死**：在仓库根跑 `discover -s .` 得到 `Ran 0 tests`（测试全在 `03_TOOLS/` 下，根目录无包标记），它靠 EXIT=5 才没伪装成绿灯。
- **本仓首页自己就写着错的单位**：`README.md`「核心结论」第二条长期记「预算按字符数算，不是字节数」——正是本轮在 `memory_health.py` 里修掉的同一处单位错误，只是它写在最能被人读到的地方。已改为「注入预算按字节、行与标题按字符」并带上 61%/92% 的实测口径；五分钟上手第 3 步改指权威尺 `qoder_index_check.py`，目录导览补 `hooks/` 一行、协议版本 `v1.0`→`v1.1`。教训：**改完尺子要顺着文档链往上查谁在教错的口径**，否则工具修好了、门面还在教旧错。
- 插件 `memory-index-gate` 升版 **0.1.1**（出货包含 `03_TOOLS/qoder_index_check.py`，尺子行为变了就必须重装）；ZIP 由 `v0.1.1` tag 去掉 `03_TOOLS/test_*` 四项打成，逐文件按 `zf.read()` 对 `git show v0.1.1:<path>` 折 CRLF 比对，不用「包内 == 工作树」那条恒等式当守卫。
- 插件再升版 **0.1.2**：本轮两处尺子修正（原始字节口径、`--check-reach` 单根守卫）都在出货件里，尺子读数会变，同纪律重装。逐根字节与层名一律不进本仓，见私有仓 profile。
- **预算必须按磁盘原始字节计，不是文本模式读到的长度**：旧实现 `len(hot.encode("utf-8"))` 建立在 universal-newlines 解码之上，CRLF 热层每行少算 1 字节——一个「磁盘上已越过注入切片」的文件被报成「还有余量」且 `hidden 0`，**误差方向恰好是低报用量**，正是预算尺最不该错的方向。修法：读原始字节，`bytes` 直接取磁盘长度，逐行前缀和用 `splitlines(keepends=True)` 的真实字节宽累加；从此 `bytes` 与 `wc -c` 逐值相等，尺子可被任意 shell 工具互校。两条 RED 先落（`AssertionError: 6609 != 6811`、`AssertionError: 0 != 1 : verdict OK`）。**发现途径要点**：不是尺子自己报的，是救援后另用独立脚本比「磁盘字节 vs 尺子读数」时撞出来的——尺子的数必须有一把不属于它的尺能读到，否则单位错误可以永久潜伏。
- **`--check-reach` 曾被拿去判所有根**：快照是单层的重构证据，旧实现却把它逐字传给每个根。多根同跑 + 一个分片重构快照 ⇒ 无关层被报成「旧路由整片落不到地」、整轮 `NEEDS ACTION`，全是伪造的丢失件；而这类假红最坏之处是把人引去「修」一个没坏的东西。改为 USAGE 守卫（EXIT=2，`--help` 同步写明「需要恰好一个 `--root`」），拒绝而不是猜归属。教训：**多根是同步轮的常态、单层是重构证据的常态，两种语义不能共用一次调用**；工具要么按根绑定输入，要么显式拒绝，不能静默套用。
- 守卫文案自己踩了被检 token：新加的多根守卫消息里写了「fake REACH-BREAK」，测试用整段子串 `assertNotIn("REACH-BREAK", out)` 立刻把它判红。改了文案而不是放松断言——断言保护的是「不得产出该 finding」，文案是可控变量。教训：**写断言时先想清楚被检字符串会不会出现在自己的报错里**，否则会误伤并诱发把守卫调松的冲动。
- 版本升版与插件发布同轮进行（遵循本仓发布纪律：升版 → 测试 → commit → push → tag）。
- **字符上限必须按行内容量，不能按存储宽度**：同一处 CRLF 修正引出第三个口径缺陷——行长/标题长度是**字符**限制，
  旧实现却拿带行尾 CR 的原始行去比 150，于是「恰好 150 字符」的行被报成超限，凭空多出 `LONG-LINE` 债务。
  方向与预算错相反（这次是高报债务），危害是**诱导人去改一批本来合规的行**。修法：比字符前剥掉行尾 `\r`；
  预算仍按磁盘原始字节。RED 用一条 150 字符 + 一条 151 字符的 CRLF 夹具，实得 `AssertionError: '2' != '1'`。
  教训：**一个文件里同时存在两种单位时，每个维度都要单独验一遍口径**——修完字节不等于字符维度也对了。
  这是同类失败（尺子与文档/被测对象口径不一致）在本机制里的第七次，且六次里有五次不是尺子自己报的。
- **重构证据必须入库，不能留在临时目录**：`--check-reach` 的唯一凭据是拆分前的 `MEMORY.md` 快照，而它当时躺在
  `%LOCALAPPDATA%\Temp` 下——系统清理就永久失去「旧路由仍可落地」的可复验性。本轮把快照按 sha256 存档进
  私有仓治理证据目录，并**用归档副本**重跑一次 reach（同值），证明归档件本身就是那份证据；逐层路径与字节只记私有仓。
- 插件再升版 **0.1.3**：本次字符口径修正也在出货件里（尺子的 `LONG-LINE` 读数会变），同纪律重装；
  出货纪律不变——ZIP = tag 树去掉 `03_TOOLS/test_*`，逐文件对 `git show` 折 CRLF 比字节，另加行为守卫。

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
