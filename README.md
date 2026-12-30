<h1 align="center">Genshin Lore Research</h1>

<p align="center">
  《原神》剧情研究助手 · 本地检索与原文回查
</p>

<p align="center">
  <a href="https://github.com/Andrew05213/genshin-lore-research/releases/download/windows-7.3-v3/Genshin-Lore-Research-Setup.exe"><img height="36" src="https://img.shields.io/badge/Windows_x64-%E4%B8%8B%E8%BD%BD_7.3_v3_%C2%B7_EXE-146B61?style=for-the-badge&amp;labelColor=102F3C" alt="下载 Windows x64 安装包 · 7.3 v3"></a>
</p>

<p align="center">
  <a href="https://github.com/Andrew05213/genshin-lore-research/releases/tag/windows-7.3-v3">发布说明</a> ·
  <a href="https://github.com/Andrew05213/genshin-lore-research/releases/download/windows-7.3-v3/Genshin-Lore-Research-Setup.exe.sha256">SHA-256</a> ·
  <a href="docs/guides/windows-desktop.md">桌面指南</a> ·
  <a href="#从源码安装">源码安装</a>
</p>

## 从一句对白查起

> **胡桃提到「往生堂」时，在和谁说话？**

1. **找原文**　搜「往生堂」，从对白、书籍和角色故事中找到相关段落。
2. **读上下文**　查看前后几句的说话者标注，留意对白是否有[不同分支](docs/guides/reading-dialogue.md)。
3. **核对出处**　逐句回查引用。使用 MCP 时，还可以把读过的几句对白存成一张[来源卡](docs/guides/reading-dialogue.md#保存可回查的来源卡)。

独立助手支持纯本地关键词检索。启用 AI 研究后，问题、近期对话和检索材料会发给[所选模型服务](docs/guides/windows-desktop.md#连接与隐私)。

## 快速开始

[下载 Windows 7.3 v3 安装包](https://github.com/Andrew05213/genshin-lore-research/releases/download/windows-7.3-v3/Genshin-Lore-Research-Setup.exe)（约 122 MiB），双击运行并选择新目录。支持 Windows 10 / 11 x64，需 .NET Framework 4.8。安装包自带 Python 和 Node.js。

| 想怎么用 | 在安装向导中选择 |
| :--- | :--- |
| 打开独立窗口查原文，也可以接入模型提问 | **独立研究助手** |
| 在 Codex、Claude Code 等客户端里调用本地检索工具 | **接入已有 AI 助手** |
| 两种方式都用，共享一份数据库 | **完整安装** |

**第一次使用**，在「研究数据」中选「本机构建 7.3」。需要 Git for Windows 和网络，建议预留 **39 GB** 磁盘空间。默认按字面检索，需要语义检索时再勾选向量索引。

**安装时就能查原文**。简中词表校验完成后，在向导里输入关键词，按回车查看片段和来源位置。完整上下文、MCP 和可选语义检索在安装完成后开放。

**从 7.3 v2 升级**，选「使用已有数据库」并指定原库的 `runtime-config.json`，无需重建。v3 沿用 v2 的数据快照。

**从 7.3 v1 升级**，想使用[12 月 24 日修订的游戏数据](https://github.com/DimbreathBot/AnimeGameData/commit/660786898272e87b5c80560aa4b1e0f6b7cd908c)和更小的索引，请选「本机构建 7.3」。只想升级程序，可选「使用已有数据库」并指定旧库的 `runtime-config.json`。原库仍使用原来的快照和索引，客户端配置不会自动切换。

<details>
<summary>其他安装方式、安装耗时与文件校验</summary>

- 可以[导入个人离线包](docs/guides/windows-desktop.md#制作与导入个人离线包)，也可以先装程序，稍后准备资料。持有对应版本下载凭证时，可选[在线快速安装](docs/guides/windows-desktop.md#在线快速安装)，支持暂停和续传。
- [7.3 v3 分段实测](docs/reviews/installation-7.3-windows.md)中，从确认联网安装到返回首屏原文用时 **3 分 45 秒**。已有来源和模型时，含向量的完整重建与 MCP 检查用时 **18 分 54 秒**，输出约 **12.88 GB**。首次联网安装估算约 **22 分 33 秒**，网络慢或内存紧张时可能更久。
- 当前安装包未做代码签名。可将 PowerShell 命令 `Get-FileHash .\Genshin-Lore-Research-Setup.exe` 的结果与发布页的 SHA-256 文件比对，核对下载内容是否一致。

</details>

### 从源码安装

下载并解压仓库，或用 Git 克隆。在仓库根目录运行对应脚本。

- **[Windows](docs/guides/windows.md)**　双击 [`setup.cmd`](setup.cmd)
- **[Linux](docs/guides/linux.md)**　运行 `bash setup.sh`

脚本会准备依赖、固定的 7.3 来源和模型，构建含向量索引的数据库，检查并配置项目级 Codex MCP。完成后，在 Codex 中打开并信任该目录，重启 MCP 连接，用 `/mcp` 确认五个工具可见。

试试仓库自带的[研究 Skill](.agents/skills/genshin-lore-research/SKILL.md)，让 Codex 帮你整理一张来源卡。

```text
$genshin-lore-research
找一段胡桃提到「往生堂」的对白。
核对前后文和说话者，附上来源卡。
请把原文能确认的内容和推测分开。
```

<details>
<summary>源码目录、手动构建与单组件验证</summary>

源码环境需要 Python 3.12+ 和 Git。安装脚本将来源放在 `data/AnimeGameData-7.3-v2/`，输出写入 `data/rebuilt-7.3-v2/`，日志位于 `data/setup-logs/`。再次运行会核验已有构建回执，保留失败现场。遇到同名但配置不同的 MCP 连接时会停止，保留原配置。

- [手动构建 7.3](docs/guides/building-dataset.md#显式构建-73) 时显式传入 `--source-version 7.3`。`--stage all` 默认包含向量阶段，需先[取得固定模型](docs/guides/building-semantic.md)并指定 `--model-cache`。只构建基础数据可用 `--without-semantic`。
- [基础组件指南](docs/guides/building-components.md)保留了 7.1 固定快照的最小示例。可用 `python scripts/build_component.py --list` 查看 14 类组件。`activity_archive` 示例只处理两条活动配置，适合验证构建环境。

</details>

## 数据与验证

下表是 [7.3 在 Windows 上的构建结果](docs/reviews/migration-7.3.md#最终验证)，统计范围限于项目核验的 35 个输入。

| 文本 | 关系 | 候选 |
| ---: | ---: | ---: |
| **3,797,656** | **662,714** | **435,353** |

引用保留来源快照、解析与导入记录、原始位置和语言。语义检索只用于发现线索。同名或相似台词不能单独确认人物身份，文件顺序也不能确定剧情顺序。

<details>
<summary>验证范围、历史版本与构建性能</summary>

- [7.3 迁移记录](docs/reviews/migration-7.3.md)列出了固定快照和 Schema20 的 33 个核心数据提供方的验证范围。语义索引核验了 106,203 条窗口映射。
- 早期验证见 [Windows 源码指南](docs/guides/windows.md)、[7.2 Windows 复验](docs/reviews/migration-7.2-windows.md) 和 [7.2 安装耗时](docs/windows-installer-performance.md)。
- 此前的 [Linux 存储优化对照](docs/compact-evidence-storage.md)中，观测构建峰值从 25.53 GB 降至 16.49 GB。两组各运行一次，使用三个并行任务。另见[完整冷构建](docs/cold-build-throughput.md)和[非向量构建](docs/nonvector-build-performance.md)记录。

</details>

## 文档与开发

[![主分支工程检查](https://github.com/Andrew05213/genshin-lore-research/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Andrew05213/genshin-lore-research/actions/workflows/ci.yml)

- **了解项目**　[文档导航](docs/README.md) · [当前状态](docs/status.md) · [架构说明](docs/architecture.md) · [源码导航](src/genshin_lore/README.md)
- **参与开发**　[开发指南](docs/development.md) · [工程质量与 CI](docs/engineering-quality.md) · [命名与迁移](docs/naming.md) · [Agent 规则](AGENTS.md)

## 许可证

原创代码与文档采用 [Apache-2.0](LICENSE) 许可。仓库和公开安装包均不包含游戏正文、游戏数据库、模型权重或向量索引。上游数据、游戏原文、外部模型和第三方依赖沿用各自的权利与许可，详见[分发说明](docs/distribution.md)。
