# 第一次使用 Echo

以下步骤面向 Windows x64。测试包仅供本机验证，尚未签名或公开分发。源码目录与解压后的测试包使用不同入口。

## 第一次从 GitHub 下载

请按下面的「从源码准备环境」操作。源码中的 `Solo.cmd` 和 `Preview.cmd` 都用于窗口试打，首次设置不需要管理员权限。文中提及的安装助手、快捷方式和系统注册属于单独构建的测试包。请勿将本仓库里的注册脚本直接用于日用电脑。

## 已有测试包时试打

已有独立安装助手测试包时，完整解压到空目录，打开 `Echo.cmd`，选「立即试打」。输入 `wojt` 并按空格，预期得到「我今天」。有续写时按 Tab 逐段接受。关闭试打窗口即可，无需注册或更换当前输入法。

## 从源码准备环境

两个源码入口共用 Python 环境和水杉权重。只有双模型版需先安装[言泉](https://www.yanquan.org/) 2.11.0 x64。在仓库根目录使用已安装的 uv 创建环境。

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements-dual.txt
```

从[水杉 rerank-v2](https://github.com/metasequoiaime/chinese-ime-lm/releases/tag/rerank-v2) 获取 [校验表](lab/SHA256SUMS) 中对应的三份 6x256 文件，按表核对 SHA-256 后放入 `.venv/models`。

**双模型环境**　用下面的命令打开临时预览。

```powershell
.\.venv\Scripts\python.exe -E -s -B -X utf8 center.py --dual
```

**独立试打**　构建文件保存在仓库内的 `work/echo11/standalone`。[构建脚本](lab/build_solo.py) 会在缺少原料时联网下载固定版本的雾凇字词表与许可文件，校验后在该目录生成索引。已有同名索引可能被替换。确认目录后执行以下命令。详见[独立版构建记录](lab/SOLO.md)。

```powershell
.\.venv\Scripts\python.exe -m lab.build_solo
if ($LASTEXITCODE -eq 0) { .\Solo.cmd }
```

## 在其他应用中输入

先保留一种可用的备用输入法。已有旧组件或状态不明时先停在试打阶段。

- **独立安装助手**　先点「安装包自检」，再「安装应用」。已注册匹配组件时点「启动试用」。首次注册需另点「注册组件」并确认管理员提示。系统试用启动默认无痕，若要体验续写，请先阅读[隐私说明](PRIVACY.md)。
- **双模型测试包**　先运行 `Check.cmd`。遇到 `Conflict` 或 `Unknown` 时保留现状。`Shared` 表示可复用组件，运行 `Setup.cmd` 安装应用即可。`Fresh` 表示尚未注册，安装后还需在程序目录运行 `Register.cmd` 并确认管理员提示。用解压目录的 `Start.cmd` 启动，单模型回退用 `Fallback.cmd`。
- **切换**　切到其他输入法，正常退出旧服务，再启动目标服务。按 Win + 空格选择「Echo 回声拼音」。不要同时启动两个服务。

## 退出与卸载

先切换到其他输入法，退出服务。独立安装助手点「卸载应用」，双模型测试包运行原解压目录的 `Remove.cmd`。两者均保留用户数据和共享组件。卸载应用不会清空词库。详见[独立版说明](distribution/SETUP-SOLO.txt)和[双模型说明](distribution/GUIDE.txt)。
