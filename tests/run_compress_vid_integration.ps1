param([string] $ScriptPath = (Join-Path (Split-Path -Parent $PSScriptRoot) 'src/_compress_vid.ps1'))
$ErrorActionPreference = 'Stop'
$ScriptPath = (Resolve-Path -LiteralPath $ScriptPath).Path
$integrationRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('compressvid-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $integrationRoot | Out-Null
$integrationCases = @(
    @{ Name = 'aac-copy-cpu'; Audio = @('-c:a', 'aac', '-b:a', '96k', '-ac', '2', '-ar', '48000'); Copy = $true; Gpu = $false },
    @{ Name = 'aac-copy-mono'; Audio = @('-c:a', 'aac', '-b:a', '64k', '-ac', '1', '-ar', '44100'); Copy = $true; Gpu = $false },
    @{ Name = 'aac-reencode'; Audio = @('-c:a', 'aac', '-b:a', '192k', '-ac', '2', '-ar', '48000'); Copy = $false; Gpu = $false },
    @{ Name = 'no-audio'; Audio = @('-an'); Copy = $false; Gpu = $false },
    @{ Name = 'aac-copy-gpu'; Audio = @('-c:a', 'aac', '-b:a', '96k', '-ac', '2', '-ar', '48000'); Copy = $true; Gpu = $true },
    @{ Name = 'full-range-cpu'; Audio = @('-an'); Copy = $false; Gpu = $false; FullRange = $true },
    @{ Name = 'full-range-gpu'; Audio = @('-an'); Copy = $false; Gpu = $true; FullRange = $true },
    @{ Name = 'named-height-cpu'; Audio = @('-an'); Copy = $false; Gpu = $false; Stem = 'clip_1080p-720p'; Geometry = '1280x720'; HeightLimit = 719; ExpectedHeight = 718 },
    @{ Name = 'named-vertical-gpu'; Audio = @('-an'); Copy = $false; Gpu = $true; Stem = 'clip_720p'; Geometry = '180x320'; HeightLimit = 180; ExpectedHeight = 180 }
)

foreach ($integrationCase in $integrationCases) {
    $caseRoot = Join-Path $integrationRoot $integrationCase.Name
    New-Item -ItemType Directory -Path $caseRoot | Out-Null
    $stem = if ($integrationCase.ContainsKey('Stem')) { $integrationCase.Stem } else { 'sample' }
    $geometry = if ($integrationCase.ContainsKey('Geometry')) { $integrationCase.Geometry } else { '320x180' }
    $expectedHeight = if ($integrationCase.ContainsKey('ExpectedHeight')) { $integrationCase.ExpectedHeight } else { 180 }
    $sourceVideo = Join-Path $caseRoot "$stem.mp4"
    $cleanStem = if ($integrationCase.ContainsKey('Stem')) { 'clip' } else { 'sample' }
    $outputVideo = Join-Path $caseRoot "$cleanStem-$($expectedHeight)p-optimized.mp4"
    $fixtureAudioOptions = $integrationCase.Audio
    if ($integrationCase.ContainsKey('FullRange')) { $fixtureAudioOptions += @('-color_range', 'pc') }
    & ffmpeg -v error -f lavfi -i "testsrc2=size=$($geometry):rate=30" -f lavfi -i 'sine=frequency=1000:sample_rate=48000' `
        -t 2 -c:v libx264 -crf 10 -pix_fmt yuv420p @fixtureAudioOptions $sourceVideo
    if ($LASTEXITCODE -ne 0) { throw "Fixture '$sourceVideo' falhou; esperado exit 0." }
    $runOptions = @('-NoProfile', '-File', $ScriptPath)
    if ($integrationCase.Gpu) { $runOptions += '-UseGpu' }
    if ($integrationCase.ContainsKey('HeightLimit')) { $runOptions += @('-MaxHeight', [string]$integrationCase.HeightLimit) }
    Push-Location $caseRoot
    try { $conversionLog = & pwsh @runOptions 2>&1; $conversionExit = $LASTEXITCODE }
    finally { Pop-Location }
    $conversionLog | Set-Content -LiteralPath (Join-Path $caseRoot 'conversion.log')
    if ($conversionExit -ne 0 -or -not (Test-Path -LiteralPath $outputVideo)) {
        throw "Conversao '$caseRoot' falhou com exit $conversionExit; esperado MP4 final. Consulte conversion.log."
    }
    $resultProbe = (& ffprobe -v error -show_streams -of json $outputVideo) | ConvertFrom-Json -AsHashtable
    if ($LASTEXITCODE -ne 0) { throw "Saida '$outputVideo' invalida; esperado ffprobe exit 0." }
    $encodedVideo = $resultProbe.streams | Where-Object { $_.codec_type -eq 'video' } | Select-Object -First 1
    $encodedAudio = @($resultProbe.streams | Where-Object { $_.codec_type -eq 'audio' })
    if ($encodedVideo.codec_name -ne 'h264') { throw "Codec '$($encodedVideo.codec_name)'; esperado h264." }
    if ($integrationCase.Copy) {
        $inputAudioHash = & ffmpeg -v error -i $sourceVideo -map 0:a:0 -c:a copy -f hash -
        if ($LASTEXITCODE -ne 0) { throw "Hash de '$sourceVideo' falhou; esperado exit 0." }
        $outputAudioHash = & ffmpeg -v error -i $outputVideo -map 0:a:0 -c:a copy -f hash -
        if ($LASTEXITCODE -ne 0 -or $inputAudioHash -ne $outputAudioHash) {
            throw "AAC de '$outputVideo' mudou; esperado hash '$inputAudioHash', recebido '$outputAudioHash'."
        }
    }
    if ($integrationCase.Name -eq 'aac-reencode') {
        if ($encodedAudio[0].codec_name -ne 'aac' -or [int]$encodedAudio[0].bit_rate -gt 160000) {
            throw "Audio de '$outputVideo' inadequado; esperado AAC proximo de 128 kbps."
        }
    }
    if ($integrationCase.Name -eq 'no-audio' -and $encodedAudio.Count -ne 0) {
        throw "Audio inesperado em '$outputVideo'; esperado zero faixas."
    }
    if ($integrationCase.ContainsKey('FullRange') -and ($encodedVideo.pix_fmt -ne 'yuvj420p' -or $encodedVideo.color_range -ne 'pc')) {
        throw "Faixa de '$outputVideo': '$($encodedVideo.pix_fmt)/$($encodedVideo.color_range)'; esperado yuvj420p/pc."
    }
    & ffmpeg -v error -i $outputVideo -f null -
    if ($LASTEXITCODE -ne 0) { throw "Decodificacao de '$outputVideo' falhou; esperado exit 0." }
    $mp4Text = [System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes($outputVideo))
    if ($mp4Text.IndexOf('moov') -gt $mp4Text.IndexOf('mdat') -or $mp4Text.IndexOf('moov') -lt 0) {
        throw "Estrutura de '$outputVideo' inesperada; esperado moov antes de mdat para faststart."
    }
    if ($integrationCase.Gpu -and $encodedVideo.tags.encoder -notmatch 'h264_nvenc') {
        Write-Warning "GPU indisponivel neste teste; conversao e AAC validados via fallback: $($encodedVideo.tags.encoder)"
    }
    if ($integrationCase.ContainsKey('Stem')) {
        $firstOutputHash = (Get-FileHash -LiteralPath $outputVideo -Algorithm SHA256).Hash
        Push-Location $caseRoot
        try { $repeatLog = & pwsh @runOptions 2>&1; $repeatExit = $LASTEXITCODE }
        finally { Pop-Location }
        if ($repeatExit -ne 0 -or ($repeatLog -join ' ') -match 'Processando:' -or (Get-FileHash -LiteralPath $outputVideo -Algorithm SHA256).Hash -ne $firstOutputHash) {
            throw "Reexecucao '$caseRoot': '$repeatExit'; esperado saida normalizada preservada sem nova codificacao."
        }
    }
    Write-Output "INTEGRATION_OK $($integrationCase.Name) encoder=$($encodedVideo.tags.encoder)"
}
Write-Output "INTEGRATION_ARTIFACTS $integrationRoot"
