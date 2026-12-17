# 7.3 固定来源迁移

源码安装器和从当前源码打包的 Windows 桌面版选择 7.3。已发布的 [Windows 7.2 安装器](https://github.com/Andrew05213/genshin-lore-research/releases/tag/windows-7.2-v1) 仍绑定 7.2。[手动构建](../guides/building-dataset.md#显式构建-73) 需显式指定 `--source-version 7.3`。升级使用新的来源和输出目录，保留旧库、回执和项目配置。

## 来源与边界

固定 [DimbreathBot/AnimeGameData 的 7.3.0 提交](https://github.com/DimbreathBot/AnimeGameData/commit/663f2f3ea151be236d223b7fc3860df101edfac4)，上游标识为 `CNRELWin7.3.0_R50044743_S49994050_D49996788`。[静态来源记录](../../manifests/source/upstream-7.3.json) 同时绑定提交和文件树 `d1878ccdd3c4d233ba80303be258e77050cf0f79`。活动和任务回顾的历史比对仍使用独立的固定来源。

沿用 Schema20 的 33 个 core providers 和 35 个 Research 输入。静态合同只声明范围和预期，不携带构建验收结果。数据库、动态绑定和向量在本地重新生成。检索默认按字面匹配，语义检索只提供候选。

| 范围 | 7.3 来源观测与处理 |
| --- | --- |
| TextMap | [布局清单](../../recipes/textmap-layout-7.3.json) 记录 34 个文件的完整摘要和 13,049,263 个键值对的分文件计数。独立核验仍解析实际来源。 |
| 角色 | 18 个主文件共 11,183 行。档案字段由 `FBFBNKHLFAO` 变为 `LHMGICJPIBI`，191 个共有 ID 的对应值一致。Fetter 范围内有 10,121 个语音变体，保留缺少变体数组的记录。 |
| 任务和对白 | 4,572 个 Quest 文件和 58,188 个 Talk 文件分别有 1,422 和 36 种根签名。保留不能解码的映射，不推断说话人或播放顺序。 |
| 回顾与图鉴 | 任务回顾有 10 行和 8 行页签分组，历史字段连续性仅适用于已对齐的物理行。CodexQuest 的主行和辅助行分别为 512 和 146。 |
| 文档与叙述 | 更新本地化字段与 Reminder 的本地编号、后继引用。保留原始路径、来源坐标和未解析关系。 |
| 活动与其他档案 | 摄影活动的根选择器命中 10 个位置，页面选择器命中另外 14 个位置。只收录两组物理位置，不据此认定活动身份或逻辑顺序。Beyond 预览有 20/21 个对齐元组一致，保留局部匹配限制。 |

## 验证记录

原生 Windows 上首次运行发现 Quest 和 Special 的路径清单受平台分隔符影响。生成器现按 Git 路径使用正斜线，已重新生成相应合同。Git 检出时也为合同和配方固定 LF，以保持相互引用的文件摘要。

随后的一次并行运行中，Git for Windows 2.47.1 的状态检查异常退出，构建按来源检查规则中止。复跑在新目录进行，仅对构建进程关闭 Git 文件系统缓存和可选锁，仍校验提交、文件树与工作区。Windows 安装器会在新建的来源目录内关闭 Git 文件系统缓存，不改全局设置或既有来源。

第三次运行在活动 16 的 EchoShell 引用核验停止。7.3 的 Reminder 本地编号字段改为 `LAJGDDBHHPP`。修正构建器和独立核验器后，24 个提示编号、103 个语音编号均命中相应目标，活动 16 与 18 分别重新生成并核验了 237 和 223,464 行。Readable 的依赖核验也已显式绑定 7.3 Document 合同。

本记录只涉及合同声明的有界范围。历史 [7.2 Windows 复验](migration-7.2-windows.md) 与[安装耗时](../windows-installer-performance.md) 分开保留。
