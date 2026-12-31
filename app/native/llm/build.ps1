# Builds runtime\llama\documental-llm.dll from shim.c.
#   pwsh -File build.ps1 -Headers <folder of llama.h and ggml*.h of the same llama.cpp build as runtime\llama>
param([Parameter(Mandatory)][string]$Headers)
$ErrorActionPreference = 'Stop'
$home_ = (Resolve-Path "$PSScriptRoot\..\..\..").Path
$dlls = "$home_\runtime\llama"
$work = Join-Path ([IO.Path]::GetTempPath()) "documental-llm-$PID"
New-Item -ItemType Directory $work | Out-Null
$vs = 'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat'
cmd /c "`"$vs`" >nul 2>&1 && set" | ForEach-Object { if ($_ -match '^([^=]+)=(.*)$') { Set-Item "env:$($matches[1])" $matches[2] } }
Push-Location $work
try {
  foreach ($d in 'llama', 'ggml', 'ggml-base') {
    $names = dumpbin /exports "$dlls\$d.dll" | ForEach-Object { if ($_ -match '^\s+\d+\s+[0-9A-F]+\s+[0-9A-F]{8}\s+(\w+)') { $matches[1] } } | Where-Object { $_ -match '^(llama|ggml)_' }
    Set-Content "$d.def" (@("LIBRARY $d.dll", 'EXPORTS') + $names)
    lib /nologo /def:$d.def /machine:x64 /out:$d.lib | Out-Null
  }
  cl /nologo /O2 /LD /MD /wd4996 /DLLAMA_SHARED /DGGML_SHARED /DGGML_BACKEND_SHARED "/I$Headers" "$PSScriptRoot\shim.c" llama.lib ggml.lib ggml-base.lib /Fe:documental-llm.dll
  if ($LASTEXITCODE) { throw 'cl failed' }
  Copy-Item documental-llm.dll $dlls -Force
} finally { Pop-Location; Remove-Item -Recurse -Force $work }
