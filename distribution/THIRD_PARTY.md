# Echo 0.19 本机测试包 · 第三方清单

仅作本机测试。未签名，未完成对外发布审查。Echo 自有代码采用 GPL-3.0-only。

- 言泉 Cassotis IME 2.11.0 由用户另行安装。运行时调用其基础词库、读音表和模型 DLL。项目仓库标示 GPL-3.0。词库和模型资产须分别核查。包内没有言泉程序、词库或权重。https://github.com/shenmin/cassotis-ime
- 水杉 chinese-ime-lm 的 rerank-v2 6x256 权重使用 Apache-2.0。随附 Apache-2.0.txt 与 NOTICE-water.txt，保留 ORT 和 JSON 内的原始署名，包含 C4、FineWeb-2、LCCC 和合成消息说明。https://github.com/metasequoiaime/chinese-ime-lm/releases/tag/rerank-v2
- Python 3.12.15 取自本机 uv 管理的 Windows 运行时。见 runtime/LICENSE.txt 及 tcl 目录。发布前还需复核独立 Python 构建、Tcl/Tk 和 VC 运行库的完整声明与分发条件。
- 版本见 requirements-dual.txt。runtime/Lib/site-packages 内保留各自的许可文件。NumPy 及随附库见 numpy 的 dist-info/licenses，ONNX Runtime 见 onnxruntime/LICENSE 和 ThirdPartyNotices.txt，flatbuffers 为 Apache-2.0，packaging 为 Apache-2.0 或 BSD-2-Clause，protobuf 为 BSD-3-Clause。依赖元数据核对不代替完整分发审查。
- 不含 Ollama、Qwen、用户词库、私人文档、会话记录或开发测试数据库。
