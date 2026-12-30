# Versioned update of an existing Echo 0.9.0 installation only.
# No layout install, unregistration, service restart or user profile changes.
param(
    [ValidateSet('Probe','Check','Apply','Restore')][string]$Action='Probe',
    [switch]$Elevated
)
$ErrorActionPreference='Stop'
if(-not [Environment]::Is64BitProcess){throw '64-bit PowerShell required.'}
$base=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'EchoIME'
$source=Join-Path $PSScriptRoot 'diagnostics\focus'
$old='0.9.0'
$fix='0.9.0.1'
$known=@{
    '0.9.0'=@{
        x64='D092DDA73194715ACE9D2A1D68F13F133A82B650096A70E25A6F8124310E39CC'
        x86='DFBD7E298A855856535C9C494C050222A6A85387C5C2FC455537D982502BE20E'
    }
    '0.9.0.1'=@{
        x64='2C995F5590AB889120D660AE7531F08D5D33E92AF5DF00AF7423EF636CE24FB9'
        x86='EA375CCCC858F6FDC9110FD78A140A196E81BAA7A834E09AAB6FFEAA0F97EFE4'
    }
}
$arches=@('x86','x64')
$views=@{x86='Registry32';x64='Registry64'}
$id='{CBDF6A87-045A-443A-9242-75B1944E87DA}'
$path="SOFTWARE\Classes\CLSID\$id\InprocServer32"
$profile="HKLM:\SOFTWARE\Microsoft\CTF\TIP\$id\LanguageProfile\0x00000804\{7DAFA2A4-CAF8-4876-8C2F-877893DC45F8}"
if(!(Test-Path -LiteralPath $profile)){throw 'Echo profile missing.'}
function Assert-EchoComponent([string]$File,[string]$Version,[string]$Arch){
    if((Get-FileHash -Algorithm SHA256 -LiteralPath $File).Hash -ne $known[$Version][$Arch]){
        throw "Unexpected Echo file $File"
    }
}
function Assert-EchoLocations {
    foreach($v in @($old,$fix)){
        foreach($arch in $arches){
            foreach($file in @($base,"$base\$v","$base\$v\$arch","$base\$v\$arch\EchoTIP.dll")){
                if((Test-Path -LiteralPath $file) -and ((Get-Item -LiteralPath $file -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)){
                    throw "Unexpected link $file"
                }
            }
        }
    }
}
function Get-EchoCurrent([bool]$Writable){
    $state=$null
    foreach($arch in $arches){
        $hive=[Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine',$views[$arch])
        try{$keys[$arch]=$hive.OpenSubKey($path,$Writable)}finally{$hive.Dispose()}
        if(!$keys[$arch]){throw "Missing Echo registration $arch"}
        $actual=$keys[$arch].GetValue('')
        if($actual -eq "$base\$old\$arch\EchoTIP.dll"){$version=$old}
        elseif($actual -eq "$base\$fix\$arch\EchoTIP.dll"){$version=$fix}
        else{throw "Unexpected registration for Echo $arch"}
        Assert-EchoComponent $actual $version $arch
        if($state -and $state -ne $version){throw 'Mismatched Echo registrations.'}
        $state=$version
    }
    return $state
}
Assert-EchoLocations
$write=$Action -in @('Apply','Restore')
$admin=([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if($Elevated -and !$admin){throw 'Administrator confirmation required.'}
$keys=@{}
try {
    $current=Get-EchoCurrent ($write -and $admin)
    if($Action -eq 'Probe'){Write-Output "Echo x86+x64 verified $current";return}
    $target=if($Action -eq 'Restore'){$old}else{$fix}
    foreach($arch in $arches){
        Assert-EchoComponent "$base\$old\$arch\EchoTIP.dll" $old $arch
        if($target -eq $fix){
            Assert-EchoComponent "$source\$arch\EchoTIP.dll" $fix $arch
            if(Test-Path -LiteralPath "$base\$fix\$arch\EchoTIP.dll"){
                Assert-EchoComponent "$base\$fix\$arch\EchoTIP.dll" $fix $arch
            }
        }
    }
    if(!$write -or $current -eq $target){
        Write-Output "Echo x86+x64 verified $current. Target $target. No changes."
        return
    }
    if(!$admin){
        $exe=Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
        $options='-NoProfile -NonInteractive -File "'+$PSCommandPath+'" -Action '+$Action+' -Elevated'
        $p=Start-Process -FilePath $exe -Verb RunAs -WindowStyle Hidden -WorkingDirectory ([Environment]::SystemDirectory) -ArgumentList $options -PassThru -Wait
        if($p.ExitCode -ne 0){throw "Echo update returned $($p.ExitCode)"}
    }else{
        foreach($arch in $arches){
            $file="$base\$target\$arch\EchoTIP.dll"
            if($target -eq $fix -and !(Test-Path -LiteralPath $file)){
                [void][IO.Directory]::CreateDirectory("$base\$fix\$arch")
                Assert-EchoLocations
                [IO.File]::Copy("$source\$arch\EchoTIP.dll",$file,$false)
            }
            Assert-EchoComponent $file $target $arch
        }
        $changed=@()
        try{
            foreach($arch in $arches){
                if($keys[$arch].GetValue('') -ne "$base\$current\$arch\EchoTIP.dll"){throw 'Echo registration changed.'}
                $keys[$arch].SetValue('',"$base\$target\$arch\EchoTIP.dll",[Microsoft.Win32.RegistryValueKind]::String)
                $changed+=$arch
                if($keys[$arch].GetValue('') -ne "$base\$target\$arch\EchoTIP.dll"){throw 'Readback failed.'}
            }
        }catch{
            foreach($arch in $changed){
                if($keys[$arch].GetValue('') -eq "$base\$target\$arch\EchoTIP.dll"){
                    $keys[$arch].SetValue('',"$base\$current\$arch\EchoTIP.dll",[Microsoft.Win32.RegistryValueKind]::String)
                }
            }
            throw
        }
    }
    foreach($arch in $arches){
        if($keys[$arch].GetValue('') -ne "$base\$target\$arch\EchoTIP.dll"){throw 'Verification failed.'}
        Assert-EchoComponent "$base\$target\$arch\EchoTIP.dll" $target $arch
    }
    Write-Output "Echo x86+x64 verified $target"
}finally{
    foreach($key in $keys.Values){if($key){$key.Dispose()}}
}
