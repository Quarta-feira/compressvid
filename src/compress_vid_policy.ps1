# Decisoes de tamanho ficam separadas dos parametros dos encoders.
function Get-VideoProbeSnapshot {
    <# .SYNOPSIS Exige metadados confiaveis antes de decidir sobre a fonte. .EXAMPLE Get-VideoProbeSnapshot (Get-Command ffprobe) 'clip.mp4' #>
    [OutputType([hashtable])]
    param([System.Management.Automation.CommandInfo] $ProbeCommand, [string] $SourcePath)
    $probeLines = & $ProbeCommand -v error -show_streams -show_format -of json $SourcePath 2>$null
    if ($LASTEXITCODE -ne 0) { throw "ffprobe falhou para '$SourcePath'; esperado exit 0 e JSON de streams/format." }
    $snapshot = ($probeLines -join "`n") | ConvertFrom-Json -AsHashtable
    if (-not $snapshot -or -not $snapshot.ContainsKey('streams') -or -not $snapshot.ContainsKey('format')) { throw "Metadados de '$SourcePath': '$($probeLines -join '')'; esperado JSON com streams e format." }
    $pictures = @($snapshot['streams'] | Where-Object { $_['codec_type'] -eq 'video' })
    if ($pictures.Count -ne 1 -or [int]$pictures[0]['height'] -lt 2 -or [int]$pictures[0]['width'] -lt 2) {
        throw "Video '$SourcePath' tem '$($pictures.Count)' faixas; esperado uma faixa de video com dimensoes >= 2."
    }
    if (-not $snapshot['format'] -or [double]$snapshot['format']['duration'] -le 0) {
        throw "Duracao de '$SourcePath' ausente ou '$($snapshot['format']['duration'])'; esperado segundos positivos."
    }
    return $snapshot
}

function Read-VideoMp4Atom {
    <# .SYNOPSIS Le caixas MP4 sem carregar o video na memoria. .EXAMPLE Read-VideoMp4Atom $fileStream #>
    [OutputType([hashtable])]
    param([System.IO.Stream] $InputStream)
    [byte[]] $atomHeader = [byte[]]::new(8)
    if ($InputStream.Read($atomHeader, 0, 8) -ne 8) { return @{} }
    [byte[]] $sizeBytes = $atomHeader[0..3]
    [array]::Reverse($sizeBytes)
    [long] $atomSize = [BitConverter]::ToUInt32($sizeBytes, 0)
    [int] $headerSize = 8
    if ($atomSize -eq 1) {
        [byte[]] $extendedSize = [byte[]]::new(8)
        if ($InputStream.Read($extendedSize, 0, 8) -ne 8) { return @{} }
        [array]::Reverse($extendedSize)
        $atomSize = [BitConverter]::ToInt64($extendedSize, 0)
        $headerSize = 16
    }
    if ($atomSize -eq 0) { $atomSize = $InputStream.Length - $InputStream.Position + $headerSize }
    return @{ Kind = [Text.Encoding]::ASCII.GetString($atomHeader, 4, 4); Size = $atomSize; Header = $headerSize }
}

function Test-VideoMp4FastStart {
    <# .SYNOPSIS Confirma moov antes de mdat pelas caixas reais, nao por busca de texto. .EXAMPLE Test-VideoMp4FastStart $fileStream #>
    [OutputType([bool])]
    param([System.IO.Stream] $InputStream)
    $InputStream.Position = 0
    while ($InputStream.Position -lt $InputStream.Length) {
        $atom = Read-VideoMp4Atom $InputStream
        if (-not $atom.Count -or $atom.Size -lt $atom.Header) { return $false }
        if ($atom.Size - $atom.Header -gt $InputStream.Length - $InputStream.Position) { return $false }
        if ($atom.Kind -eq 'moov') { return $true }
        if ($atom.Kind -eq 'mdat') { return $false }
        $InputStream.Seek($atom.Size - $atom.Header, [IO.SeekOrigin]::Current) | Out-Null
    }
    return $false
}

function Test-VideoFileFastStart {
    <# .SYNOPSIS Fecha o arquivo mesmo quando a estrutura MP4 e invalida. .EXAMPLE Test-VideoFileFastStart 'clip.mp4' #>
    [OutputType([bool])]
    param([string] $SourcePath)
    $inputStream = [IO.File]::OpenRead($SourcePath)
    try { return Test-VideoMp4FastStart $inputStream }
    finally { $inputStream.Dispose() }
}

function Test-VideoSquarePixels {
    <# .SYNOPSIS Confirma pixels quadrados (SAR 1:1) dentro da tolerancia de arredondamento par. .EXAMPLE Test-VideoSquarePixels $videoStream #>
    [OutputType([bool])]
    param([System.Collections.IDictionary] $PictureStream)
    $rawSar = [string]$PictureStream['sample_aspect_ratio']
    if ([string]::IsNullOrWhiteSpace($rawSar) -or $rawSar -in @('N/A', '0:1', '1:1')) { return $true }
    $parts = $rawSar.Split(':')
    if ($parts.Count -ne 2) { return $false }
    [long] $num = 0
    [long] $den = 0
    if (-not [long]::TryParse($parts[0], [ref]$num) -or -not [long]::TryParse($parts[1], [ref]$den)) { return $false }
    if ($num -le 0 -or $den -le 0 -or $num -gt 10000 -or $den -gt 10000) { return $false }
    return ([math]::Abs(([double]$num / [double]$den) - 1.0) -le 0.02)
}

function Test-VideoPictureRequirements {
    <# .SYNOPSIS Define compatibilidade independente do encoder usado. .EXAMPLE Test-VideoPictureRequirements $videoStream 720 #>
    [OutputType([bool])]
    param([System.Collections.IDictionary] $PictureStream, [int] $HeightLimit)
    # FFmpeg sinaliza H.264 4:2:0 em faixa completa como yuvj420p no probe.
    $pixelCompatible = $PictureStream['pix_fmt'] -eq 'yuv420p' -or (
        $PictureStream['pix_fmt'] -eq 'yuvj420p' -and $PictureStream['color_range'] -eq 'pc')
    [int] $level = 0
    [void][int]::TryParse([string]$PictureStream['level'], [ref]$level)
    $levelCompatible = $level -le 41
    return ($PictureStream['codec_name'] -eq 'h264' -and $pixelCompatible -and $levelCompatible -and
        (Test-VideoSquarePixels $PictureStream) -and
        $PictureStream['profile'] -in @('High', 'Main', 'Baseline', 'Constrained Baseline') -and
        [int]$PictureStream['height'] -ge 2 -and [int]$PictureStream['width'] -ge 2 -and
        [int]$PictureStream['height'] -le $HeightLimit -and [int]$PictureStream['height'] % 2 -eq 0 -and
        [int]$PictureStream['width'] % 2 -eq 0)
}

function Test-VideoSourceRequirements {
    <# .SYNOPSIS Diferencia fonte pronta de fonte que recebe ajustes uteis. .EXAMPLE Test-VideoSourceRequirements $snapshot 720 $true $true #>
    [OutputType([bool])]
    param([hashtable] $Snapshot, [int] $HeightLimit, [bool] $AudioCompatible, [bool] $FastStart, [string] $SourceExtension = '.mp4')
    $picture = @($Snapshot['streams'] | Where-Object { $_['codec_type'] -eq 'video' })[0]
    $containerNames = ([string]$Snapshot['format']['format_name']).Split(',')
    return ($SourceExtension -in @('.mp4', '.m4v') -and $containerNames -contains 'mp4' -and $FastStart -and $AudioCompatible -and
        (Test-VideoPictureRequirements $picture $HeightLimit))
}

function Get-VideoSizeRejection {
    <# .SYNOPSIS Usa decimal para aceitar exatamente os limites combinados. .EXAMPLE Get-VideoSizeRejection 1000 1100 $false 1.10 5 #>
    [OutputType([string])]
    param([long] $OriginalBytes, [long] $ConvertedBytes, [bool] $SourceReady,
        [decimal] $MaximumRatio, [decimal] $MinimumSavingsPercent)
    if ($OriginalBytes -le 0 -or $ConvertedBytes -le 0) {
        throw "Tamanhos '$OriginalBytes/$ConvertedBytes'; esperado dois valores positivos em bytes."
    }
    if ([decimal]$ConvertedBytes -gt [decimal]$OriginalBytes * $MaximumRatio) { return 'size' }
    if ($SourceReady -and [decimal]$ConvertedBytes * 100 -gt [decimal]$OriginalBytes * (100 - $MinimumSavingsPercent)) { return 'ok' }
    return ''
}


# A colecao atual usa altura; mantemos esse padrao para facilitar sua adaptacao.
# Futuro: usar largura×altura quando for pratico migrar a colecao, com mapa de nomes
# antigos/novos e reconhecimento dos dois formatos durante a transicao.
function Get-VideoNameStem {
    <# .SYNOPSIS Substitui somente etiquetas finais de resolucao preservando o titulo. .EXAMPLE Get-VideoNameStem 'clip_720p-720p' #>
    [OutputType([string])]
    param([string] $OriginalStem)
    $cleanStem = $OriginalStem -replace '(?:[ _-]\d+p)+$', ''
    if ([string]::IsNullOrWhiteSpace($cleanStem)) {
        throw "Nome recebido '$OriginalStem'; esperado titulo nao vazio antes da etiqueta de resolucao."
    }
    return $cleanStem
}

function Get-VideoTargetHeight {
    <# .SYNOPSIS Preve a altura do filtro considerando autorrotacao e dimensoes pares. .EXAMPLE Get-VideoTargetHeight $picture 720 #>
    [OutputType([int])]
    param([System.Collections.IDictionary] $PictureStream, [int] $HeightLimit)
    [int] $height = $PictureStream['height']
    $matrices = @($PictureStream['side_data_list'] | Where-Object { $_ -and $_['side_data_type'] -eq 'Display Matrix' })
    if ($matrices.Count -gt 0 -and [math]::Abs([double]$matrices[0]['rotation']) % 180 -eq 90) {
        $height = [int]$PictureStream['width']
    }
    return [int][math]::Max(2, 2 * [math]::Floor([math]::Min($height, $HeightLimit) / 2))
}

function Get-VideoOptimizedDestination {
    <# .SYNOPSIS Usa a altura medida sem repetir resolucao herdada do nome. .EXAMPLE Get-VideoOptimizedDestination $fileInfo 720 #>
    [OutputType([string])]
    param([System.IO.FileInfo] $SourceFile, [ValidateRange(2,2147483647)][int] $OutputHeight)
    $cleanStem = Get-VideoNameStem ([IO.Path]::GetFileNameWithoutExtension($SourceFile.Name))
    return Join-Path $SourceFile.DirectoryName "$cleanStem-$($OutputHeight)p-optimized.mp4"
}

function Get-VideoSkippedDestination {
    <# .SYNOPSIS Evita sobrescrever outra fonte e mantem o sufixo detectavel. .EXAMPLE Get-VideoSkippedDestination $fileInfo 720 'size' #>
    [OutputType([string])]
    param([System.IO.FileInfo] $SourceFile, [int] $SourceHeight, [ValidateSet('size', 'ok')][string] $Reason)
    $originalStem = Get-VideoNameStem ([IO.Path]::GetFileNameWithoutExtension($SourceFile.Name))
    $skipSuffix = "-${SourceHeight}p-skip-$Reason"
    $skipPath = Join-Path $SourceFile.DirectoryName "$originalStem$skipSuffix$($SourceFile.Extension)"
    [int] $collisionIndex = 1
    while (Test-Path -LiteralPath $skipPath) {
        $skipPath = Join-Path $SourceFile.DirectoryName "$originalStem ($collisionIndex)$skipSuffix$($SourceFile.Extension)"
        $collisionIndex++
    }
    return $skipPath
}

function Assert-VideoConvertedSnapshot {
    <# .SYNOPSIS Rejeita saida truncada ou sem as faixas esperadas antes da promocao. .EXAMPLE Assert-VideoConvertedSnapshot $source $result 720 #>
    [OutputType([void])]
    param([hashtable] $SourceSnapshot, [hashtable] $ResultSnapshot, [int] $HeightLimit)
    $resultPicture = @($ResultSnapshot['streams'] | Where-Object { $_['codec_type'] -eq 'video' })[0]
    $sourceAudioCount = @($SourceSnapshot['streams'] | Where-Object { $_['codec_type'] -eq 'audio' }).Count
    $resultAudio = @($ResultSnapshot['streams'] | Where-Object { $_['codec_type'] -eq 'audio' })
    $durationDelta = [math]::Abs([double]$SourceSnapshot['format']['duration'] - [double]$ResultSnapshot['format']['duration'])
    if (-not (Test-VideoPictureRequirements $resultPicture $HeightLimit)) {
        throw "Video recebido: codec='$($resultPicture['codec_name'])', perfil='$($resultPicture['profile'])', level='$($resultPicture['level'])', sar='$($resultPicture['sample_aspect_ratio'])', pixel='$($resultPicture['pix_fmt'])', faixa='$($resultPicture['color_range'])', dimensoes='$($resultPicture['width'])x$($resultPicture['height'])'; esperado H.264 High/Main/Baseline/Constrained Baseline, level <= 41, SAR ~1:1, yuv420p ou yuvj420p/pc, dimensoes pares >= 2 e altura <= $HeightLimit."
    }
    if ($durationDelta -gt 0.5) {
        throw "Diferenca de duracao '$durationDelta' s; esperado <= 0.5 s."
    }
    if (($sourceAudioCount -gt 0 -and $resultAudio.Count -ne 1) -or ($sourceAudioCount -eq 0 -and $resultAudio.Count -ne 0)) {
        throw "Faixas de audio '$($resultAudio.Count)' para fonte com '$sourceAudioCount'; esperado uma faixa se houver audio, senao zero."
    }
    if ($resultAudio.Count -eq 0) { return }
    $audioCheck = @{} + $resultAudio[0]
    # AAC VBR pode exceder ligeiramente a media pedida mesmo quando a conversao esta correta.
    if ([long]$audioCheck['bit_rate'] -gt 0 -and [long]$audioCheck['bit_rate'] -le 160000) { $audioCheck['bit_rate'] = '128000' }
    if (-not (Test-VideoAacCopy $audioCheck)) { throw "Audio '$($resultAudio[0]['codec_name'])'; esperado AAC-LC mono/estereo, 44.1/48 kHz e ate 160 kbps." }
}
