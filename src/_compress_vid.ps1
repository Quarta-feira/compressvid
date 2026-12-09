<#
Como usar:
1) De qualquer pasta, execute com caminho completo:
   & "C:\caminho\para\compressvid\src\_compress_vid.ps1" -UseGpu -DeleteOriginal

2) Se quiser um atalho no PowerShell, adicione isto ao seu profile:
   notepad $PROFILE

   Em seguida, cole:
   function compressvid {
       & "C:\caminho\para\compressvid\src\_compress_vid.ps1" @args
   }

   Depois recarregue o profile com:
   . $PROFILE

   E use:
   compressvid -UseGpu -DeleteOriginal

   Para incluir todas as subpastas:
   compressvid -UseGpu -DeleteOriginal -Recurse
#>

param(
    [int]    $Crf          = 23,
    [ValidateRange(2, 2147483647)]
    [int]    $MaxHeight    = 720,
    [string] $Preset       = "slow",
    [switch] $DeleteOriginal,
    [switch] $MoveOriginal,
    [switch] $UseGpu,       # use -UseGpu para tentar acelerar com NVENC
    [switch] $Recurse,
    [int]    $GpuCqOffset  = 5,   # para qualidade similar no gpu: +3; teste com +5 provou qualidade aceitável e tamanho menor
    [ValidateRange(1, 10)]
    [decimal] $MaxSizeRatio = 1.10,
    [ValidateRange(0, 100)]
    [decimal] $MinSavingsPercent = 5,
    [Alias('h')]
    [switch] $Help
)

$CompressVideoHelpText = @'
compressvid
  Compacta videos para MP4 H.264, com altura limitada por -MaxHeight (padrao: 720).

USO
  compressvid [opcoes]

EXEMPLOS
  compressvid -UseGpu
  compressvid -Recurse -MoveOriginal
  compressvid -Crf 23 -MaxHeight 720

OPCOES (valores padrao entre parenteses)
  -Crf <int>               Qualidade na CPU e base do CQ na GPU (23).
  -Preset <nome>           Preset da CPU (slow); GPU usa p7.
  -MaxHeight <int>         Altura maxima sem ampliar (720); minimo 2.
  -GpuCqOffset <int>       CQ = Crf + offset, limitado a 0..51 (5).
                          Com os padroes, NVENC usa CQ 28.
  -UseGpu                  Tenta NVENC; falha recua para CPU (desligado).
  -Recurse                 Inclui subpastas, excluindo original/ (desligado).
  -MoveOriginal            Move originais aceitos para original/ (desligado).
  -DeleteOriginal          Remove originais aceitos apos validar (desligado).
                          Incompativel com -MoveOriginal.
                          Sem ambos, mantem originais ao lado da saida.
  -MaxSizeRatio <decimal>  Limite de tamanho, de 1 a 10 (1.10).
                          Aceita ate 110% quando a fonte precisa de ajustes.
  -MinSavingsPercent <n>   Economia minima para fonte pronta, de 0 a 100 (5).
  -Help | -h               Mostra este manual sem processar arquivos.

TAMANHO
  Faz uma tentativa; resultado rejeitado nao provoca outra codificacao.
  Preserva e renomeia a fonte: -<altura>p-skip-size ou -<altura>p-skip-ok.
  Esses sufixos sao ignorados; remova o sufixo para tentar novamente.
  O nome usa a altura real em pixels, nao o limite de -MaxHeight.
  Etiquetas finais como _720p ou -1080p sao substituidas, sem acumular.
  Neste script, <altura>p informa a altura; nao garante o formato HD 16:9.
  Nomes antigos continuam reconhecidos e nao sao renomeados automaticamente.
  ffprobe e obrigatorio para verificar fonte, resolucao e resultado.
  Fonte pronta: MP4/M4V, H.264 4:2:0 de 8 bits, dimensoes pares no limite,
  yuv420p ou yuvj420p com faixa completa coerente,
  faststart e AAC compativel ou ausencia de audio.
  Com -DeleteOriginal, verifica tambem a decodificacao completa da saida.
  MP4 rejeitado por tamanho recebe tentativa de faststart se ainda nao tiver.
  Copia todas as faixas e metadados, sem recodificar audio/video.
  Em falha de remux, preserva o conteudo original e mantem skip-size.
  Em falha de leitura, codificacao ou validacao, preserva o nome da fonte.
  Mantenha os auxiliares compress_vid_*.ps1 ao lado deste script.

AUDIO
  Preserva AAC-LC mono/estereo, 44,1/48 kHz, ate 128 kbps, com uma unica faixa.
  Caso contrario, converte para AAC-LC estereo, 48 kHz, alvo de 128 kbps.
  A validacao tolera bitrate medio de ate 160 kbps no AAC VBR.

RESUMO
  Mostra resultado compacto; categorias vazias sao omitidas.
  Separa rejeicoes novas e anteriores, falhas e destino dos originais.
  Faststart distingue fontes que ja tinham, aplicacoes novas e falhas.
  A reducao de tamanho considera somente as conversoes aceitas.
  -MoveOriginal guarda backups e nao libera o espaco desses originais.
  O saldo de disco considera apenas remocoes confirmadas das fontes aceitas.
'@

function Show-CompressVideoHelp {
    <# .SYNOPSIS Mostra o manual curto do compressvid. .EXAMPLE Show-CompressVideoHelp #>
    [OutputType([string])]
    param()

    return $CompressVideoHelpText.Trim()
}

if ($Help) { Show-CompressVideoHelp; return }

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ($DeleteOriginal -and $MoveOriginal) {
    Write-Error "Use apenas um dos parâmetros: -DeleteOriginal OU -MoveOriginal, não ambos."
    exit 1
}

$ffmpegCommand = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ffmpegCommand) {
    Write-Error "ffmpeg não encontrado no PATH. Instale o ffmpeg ou adicione-o ao PATH."
    exit 1
}

if ($UseGpu) {
    $ffmpegEncoders = & $ffmpegCommand -hide_banner -encoders 2>&1
    if (-not ($ffmpegEncoders -match 'h264_nvenc')) {
        Write-Warning "Você pediu uso de GPU (-UseGpu), mas ffmpeg não reportou h264_nvenc. Irei usar CPU (libx264)."
        $UseGpu = $false
    }
}

# Extensões e parâmetros
$videoExtensions = @(".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")
$audioRate = "128k"
$ffprobeCommand = Get-Command ffprobe -ErrorAction SilentlyContinue
$fallbackAudioArguments = @('-c:a', 'aac', '-b:a', $audioRate, '-ac', '2', '-ar', '48000')
$gop       = 60
if (-not $ffprobeCommand) { throw "ffprobe encontrado: '$ffprobeCommand'; esperado ffprobe no PATH para validar tamanho e resolucao." }
. (Join-Path $PSScriptRoot 'compress_vid_policy.ps1')
. (Join-Path $PSScriptRoot 'compress_vid_faststart.ps1')
. (Join-Path $PSScriptRoot 'compress_vid_summary.ps1')

# Estatísticas
$videoCounts = @{
    Found = 0; Accepted = 0; OptimizedSkipped = 0; RejectedSkipped = 0; ExistingSkipped = 0
    SourceErrors = 0; EncodeErrors = 0; ValidationErrors = 0; RejectionErrors = 0; OriginalActionErrors = 0
    SizeRejected = 0; SavingsRejected = 0
    FastStartExisting = 0; FastStartApplied = 0; FastStartErrors = 0; FastStartNotApplicable = 0
    Moved = 0; Removed = 0
    OriginalBytes = [long]0; ConvertedBytes = [long]0; MovedBytes = [long]0; RemovedBytes = [long]0
}
$originalMode = if ($DeleteOriginal) { 'remover' } elseif ($MoveOriginal) { 'mover' } else { 'manter' }

$workingDir = (Get-Location).Path
$originalDir = Join-Path -Path $workingDir -ChildPath "original"
$directorySeparator = [System.IO.Path]::DirectorySeparatorChar
$originalDirPrefix = $originalDir.TrimEnd($directorySeparator) + $directorySeparator

function Format-Size {
    param([long]$Bytes)
    if ($Bytes -ge 1GB) { return ("{0:N2} GB" -f ($Bytes / 1GB)) }
    elseif ($Bytes -ge 1MB) { return ("{0:N2} MB" -f ($Bytes / 1MB)) }
    elseif ($Bytes -ge 1KB) { return ("{0:N2} KB" -f ($Bytes / 1KB)) }
    else { return ("{0} B" -f $Bytes) }
}

function Test-VideoAacCopy {
    <# .SYNOPSIS Verifica compatibilidade sem recodificar audio adequado. .EXAMPLE Test-VideoAacCopy $audioStream #>
    [OutputType([bool])]
    param([System.Collections.IDictionary] $AudioStream)
    if (-not $AudioStream) { return $false }
    [long] $bitrate = 0
    [int] $channels = 0
    [int] $sampleRate = 0
    if (-not [long]::TryParse([string]$AudioStream['bit_rate'], [ref]$bitrate)) { return $false }
    if (-not [int]::TryParse([string]$AudioStream['channels'], [ref]$channels)) { return $false }
    if (-not [int]::TryParse([string]$AudioStream['sample_rate'], [ref]$sampleRate)) { return $false }
    return ($AudioStream['codec_name'] -eq 'aac' -and $AudioStream['profile'] -eq 'LC' -and
        $channels -in @(1, 2) -and $sampleRate -in @(44100, 48000) -and
        $bitrate -gt 0 -and $bitrate -le 128000)
}

function Get-VideoAudioArguments {
    <# .SYNOPSIS Copia somente audio cuja compatibilidade foi confirmada. .EXAMPLE Get-VideoAudioArguments $ffprobeCommand $fullPath $fallbackAudioArguments #>
    [OutputType([string[]])]
    param([System.Management.Automation.CommandInfo] $ProbeCommand, [string] $SourcePath, [string[]] $FallbackArguments)
    if (-not $ProbeCommand) { return $FallbackArguments }
    try {
        $probeJson = & $ProbeCommand -v error -select_streams a -show_entries stream=codec_name,profile,channels,sample_rate,bit_rate -of json $SourcePath 2>$null
        if ($LASTEXITCODE -ne 0) { return $FallbackArguments }
        $audioProbe = ($probeJson -join "`n") | ConvertFrom-Json -AsHashtable
        $audioStreams = @($audioProbe['streams'])
        # Com varias faixas, mantemos a selecao automatica e a conversao anteriores.
        if ($audioStreams.Count -eq 1 -and (Test-VideoAacCopy $audioStreams[0])) {
            return @('-c:a', 'copy')
        }
    }
    catch { Write-Warning "Nao foi possivel verificar o audio de '$SourcePath'; esperado JSON de streams do ffprobe. Usando AAC." }
    return $FallbackArguments
}
if ($Recurse) {
    Write-Host "Procurando vídeos na pasta atual e nas subpastas..."
}
else {
    Write-Host "Procurando vídeos na pasta atual..."
}

$searchParameters = @{ File = $true }
if ($Recurse) { $searchParameters.Recurse = $true }

$videoFiles = @(Get-ChildItem @searchParameters | Where-Object {
    $videoExtensions -contains $_.Extension -and
    -not $_.FullName.StartsWith($originalDirPrefix, [System.StringComparison]::OrdinalIgnoreCase)
})
$videoCounts.Found = $videoFiles.Count

# heurística para mapear CRF -> CQ (ajustável)
[int]$cq = [math]::Max(0, [math]::Min(51, $Crf + $GpuCqOffset))
if ($UseGpu) {
    Write-Host "Usando NVENC CQ = $cq (Crf $Crf + offset $GpuCqOffset)"
}

foreach ($item in $videoFiles) {
    $file     = $item.Name
    $fullPath = $item.FullName
    $base = [System.IO.Path]::GetFileNameWithoutExtension($file)
    $suffix = "-${MaxHeight}p-optimized"
    if ($base -match '-\d+p-optimized$') {
        Write-Host "Ignorando (ja otimizado): $file"
        $videoCounts.OptimizedSkipped++
        continue
    }
    if ($base -match '-\d+p-skip-(size|ok)$') {
        $previousReason = if ($Matches[1] -eq 'size') { 'tamanho excessivo' } else { 'economia insuficiente' }
        Write-Host "Ignorando (tentativa anterior rejeitada por $previousReason): $file"
        $videoCounts.RejectedSkipped++
        continue
    }

    $outBase = "$base$suffix"
    $out = Join-Path -Path $item.DirectoryName -ChildPath "${outBase}.mp4"
    if (Test-Path -LiteralPath $out) {
        Write-Host "Ignorando (arquivo de saída já existe): $out"
        $videoCounts.ExistingSkipped++
        continue
    }

    try {
        $sourceSnapshot = Get-VideoProbeSnapshot $ffprobeCommand $fullPath
        $sourcePicture = @($sourceSnapshot['streams'] | Where-Object { $_['codec_type'] -eq 'video' })[0]
        $sourceAudio = @($sourceSnapshot['streams'] | Where-Object { $_['codec_type'] -eq 'audio' })
        $sourceAudioReady = $sourceAudio.Count -eq 0 -or ($sourceAudio.Count -eq 1 -and (Test-VideoAacCopy $sourceAudio[0]))
        $sourceHasFastStart = Test-VideoFileFastStart $fullPath
        $sourceReady = Test-VideoSourceRequirements $sourceSnapshot $MaxHeight $sourceAudioReady $sourceHasFastStart $item.Extension
        $plannedHeight = Get-VideoTargetHeight $sourcePicture $MaxHeight
        $plannedDestination = Get-VideoOptimizedDestination $item $plannedHeight
    }
    catch { Write-Warning "Fonte '$file' nao verificada: $_"; $videoCounts.SourceErrors++; continue }
    $out = $plannedDestination
    if (Test-Path -LiteralPath $out) {
        Write-Host "Ignorando (arquivo de saida ja existe): $out"
        $videoCounts.ExistingSkipped++
        continue
    }
    Write-Host "Processando: $file -> $out"
    $tmp = "$out.part"
    # yuv420p exige dimensões pares; iw*sar e setsar=1 normalizam entradas anamórficas para pixels quadrados.
    $vf = "scale='if(gt(ih,$MaxHeight),-2,max(2,trunc(iw*sar/2)*2))':'max(2,trunc(min(ih,$MaxHeight)/2)*2)',setsar=1"
    $videoAudioArguments = @(Get-VideoAudioArguments $ffprobeCommand $fullPath $fallbackAudioArguments)
    if ($videoAudioArguments -contains 'copy') { Write-Host 'Audio AAC compativel: preservando sem recodificar.' }

    if ($UseGpu) {
        # p7 prioriza qualidade; CQ mantém o controle de qualidade no modo VBR.
        # Limites compatíveis com H.264 High@L4.1 evitam promoção automática para Level 5.0 no NVENC.
        $nvencPreset = "p7"
        $nvencLookahead = 32
        $nvencMaxRate = "20M"
        $nvencBufferSize = "40M"

        & $ffmpegCommand -hide_banner -loglevel info `
            -hwaccel auto -i "$fullPath" `
            -vf $vf `
            -c:v h264_nvenc -preset $nvencPreset -profile:v high -level 4.1 -tune hq `
            -rc vbr -cq $cq -b:v 0 -maxrate $nvencMaxRate -bufsize $nvencBufferSize `
            -rc-lookahead $nvencLookahead -bf 2 `
            -spatial-aq 1 -aq-strength 8 `
            -pix_fmt yuv420p `
            @videoAudioArguments `
            -movflags +faststart `
            -f mp4 -y "$tmp"
    }
    if ($UseGpu -and $LASTEXITCODE -ne 0) {
        Write-Warning "NVENC falhou em '$file' (código $LASTEXITCODE). Tentando novamente com CPU."
    }
    if (-not $UseGpu -or $LASTEXITCODE -ne 0) {
        # CPU path (libx264) — comportamento antigo
        & $ffmpegCommand -hide_banner -loglevel info `
            -i "$fullPath" `
            -vf $vf `
            -c:v libx264 -crf $Crf -preset $Preset `
            -pix_fmt yuv420p `
            -profile:v high -level 4.1 `
            -g $gop -keyint_min $gop -sc_threshold 0 `
            @videoAudioArguments `
            -movflags +faststart `
            -f mp4 -y "$tmp"
    }

    if ($LASTEXITCODE -ne 0) {
        Write-Warning "ffmpeg falhou ao processar '$file' (código $LASTEXITCODE)."
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
        $videoCounts.EncodeErrors++
        continue
    }

    $resultStage = 'ValidationErrors'
    try {
        $origSize = (Get-Item -LiteralPath $fullPath).Length
        $newSize = (Get-Item -LiteralPath $tmp).Length
        $resultSnapshot = Get-VideoProbeSnapshot $ffprobeCommand $tmp
        Assert-VideoConvertedSnapshot $sourceSnapshot $resultSnapshot $MaxHeight
        if (-not (Test-VideoFileFastStart $tmp)) { throw "Saida '$tmp'; esperado MP4 com moov antes de mdat." }
        $sizeRejection = Get-VideoSizeRejection $origSize $newSize $sourceReady $MaxSizeRatio $MinSavingsPercent
        if ($sizeRejection) {
            $resultStage = 'RejectionErrors'
            Remove-Item -LiteralPath $tmp -Force
            $skipDestination = Get-VideoSkippedDestination $item ([int]$sourcePicture['height']) $sizeRejection
            Move-Item -LiteralPath $fullPath -Destination $skipDestination
            if ($sizeRejection -eq 'size') {
                $videoCounts.SizeRejected++
                Invoke-VideoRejectedFastStart $ffmpegCommand $ffprobeCommand $sourceSnapshot $skipDestination $item.Extension $sourceHasFastStart $MaxSizeRatio $videoCounts
            }
            else { $videoCounts.SavingsRejected++ }
            Write-Host ("Rejeitado ({0}): {1} -> {2}; arquivo mantido em {3}" -f $sizeRejection, (Format-Size $origSize), (Format-Size $newSize), $skipDestination)
            continue
        }
        if ($DeleteOriginal) {
            & $ffmpegCommand -v error -xerror -i $tmp -f null -
            if ($LASTEXITCODE -ne 0) { throw "Decodificacao '$tmp' falhou com '$LASTEXITCODE'; esperado exit 0." }
        }
        # A altura real prevalece sobre a previsao e o limite configurado.
        $out = Get-VideoOptimizedDestination $item ([int](@($resultSnapshot['streams'] | Where-Object { $_['codec_type'] -eq 'video' })[0]['height']))
        if (Test-Path -LiteralPath $out) { throw "Saida '$out' existente; esperado destino livre para preservar arquivos anteriores." }
        Move-Item -LiteralPath $tmp -Destination $out
    }
    catch {
        Write-Warning "Resultado de '$file' nao aceito: $_"
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
        $videoCounts[$resultStage]++
        continue
    }
    Write-Host "Concluido: $out"
    $videoCounts.OriginalBytes += $origSize
    $videoCounts.ConvertedBytes += $newSize
    $videoCounts.Accepted++

    Write-Host ("Tamanho original: {0}  | novo: {1}" -f (Format-Size $origSize), (Format-Size $newSize))

    if ($DeleteOriginal) {
        try {
            Remove-Item -LiteralPath $fullPath -Force
            $videoCounts.Removed++; $videoCounts.RemovedBytes += $origSize
            Write-Host "Original removido: $file"
        }
        catch { $videoCounts.OriginalActionErrors++; Write-Warning "Falha ao remover original '$file': $_" }
    }
    elseif ($MoveOriginal) {
        try {
            $relativeDir = [System.IO.Path]::GetRelativePath($workingDir, $item.DirectoryName)
            $destOriginalDir = if ($relativeDir -eq ".") {
                $originalDir
            }
            else {
                Join-Path -Path $originalDir -ChildPath $relativeDir
            }
            if (-not (Test-Path -LiteralPath $destOriginalDir)) {
                New-Item -ItemType Directory -Path $destOriginalDir -Force | Out-Null
            }
            $destOrigPath = Join-Path -Path $destOriginalDir -ChildPath $file
            # Uma nova execução não deve substituir um backup anterior de mesmo nome.
            $originalCollisionIndex = 1
            while (Test-Path -LiteralPath $destOrigPath) {
                $originalCollisionName = '{0} ({1}){2}' -f $base, $originalCollisionIndex, $item.Extension
                $destOrigPath = Join-Path -Path $destOriginalDir -ChildPath $originalCollisionName
                $originalCollisionIndex++
            }
            Move-Item -LiteralPath $fullPath -Destination $destOrigPath
            $videoCounts.Moved++; $videoCounts.MovedBytes += $origSize
            Write-Host "Original movido para: $destOrigPath"
        }
        catch { $videoCounts.OriginalActionErrors++; Write-Warning "Falha ao mover original '$file' para '$originalDir': $_" }
    }
}

Get-VideoRunSummary $videoCounts $MinSavingsPercent $originalMode ${function:Format-Size} | ForEach-Object { Write-Host $_ }
