param([string] $ScriptPath = (Join-Path (Split-Path -Parent $PSScriptRoot) 'src/_compress_vid.ps1'))
$videoScriptPath = $ScriptPath
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'src/compress_vid_policy.ps1')
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'src/compress_vid_faststart.ps1')
$realVideoFfmpeg = (Get-Command ffmpeg -CommandType Application | Select-Object -First 1).Source
$videoSyntax = [System.Management.Automation.Language.Parser]::ParseFile($videoScriptPath, [ref]$null, [ref]$null)
foreach ($audioFunctionName in @('Test-VideoAacCopy', 'Get-VideoAudioArguments')) {
    $audioFunctionSyntax = $videoSyntax.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $audioFunctionName }, $true)
    . ([scriptblock]::Create($audioFunctionSyntax.Extent.Text))
}

class FakeVideoProbe {
    static [string] $Json = '{"streams":[]}'
    static [int] $ExitCode = 0
    static [string] $SourceJson = ''
    static [string] $ResultJson = '' 
}

function global:ffprobe {
    <# .SYNOPSIS Fornece metadados controlados nos testes. .EXAMPLE ffprobe -of json clip.mp4 #>
    [OutputType([string])]
    param()
    $global:LASTEXITCODE = [FakeVideoProbe]::ExitCode
    if ($args -notcontains '-show_streams') { return [FakeVideoProbe]::Json }
    if ([string]$args[-1] -like '*.part' -and [FakeVideoProbe]::ResultJson) { return [FakeVideoProbe]::ResultJson }
    if ([string]$args[-1] -notlike '*.part' -and [FakeVideoProbe]::SourceJson) { return [FakeVideoProbe]::SourceJson }
    $audioSnapshot = [FakeVideoProbe]::Json | ConvertFrom-Json -AsHashtable
    $pictureFixture = @{ codec_type = 'video'; codec_name = 'h264'; pix_fmt = 'yuv420p'; profile = 'High'; level = 31; width = 320; height = 180 }
    $fixtureStreams = @($pictureFixture)
    foreach ($audioFixture in @($audioSnapshot['streams'])) { $fixtureStreams += (@{ codec_type = 'audio' } + $audioFixture) }
    return (@{ streams = $fixtureStreams; format = @{ duration = '2.0'; format_name = 'mov,mp4' } } | ConvertTo-Json -Depth 5 -Compress)
}

class FakeVideoEncoder {
    static [bool] $FailGpu = $false
    static [bool] $FailCpu = $false
    static [bool] $HasGpu = $true
    static [bool] $FailDecode = $false
    static [int] $OutputBytes = 90
    static [System.Collections.Generic.List[string]] $Codecs = @()
    static [System.Collections.Generic.List[string]] $Invocations = @()

    static [string] AvailableCodec() {
        if ([FakeVideoEncoder]::HasGpu) { return 'h264_nvenc' }
        return 'libx264'
    }

    static [int] Encode([string[]] $EncoderArguments) {
        [string] $codec = $EncoderArguments | Where-Object { $_ -in @('h264_nvenc', 'libx264') } | Select-Object -First 1
        [FakeVideoEncoder]::Codecs.Add($codec)
        [FakeVideoEncoder]::Invocations.Add($EncoderArguments -join ' ')
        $outputPath = $EncoderArguments[-1]
        [byte[]] $fixtureBytes = [byte[]]::new([FakeVideoEncoder]::OutputBytes)
        [byte[]] $moovBox = @(0, 0, 0, 8, 109, 111, 111, 118)
        $moovBox.CopyTo($fixtureBytes, 0)
        [byte[]] $payloadSize = [BitConverter]::GetBytes([uint32]($fixtureBytes.Length - 8))
        [array]::Reverse($payloadSize)
        $payloadSize.CopyTo($fixtureBytes, 8)
        [Text.Encoding]::ASCII.GetBytes('mdat').CopyTo($fixtureBytes, 12)
        [System.IO.File]::WriteAllBytes($outputPath, $fixtureBytes)
        if ($codec -eq 'h264_nvenc' -and [FakeVideoEncoder]::FailGpu) { return 1 }
        if ($codec -eq 'libx264' -and [FakeVideoEncoder]::FailCpu) { return 1 }
        return 0
    }
}


class FakeVideoCopy {
    static [bool] $FailCopy = $true
    static [bool] $FailHash = $false
    static [bool] $ChangeHash = $false
    static [int] $OutputBytes = 100
    static [System.Collections.Generic.List[string]] $Invocations = @()

    static [string] StreamHash([string[]] $HashArguments) {
        if ([FakeVideoCopy]::ChangeHash -and ($HashArguments -join ' ') -like '*.faststart.part*') { return '0,v,SHA256=changed' }
        return '0,v,SHA256=original'
    }

    static [int] Remux([string[]] $CopyArguments) {
        [FakeVideoCopy]::Invocations.Add($CopyArguments -join ' ')
        [byte[]] $copyBytes = [byte[]]::new([FakeVideoCopy]::OutputBytes)
        [byte[]] $copyHeader = @(0,0,0,8,109,111,111,118)
        $copyHeader.CopyTo($copyBytes, 0)
        [byte[]] $payloadBytes = [BitConverter]::GetBytes([uint32]($copyBytes.Length - 8))
        [array]::Reverse($payloadBytes)
        $payloadBytes.CopyTo($copyBytes, 8)
        [Text.Encoding]::ASCII.GetBytes('mdat').CopyTo($copyBytes, 12)
        [IO.File]::WriteAllBytes($CopyArguments[-1], $copyBytes)
        return [int][FakeVideoCopy]::FailCopy
    }
}

function global:ffmpeg {
    <# .SYNOPSIS Adapta o encoder falso ao comando do script. .EXAMPLE ffmpeg -encoders #>
    [OutputType([string])]
    param()
    [string[]] $EncoderArguments = $args
    if ($EncoderArguments -contains '-encoders') {
        $global:LASTEXITCODE = 0
        return [FakeVideoEncoder]::AvailableCodec()
    }
    if ($EncoderArguments -contains 'streamhash') {
        $global:LASTEXITCODE = [int][FakeVideoCopy]::FailHash
        return [FakeVideoCopy]::StreamHash($EncoderArguments)
    }
    if ($EncoderArguments -contains '-map_metadata') { $global:LASTEXITCODE = [FakeVideoCopy]::Remux($EncoderArguments); return }
    if ($EncoderArguments -contains '-xerror') {
        $global:LASTEXITCODE = [int][FakeVideoEncoder]::FailDecode
        return
    }
    $global:LASTEXITCODE = [FakeVideoEncoder]::Encode($EncoderArguments)
}


class FakeVideoOriginalFailure {
    static [bool] $Enabled = $false
    static [void] Reject([string] $SourcePath) {
        throw "Acao bloqueada para '$SourcePath'; esperado falha de I/O simulada."
    }
}

Describe 'compressvid regressions' {
    BeforeEach {
        [FakeVideoOriginalFailure]::Enabled = $false
        [FakeVideoCopy]::FailCopy = $true
        [FakeVideoCopy]::FailHash = $false
        [FakeVideoCopy]::ChangeHash = $false
        [FakeVideoCopy]::OutputBytes = 100
        [FakeVideoCopy]::Invocations.Clear()
        [FakeVideoEncoder]::FailGpu = $false
        [FakeVideoEncoder]::FailCpu = $false
        [FakeVideoEncoder]::HasGpu = $true
        [FakeVideoEncoder]::OutputBytes = 90
        [FakeVideoEncoder]::FailDecode = $false
        [FakeVideoProbe]::SourceJson = ''
        [FakeVideoProbe]::ResultJson = '' 
        [FakeVideoEncoder]::Codecs.Clear()
        [FakeVideoEncoder]::Invocations.Clear()
        [FakeVideoProbe]::Json = '{"streams":[]}'
        [FakeVideoProbe]::ExitCode = 0
        $caseDirectory = Join-Path $TestDrive ([guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $caseDirectory | Out-Null
        Set-Content -LiteralPath (Join-Path $caseDirectory 'clip.mp4') -Value ('x' * 100) -NoNewline
        Push-Location $caseDirectory
    }

    AfterEach { Pop-Location }

    It 'aceita AAC-LC compativel e rejeita metadados ausentes ou inadequados' {
        $compatibleAudio = @{ codec_name = 'aac'; profile = 'LC'; channels = 2; sample_rate = '48000'; bit_rate = '128000' }
        Test-VideoAacCopy $compatibleAudio | Should Be $true
        foreach ($field in @('codec_name', 'profile', 'channels', 'sample_rate', 'bit_rate')) {
            $incompleteAudio = $compatibleAudio.Clone()
            $incompleteAudio.Remove($field)
            Test-VideoAacCopy $incompleteAudio | Should Be $false
        }
        foreach ($badValue in @('0', '-1', '128001', 'N/A')) {
            $compatibleAudio.bit_rate = $badValue
            Test-VideoAacCopy $compatibleAudio | Should Be $false
        }
        Test-VideoAacCopy @{ codec_name = 'aac'; profile = 'LC'; channels = 1; sample_rate = '44100'; bit_rate = '96000' } | Should Be $true
        Test-VideoAacCopy @{ codec_name = 'aac'; profile = 'HE-AAC'; channels = 2; sample_rate = '48000'; bit_rate = '96000' } | Should Be $false
        Test-VideoAacCopy @{ codec_name = 'aac'; profile = 'LC'; channels = 6; sample_rate = '48000'; bit_rate = '96000' } | Should Be $false
        Test-VideoAacCopy @{ codec_name = 'opus'; profile = 'LC'; channels = 2; sample_rate = '48000'; bit_rate = '96000' } | Should Be $false
    }

    It 'preserva AAC na GPU e tambem no fallback sem filtros de audio' {
        [FakeVideoProbe]::Json = '{"streams":[{"codec_name":"aac","profile":"LC","channels":2,"sample_rate":"48000","bit_rate":"96000"}]}'
        [FakeVideoEncoder]::FailGpu = $true
        & $videoScriptPath -UseGpu
        [FakeVideoEncoder]::Invocations.Count | Should Be 2
        foreach ($invocation in [FakeVideoEncoder]::Invocations) {
            $invocation | Should Match '-c:a copy'
            $invocation | Should Not Match '-ac 2|-ar 48000|-b:a'
        }
        [FakeVideoEncoder]::Invocations[0] | Should Match '-spatial-aq 1 -aq-strength 8'
        [FakeVideoEncoder]::Invocations[1] | Should Not Match '-spatial-aq'
    }

    It 'usa conversao anterior sem probe ou com resposta incompleta invalida ou multiplas faixas' {
        $fallbackOptions = @('-c:a', 'aac', '-b:a', '128k', '-ac', '2', '-ar', '48000')
        (Get-VideoAudioArguments $null 'clip.mp4' $fallbackOptions) -join ' ' | Should Be ($fallbackOptions -join ' ')
        foreach ($probeResponse in @('{}', '{"streams":[]}', '{"streams":[{}]}', '{"streams":[{},{}]}', 'invalid')) {
            [FakeVideoProbe]::Json = $probeResponse
            (Get-VideoAudioArguments (Get-Command ffprobe) 'clip.mp4' $fallbackOptions) -join ' ' | Should Be ($fallbackOptions -join ' ')
        }
        [FakeVideoProbe]::ExitCode = 1
        (Get-VideoAudioArguments (Get-Command ffprobe) 'clip.mp4' $fallbackOptions) -join ' ' | Should Be ($fallbackOptions -join ' ')
    }

    It 'repete na CPU quando NVENC falha e substitui a saida parcial' {
        [FakeVideoEncoder]::FailGpu = $true
        & $videoScriptPath -UseGpu
        ([FakeVideoEncoder]::Codecs -join ',') | Should Be 'h264_nvenc,libx264'
        Test-Path './clip-180p-optimized.mp4' | Should Be $true
        Test-Path './clip-180p-optimized.mp4.part' | Should Be $false
        Test-Path './clip.mp4' | Should Be $true
    }

    It 'nao repete na CPU quando NVENC funciona' {
        & $videoScriptPath -UseGpu
        ([FakeVideoEncoder]::Codecs -join ',') | Should Be 'h264_nvenc'
    }

    It 'usa CPU quando o encoder NVENC nao esta listado' {
        [FakeVideoEncoder]::HasGpu = $false
        & $videoScriptPath -UseGpu
        ([FakeVideoEncoder]::Codecs -join ',') | Should Be 'libx264'
    }

    It 'preserva original e remove parcial quando GPU e CPU falham' {
        [FakeVideoEncoder]::FailGpu = $true
        [FakeVideoEncoder]::FailCpu = $true
        & $videoScriptPath -UseGpu -DeleteOriginal
        ([FakeVideoEncoder]::Codecs -join ',') | Should Be 'h264_nvenc,libx264'
        Test-Path './clip.mp4' | Should Be $true
        Test-Path './clip-180p-optimized.mp4' | Should Be $false
        Test-Path './clip-180p-optimized.mp4.part' | Should Be $false
    }

    It 'aceita aumento de exatamente 10% quando ha ajustes e respeita DeleteOriginal' {
        [FakeVideoEncoder]::OutputBytes = 110
        & $videoScriptPath -DeleteOriginal
        Test-Path './clip.mp4' | Should Be $false
        (Get-Item './clip-180p-optimized.mp4').Length | Should BeGreaterThan 4
    }

    It 'preserva backups existentes e a hierarquia recursiva' {
        New-Item -ItemType Directory './sub', './original/sub' | Out-Null
        Move-Item './clip.mp4' './sub/clip.mp4'
        Set-Content './original/sub/clip.mp4' 'backup zero'
        Set-Content './original/sub/clip (1).mp4' 'backup one'
        & $videoScriptPath -Recurse -MoveOriginal
        (Get-Content './original/sub/clip.mp4') | Should Be 'backup zero'
        (Get-Content './original/sub/clip (1).mp4') | Should Be 'backup one'
        (Get-Content './original/sub/clip (2).mp4') | Should Be ('x' * 100)
        Test-Path './sub/clip.mp4' | Should Be $false
        [FakeVideoEncoder]::Codecs.Count | Should Be 1
    }

    It 'move sem sufixo quando nao existe colisao' {
        $moveLog = (& $videoScriptPath -MoveOriginal 6>&1 | Out-String)
        $moveLog | Should Match 'movidos para original/: 1'
        $moveLog | Should Match 'Espaco adicional ocupado: 90 B'
        (Get-Content './original/clip.mp4') | Should Be ('x' * 100)
    }


    It 'contabiliza falha de mover ou remover sem declarar espaco liberado' {
        [FakeVideoOriginalFailure]::Enabled = $true
        Mock Remove-Item { [FakeVideoOriginalFailure]::Reject($LiteralPath) } -ParameterFilter { [FakeVideoOriginalFailure]::Enabled -and $LiteralPath -like '*clip.mp4' }
        Mock Move-Item { [FakeVideoOriginalFailure]::Reject($LiteralPath) } -ParameterFilter { [FakeVideoOriginalFailure]::Enabled -and $LiteralPath -like '*clip.mp4' }
        foreach ($originalAction in @('DeleteOriginal', 'MoveOriginal')) {
            $actionOptions = @{ $originalAction = $true }
            $actionLog = (& $videoScriptPath @actionOptions 6>&1 | Out-String)
            $actionLog | Should Match '1 convertidos'
            $actionLog | Should Match 'mover/remover original: 1'
            $actionLog | Should Match 'mantidos ao lado da saida: 1'
            $actionLog | Should Match 'Espaco adicional ocupado: 90 B'
            $actionLog | Should Not Match 'Espaco liberado:'
            Test-Path './clip.mp4' | Should Be $true
            Microsoft.PowerShell.Management\Remove-Item -LiteralPath './clip-180p-optimized.mp4'
        }
    }

    It 'rejeita altura menor que dois antes de converter' {
        $heightRejected = $false
        try { & $videoScriptPath -MaxHeight 1 } catch { $heightRejected = $true }
        $heightRejected | Should Be $true
        [FakeVideoEncoder]::Codecs.Count | Should Be 0
    }


    It 'rejeita aumento de 100% sem apagar ou mover original nem repetir CPU' {
        [FakeVideoEncoder]::OutputBytes = 200
        & $videoScriptPath -UseGpu -DeleteOriginal
        Test-Path './clip-180p-skip-size.mp4' | Should Be $true
        (Get-Content './clip-180p-skip-size.mp4') | Should Be ('x' * 100)
        Test-Path './clip-180p-optimized.mp4' | Should Be $false
        Test-Path './clip-180p-optimized.mp4.part' | Should Be $false
        [FakeVideoEncoder]::Codecs.Count | Should Be 1
        & $videoScriptPath -Recurse -MoveOriginal
        [FakeVideoEncoder]::Codecs.Count | Should Be 1
        Test-Path './original' | Should Be $false
    }

    It 'aceita limites exatos e separa economia insuficiente de tamanho excessivo' {
        Get-VideoSizeRejection 1000 1100 $false 1.10 5 | Should Be ''
        Get-VideoSizeRejection 1000 1101 $false 1.10 5 | Should Be 'size'
        Get-VideoSizeRejection 1000 950 $true 1.10 5 | Should Be ''
        Get-VideoSizeRejection 1000 951 $true 1.10 5 | Should Be 'ok'
        Get-VideoSizeRejection 1000 1101 $true 1.10 5 | Should Be 'size'
        $invalidSizeRejected = $false
        try { Get-VideoSizeRejection 0 100 $false 1.10 5 } catch { $invalidSizeRejected = $true }
        $invalidSizeRejected | Should Be $true
    }

    It 'rejeita fonte pronta sem economia de 5% com sufixo ok' {
        [FakeVideoEncoder]::OutputBytes = 100
        [FakeVideoEncoder]::Encode(@('libx264', (Join-Path $caseDirectory 'clip.mp4'))) | Out-Null
        [FakeVideoEncoder]::Codecs.Clear()
        [FakeVideoEncoder]::OutputBytes = 96
        & $videoScriptPath -MoveOriginal
        Test-Path './clip-180p-skip-ok.mp4' | Should Be $true
        Test-Path './original' | Should Be $false
        [FakeVideoEncoder]::Codecs.Count | Should Be 1
        & $videoScriptPath
        [FakeVideoEncoder]::Codecs.Count | Should Be 1
    }

    It 'evita colisoes mantendo sufixo e extensao originais' {
        Rename-Item './clip.mp4' 'clip.mkv'
        Set-Content './clip-180p-skip-size.mkv' 'existing'
        $skipPath = Get-VideoSkippedDestination (Get-Item './clip.mkv') 180 'size'
        $skipPath | Should Match 'clip \(1\)-180p-skip-size.mkv$'
        [FakeVideoEncoder]::OutputBytes = 200
        & $videoScriptPath
        Test-Path './clip (1)-180p-skip-size.mkv' | Should Be $true
        (Get-Content './clip-180p-skip-size.mkv') | Should Be 'existing'
    }

    It 'le caixas reais e rejeita texto moov escondido em mdat ou caixa truncada' {
        [byte[]] $validBoxes = @(0,0,0,8,109,111,111,118,0,0,0,8,109,100,97,116)
        $atomStream = [IO.MemoryStream]::new($validBoxes)
        (Read-VideoMp4Atom $atomStream).Kind | Should Be 'moov'
        Test-VideoMp4FastStart $atomStream | Should Be $true
        $atomStream.Dispose()
        [IO.File]::WriteAllBytes((Join-Path $caseDirectory 'valid.mp4'), $validBoxes)
        Test-VideoFileFastStart (Join-Path $caseDirectory 'valid.mp4') | Should Be $true
        $extendedStream = [IO.MemoryStream]::new([byte[]]@(0,0,0,1,109,111,111,118,0,0,0,0,0,0,0,16))
        (Read-VideoMp4Atom $extendedStream).Size | Should Be 16
        $extendedStream.Dispose()
        foreach ($badBoxes in @(@(0,0,0,16,109,100,97,116,109,111,111,118,0,0,0,0), @(0,0,0,80,109,111,111,118), @(1,2,3))) {
            $badStream = [IO.MemoryStream]::new([byte[]]$badBoxes)
            Test-VideoMp4FastStart $badStream | Should Be $false
            $badStream.Dispose()
        }
    }

    It 'exige faststart video adequado container MP4 e audio adequado para regra de 5%' {
        $snapshot = (Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4')
        Test-VideoSourceRequirements $snapshot 720 $true $true | Should Be $true
        Test-VideoSourceRequirements $snapshot 720 $true $false | Should Be $false
        Test-VideoSourceRequirements $snapshot 720 $false $true | Should Be $false
        Test-VideoSourceRequirements $snapshot 720 $true $true '.mov' | Should Be $false
        $snapshot.streams[0].codec_name = 'hevc'
        Test-VideoPictureRequirements $snapshot.streams[0] 720 | Should Be $false
        $snapshot.streams[0].codec_name = 'h264'
        $snapshot.streams[0].height = 1080
        Test-VideoPictureRequirements $snapshot.streams[0] 720 | Should Be $false
        $snapshot.streams[0].height = 180
        $snapshot.format.format_name = 'matroska,webm'
        Test-VideoSourceRequirements $snapshot 720 $true $true | Should Be $false
    }


    It 'aceita H264 full range sem perder as outras restricoes' {
        $snapshot = Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4'
        $picture = $snapshot.streams[0]
        $picture.pix_fmt = 'yuvj420p'; $picture.color_range = 'pc'
        Test-VideoPictureRequirements $picture 720 | Should Be $true
        Assert-VideoConvertedSnapshot $snapshot $snapshot 720
        [FakeVideoProbe]::ResultJson = $snapshot | ConvertTo-Json -Depth 5 -Compress
        & $videoScriptPath -UseGpu
        Test-Path './clip-180p-optimized.mp4' | Should Be $true
        foreach ($badPixel in @('yuv422p', 'yuv444p', 'yuv420p10le')) {
            $picture.pix_fmt = $badPixel
            Test-VideoPictureRequirements $picture 720 | Should Be $false
        }
        $picture.pix_fmt = 'yuvj420p'; $picture.color_range = 'tv'
        Test-VideoPictureRequirements $picture 720 | Should Be $false
        $pixelFailure = ''
        try { Assert-VideoConvertedSnapshot $snapshot $snapshot 720 } catch { $pixelFailure = $_.Exception.Message }
        $pixelFailure | Should Match "pixel='yuvj420p'.*faixa='tv'.*esperado"
        $picture.Remove('color_range')
        Test-VideoPictureRequirements $picture 720 | Should Be $false
    }

    It 'preserva fonte sem marca de rejeicao quando metadados ou saida sao invalidos' {
        [FakeVideoProbe]::SourceJson = '{}'
        $invalidProbeRejected = $false
        try { Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4' } catch { $invalidProbeRejected = $true }
        $invalidProbeRejected | Should Be $true
        & $videoScriptPath -DeleteOriginal
        Test-Path './clip.mp4' | Should Be $true
        [FakeVideoEncoder]::Codecs.Count | Should Be 0
        [FakeVideoProbe]::SourceJson = ''
        $sourceSnapshot = Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4'
        $invalidSnapshot = Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4'
        $invalidSnapshot.format.duration = '1'
        $invalidResultRejected = $false
        try { Assert-VideoConvertedSnapshot $sourceSnapshot $invalidSnapshot 720 } catch { $invalidResultRejected = $true }
        $invalidResultRejected | Should Be $true
        [FakeVideoProbe]::ResultJson = $invalidSnapshot | ConvertTo-Json -Depth 5 -Compress
        & $videoScriptPath -DeleteOriginal
        Test-Path './clip.mp4' | Should Be $true
        Test-Path './clip-180p-optimized.mp4.part' | Should Be $false
        @(Get-ChildItem '*skip*').Count | Should Be 0
    }

    It 'nao apaga original quando verificacao completa de decodificacao falha' {
        [FakeVideoEncoder]::FailDecode = $true
        & $videoScriptPath -DeleteOriginal
        Test-Path './clip.mp4' | Should Be $true
        Test-Path './clip-180p-optimized.mp4' | Should Be $false
    }


    It 'aplica faststart no rejeitado copiando todas as faixas e sem segunda codificacao' {
        [FakeVideoCopy]::FailCopy = $false
        [FakeVideoEncoder]::OutputBytes = 200
        $fastLog = (& $videoScriptPath -UseGpu -DeleteOriginal 6>&1 | Out-String)
        $fastLog | Should Match 'aplicado agora: 1'
        $fastLog | Should Not Match 'ja tinham faststart: 0'
        $preservedClip = Join-Path $caseDirectory 'clip-180p-skip-size.mp4'
        Test-Path $preservedClip | Should Be $true
        Test-VideoFileFastStart $preservedClip | Should Be $true
        [FakeVideoEncoder]::Codecs.Count | Should Be 1
        [FakeVideoCopy]::Invocations.Count | Should Be 1
        [FakeVideoCopy]::Invocations[0] | Should Match '-map 0 -c copy -map_metadata 0 -map_chapters 0'
        @(Get-ChildItem '*.part').Count | Should Be 0
        & $videoScriptPath
        [FakeVideoCopy]::Invocations.Count | Should Be 1
    }

    It 'mantem bytes e sufixo skip-size quando faststart falha' {
        [FakeVideoEncoder]::OutputBytes = 200
        $fastLog = (& $videoScriptPath -DeleteOriginal 6>&1 | Out-String)
        $fastLog | Should Match 'falhas ao aplicar: 1'
        [FakeVideoCopy]::Invocations.Count | Should Be 1
        (Get-Content './clip-180p-skip-size.mp4') | Should Be ('x' * 100)
        @(Get-ChildItem '*.part').Count | Should Be 0
    }

    It 'nao tenta faststart em MKV nem em fonte que ja possui faststart' {
        Rename-Item './clip.mp4' 'clip.mkv'
        [FakeVideoEncoder]::OutputBytes = 200
        & $videoScriptPath
        [FakeVideoCopy]::Invocations.Count | Should Be 0
        [FakeVideoEncoder]::OutputBytes = 100
        [FakeVideoEncoder]::Encode(@('libx264', (Join-Path $caseDirectory 'ready.mp4'))) | Out-Null
        [FakeVideoEncoder]::OutputBytes = 200
        $fastLog = (& $videoScriptPath 6>&1 | Out-String)
        $fastLog | Should Match 'ja tinham faststart: 1'
        $fastLog | Should Not Match 'remux nao previsto para a extensao: 0'
        [FakeVideoCopy]::Invocations.Count | Should Be 0
    }

    It 'rejeita copia maior que 110% ou com hashes divergentes sem substituir fonte' {
        [FakeVideoCopy]::FailCopy = $false
        $snapshot = Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4'
        foreach ($copyFailure in @('size', 'hash', 'hash-error')) {
            [FakeVideoCopy]::OutputBytes = if ($copyFailure -eq 'size') { 111 } else { 100 }
            [FakeVideoCopy]::ChangeHash = $copyFailure -eq 'hash'
            [FakeVideoCopy]::FailHash = $copyFailure -eq 'hash-error'
            Invoke-VideoFastStartFallback (Get-Command ffmpeg) (Get-Command ffprobe) $snapshot (Join-Path $caseDirectory 'clip.mp4') 1.10 | Should Be $false
            (Get-Content './clip.mp4') | Should Be ('x' * 100)
            @(Get-ChildItem '*.part').Count | Should Be 0
        }
    }

    It 'valida hashes faixas e duracao da copia independentemente do perfil de compressao' {
        (Get-VideoCopiedStreamHashes (Get-Command ffmpeg) './clip.mp4') | Should Be '0,v,SHA256=original'
        $snapshot = Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4'
        $alteredSnapshot = Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4'
        $alteredSnapshot.streams[0].height = 1080
        $layoutRejected = $false
        try { Assert-VideoCopiedLayout $snapshot $alteredSnapshot } catch { $layoutRejected = $true }
        $layoutRejected | Should Be $true
        [FakeVideoCopy]::FailCopy = $false
        $copyPath = Join-Path $caseDirectory 'verified.faststart.part'
        [FakeVideoCopy]::Remux(@($copyPath)) | Out-Null
        Assert-VideoFastStartCopy (Get-Command ffmpeg) (Get-Command ffprobe) $snapshot (Join-Path $caseDirectory 'clip.mp4') $copyPath 1.10
    }

    It 'codifica dimensoes pares e impares com FFmpeg real sem gravar videos' {
        $filterLine = Get-Content $videoScriptPath | Where-Object { $_ -match '^\s*\$vf = ' }
        $filterTemplate = ($filterLine -split '"')[1]
        foreach ($geometry in @('641x359', '640x360', '1281x721', '1280x720')) {
            foreach ($heightLimit in @(720, 719)) {
                $videoFilter = $filterTemplate.Replace('$MaxHeight', [string]$heightLimit)
                & $realVideoFfmpeg -v error -f lavfi -i "testsrc=size=${geometry}:rate=1" `
                    -vf $videoFilter -frames:v 1 -c:v libx264 -pix_fmt yuv420p -f null -
                $LASTEXITCODE | Should Be 0
            }
        }
    }

    It 'rejeita SAR anamorfico pasp gigante e level acima de 4.1 na politica de imagem' {
        $snapshot = Get-VideoProbeSnapshot (Get-Command ffprobe) './clip.mp4'
        $picture = $snapshot.streams[0]
        foreach ($validSar in @('1:1', '405:406', 'N/A', '0:1')) {
            $picture['sample_aspect_ratio'] = $validSar
            Test-VideoSquarePixels $picture | Should Be $true
            Test-VideoPictureRequirements $picture 720 | Should Be $true
        }
        foreach ($badSar in @('3:8', '81:256', '9:16', '60:149', '14982944:15035601', 'invalid')) {
            $picture['sample_aspect_ratio'] = $badSar
            Test-VideoSquarePixels $picture | Should Be $false
            Test-VideoPictureRequirements $picture 720 | Should Be $false
        }
        $picture['sample_aspect_ratio'] = '1:1'
        $picture['level'] = 41
        Test-VideoPictureRequirements $picture 720 | Should Be $true
        $picture['level'] = 50
        Test-VideoPictureRequirements $picture 720 | Should Be $false
    }

    It 'envia level 4.1 no NVENC e normaliza SAR com setsar=1 no filtro' {
        & $videoScriptPath -UseGpu
        [FakeVideoEncoder]::Invocations.Count | Should Be 1
        [FakeVideoEncoder]::Invocations[0] | Should Match '-level 4\.1'
        [FakeVideoEncoder]::Invocations[0] | Should Match 'setsar=1'
        [FakeVideoEncoder]::Invocations[0] | Should Match 'iw\*sar'
    }

    It 'normaliza entrada anamorfica 1080x720 SAR 3:8 para pixels quadrados com FFmpeg real' {
        $realFfprobe = (Get-Command ffprobe -CommandType Application | Select-Object -First 1).Source
        $filterLine = Get-Content $videoScriptPath | Where-Object { $_ -match '^\s*\$vf = ' }
        $videoFilter = ($filterLine -split '"')[1].Replace('$MaxHeight', '720')
        $anamorphicOut = Join-Path $caseDirectory 'anamorphic_norm.mp4'
        & $realVideoFfmpeg -v error -f lavfi -i 'testsrc=size=1080x720:rate=1' `
            -vf "setsar=3/8,$videoFilter" -frames:v 1 -c:v libx264 -profile:v high -level 4.1 -pix_fmt yuv420p -y $anamorphicOut
        $LASTEXITCODE | Should Be 0
        $probeOut = (& $realFfprobe -v error -select_streams v:0 -show_entries stream=width,height,sample_aspect_ratio,level -of json $anamorphicOut) -join "`n"
        $stream = ($probeOut | ConvertFrom-Json).streams[0]
        $stream.width | Should Be 404
        $stream.height | Should Be 720
        $stream.sample_aspect_ratio | Should Be '1:1'
        ([int]$stream.level) | Should BeLessThan 42
    }
}

Remove-Item Function:\ffmpeg
Remove-Item Function:\ffprobe
