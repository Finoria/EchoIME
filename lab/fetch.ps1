$ErrorActionPreference="Stop"
$root=Join-Path $PSScriptRoot "../work/echo11"
New-Item -ItemType Directory -Force $root | Out-Null
$expected=@{}
foreach($entry in Get-Content "$PSScriptRoot/SHA256SUMS"){
  $hex,$file=$entry -split '  '
  $expected[$file]="sha256:"+$hex
}
foreach($tag in "rerank-v2","model-v1"){
 $release=Invoke-RestMethod "https://api.github.com/repos/metasequoiaime/chinese-ime-lm/releases/tags/$tag"
 foreach($asset in $release.assets){
  if($asset.name -notmatch '^(rerank-(6x256|8x448)\.(ort|model\.json|vocab\.json)|sentence-model\.safetensors)$'){continue}
  if($expected[$asset.name] -ne $asset.digest){throw "Unexpected release digest"}
  $out=Join-Path $root $asset.name
  if(!(Test-Path $out) -or ("sha256:"+(Get-FileHash $out).Hash) -ne $asset.digest){
   Invoke-WebRequest $asset.browser_download_url -OutFile "$out.part"
   if(("sha256:"+(Get-FileHash "$out.part").Hash) -ne $asset.digest){throw "Digest mismatch: $out"}
   Move-Item -LiteralPath "$out.part" -Destination $out -Force
  }
  Write-Output "$($asset.name) $($asset.digest)"
 }
}

foreach($f in $expected.Keys){if(("sha256:"+(Get-FileHash (Join-Path $root $f)).Hash) -ne $expected[$f]){throw "Missing or modified $f"}}
