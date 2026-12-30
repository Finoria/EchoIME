# 从源码构建与测试

要生成公开的 Windows x64 安装程序，请参阅[独立版打包与验证](distribution/RELEASE.md)。下文介绍开发环境。先按[上手指南](GETTING_STARTED.md)创建仓库内的 Python 3.12 环境并准备水杉 8M。只用独立试打时，无需 MSVC、言泉或管理员权限。

## 在窗口里试打

在仓库根目录运行。索引构建会下载固定版本的字词表并校验，输出在本仓库的 `work/echo11/standalone`。

```powershell
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -E -s -B -X utf8 -m lab.build_solo
if ($LASTEXITCODE -eq 0) { & $py -E -s -B -X utf8 -m lab.solo }
```

已安装言泉 2.11.0 x64 时，可改用 `Preview.cmd`。输入 `wojt`，看能否选到「我今天」。关闭试打窗口后临时词库清空。验收页中的桌面快捷方式属于本地安装环境，下载源码不会自动创建。可在本地浏览器查看 [按钮指南](button-guide.html) 和 [功能验收页](acceptance.html)。

## 复测首键修复

安装 Visual Studio 的 C++ 桌面工具、x86 与 x64 编译器和 Windows 10 或 11 SDK。使用 64 位 PowerShell，当前目录为仓库根目录。先构建隔离组件。测试还需要双模型环境和言泉。

```powershell
& ./native/build.ps1 -FocusFix
& ./.venv/Scripts/python.exe -E -s -B -X utf8 smoke_native.py --dual --focus-fix
```

如需指定非默认目录，可将 `-SdkRoot` 指向包含 Include 与 Lib 的 SDK 根目录。必要时用 `-CompilerRoot` 指向本机受信任的 MSVC 版本目录。测试在临时文档中回放固定字母，附加 `--context`、`--private` 或 `--exclude` 分别测试不同模式。

- `native/tip.cpp` 是开发分支的输入组件，含候选展示与选词实验。可用 `./native/build.ps1 -SoloFromSource` 生成隔离构建。
- `native/base_090` 保留 Echo 0.9.0 的源码基线。构建参数 `-FocusFix` 从该目录生成 0.9.0.1，复用开发分支的光标检查。修复前后差异见生成的 `native/diagnostics/focus/src/changes.diff`。这条路径无需访问旧 Git 仓库。
- 安装和更新脚本校验已知二进制指纹，只适用于相匹配的受测环境。请勿移除校验或把不同版本的组件混用。上述隔离测试不修改系统注册。

## 已知边界

遇到应用重复报告相同光标时，Echo 会检查输入框、光标位置和正文是否变化。实际失焦、正文被改或位置无法确认时，出于隔离需要仍会取消组字。各软件的输入框实现不同，不能从模拟回放推断全部软件的表现。

模型、索引、用户记录和本地运行环境不随 Git 提交。提交问题时请写明软件版本、操作步骤、虚构例词及预期与实际结果，避免附上真实词库、聊天记录或含私人内容的截图。
