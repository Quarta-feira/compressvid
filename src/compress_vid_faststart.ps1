# O fallback modifica apenas o conteiner; hashes das faixas impedem perda silenciosa.
function Get-VideoCopiedStreamHashes {
    <# .SYNOPSIS Confirma conteudo comprimido sem decodificar ou recodificar. .EXAMPLE Get-VideoCopiedStreamHashes (Get-Command ffmpeg) 'clip.mp4' #>
    [OutputType([string[]])]
    param([System.Management.Automation.CommandInfo] $EncoderCommand, [string] $SourcePath)
    $hashLines = @(& $EncoderCommand -v error -i $SourcePath -map 0 -c copy -f streamhash -hash sha256 - 2>$null)
    if ($LASTEXITCODE -ne 0 -or $hashLines.Count -eq 0) {
        throw "Hashes de '$SourcePath': exit '$LASTEXITCODE', '$($hashLines.Count)' linhas; esperado exit 0 e hashes de todas as faixas."
    }
    return [string[]]$hashLines
}

function Assert-VideoCopiedLayout {
    <# .SYNOPSIS Protege faixas e caracteristicas originais mesmo quando nao atendem ao perfil de compressao. .EXAMPLE Assert-VideoCopiedLayout $source $copy #>
    [OutputType([void])]
    param([hashtable] $SourceSnapshot, [hashtable] $CopySnapshot)
    $sourceStreams = @($SourceSnapshot['streams'])
    $copyStreams = @($CopySnapshot['streams'])
    if ($sourceStreams.Count -ne $copyStreams.Count) { throw "Copia com '$($copyStreams.Count)' faixas; esperado '$($sourceStreams.Count)'." }
    $durationDelta = [math]::Abs([double]$SourceSnapshot['format']['duration'] - [double]$CopySnapshot['format']['duration'])
    if ($durationDelta -gt 0.5) { throw "Diferenca de duracao '$durationDelta'; esperado <= 0.5 segundos." }
    $streamProperties = @('codec_type', 'codec_name', 'profile', 'width', 'height', 'pix_fmt', 'channels', 'sample_rate')
    for ($streamIndex = 0; $streamIndex -lt $sourceStreams.Count; $streamIndex++) {
        foreach ($propertyName in $streamProperties) {
            if ([string]$sourceStreams[$streamIndex][$propertyName] -ne [string]$copyStreams[$streamIndex][$propertyName]) {
                throw "Faixa '$streamIndex', '$propertyName'='$($copyStreams[$streamIndex][$propertyName])'; esperado '$($sourceStreams[$streamIndex][$propertyName])'."
            }
        }
    }
}

function Assert-VideoFastStartCopy {
    <# .SYNOPSIS Exige ganho de faststart sem crescimento excessivo ou alteracao das faixas. .EXAMPLE Assert-VideoFastStartCopy $ffmpeg $ffprobe $snapshot 'clip.mp4' 'copy.part' 1.10 #>
    [OutputType([void])]
    param([System.Management.Automation.CommandInfo] $EncoderCommand, [System.Management.Automation.CommandInfo] $ProbeCommand,
        [hashtable] $SourceSnapshot, [string] $SourcePath, [string] $CopyPath, [decimal] $MaximumRatio)
    $copySnapshot = Get-VideoProbeSnapshot $ProbeCommand $CopyPath
    Assert-VideoCopiedLayout $SourceSnapshot $copySnapshot
    if (-not (Test-VideoFileFastStart $CopyPath)) { throw "Copia '$CopyPath'; esperado moov antes de mdat." }
    $rejection = Get-VideoSizeRejection (Get-Item -LiteralPath $SourcePath).Length (Get-Item -LiteralPath $CopyPath).Length $false $MaximumRatio 0
    if ($rejection) { throw "Copia '$CopyPath' rejeitada por '$rejection'; esperado tamanho <= $MaximumRatio vezes a fonte." }
    $sourceHashes = @(Get-VideoCopiedStreamHashes $EncoderCommand $SourcePath)
    $copyHashes = @(Get-VideoCopiedStreamHashes $EncoderCommand $CopyPath)
    if (($sourceHashes -join "`n") -cne ($copyHashes -join "`n")) { throw "Hashes de '$CopyPath' divergentes; esperado conteudo comprimido identico a '$SourcePath'." }
}

function Invoke-VideoFastStartFallback {
    <# .SYNOPSIS Substitui atomicamente apenas uma copia validada, preservando a fonte em falha. .EXAMPLE Invoke-VideoFastStartFallback $ffmpeg $ffprobe $snapshot 'clip-720p-skip-size.mp4' 1.10 #>
    [OutputType([bool])]
    param([System.Management.Automation.CommandInfo] $EncoderCommand, [System.Management.Automation.CommandInfo] $ProbeCommand,
        [hashtable] $SourceSnapshot, [string] $SourcePath, [decimal] $MaximumRatio)
    $copyPath = "$SourcePath.$([guid]::NewGuid().ToString('N')).faststart.part"
    try {
        & $EncoderCommand -hide_banner -loglevel error -i $SourcePath -map 0 -c copy -map_metadata 0 -map_chapters 0 -movflags +faststart -f mp4 -n $copyPath
        if ($LASTEXITCODE -ne 0) { throw "Faststart de '$SourcePath' retornou '$LASTEXITCODE'; esperado exit 0." }
        Assert-VideoFastStartCopy $EncoderCommand $ProbeCommand $SourceSnapshot $SourcePath $copyPath $MaximumRatio
        # Replace mantem a fonte existente se a troca atomica nao puder ser concluida.
        [IO.File]::Replace($copyPath, $SourcePath, [NullString]::Value)
        return $true
    }
    catch { Write-Warning "Faststart nao aplicado em '$SourcePath'; conteudo original preservado: $_"; return $false }
    finally { if (Test-Path -LiteralPath $copyPath) { Remove-Item -LiteralPath $copyPath -Force } }
}

function Invoke-VideoRejectedFastStart {
    <# .SYNOPSIS Registra faststart existente antes de decidir sobre remux. .EXAMPLE Invoke-VideoRejectedFastStart $ffmpeg $ffprobe $snapshot 'clip.mp4' '.mp4' $true 1.10 $counts #>
    [OutputType([void])]
    param([System.Management.Automation.CommandInfo] $EncoderCommand, [System.Management.Automation.CommandInfo] $ProbeCommand,
        [hashtable] $SourceSnapshot, [string] $SourcePath, [string] $SourceExtension,
        [bool] $HasFastStart, [decimal] $MaximumRatio, [hashtable] $Counts)
    if ($HasFastStart) {
        $Counts.FastStartExisting++
        Write-Host "Faststart ja existente na fonte rejeitada: $SourcePath"
        return
    }
    if ($SourceExtension -ne '.mp4') { $Counts.FastStartNotApplicable++; return }
    $applied = Invoke-VideoFastStartFallback $EncoderCommand $ProbeCommand $SourceSnapshot $SourcePath $MaximumRatio
    if (-not $applied) { $Counts.FastStartErrors++; return }
    $Counts.FastStartApplied++
    Write-Host "Faststart aplicado sem recodificar: $SourcePath"
}
