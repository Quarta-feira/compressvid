param([string] $ScriptPath = (Join-Path (Split-Path -Parent $PSScriptRoot) 'src/_compress_vid.ps1'))
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'src/compress_vid_policy.ps1')
$ScriptPath = (Resolve-Path -LiteralPath $ScriptPath).Path
$policyRoot = Join-Path ([IO.Path]::GetTempPath()) ('compressvid-policy-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $policyRoot | Out-Null
$policyCases = @(
    @{ Name = 'size'; Filter = 'testsrc2=size=320x180:rate=30'; FixtureCrf = 40; EncodeCrf = 1; FastStart = $false; OriginalAction = '-DeleteOriginal' },
    @{ Name = 'size-audio'; Filter = 'testsrc2=size=320x180:rate=30'; FixtureCrf = 40; EncodeCrf = 1; FastStart = $false; OriginalAction = '-MoveOriginal' },
    @{ Name = 'size-ready'; Filter = 'testsrc2=size=320x180:rate=30'; FixtureCrf = 40; EncodeCrf = 1; FastStart = $true; OriginalAction = '-DeleteOriginal' },
    @{ Name = 'ok'; Filter = 'color=c=blue:size=320x180:rate=30'; FixtureCrf = 23; EncodeCrf = 23; FastStart = $true; OriginalAction = '-MoveOriginal' }
)
foreach ($policyCase in $policyCases) {
    $caseFolder = Join-Path $policyRoot $policyCase.Name
    New-Item -ItemType Directory -Path $caseFolder | Out-Null
    $sourceClip = Join-Path $caseFolder 'guard.mp4'
    $expectedReason = if ($policyCase.Name -eq 'ok') { 'ok' } else { 'size' }
    $skippedClip = Join-Path $caseFolder "guard-180p-skip-$expectedReason.mp4"
    $sourceOptions = @('-v', 'error', '-f', 'lavfi', '-i', $policyCase.Filter)
    if ($policyCase.Name -eq 'size-audio') { $sourceOptions += @('-f', 'lavfi', '-i', 'sine=frequency=1000:sample_rate=48000') }
    $sourceOptions += @('-t', '2', '-c:v', 'libx264', '-crf', [string]$policyCase.FixtureCrf, '-preset', 'slow', '-pix_fmt', 'yuv420p',
        '-profile:v', 'high', '-level', '4.1', '-g', '60', '-keyint_min', '60', '-sc_threshold', '0')
    if ($policyCase.Name -eq 'size-audio') {
        $sourceOptions += @('-map', '0:v', '-map', '1:a', '-map', '1:a', '-c:a', 'aac', '-b:a', '96k', '-metadata:s:a:0', 'language=eng', '-metadata:s:a:1', 'language=por')
    } else { $sourceOptions += '-an' }
    if ($policyCase.FastStart) { $sourceOptions += @('-movflags', '+faststart') }
    & ffmpeg @sourceOptions $sourceClip
    if ($LASTEXITCODE -ne 0) { throw "Fixture '$sourceClip': '$LASTEXITCODE'; esperado exit 0." }
    $originalStreamHash = & ffmpeg -v error -i $sourceClip -map 0 -c copy -f streamhash -hash sha256 -
    if ($LASTEXITCODE -ne 0) { throw "Hashes de '$sourceClip' falharam; esperado exit 0." }
    $originalHash = (Get-FileHash -LiteralPath $sourceClip -Algorithm SHA256).Hash
    Push-Location $caseFolder
    try {
        $policyLog = & pwsh -NoProfile -File $ScriptPath -Crf $policyCase.EncodeCrf $policyCase.OriginalAction 2>&1
        $policyExit = $LASTEXITCODE
        $secondRun = & pwsh -NoProfile -File $ScriptPath -Recurse 2>&1
        $secondExit = $LASTEXITCODE
    }
    finally { Pop-Location }
    if ($policyExit -ne 0 -or -not (Test-Path -LiteralPath $skippedClip)) {
        throw "Rejeicao '$($policyCase.Name)' com exit '$policyExit'; esperado '$skippedClip'. Log: $($policyLog -join [Environment]::NewLine)"
    }
    if ($policyCase.FastStart -and (Get-FileHash -LiteralPath $skippedClip -Algorithm SHA256).Hash -ne $originalHash) {
        throw "Fonte '$skippedClip' mudou; esperado SHA256 '$originalHash'."
    }
    $preservedStreamHash = & ffmpeg -v error -i $skippedClip -map 0 -c copy -f streamhash -hash sha256 -
    if ($LASTEXITCODE -ne 0 -or ($originalStreamHash -join "`n") -cne ($preservedStreamHash -join "`n")) {
        throw "Hashes das faixas de '$skippedClip' divergentes; esperado conteudo comprimido original."
    }
    if (-not (Test-VideoFileFastStart $skippedClip)) { throw "Fonte '$skippedClip'; esperado faststart preservado ou aplicado." }
    if (-not $policyCase.FastStart -and ($policyLog -join "`n") -notmatch 'Faststart aplicado sem recodificar') {
        throw "Log de '$skippedClip'; esperado confirmacao de faststart aplicado."
    }
    if ($policyCase.Name -eq 'size-audio') {
        $copiedSnapshot = (& ffprobe -v error -show_streams -of json $skippedClip) | ConvertFrom-Json -AsHashtable
        $copiedAudio = @($copiedSnapshot.streams | Where-Object { $_.codec_type -eq 'audio' })
        if ($LASTEXITCODE -ne 0 -or $copiedAudio.Count -ne 2 -or $copiedAudio[0].tags.language -ne 'eng' -or $copiedAudio[1].tags.language -ne 'por') {
            throw "Faixas/idiomas de '$skippedClip'; esperado dois audios eng e por preservados."
        }
    }
    if (@(Get-ChildItem -LiteralPath $caseFolder -Filter '*.part').Count -gt 0 -or (Test-Path -LiteralPath (Join-Path $caseFolder 'original'))) {
        throw "Rejeicao '$caseFolder' deixou parcial ou moveu original; esperado apenas a fonte renomeada."
    }
    if ($secondExit -ne 0 -or ($secondRun -join "`n") -match 'Processando:') {
        throw "Segunda execucao '$caseFolder': '$secondExit'; esperado ignorar o arquivo marcado."
    }
    Write-Output "POLICY_INTEGRATION_OK $($policyCase.Name) STREAM_HASHES_UNCHANGED FASTSTART_OK REPEAT_SKIPPED"
}
Write-Output "POLICY_INTEGRATION_ARTIFACTS $policyRoot"
