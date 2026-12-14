# Downloads the optional RTMDet-hand box detector (Apache-2.0) once and checks SHA-256.
# Never fails the caller: without the model, tracking simply skips that fallback.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root 'rtmdet_hand.onnx'
$url = 'https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/rtmdet_nano_8xb32-300e_hand-267f9c8f.zip'
$zipHash = '9C0370A43C02B2FE42B4382ABA7383D97CFA3ED35623B655CAC4F0C25CFDE402'
$modelHash = '568D3EA97A5B142488366B67E036B6A5CB0A1FEF9087A710CB8E66B6979FBAC2'
$zip = Join-Path $root 'rtmdet_hand.zip'
$tmp = Join-Path $root 'rtmdet_hand.onnx.tmp'
try {
  if (Test-Path -LiteralPath $target) {
    if ((Get-FileHash -LiteralPath $target).Hash -eq $modelHash) { exit 0 }
    Remove-Item -LiteralPath $target -Force
  }
  & curl.exe -fLsS $url -o $zip
  if ($LASTEXITCODE -ne 0) { throw 'download failed' }
  if ((Get-FileHash -LiteralPath $zip).Hash -ne $zipHash) { throw 'archive checksum mismatch' }
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $archive = [IO.Compression.ZipFile]::OpenRead($zip)
  try {
    $entry = $archive.Entries | Where-Object { $_.Name -eq 'end2end.onnx' } | Select-Object -First 1
    if (-not $entry) { throw 'model missing in archive' }
    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $tmp, $true)
  } finally { $archive.Dispose() }
  if ((Get-FileHash -LiteralPath $tmp).Hash -ne $modelHash) { throw 'model checksum mismatch' }
  Move-Item -LiteralPath $tmp -Destination $target -Force
  Write-Host 'Fallback hand detector installed.'
} catch {
  Write-Host "Fallback hand detector unavailable ($($_.Exception.Message)); MediaPipe tracking still works."
} finally {
  Remove-Item -LiteralPath $zip, $tmp -Force -ErrorAction SilentlyContinue
}
exit 0
