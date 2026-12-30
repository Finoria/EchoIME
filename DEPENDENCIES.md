# 第三方依赖与许可核对

此页记录预览版使用的具体组件。Echo 自有代码采用 [GPL-3.0-only](LICENSE)，以下信息不能代替对最终分发文件的逐项核对。

| 组件 | Echo 如何使用 | 上游标注与发布前检查 |
| --- | --- | --- |
| [言泉 Cassotis IME](https://github.com/shenmin/cassotis-ime) | 双模型与单模型回退均读取另装的 2.11.0 词库、读音表，并加载模型 DLL | 项目 GPL-3.0。核实对应版本 DLL、模型和词库条款，以及进程内调用对组合分发的影响。用户另装不等于已解决全部授权问题 |
| [水杉 Windows](https://github.com/metasequoiaime/msime-windows) | 仅用于区分上游项目，Echo 的 8M 权重来自下列独立发布页 | Windows 项目标注 GPL-3.0。检查是否另有代码移植，不能从权重许可推断代码许可 |
| [水杉 rerank-v2](https://github.com/metasequoiaime/chinese-ime-lm/releases/tag/rerank-v2) | 两个引擎使用 6×256 权重 | 该版本权重 Apache-2.0。分发时附许可证和适用声明，保留计算图及 model.json 中的 attribution 和[语料署名](distribution/NOTICE-water.txt) |
| [雾凇拼音固定快照](https://github.com/iDvel/rime-ice/tree/a324536f15d62f0f46315c4ee93f58d01d294342/cn_dicts) | 独立版转换 8105.dict.yaml 和 base.dict.yaml 生成 SQLite 索引 | 项目记录为 GPL-3.0。原表含不同来源，须复核文件头、来源、转换说明及索引分发条件 |
| Python、Tcl/Tk、VC 运行库、ONNX Runtime 等 | 本机测试包运行环境 | 逐包核对版本、运行库分发条件、附带许可证和第三方声明，见[测试包清单](distribution/THIRD_PARTY.md) |

公开 Release 的独立版包含水杉权重及元数据、字词索引与原表、Python 运行环境和 Echo 系统输入组件。[安装包清单与来源](distribution/RELEASE.txt)和[打包流程](distribution/RELEASE.md)列出了具体内容。Git 源码树不含二进制程序或权重。独立版不包含言泉、Ollama 或 Qwen。
