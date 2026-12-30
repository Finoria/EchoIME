# 独立版 r168 Beta 1 打包与验证

普通用户可从 [GitHub Releases](https://github.com/Finoria/EchoIME/releases/tag/r168-beta.1) 下载单个 Windows x64 安装程序。安装流程和组件来源见[使用说明](RELEASE.txt)。

## 构建环境

- Windows x64，PowerShell，仓库内的 Python 3.12.15 x64 虚拟环境。使用带 Tcl/Tk 的 python-build-standalone 20261013 运行时。按[源码上手指南](../GETTING_STARTED.md)安装 requirements-dual.txt 中的依赖，准备 lab/SHA256SUMS 所列的三份 rerank-6x256 文件，运行一次 `python -m lab.build_solo` 获取校验过的雾凇原表。打包从这些原表重新离线建索引。
- MSVC 14.51.36231、Windows SDK 10.0.26100.0、x64 Visual C++ CRT 的 Microsoft.VC145.CRT 目录。构建需要对应该工具链的分发权限。构建脚本只接受已核验的 x86 和 x64 组件。更换工具链或源文件时，应复核产物与测试结果，再同步更新 release.py 与 native/setup.ps1 的指纹。
- 使用 [NSIS 3.0.4.1 便携构建工具](https://github.com/electron-userland/electron-builder-binaries/releases/download/nsis-3.0.4.1/nsis-3.0.4.1.7z)。压缩包 SHA-256 为 `9877df902530f96357d13a7a31ae2b9df67f48b11ffc9a1700a7c961574ec5fa`。将解压后含 Bin 和 COPYING 的目录传给构建脚本。

## 从仓库根目录运行

将下面的两个示例路径换成本机目录。输出目录必须尚不存在。若 SDK 或编译器不在默认位置，可按 [BUILD.md](../BUILD.md) 指定参数。

```powershell
$nsis = 'C:\BuildTools\nsis'
$crt = 'C:\BuildTools\Microsoft.VC145.CRT'
$out = Join-Path $PWD 'dist\r168-beta.1'
& ./native/build.ps1 -FocusFix
if ($LASTEXITCODE) { throw 'Native build failed' }
& ./.venv/Scripts/python.exe -E -s -B -X utf8 distribution/release.py $out $crt $nsis
if ($LASTEXITCODE) { throw 'Payload staging failed' }
& "$out/payload/runtime/python.exe" -I -B -X utf8 distribution/test_release_home.py "$out/payload"
if ($LASTEXITCODE) { throw 'Launcher check failed' }
& "$nsis/Bin/makensis.exe" /INPUTCHARSET UTF8 /V3 "$out/release.nsi"
if ($LASTEXITCODE) { throw 'NSIS failed' }
$exe = Join-Path $out 'EchoIME-r168-beta.1-Windows-x64-Setup.exe'
$p = Start-Process -FilePath $exe -ArgumentList '/VERIFY' -PassThru -Wait -WindowStyle Hidden
if ($p.ExitCode) { throw 'Isolated setup check failed' }
Get-FileHash -LiteralPath $exe -Algorithm SHA256
```

## 验证范围

- 只打包允许清单中的源码、图标、运行环境、原表和生成索引、模型、许可与组件。原表的文件头和哈希保留。原生组件来自 `native/diagnostics/focus`，脚本将安装模板的 `$soloRelease` 切换为真，限制为首次注册并检查版本归属。默认开发脚本的目标版本保持原样。
- `/VERIFY` 将应用部署到临时中文路径，执行与安装时相同的拼音、图形界面、水杉和连续 Tab 自检，生成临时快捷方式及卸载程序，调用相同的逐文件卸载逻辑。不会在桌面留下快捷方式，不会注册系统组件或写入 Windows 卸载项。
- 在干净的测试仓库里，可将 FocusFix 生成的两组 EchoTIP.dll 和 Smoke.exe 复制到对应的 native/bin/x64 和 native/bin/x86，运行 `./native/build.ps1 -SoloSmoke`，再用 `distribution/portable.py` 的 regression 函数在独立临时目录对 payload 跑三个测试模块。测试客户端不进入安装包。
- 清单用于发现安装文件变化。分发文件未进行代码签名，请从官方发布页下载并核对摘要。系统输入首次注册、注销与其他输入法共存仍需在全新 Windows 上验收。

