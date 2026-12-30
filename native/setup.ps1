param([ValidateSet('Install','Remove','Probe')][string]$Action='Install',[switch]$Elevated,[switch]$FreshOnly)
$ErrorActionPreference='Stop'
$soloRelease=$false
if(-not [Environment]::Is64BitProcess){throw 'Run with 64-bit PowerShell.'}
$root=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'EchoIME'
$version=Join-Path $root '0.9.0'
$hashes=@{
    x64='D092DDA73194715ACE9D2A1D68F13F133A82B650096A70E25A6F8124310E39CC'
    x86='DFBD7E298A855856535C9C494C050222A6A85387C5C2FC455537D982502BE20E'
}
if($soloRelease){
    $version=Join-Path $root '0.9.0.1'
    $hashes=@{
        x64='2C995F5590AB889120D660AE7531F08D5D33E92AF5DF00AF7423EF636CE24FB9'
        x86='EA375CCCC858F6FDC9110FD78A140A196E81BAA7A834E09AAB6FFEAA0F97EFE4'
    }
    $marker=Join-Path $version 'Solo-r168.marker'
    $FreshOnly=$Action -ne 'Remove'
}
$v081=@{
    x64='717DF05669490D976D1323615778F014A89C68151BFC0074AFE243A3E204F144'
    x86='D7C2C8C11C16E280FEA3939A218C128A71C6BBE1A706A37D2130AE68EB58A651'
}
$v080=@{
    x64='53710AD1A2051D61A6F6080642F2BC80B46B2A419C6815B3222D731BB4ABAAFD'
    x86='F2F83D44F207C99DA9C3318F65B00C2EFA76057742AF81B107F70F3F29C54190'
}
$v072=@{
    x64='0A4D49F0857EF86F90A580DB5C5C9726AE4B236F496FBDA9824F29129C1C7994'
    x86='5A49494287717377BEF1B1E0619AC4190FF5207FE46E43E6E5CA4B8B2E6107BC'
}
$v071=@{
    x64='A33C11F9AB443AA5F77D86A1AB97D30EDAA9F78C46BD4E769686D5C76CB12981'
    x86='4DF43B4F19CE4BC561B1EEEF08C444536E64D5FC1F1D2D9454C2D3CF2A42B554'
}
$v07=@{
    x64='265FDB62B2416CED6BC15115BB4180D4796A8E337B7687BE32093B41E5A1FFCD'
    x86='F764C004B2561A35B1B5BD81CC3D5E3A10676A9D04311F492434E3E1FA3F1FE2'
}
$v06=@{
    x64='88F35D21BC988CDED5528ABD6A4D1CF6FA18769F317B5D8CEA372565381B5E9C'
    x86='6DCF012620FFC04D698323888D96D8A6195A0A8F4CA0E65F46B869DF38DC5F73'
}
$priorHashes=@{
    x64='F5679B9F604D84B96831D120BFB08A5557CA1323D9E40E7A838D1C9B3A270FD0'
    x86='04995493EEF12BB1CD997BEF2CCF379D1BFBB3FD82368452509E1B7003CA7550'
}
$system=[Environment]::SystemDirectory
$reg=@{x64="$system\regsvr32.exe";x86="$env:SystemRoot\SysWOW64\regsvr32.exe"}
function Assert-EchoDll([string]$Path,[string]$Arch) {
    if((Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash -ne $hashes[$Arch]){throw "Unexpected DLL digest: $Path"}
}
function Update-EchoCom {
    # Existing profile and language ordering are preserved. Only Echo's two
    # InprocServer32 paths change. No unregistration or third-party installer.
    $views=@{x86='Registry32';x64='Registry64'}
    $keys=@{}
    $saved=@{}
    $path='SOFTWARE\Classes\CLSID\{CBDF6A87-045A-443A-9242-75B1944E87DA}\InprocServer32'
    try {
        foreach($a in 'x86','x64'){
            $hive=[Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine',$views[$a])
            try{$keys[$a]=$hive.OpenSubKey($path,$true)}finally{$hive.Dispose()}
            if(-not $keys[$a]){throw "Missing Echo COM key: $a"}
            $saved[$a]=$keys[$a].GetValue('')
            if($saved[$a] -eq "$root\0.5.0\$a\EchoTIP.dll"){
                if((Get-FileHash -LiteralPath $saved[$a]).Hash -ne $priorHashes[$a]){throw 'Unexpected prior build.'}
            }elseif($saved[$a] -eq "$root\0.6.0\$a\EchoTIP.dll"){
                if((Get-FileHash -LiteralPath $saved[$a]).Hash -ne $v06[$a]){throw 'Unexpected prior build.'}
            }elseif($saved[$a] -eq "$root\0.7.0\$a\EchoTIP.dll"){
                if((Get-FileHash -LiteralPath $saved[$a]).Hash -ne $v07[$a]){throw 'Unexpected prior build.'}
            }elseif($saved[$a] -eq "$root\0.7.1\$a\EchoTIP.dll"){
                if((Get-FileHash -LiteralPath $saved[$a]).Hash -ne $v071[$a]){throw 'Unexpected prior build.'}
            }elseif($saved[$a] -eq "$root\0.7.2\$a\EchoTIP.dll"){
                if((Get-FileHash -LiteralPath $saved[$a]).Hash -ne $v072[$a]){throw 'Unexpected prior build.'}
            }elseif($saved[$a] -eq "$root\0.8.0\$a\EchoTIP.dll"){
                if((Get-FileHash -LiteralPath $saved[$a]).Hash -ne $v080[$a]){throw 'Unexpected prior build.'}
            }elseif($saved[$a] -eq "$root\0.8.1\$a\EchoTIP.dll"){
                if((Get-FileHash -LiteralPath $saved[$a]).Hash -ne $v081[$a]){throw 'Unexpected prior build.'}
            }elseif($saved[$a] -ne "$version\$a\EchoTIP.dll"){throw 'Unexpected Echo version.'}
        }
        try {
            foreach($a in 'x86','x64'){
                $keys[$a].SetValue('',"$version\$a\EchoTIP.dll",[Microsoft.Win32.RegistryValueKind]::String)
                if($keys[$a].GetValue('') -ne "$version\$a\EchoTIP.dll"){throw "Registration failed: $a"}
            }
        } catch {
            foreach($a in 'x86','x64'){$keys[$a].SetValue('',$saved[$a])}
            throw
        }
    }finally{foreach($key in $keys.Values){if($key){$key.Dispose()}}}
}
function Invoke-EchoRegistration([string]$Arch,[bool]$Remove){
    $dll="$version\$Arch\EchoTIP.dll"
    Assert-EchoDll $dll $Arch
    $opts=if($Remove){'/s /u '}else{'/s '}
    $p=Start-Process -FilePath $reg[$Arch] -ArgumentList ($opts+'"'+$dll+'"') -WindowStyle Hidden -WorkingDirectory $system -PassThru -Wait
    if($p.ExitCode -ne 0){throw "Registration operation failed for $Arch ($($p.ExitCode))"}
}
function Set-EchoUser([int]$mode){
    Add-Type -TypeDefinition @"
using System.Runtime.InteropServices;
public static class EchoUser {
    [DllImport("input.dll",CharSet=CharSet.Unicode,ExactSpelling=true,SetLastError=true)]
    public static extern bool InstallLayoutOrTip(string id, int flags);
}
"@
    if(-not [EchoUser]::InstallLayoutOrTip('0804:{CBDF6A87-045A-443A-9242-75B1944E87DA}{7DAFA2A4-CAF8-4876-8C2F-877893DC45F8}', $mode)){throw 'Windows could not update the Echo user profile.'}
}
function Get-EchoRegistrationState {
    $id='{CBDF6A87-045A-443A-9242-75B1944E87DA}'
    $profile="SOFTWARE\Microsoft\CTF\TIP\$id\LanguageProfile\0x00000804\{7DAFA2A4-CAF8-4876-8C2F-877893DC45F8}"
    $com="SOFTWARE\Classes\CLSID\$id"
    $machine=Test-Path -LiteralPath "HKLM:\$profile"
    $anyTip=Test-Path -LiteralPath "HKLM:\SOFTWARE\Microsoft\CTF\TIP\$id"
    $views=@{x86='Registry32';x64='Registry64'}
    $count=0
    foreach($a in 'x86','x64'){
        $hive=[Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine',$views[$a])
        $key=$null
        try{
            $key=$hive.OpenSubKey($com)
            if($key){
                $count++
                $server=$key.OpenSubKey('InprocServer32')
                if(-not $server){return 'Conflict'}
                try{
                    if($server.GetValue('') -ne "$version\$a\EchoTIP.dll"){return 'Conflict'}
                    Assert-EchoDll "$version\$a\EchoTIP.dll" $a
                }finally{$server.Dispose()}
            }
        }finally{if($key){$key.Dispose()};$hive.Dispose()}
    }
    if($machine -and $count -eq 2){return 'Shared'}
    if($anyTip -or $count){return 'Conflict'}
    if(Test-Path -LiteralPath $version){
        if(!$soloRelease -or !(Test-Path -LiteralPath $marker)){return 'Conflict'}
        foreach($arch in 'x86','x64'){
            $existing="$version\$arch\EchoTIP.dll"
            if(Test-Path -LiteralPath $existing){Assert-EchoDll $existing $arch}
        }
    }
    return 'Fresh'
}
if($soloRelease -and $Action -eq 'Remove'){
    if((Get-EchoRegistrationState) -ne 'Shared' -or !(Test-Path -LiteralPath $marker) -or [IO.File]::ReadAllText($marker) -cne 'EchoIME-Solo-r168'){throw 'Retaining shared Echo components.'}
}
if($Action -eq 'Probe' -or $FreshOnly){
    if($Action -eq 'Remove'){throw 'Shared removal is not supported by Solo.'}
    $state=Get-EchoRegistrationState
    Write-Output "Echo registration: $state"
    if($Action -eq 'Probe'){exit 0}
    if($state -eq 'Shared'){
        Write-Output 'Existing Echo registration retained. No changes made.'
        exit 0
    }
    if($state -ne 'Fresh'){throw 'Existing or incomplete Echo installation. No changes made.'}
}
$admin=([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if(-not $Elevated){
    if($admin){throw 'Please start setup from a normal user account.'}
    if($Action -eq 'Install'){
        foreach($arch in 'x86','x64'){Assert-EchoDll "$PSScriptRoot\bin\$arch\EchoTIP.dll" $arch}
    }
    $argsLine='-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+$PSCommandPath+'" -Action '+$Action+' -Elevated'
    if($FreshOnly){$argsLine+=' -FreshOnly'}
    $proc=Start-Process -FilePath "$system\WindowsPowerShell\v1.0\powershell.exe" -Verb RunAs -WindowStyle Hidden -ArgumentList $argsLine -Wait -PassThru -WorkingDirectory $system
    if($proc.ExitCode -ne 0){
        if(Test-Path "$root\setup-error.txt"){Get-Content -LiteralPath "$root\setup-error.txt"}
        throw "Echo $Action failed ($($proc.ExitCode))."
    }
    if($Action -eq 'Install'){
        $tip='HKCU:\Software\Microsoft\CTF\TIP\{CBDF6A87-045A-443A-9242-75B1944E87DA}\LanguageProfile\0x00000804\{7DAFA2A4-CAF8-4876-8C2F-877893DC45F8}'
        if(!(Test-Path -LiteralPath $tip) -or (Get-ItemProperty -LiteralPath $tip).Enable -ne 1){Set-EchoUser 0}
    }else{Set-EchoUser 1}
    Write-Output "Echo $Action finished."
    exit 0
}
if(-not $admin){throw 'Administrator permission required.'}
foreach($p in @($root,$version,"$version\x86","$version\x64","$version\x86\EchoTIP.dll","$version\x64\EchoTIP.dll","$root\setup-error.txt")){
    if((Test-Path -LiteralPath $p) -and ((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)){throw 'Unexpected link in destination.'}
}
try {
    if($Action -eq 'Install'){
        if($soloRelease -and !(Test-Path -LiteralPath $marker)){
            $null=New-Item -ItemType Directory -Path $version -Force
            [IO.File]::WriteAllText($marker,'EchoIME-Solo-r168',[Text.Encoding]::ASCII)
        }
        foreach($arch in 'x86','x64'){
            $target="$version\$arch\EchoTIP.dll"
            $null=New-Item -ItemType Directory -Path "$version\$arch" -Force
            if(-not (Test-Path -LiteralPath $target)){[IO.File]::Copy("$PSScriptRoot\bin\$arch\EchoTIP.dll",$target,$false)}
            Assert-EchoDll $target $arch
        }
        if(Test-Path -LiteralPath 'HKLM:\SOFTWARE\Microsoft\CTF\TIP\{CBDF6A87-045A-443A-9242-75B1944E87DA}\LanguageProfile\0x00000804\{7DAFA2A4-CAF8-4876-8C2F-877893DC45F8}'){
            if($FreshOnly){throw 'Echo registration appeared during setup.'}
            Update-EchoCom
            exit 0
        }
        Invoke-EchoRegistration 'x86' $false
        try {Invoke-EchoRegistration 'x64' $false}
        catch {
            try {Invoke-EchoRegistration 'x64' $true}catch{}
            Invoke-EchoRegistration 'x86' $true
            throw
        }
    } else {
        foreach($arch in 'x64','x86'){
            $target="$version\$arch\EchoTIP.dll"
            if(Test-Path -LiteralPath $target){Invoke-EchoRegistration $arch $true}
        }
        foreach($arch in 'x64','x86'){
            $target="$version\$arch\EchoTIP.dll"
            if(Test-Path -LiteralPath $target){try{Remove-Item -LiteralPath $target -Force}catch{Write-Warning 'DLL in use. Sign out before cleaning up.'}}
        }
    }
    exit 0
}catch{
    if(Test-Path $root){$_ | Out-String | Set-Content -LiteralPath "$root\setup-error.txt" -Encoding UTF8}
    exit 1
}
