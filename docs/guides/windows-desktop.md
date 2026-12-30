# Windows 桌面版与 7.3 本机构建

Genshin Lore Research 桌面版适用于 Windows 10/11 x64，使用 .NET Framework 4.8 的 WPF。安装包包含程序、专用 Python 运行环境及所需组件，独立助手另用随包提供的 Node.js 和 Pi。普通使用无需配置系统 Python 或 Node.js。源码仓库中的 [setup.cmd](../../setup.cmd) 仍保留原来的完整构建和项目级 Codex 配置流程。

## 安装

本页对应 7.3 v3 安装器，沿用 v2 的游戏数据快照。请在新目录安装。选「本机构建 7.3」会使用[修订后的快照](https://github.com/DimbreathBot/AnimeGameData/commit/660786898272e87b5c80560aa4b1e0f6b7cd908c)，来源和输出目录分别为 `AnimeGameData-7.3-v2` 与 `rebuilt-7.3-v2`。选「使用已有数据库」可继续读取 7.3 v2 或 v1 的原库，保留旧快照、索引和引用。离线包与分块凭证必须匹配快照，请用对应的 [7.3 v1](https://github.com/Andrew05213/genshin-lore-research/releases/tag/windows-7.3-v1) 或 [7.2](https://github.com/Andrew05213/genshin-lore-research/releases/tag/windows-7.2-v1) 安装器导入旧包。

[7.3 v1 发布时实测](../reviews/migration-7.3.md#最终验证)使用已下载的固定来源和模型，含向量的本地重建用时约 25 分 39 秒。若已建好库，选择「使用已有数据库」并连接 MCP 用时约 50.5 秒。

[优化后源码实测](../reviews/first-build-7.3-windows.md)中，默认基础构建自动选择了三路，连同桌面检查用时 **15 分 52 秒**，输出约 **11.92 GB**。启用向量并指定四路的完整构建连同桌面检查用时 **18 分 02 秒**，输出约 **12.88 GB**。首次联网安装还要计入下载、解包和客户端配置时间，另需为固定来源、可选模型和构建时的临时文件预留空间。

双击 `Genshin-Lore-Research-Setup.exe`，选择当前账户可写的**新目录**。已有目录不会被覆盖。程序按文件校验后发布启动入口。当前是便携式用户安装，可选桌面快捷方式，不注册系统服务。当前构建没有代码签名，文件摘要用于核对字节，不证明发布者身份。

- **独立研究助手**提供中文桌面窗口。输入简短关键词，本地服务查找候选、回读正文并核对出处。不使用 AI 时不需要密钥。
- **接入已有 AI 助手**安装数据引擎和配置工具，跳过 Node.js 与 Pi。若需独立窗口，可在新目录重新安装并选用已有数据库。
- **完整安装**同时提供两种入口，使用同一份运行配置。

研究数据可以单独准备。优先使用较短的本地路径，避免部分 Windows 应用的路径长度限制。

| 场景 | 选择 | 需要准备的内容 |
| --- | --- | --- |
| 已有私有下载凭证 | 在线快速安装 | 选择可信的 `.glrkey`。无需 Git，支持暂停、续传、选装语义检索。全新安装建议预留 22 GB。 |
| 本机已经建好库 | 使用已有数据库 | 选择原位置的 `runtime-config.json`。保留完整数据、模型和动态绑定。 |
| 换机、重装或离线使用 | 导入个人离线包 | 选择自己导出的 `.glrpack` 和存放目录。无需 Git 或网络。 |
| 第一次准备资料 | 本机构建 7.3 | 需要 Git for Windows 和网络。两份固定来源、可选模型、22 GB 构建空间和 1 GB 余量合计建议预留 39 GB。 |
| 只想先装程序 | 稍后准备 | 暂时不能查询，也不会写客户端配置。重新打开安装目录中的 `Genshin Lore Research.exe` 可继续设置。 |

选「本机构建 7.3」后，安装器并行准备完整的固定 7.3 来源和用于核验的历史文件。新建历史目录时，Git 按清单只检出活动和任务回顾需要的 43 个文件。服务器不支持对象过滤时，传输量可能更大。安装器会检查 Git 版本、工作区和文件摘要，保留已有的完整历史目录。只有勾选语义索引才会取得固定模型并生成向量，默认检索保持 literal。

向导按 CPU 和内存余量选择并行度。内存余量取可用物理内存与 Windows 剩余提交额度的较小值。至少 12 个逻辑处理器且有 14 GiB 余量时最多六路，其余设备使用一至四路。安装时可最小化到任务栏，进度按步骤显示已核验的来源组数或向量数。完成页和安装目录下 `setup-*.log` 的用时都不含等待用户确认配置的时间。

**7.3 v3 安装向导**在「本机构建 7.3」期间提供「安装中也能查原文」。主快照和两份简中 TextMap 通过校验后，就可以输入关键词，按回车查看原文片段及文件位置，每页最多 8 条。相同文本在不同位置分别显示。查不到某个词只说明这两份简中表没有字面命中。对白上下文、关联、MCP 和选装的语义检索要等安装完成。查询在本地进行，安装日志不记录关键词和结果，也不额外生成预览数据库。

向导还会在构建期间随内存恢复增加并发，在统一索引开始前重新评估可用内存。[新版联网与本地分段实测](../reviews/installation-7.3-windows.md)中，简中原文首屏在 3 分 45 秒返回。已有来源和模型时完整重建并检查 MCP 用时 18 分 54 秒。首次联网安装分段估算约 22 分 33 秒。网络速度和可用内存会影响实际耗时。

新下载先在独立目录中核验。下载中断后可重试，成功的来源仍会校验固定版本和工作区状态。已有构建只接受完整且匹配的阶段回执。遇到未完成数据库或身份变化时请保留失败目录及安装日志，按 [完整构建指南](building-dataset.md) 排查，必要时另选新目录。

## 在线快速安装

将单独取得的 `Genshin-Lore-Research-7.3.glrkey` 放在安装器旁边，或在「在线快速安装」中选择凭证。旁边同时有同名个人离线包时优先使用离线包。确认页会显示凭证指定的来源和完整下载量。确认安装前不会向资料服务器发送请求。普通程序包不带凭证或默认服务器。

- 默认勾选凭证中可用的语义索引和模型。关闭后只下载基础库和统一索引，默认搜索仍按字面匹配。两种目标分别为 `quick-7.3` 与 `quick-7.3-basic`，不会覆盖已有目录。
- 下载时可以暂停，随后点击「继续下载」。退出后重新打开**已安装的程序**，选择同一凭证与资料目录也可继续。重试会检查本机的加密缓存，服务器支持 HTTP Range 时可在分块内续传，否则只重新下载未完成的分块。
- 保留 `.glr-downloads` 可以复用同一批次已核验的密文。使用同一完整凭证从基础版切换到完整版时只需补下语义资料，解压后的两份库会分别占用空间。可以先选「使用已有数据库」重新连接已完成的资料。无需重试或复用时，退出安装器后可以移除这份下载缓存。
- 服务端只需保存加密文件。安装器在本地验证、解密、解压并重建路径，核对组件、索引和模型的摘要。应用数据和原始核验回执在本机可读，含游戏原文与部分原构建路径。不要共享资料目录、暂存目录或下载凭证。请仅使用自己信任且有权使用的资料。

### 准备下载目录

制包方需保留本机完整来源构建、原始输入、模型及核验记录。以下命令在安装目录执行。源码开发环境也可用 Python 3.12 和对应依赖运行同一制包脚本。例中的地址需要换为实际控制的 HTTPS 目录。

```powershell
.\python\python.exe -X utf8 .\desktop\packaging\build_quick.py create --config "D:\Lore\rebuilt-7.3-v2\runtime-config.json" --output "D:\Host\7.3" --access "D:\Private\Genshin-Lore-Research-7.3.glrkey" --base "https://files.example.com/7.3"
.\python\python.exe -X utf8 .\desktop\packaging\build_quick.py verify --output "D:\Host\7.3" --access "D:\Private\Genshin-Lore-Research-7.3.glrkey"
```

`create` 重新核对构建环境、输入、阶段回执和文件摘要。每次制包生成独立随机密钥。制包程序按最多 32 MiB 原始数据分块，用 Zstandard 压缩，以 AES-256-GCM 分别加密分块和清单。每个对象使用独立的随机 nonce，分块认证绑定资料文件名和块序号。对象名为密文的 SHA-256 加 `.glrchunk`。私有凭证固定了目录、密钥和加密清单的摘要。`verify` 检查目录中没有多余或缺失文件，在内存中逐块认证、解压并复算所有资料文件的摘要。两条命令都不上传文件。

**只将输出目录里的 `.glrchunk` 放入获准使用的静态文件服务。** 服务须以原始字节直接响应 GET，建议支持 Range。安装器不跟随重定向。远程地址必须使用 HTTPS，不可包含用户名、密码、查询参数或片段。只有本机回环测试允许 HTTP。凭证文件必须通过独立可信渠道取得，不要随分块、安装器或源码公开。任何持有凭证和分块的人均可解密。迁移地址时可用下面的命令生成另一份凭证，不会更换密钥或撤销旧凭证。如需更换密钥，必须重新制包。

```powershell
.\python\python.exe -X utf8 .\desktop\packaging\build_quick.py repoint --from-key "D:\Private\Genshin-Lore-Research-7.3.glrkey" --base "https://files.example.com/new/7.3" --access "D:\NewPrivate\Genshin-Lore-Research-7.3.glrkey"
```

源码仓库内的本机测试可用 `--base http://127.0.0.1:17862` 制作测试凭证，再从仓库根目录运行 `python desktop/packaging/preview_quick.py "D:\Host\7.3"`。此服务器只监听本机，仅接受指定格式的分块请求。可用 `--mbps 30` 对所有连接合计限速，或用 `--installer "<安装器完整路径>"` 在向导退出时自动结束服务。

## 制作与导入个人离线包

在支持离线导出的版本中完成一次本机构建，保留原始来源、回执和生成目录。打开设置里的「研究数据」，选择「使用已有数据库」并指定该次构建的运行配置，点击「导出个人离线包」。导出时会重新核对构建、验证记录和文件摘要。也可以在安装目录的 PowerShell 运行随包工具。

```powershell
.\python\python.exe -X utf8 .\desktop\backend\offline.py --config "D:\Lore\rebuilt-7.3-v2\runtime-config.json" --output "D:\Backup\Genshin-Lore-Research-7.3.glrpack"
```

将默认文件名的离线包放在安装程序旁，向导会预选它。也可以手动浏览文件。导入会检查可用空间，逐文件验证摘要，在所选目录新建 `offline-7.3`，按新位置生成本地路径绑定，再校验实际 MCP 服务。已有目标不会被覆盖。导入保留原来的关键词和可选语义能力。此副本供检索使用，不能用于恢复来源构建或代替原始构建回执。老版绝对路径资料仍可在原位置直接连接。

**仅导入本人制作、来源可信的离线包。** 文件摘要可以检测损坏，无法证明第三方发布者身份。离线包含上游原文、构建时的本地路径，以及构建时选用的向量模型。不要公开分发或提交到 Git。客户端设置、密钥、聊天记录与原始 Git 工作区不纳入离线包。

## 连接与隐私

安装器检查 PATH 中的 Codex 和 Claude Code，可手动勾选。指定已有项目后确认预览，核验通过才会按选择写入该项目的 `.codex/config.toml` 或 `.mcp.json`。原配置存在时保留同目录的 before-glr 备份，同名且不同配置会停止。通用 JSON 仅供复制。客户端可能需要重新加载项目并确认信任。检索范围、证据身份和来源限制见 [对白阅读](reading-dialogue.md)。

在「客户端与模型」中启用 AI 研究，选择预设或「自定义」，填写服务基础地址和模型名称。OpenAI 默认使用 Responses，DeepSeek、本机和自定义服务默认使用 Chat Completions。所有服务均可在「接口协议」切换。切换协议保留地址、模型名称和密钥，切换到其他服务预设会恢复该预设的默认协议。

例如，基础地址填 `https://gateway.example/api/v1`。选择 Responses 后，程序会请求 `/api/v1/responses`，选择 Chat Completions 后会请求 `/api/v1/chat/completions`。测试连接与正式提问使用相同协议。保存设置后，下次启动沿用所选协议。模型需支持流式响应与工具调用。本机回环 HTTP 接口可不填密钥，远程接口需要 HTTPS 和密钥。

模型名称可直接手填，也可在填写地址和密钥后点击「获取模型列表」并下拉选择。安装向导和已安装应用的设置页都支持此操作。程序仅在点击后向基础地址追加 `/models` 并发送 GET 请求，若已填写密钥则使用 Bearer 认证。获取列表不会发起模型对话。列表仅在本页使用，切换地址或密钥后需要重新获取。若服务不支持列出模型，仍可手动输入模型 ID。

获取列表后，点击模型名称右侧的箭头，或在名称框按 ↓ 打开搜索。搜索在本机进行，忽略大小写，空格分隔的关键词须全部命中。例如 `gpt mini` 可以匹配 `gpt-4.1-mini`。用 ↑ 和 ↓ 移动，按 Enter 或点击结果选用模型。按 Esc 关闭列表会保留原来的模型名。

测试连接会发出一条简短的模型请求，可能计费。启用 AI 研究会把问题、最近至多 20 条会话消息及工具返回的材料发给所选服务。只选关键词检索不会把请求转给模型。API 密钥用 Windows 当前账户的 DPAPI 保护并绑定服务地址，更换服务需重新填写。模型回答需要自行核对，来源检查只验证引用身份。

程序将设置保存在安装目录的 preferences.json。对话历史仅在内存中使用。项目配置、备份、日志、来源卡和数据库可能包含本机路径及私人材料，请勿提交或公开。退出客户端后可用备份恢复配置；若之后又改过配置或没有备份，仅移除本次添加的服务器项，保留其余条目。取消勾选不会自动删除原有项目配置。卸载时先断开连接，再移除快捷方式和程序目录。若数据放在程序目录内，应先保留数据、绑定和日志，避免误删。

## 从源码生成安装包

在原生 Windows、Git checkout 根目录准备 .NET SDK 9（Roslyn）、Node.js 24 与 npm、Python 3.12 和一份干净的可搬迁 Windows x64 CPython 3.12（含 pip、DLLs 和 Lib）。以下 PowerShell 命令中的路径替换为实际独立运行环境。Python 构建脚本需要新的 build/glr-runtime/python 目录；依赖准备会联网，若 hnswlib 缺 wheel，需 C++ Build Tools。

```powershell
$env:PYTHONUTF8 = '1'
npm.cmd --prefix desktop/agent ci --ignore-scripts
npm.cmd --prefix desktop/agent run build
npm.cmd --prefix desktop/agent test
python desktop/packaging/build_runtime.py --source-python "<standalone-python>"
python desktop/packaging/build_windows.py --fetch-node
```

打包脚本会核对 Node.js 压缩包与许可文件摘要并重新打包 Pi。后续已有本地输入时省略 --fetch-node。安装包与 SHA-256 在 dist 目录，文件清单及界面截图在 build/glr-windows。仅预览界面可运行 `python desktop/packaging/build_windows.py --ui-only`，该命令生成的 smoke.exe 不含安装载荷。

公开安装器可以随附两份静态清单。打包时从仓库中的活动和任务回顾合同汇总历史文件路径、Git 对象标识和 SHA-256。另一份 [TextMap 布局清单](../../recipes/textmap-layout-7.3.json) 只记录版本、格式、整文件 SHA-256 和条目数。它不含逐句哈希、文本键、正文或向量。安装时按本机文件的完整 SHA-256 选择读取方式，独立验证仍逐项解析本机原始文件。维护者可使用已核对的 7.3 来源重新生成清单，在仓库根目录运行以下命令并与仓库文件对照。输出文件须不存在。

```powershell
python scripts/maintenance/textmap_layout.py --version 7.3 --source data/AnimeGameData-7.3-v2 --output data/textmap-layout-check.json
```

准备公开 Release 时指定一个尚不存在的目录。脚本在界面测试通过后复核 EXE 的 SHA-256，只将安装器和同名 `.exe.sha256` 写入这个目录。命令不会上传文件。

```powershell
python desktop/packaging/build_windows.py --release-dir dist/Windows-Release-7.3
```

发布时只选择该目录里的两个文件。个人离线包、下载凭证、分块、数据库和测试日志均不属于公开安装器。

## 核验范围

运行完整打包命令后，在 PowerShell 指定尚不存在的试装目录。检查使用实际向导逻辑，不写个人客户端设置或快捷方式。

```powershell
python -m pytest -q desktop/backend tests/test_setup_project.py tests/test_research_pipeline.py
$trial = Join-Path $PWD 'build\desktop-trial'
$tools = Join-Path $PWD 'build\mcp-trial'
.\build\glr-windows\smoke.exe --unpack $trial both
.\build\glr-windows\smoke.exe --unpack $tools mcp
.\build\glr-windows\smoke.exe --probe $trial "<absolute-runtime-config.json>"
```

最后一项需自行准备来源核验通过的本地语料。它通过随包运行时执行关键词查询、回读和引用核对。合成模型、项目配置和已建数据库检查不涵盖全新 Windows 冷构建、在线模型回答质量、实际第三方客户端会话、软件签名或正式发布验收。
