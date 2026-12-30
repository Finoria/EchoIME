param([string]$SdkRoot=(Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Windows Kits\10'),[string]$CompilerRoot='' ,[switch]$TestsOnly,[switch]$SpaceDiagnostics,[switch]$SoloSmoke,[switch]$SoloFromSource,[switch]$FocusFix)
$ErrorActionPreference='Stop'
if($FocusFix){
    if($TestsOnly -or $SpaceDiagnostics -or $SoloSmoke -or $SoloFromSource){throw 'Use FocusFix alone'}
    & "$PSScriptRoot\..\.venv\Scripts\python.exe" -I -B -X utf8 "$PSScriptRoot\prepare_focus.py"
    if($LASTEXITCODE){throw 'Cannot prepare the daily 0.9.0 sources'}
}
if($SoloFromSource){
    if($TestsOnly -or $SpaceDiagnostics){throw 'SoloFromSource requires a clean non-instrumented build'}
    $SoloSmoke=$true
}
$vswhere="${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs=& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
$vc=(Get-ChildItem "$vs\VC\Tools\MSVC" -Directory | Sort-Object Name -Descending | Select-Object -First 1).FullName
$inc=(Get-ChildItem "$SdkRoot\Include" -Directory | Sort-Object Name -Descending | Select-Object -First 1).FullName
$libvc=$vc
if($CompilerRoot){$vc=(Resolve-Path -LiteralPath $CompilerRoot).Path}
$sdkLib=Join-Path $SdkRoot "Lib\$(Split-Path $inc -Leaf)"
if(!(Test-Path -LiteralPath $sdkLib)){$sdkLib=$SdkRoot}
$oldI=$env:INCLUDE
$oldL=$env:LIB
$oldPath=$env:Path
Push-Location $PSScriptRoot
try {
  foreach($arch in @("x64","x86")){
    $dir="$vc\bin\Hostx64\$arch"
    $env:Path="$dir;$vc\bin\Hostx64\x64;$oldPath"
    $env:INCLUDE="$vc\include;$inc\um;$inc\shared;$inc\ucrt;$inc\winrt"
    $env:LIB="$libvc\lib\$arch;$sdkLib\um\$arch;$sdkLib\ucrt\$arch"
    $target=if($SoloSmoke -and $SpaceDiagnostics){"diagnostics/digits/$arch"}elseif($SoloSmoke){"diagnostics\solo\$arch"}elseif($SpaceDiagnostics){"diagnostics\$arch"}else{"bin\$arch"}
    if($FocusFix){$target="diagnostics\focus\$arch"}
    $out=New-Item -ItemType Directory -Force $target
    $intermediate=New-Item -ItemType Directory -Force "$PSScriptRoot\..\work\obj\$arch"
    $args1=@('/nologo','/std:c++17','/permissive-','/W4','/utf-8','/EHsc','/O2','/MT','/DUNICODE','/D_UNICODE','/guard:cf',"/Fo$intermediate\")
    $link=@('/link','/guard:cf','/DYNAMICBASE','/NXCOMPAT','ole32.lib','oleaut32.lib','user32.lib','advapi32.lib','uuid.lib','gdi32.lib')
    if($FocusFix){
        # Keep the tested base, the preview and this fix in separate folders.
        & "$dir\cl.exe" @args1 /LD "/Fe$out\EchoTIP.dll" diagnostics\focus\src\tip.cpp @link /Brepro /DEF:diagnostics\focus\src\echo.def "/IMPLIB:$intermediate\EchoFocus.lib"
        if($LASTEXITCODE){throw "Focus fix $arch build failed"}
        & "$dir\cl.exe" @args1 "/Fe$out\Smoke.exe" smoke.cpp @link
        if($LASTEXITCODE){throw "Focus test $arch build failed"}
        continue
    }
    if($SoloSmoke -and -not $SpaceDiagnostics){
        if($SoloFromSource){
            # Build ordinary code beside the isolated clients. Never touch bin or registration.
            & "$dir\cl.exe" @args1 /LD "/Fe$out\EchoTIP.dll" tip.cpp @link /DEF:echo.def "/IMPLIB:$intermediate\EchoTIP.lib"
            if ($LASTEXITCODE) {throw "Isolated TIP $arch build failed"}
            & "$dir\cl.exe" @args1 "/Fe$out\ContextSmoke.exe" smoke.cpp @link
            if ($LASTEXITCODE) {throw "Isolated context harness $arch build failed"}
        }else{
            Copy-Item -LiteralPath "bin\$arch\EchoTIP.dll" -Destination "$out\EchoTIP.dll"
        }
        & "$dir\cl.exe" @args1 /DECHO_SOLO_SMOKE "/Fe$out\Smoke.exe" smoke.cpp @link
        if ($LASTEXITCODE) {throw "Solo harness $arch build failed"}
        continue
    }
    if($SpaceDiagnostics){
        # Keep instrumented DLLs out of both the installer and ordinary tests.
        $args1 += '/DECHO_SPACE_DIAGNOSTICS'
        if($SoloSmoke){$args1 += '/DECHO_SOLO_SMOKE'}
        & "$dir\cl.exe" @args1 /LD "/Fe$out\EchoTIP.dll" tip.cpp @link /DEF:echo.def "/IMPLIB:$intermediate\EchoTIP.lib"
        if ($LASTEXITCODE) {throw "Diagnostic TIP $arch build failed"}
        & "$dir\cl.exe" @args1 "/Fe$out\Smoke.exe" smoke.cpp @link
        if ($LASTEXITCODE) {throw "Diagnostic harness $arch build failed"}
        continue
    }
    if(-not $TestsOnly){
        & "$dir\cl.exe" @args1 /LD "/Fe$out\EchoTIP.dll" tip.cpp @link /DEF:echo.def "/IMPLIB:$intermediate\EchoTIP.lib"
        if ($LASTEXITCODE) {throw "TIP $arch build failed"}
    }
    if(Test-Path smoke.cpp){
        & "$dir\cl.exe" @args1 "/Fe$out\Smoke.exe" smoke.cpp @link
        if ($LASTEXITCODE) {throw "Smoke $arch build failed"}
        & "$dir\cl.exe" @args1 /DECHO_LIVE "/Fe$out\Live.exe" smoke.cpp @link
        if ($LASTEXITCODE) {throw "Live $arch build failed"}
        & "$dir\cl.exe" @args1 "/Fe$out\Editor.exe" editor.cpp @link
        if ($LASTEXITCODE) {throw "Editor $arch build failed"}
    }
  }
} finally {
  $env:INCLUDE=$oldI
  $env:LIB=$oldL
  $env:Path=$oldPath
  Pop-Location
}

if(-not $TestsOnly -and -not $SpaceDiagnostics -and -not $SoloSmoke -and -not $FocusFix){
  $fx="$env:windir\Microsoft.NET\Framework64\v4.0.30319"
  & "$fx\csc.exe" /nologo /optimize+ /codepage:65001 /r:"$fx\WPF\UIAutomationClient.dll" /r:"$fx\WPF\UIAutomationTypes.dll" /r:"$fx\WPF\WindowsBase.dll" "/out:$PSScriptRoot\bin\x64\SceneReader.exe" "$PSScriptRoot\SceneReader.cs"
  if($LASTEXITCODE){throw "SceneReader build failed"}
}
