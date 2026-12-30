# 完整有界数据重建

`scripts/build.py` 将固定来源重新解析为 35 个独立输入、Schema20 的 33 个 core providers 和统一 Research 索引。它不使用已部署数据库，不复制历史验收凭据，也不生成全游戏覆盖声明。

Windows 7.3 从空目录重建、输出空间及字面查询的同机对照见[首次构建与检索实测](../reviews/first-build-7.3-windows.md)。7.2 桌面版的联网构建、个人离线包导入及 MCP 验收时间见 [Windows 完整安装实测](../windows-installer-performance.md)。

早期固定来源新目录构建、非向量同条件对照和资源测量见 [非向量完整构建性能](../nonvector-build-performance.md)。更早执行见 [完整重建实验](../history/full-rebuild.md)、[Linux 性能记录](../linux-build-performance.md)；此前的整改与未通过范围见 [工程质量记录](../engineering-quality.md)。不同实现和运行的结果分别记录，不沿用历史成功。原 14 类基础组件入口和失败记录仍保留，不能代替完整链路的结果。

## 输入

安装方式及 7.1 源码取得方式见 [基础重建指南](building-components.md)。另需历史来源快照，仅供原有 Event/Review 字段连续性 oracle 核对：

```sh
git -C data/AnimeGameData worktree add --detach ../AnimeGameData-history \
  26df1dfbdf05a82bbb1d97506859f3e1c40718d8
```

两个 checkout 都须保持干净。历史源码不是旧版数据库，不参与当前游戏文本查询；不能用 7.1 源码替代它而跳过原校验。

### 显式构建 7.3

当前源码安装器固定到 [7.3 来源](https://github.com/DimbreathBot/AnimeGameData/commit/660786898272e87b5c80560aa4b1e0f6b7cd908c)。提交为 `660786898272e87b5c80560aa4b1e0f6b7cd908c`，文件树为 `e71f095c6d92fe8b4b29d9edccb725e946936f03`。手动重建时可用以下命令取得独立快照。历史来源仍使用上方指定的提交，向量阶段须先按[模型准备指南](building-semantic.md)取得固定模型。

```sh
git init data/AnimeGameData-7.3-v2
git -C data/AnimeGameData-7.3-v2 config core.autocrlf false
git -C data/AnimeGameData-7.3-v2 remote add origin https://github.com/DimbreathBot/AnimeGameData.git
git -C data/AnimeGameData-7.3-v2 fetch --depth 1 origin 660786898272e87b5c80560aa4b1e0f6b7cd908c
git -C data/AnimeGameData-7.3-v2 checkout --detach FETCH_HEAD
.venv/bin/python scripts/build.py --source-version 7.3 --source data/AnimeGameData-7.3-v2 --historical-source data/AnimeGameData-history --output-root data/rebuilt-7.3-v2 --model-cache data/model-cache --stage all
```

Windows 将 Python 路径替换为 `.venv/Scripts/python.exe`。输出中的 `runtime-config.json` 属于新库，已有 MCP 项目不会被手动构建切换。详情见 [7.3 迁移记录](../reviews/migration-7.3.md)。

### 显式构建 7.2

`--source-version 7.2` 选择独立的固定合同，来源 commit 为
`d54f6f0d423ded9d055bb740a3e5f3aa8f2667f1`，tree 为
`5b334e711319726c504da95dbfe6ebb26baaa7d3`。
将该 commit checkout 到单独目录，在下方完整命令中指定该 `--source`、
追加 `--source-version 7.2`，并选择新的 `--output-root`。
历史 oracle 来源和模型准备要求保持不变。不会从旧数据库 patch 出新版本。

版本选择绑定所有输入、动态 manifest、Research corpus 和新向量；
缺失或错配会报错，不寻找相邻版本。手动 `scripts/build.py` 的默认参数仍为固定 7.1，
7.2 发行版的一键安装器显式传入 `--source-version 7.2`，使用 `data/AnimeGameData-7.2/`
和 `data/rebuilt-7.2/`，检查后配置项目级 MCP；既有来源、输出和客户端不自动迁移。
手动 7.2 构建不自动部署、切换 Codex 或取得正式 release 身份。
执行范围及来源差异见 [7.2 迁移记录](../reviews/migration-7.2.md)。

## 容量

公开源码不设置固定项目容量上限。默认按输出卷真实空闲空间扣除 1 GB 余量，检查本次构建的预计新增空间。进入统一索引和向量阶段时，重新检查磁盘余量，并从初始预算中扣除本次输出目录的新增占用。已有的来源和旧版本目录无需反复遍历。设置私有项目上限或预警线后，继续统计整个项目及输出目录，按文件身份去重。系统临时卷和依赖下载也须有足够空间。

可用 `--available-allocated-bytes` 显式给本次新增写入设定更小预算。若开发机器另有项目额度，将 `hard_limit_bytes`、`warning_bytes` 写入未跟踪的私有 JSON（正整数字节或 `null`），通过环境变量 `GENSHIN_LORE_STORAGE_POLICY` 指定其绝对路径。未选择私有文件时不启用额度；已选择但缺失或格式错误时拒绝继续。私有 hard 余量按项目 allocated bytes 及归属临时路径去重统计，不能用磁盘空闲代替。安装器、构建器和子进程继承相同私有设置；文件与机器专属数值不得提交 Git 或打包。

默认含向量的全链路预检要求 22 GB 新增峰值预算；显式 `--without-semantic` 的基础数据构建要求 20 GB。默认使用文件级身份归一化的 R0 storage v2，并省去索引 VACUUM 的第二份映像；显式 `--compact-index` 保留原压缩模式，预检分别为 28/26 GB。真实来源对照及峰值口径见 [存储布局记录](../compact-evidence-storage.md)。另检查输出文件系统的可用空间。该预算不包含尚未取得的上游 checkout、依赖或模型下载。统一索引构建及完整 oracle 使用较多 RAM；当前验证环境有约 16 GB RAM 和 4 GB swap。并行模式须另核对实际内存与临时空间峰值；磁盘预检不等于 RAM 上限。

Character 构建器与独立 oracle 各自按关系一次读取候选行，保留空集合、多候选及所有物理身份核对；foundation 的独立来源核验仍在每次资格检查时重放。M3/special 的 TextMap 查找可以仅为所需 key 生成 lexical hash，但仍完整解析所有词条，检查类型、重复 key、分隔符与尾随内容；完整物理 TextMap 扫描保持原行为。

部分独立 oracle 和 Character 已封存输入使用有界 SQLite mmap，只作用于 `mode=ro&immutable=1` 的只读连接，上限为每库 2 GiB，并继续执行完整性、外键、来源行集和字节 seal 核验。存在 WAL、SHM 或 journal 时拒绝读取并保留现场。SQLite 可以按平台限制缩小或禁用映射，普通读取仍执行相同核验。写入、VACUUM 和发布使用原有连接；Windows 下不对仍需截断或替换的数据库启用此读取方式。

新建的完整索引用 `research_text` 只读视图提供原有列。正文、物理主键、父项、语言和来源坐标逐条保留，重复的来源表、字段、文件和解析批次信息单独存储。两个来源有相同正文时仍有各自的记录和引用。已有平铺索引仍可读取，阶段恢复继续要求实现和输入完全匹配。

新库的 FTS5 索引使用大小写敏感的 trigram，只保存命中行号，不存词位。适合走全文索引的字面查询取最多四个三字符片段求交集，在排序和截取页面前用 `instr` 核对连续原文。直接对内部索引执行长短语 `MATCH` 不再适用。请使用 `search_evidence`。短词或含标点的扫描查询在当前连接内最多保留 16 组排序位置，每组最多 256 对等级和行号。翻页仍回查来源，关闭连接即清空，原有游标可在同一语料重新打开后使用。

Research 的适用父项和正文投影使用流式 `executemany`，按原顺序逐行消费来源，不累积整表待写列表；父项查询按最多 512 个来源行分批。每次批量写入完成后才检查 coverage 或运行后续投影，全部物理身份、候选、SQLite 约束和完整独立 oracle 保留。512 行限制不是进程总内存上限，单行正文大小仍影响内存。构建报告的 `phase_seconds` 分别记录投影、FTS、独立 oracle、压缩和发布耗时，`component_seconds` 记录各输入的投影及 seal 检查耗时。

Research 在目标目录创建独占的 `.research-*.sqlite` 私有磁盘库。SQLite 主缓存默认 16 MiB，`--jobs 3`、`--jobs 4` 或 `--jobs 6` 时为 256 MiB。临时库缓存为 8 MiB，关闭写库 mmap，临时工作使用文件。主库 `max_page_count` 根据本阶段剩余额度限制，默认保留一个数据库映像和 16 MiB reserve。显式压缩模式为两个映像保留空间，压缩前再次核对页数及输出和系统临时卷空闲。保留原 `journal_mode=OFF` 与 `synchronous=FULL`，不引入未计入预算的全库回滚镜像。以上限制适用于 SQLite 缓存和页数，整个 Python 进程及独立核验器的内存峰值仍需另行监测。

投影边界、FTS、oracle、可选 VACUUM 和发布事件逐条刷盘到 `index-oracles/index-staging-*.jsonl`。两份完整核验报告分别保存。旧 `index-memory-oracle-*.json` 文件名保留兼容，但现在核验的是磁盘 staging。最终映像由新的只读连接执行同样的完整核验，写入 `index-final-image-oracle-*.json`；两次结果必须一致，验证期间及发布后的字节 SHA 均须匹配。显式压缩模式还保留 `index-post-vacuum-oracle-*.json`。发布采用禁止覆盖的重命名。失败时保留已创建的私有/已发布数据库、现存 sidecar 和诊断，不以删除现场回滚；SQLite 关闭连接仍可能回滚未提交事务，失败字节不自动具备恢复或查询资格。

## 构建

先运行无游戏数据测试，再执行高成本完整构建：

```sh
.venv/bin/python -m pytest -q
```

其中 `tests/test_research_pipeline.py` 使用微型合成 SQLite 输入，实际贯通阶段回执、
索引 builder、独立完整 oracle、新配置及五工具 MCP 子进程；还检查空 scope、
unsupported 保留、声明遗漏、虚报 complete、搜索分页和两输出隔离。
Event/Native 的实际调度签名与动态路径另由编排测试检查。
这些检查适合修改后的第一轮反馈，不代替真实来源的全量正文/关系验证。
完整重建是最后的来源验收，不应当用来逐个发现参数、状态和声明接线错误。

以下 `HEADROOM_BYTES` 应填入刚完成的项目容量实测余量：

先完成 [固定模型与 semantic 依赖准备](building-semantic.md)。构建过程不自动下载模型：

```sh
.venv/bin/python scripts/build.py \
  --source data/AnimeGameData \
  --historical-source data/AnimeGameData-history \
  --output-root data/rebuilt \
  --model-cache data/model-cache \
  --stage all
```

主链顺序为 core、Character、NPC/Dialog/Reminder、独立文本组件、Quest/Talk、Codex、R0、Readable/Subtitle、Event、Native、统一索引和向量 overlay。默认 `--jobs 2` 提前以独立进程构建 R0；到主链 R0 屏障时等待，并核对其完整资格回执。进程隔离 GC、输入缓存和 SQLite writer；不并行写同一数据库，统一索引和向量阶段仍等待全部必需输入。

`--jobs 1` 保留完整串行路径，适用于内存受限环境或串行对照。`--jobs 3`、`--jobs 4` 和 `--jobs 6` 在全量构建中使用一个协调进程，分别启动最多三个、四个和六个独立来源进程，按声明的依赖启动十五组任务。R0、Quest/Talk 和 core 可以同时开始，第四个进程可同时处理叙事。Codex 等待 core，Readable 等待 R0 和独立文本。叙事就绪后可处理除 Event 12 以外的活动资料。Event 12、任务后续组件和 Talk 物理归档等候 Quest/Talk 来源组。Native 的三个分组分别等待所需的活动、任务和叙事产物。各组返回后协调进程重新核验依赖，全部通过后才进入统一索引。单独指定组件阶段时不会自动扩展任务。

Windows 上的 R0、任务对白和可读文本扫描可并发预读小文件，每次扫描独立打开原始来源，仍按清单顺序解析和写入。每个扫描进程最多保留 32 个预读请求，每个请求最多缓存 256 KiB，大文件按顺序单独读取。预读队列上限不包括解析、数据库缓存和核验所需的内存。

统一索引始终由单个进程写入。完整核验独立执行两次，每次都检查覆盖范围、容器、关系、候选和所有正文的来源及归属。并行读取时按连续 ID 区间分配正文，核对区间、总行数和文件身份。两份完整报告必须一致。

| 构建选项 | 未启用 `--compact-index` 时的索引核验 |
| --- | --- |
| `--jobs 1` 或 `2` | 两轮依次执行，每轮在同一进程内核对全部行。 |
| `--jobs 3` | 两轮依次执行，每轮使用一个主进程和两个只读正文进程。 |
| `--jobs 4` | 两轮同时执行，每轮使用一个主进程和一个只读正文进程。 |
| `--jobs 6` | 两轮同时执行，每轮使用一个主进程和两个只读正文进程。 |

同时核验只在最后一次写入已提交并刷盘后开始。核验前、关闭写连接后和发布后的文件摘要必须一致。显式启用 `--compact-index` 时，先核验原库，再核验压缩后的映像，每轮最多三个只读正文进程。

Windows 桌面源码安装器与未指定并发数的 `setup.cmd` 默认启用 `--adaptive-jobs`。直接运行 `scripts/build.py` 时可在 `--stage all` 下显式启用，此时 `--jobs` 是并发上限。所有档位均按上述十五组依赖调度。内存恢复后可提升并发，启动 core 时重新评估 TextMap 缓存，来源进程结束后再选择索引并发度。动态选中两路时，SQLite 主缓存为 256 MiB，两轮核验依次执行，每轮使用一个主进程和一个只读正文进程，也可提前计算向量。手动固定两路仍按上表执行。

Windows 动态调度和固定三路及以上的全量构建在启动额外来源进程和提前计算向量前，会重新检查可用物理内存及系统剩余提交额度。任一低于 5 GiB 时，协调进程等待在途来源任务释放资源，至少允许一个已就绪的任务继续。向量预计算遇到同样的条件时延至索引发布后执行。其他程序在检查后的突发分配仍可能导致内存不足。

动态构建含向量时，Windows 构建进程默认设置 `OPENBLAS_NUM_THREADS=1`，减少 NumPy 初始化时的内存预留。保留调用方已有的环境变量和独立的 `--embedding-threads` 参数。恢复时按原始调用记录核对索引并发数，仍须通过完整的身份、参数、文件摘要和独立验证检查。

三路、四路和六路全量向量构建可在全部文本行提交后，与查询索引、全文索引和两轮来源核验并行计算本次输入的文本向量。这部分计算只使用内存和显式指定的固定模型。只有索引完成核验和发布，并重新比对实现、模型、环境与按物理顺序提取的每个文本窗口后，才会写入语义文件。语义阶段仍须独立验证。失败时停止未完成推理，不从磁盘加载旧向量。此模式增加临时内存占用。Windows 显式使用至少 4 个推理线程时每批处理 16 条输入，其余情况保持 32 条。可用 `--embedding-threads` 指定线程数。

失败会停止后续阶段，并终止、等待本次 worker 及其验证器后代退出。Linux 使用独立进程组，Windows 在释放启动门之前加入独立 Job Object。所有进程树先停止，随后才关闭和写入诊断。一个清理错误不会跳过另一个 worker。日志、未完成数据库和 sidecar 保留，退出码为零不代替来源核验。输出根目录仍只允许一个构建协调进程，不能对同一路径同时启动两个独立 `--stage all`。

仅需基础数据时显式加 `--without-semantic`，不需要模型参数。生成的依赖绑定只引用本次输出；来源读取失败、scope 漂移或 seal 错配时停止，不寻找其他部署的数据库。

Research 独立 oracle 每批最多回读 256 个物理键，保持每个请求的身份、顺序及缺失/歧义检查；同一身份的重复请求不合并。容器和候选数量通过完整关联核对，初始及最终映像的两次完整来源 oracle 均保留。批量读取不是抽样或整体内存硬上限，单行正文大小仍影响峰值。

每个阶段保留 `invocation.json`、`build.json`、`verify.json`、`verified.json` 与 artifact。只有明确成功的独立验证结果才能创建最后的成功回执；NOT_RUN、SKIPPED、PARTIAL、空结果、未知或冲突状态均拒绝。失败结果和诊断保留，不覆盖旧证据。

v3 阶段回执绑定 Python/SQLite/直接依赖版本、阶段代码域、SQL、静态 manifest/recipe、显式依赖与参数，以及三个报告文件的 size/SHA。恢复逐项检查，并拒绝 SQLite sidecar。未核验、失败、损坏或旧版回执不能自动恢复，必须保留原目录并使用新输出。代码域在 `recipes/build-code-scopes.json` 明确列出；未分类实现和全部静态合同仍共享，未知阶段绑定全部实现。v2 不自动转签为 v3。明确隔离的对白运行时代码变化不使数据阶段失效；无关文档、测试和 Git commit 变化不使回执失效。

Character 后续组件通过本次 metadata 中显式的 `local-character-foundation-v1` 合同消费新 foundation：检查本次 artifact、完整 v3 回执、报告 seal、实现/环境和来源 scope，并重跑原独立 foundation 来源 oracle，要求结果与已封存报告一致。text/lore/voice 的 release 和 run 身份绑定本次 foundation 的实际 size/SHA，lore/voice 的 text 依赖也须精确匹配该 foundation。没有本地合同的历史路径继续要求原固定 artifact seal；不将新数据库写成历史 artifact，也不修改历史凭据。

Native Message 属于 `--stage quest`：先完成本次 Quest/Talk、QuestNarrative 和独立 oracle，再在 metadata 中生成 `local-native-message-quest-narrative-v1` 绑定。消费时核对这两个阶段的当前 v3 回执、完整显式输入、实现/环境和 artifact/report seal，重跑 QuestNarrative 独立来源 oracle；MainQuest 候选集从本次目标 occurrence 与消息原始 locator 完整重建。历史 message scope 的路径、parser/run 与 seal 原样保留，不作为新构建的依赖。

Readable 与 Subtitle 在消费 R0 前先核对本次完整 v3 依赖回执，再将精确 R0 size/SHA 写入本次 `metadata/` 下的作用域。其来源范围和 run 约束保留，builder 与独立 verifier 使用同一份作用域并继续精确核验；该动态文件也纳入阶段输入 seal。源码中的历史作用域及字节 seal 不改写，未核验、漂移或其他输出的依赖回执不能用来生成当前绑定。

动态文件不再写入源码树：

```text
data/rebuilt/
├── <component>/artifact.sqlite + build/verify/invocation/verified.json
├── bound-scopes/
├── metadata/manifests/          # 此次 bundle/profile/registry/资格绑定
├── complete-bindings.json       # 此次 exact artifacts 的显式本地路径
├── index-oracles/
├── semantic/                    # 向量、映射、独立 oracle 与专用成功回执
├── runtime-config.literal.json  # 默认完整构建中的基础数据显式入口
└── runtime-config.json
```

运行配置的四个文件路径相对于 `runtime-config.json` 解析，不相对于调用者工作目录；既有绝对路径仍兼容。artifact 和来源身份绑定保留显式本地路径，不能只移动配置后猜测新数据位置。输出间不共享动态 manifest，不修改模块全局变量指向其他构建。两套小型输出已做并行隔离测试；大型构建仍须按实际同时峰值逐次安排。

`--stage` 可用于定位阶段，但不是完整通过的替代。原始失败目录须保留；不能覆盖旧 artifact 或删除失败报告后宣称首次通过。

## 启动

成功后生成 `data/rebuilt/runtime-config.json`，并执行 runtime smoke。还可单独检查或启动 stdio MCP：

```sh
.venv/bin/python scripts/serve.py \
  --config data/rebuilt/runtime-config.json --check

.venv/bin/python scripts/serve.py \
  --config data/rebuilt/runtime-config.json
```

默认 surface 复用原五工具：describe/search/read/follow/inspect。加 `--surface narrative` 复用独立 query/inspect 便利接口及 Book/Story 续读。客户端通过上述 stdio 命令连接；源码安装和数据构建不自动修改个人 Codex 配置。

五工具请求使用生成 profile 中的 `corpus_ref`。此来源核验入口尚未晋级为正式 release；便利接口的自然问题应明确写出本次构建的版本，如“7.2这本《终北祷歌·上》讲什么？”。单个配置只读取其固定版本，不继承原部署的日常默认配置。

生成配置绑定本次 exact artifacts、parser/run、来源归档和索引。其 `accepted` 历史字段仅满足已有 prepublication 协议，`product_accepted=false`，不是正式 release 晋级，也不是复制原部署的 acceptance。

程序化检查可启动真实 stdio 客户端，验证工具发现、五工具调用和 Book/Story 续读：

```sh
.venv/bin/python scripts/check.py \
  --config data/rebuilt/runtime-config.json
```

该检查不调用语言模型，不代表模型自主研究或最终答案质量验收。

## 范围

- 重建的是显式固定 snapshot 的有界数据产品及 literal Research 服务，不是全部游戏数据；未指定 `--source-version` 时仍为 7.1。
- 8 项 historical contract gaps 和 12 条 component gap records 不因重建消失；候选、未判明关系及有限 Event 范围保留。
- 默认完整入口包括独立 semantic overlay。`--without-semantic` 或单独 `--stage index` 仅构建基础数据；不能将 literal 启动成功写成 semantic 已验证。向量失败时保留基础数据配置，但不交付一个冒充完整向量构建的默认配置。
- 新来源绑定和代码会产生新的 parser/run 与 seal。完整来源正文和坐标核验，比复写旧数据库 SHA 更重要；不声称跨目录、跨 Python/SQLite 版本的数据库字节完全相同。
- 生成数据库、来源正文和包含路径的绑定均不提交 Git。静态 scope 与重建 recipe 保持 tracked；本次运行配置为 ignored 本地产物。
