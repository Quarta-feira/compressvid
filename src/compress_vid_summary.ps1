# Backups continuam no disco; reducao do arquivo e saldo de espaco sao medidas diferentes.
function Get-VideoCountDetails {
    <# .SYNOPSIS Omite categorias vazias mantendo os motivos relevantes. .EXAMPLE Get-VideoCountDetails $counts @{ Accepted = 'convertidos' } #>
    [OutputType([string[]])]
    param([hashtable] $Counts, [System.Collections.IDictionary] $Labels)
    foreach ($key in $Labels.Keys) {
        if ($Counts[$key] -gt 0) { "$($Labels[$key]): $($Counts[$key])" }
    }
}

function Get-VideoFailureSummary {
    <# .SYNOPSIS Destaca apenas etapas com falha. .EXAMPLE Get-VideoFailureSummary $counts #>
    [OutputType([string[]])]
    param([hashtable] $Counts)
    $labels = [ordered]@{ SourceErrors = 'leitura da fonte'; EncodeErrors = 'codificacao'; ValidationErrors = 'validacao da saida'
        RejectionErrors = 'preservacao da fonte rejeitada'; OriginalActionErrors = 'mover/remover original' }
    $details = @(Get-VideoCountDetails $Counts $labels)
    if ($details.Count -gt 0) { return "Falhas: $($details -join '; ')." }
    return @()
}

function Get-VideoOutcomeSummary {
    <# .SYNOPSIS Resume esta execucao distinguindo rejeicoes anteriores das novas. .EXAMPLE Get-VideoOutcomeSummary $counts 5 #>
    [OutputType([string[]])]
    param([hashtable] $Counts, [decimal] $MinimumSavings)
    $ignored = $Counts.OptimizedSkipped + $Counts.RejectedSkipped + $Counts.ExistingSkipped
    $ignoreLabels = [ordered]@{ OptimizedSkipped = 'ja otimizados'; RejectedSkipped = 'rejeitados anteriormente'; ExistingSkipped = 'saida ja existente' }
    $rejectLabels = [ordered]@{ SizeRejected = 'tamanho excessivo'; SavingsRejected = "economia menor que $MinimumSavings%" }
    $ignoreDetails = @(Get-VideoCountDetails $Counts $ignoreLabels)
    $rejectDetails = @(Get-VideoCountDetails $Counts $rejectLabels)
    "Nesta execucao: $($Counts.Found) arquivos, $($Counts.Accepted) convertidos, $ignored ignorados."
    if ($ignoreDetails.Count -gt 0) { "Ignorados: $($ignoreDetails -join '; ')." }
    if ($rejectDetails.Count -gt 0) { "Rejeitados nesta execucao: $($rejectDetails -join '; '). Fontes preservadas com skip." }
}

function Get-VideoFastStartSummary {
    <# .SYNOPSIS Evita zeros ambiguos e deixa claro quando skips nao foram reavaliados. .EXAMPLE Get-VideoFastStartSummary $counts #>
    [OutputType([string[]])]
    param([hashtable] $Counts)
    if ($Counts.SizeRejected -eq 0) {
        if ($Counts.RejectedSkipped -gt 0) { return @('', 'Faststart dos rejeitados: nenhuma nova fonte para verificar.', 'Arquivos skip anteriores nao foram reavaliados.') }
        return @()
    }
    $labels = [ordered]@{ FastStartExisting = 'ja tinham faststart'; FastStartApplied = 'aplicado agora'
        FastStartErrors = 'falhas ao aplicar'; FastStartNotApplicable = 'sem faststart, remux nao previsto para a extensao' }
    $details = @(Get-VideoCountDetails $Counts $labels)
    return @('', "Faststart dos rejeitados nesta execucao: $($details -join '; ').")
}

function Get-VideoOriginalSummary {
    <# .SYNOPSIS Mostra o destino efetivo dos originais, inclusive em falha parcial. .EXAMPLE Get-VideoOriginalSummary $counts 'mover' #>
    [OutputType([string[]])]
    param([hashtable] $Counts, [ValidateSet('manter','mover','remover')][string] $OriginalMode)
    if ($Counts.Accepted -eq 0) { return @() }
    $originalCounts = @{ Moved = $Counts.Moved; Removed = $Counts.Removed; Kept = $Counts.Accepted - $Counts.Moved - $Counts.Removed }
    $labels = [ordered]@{ Moved = 'movidos para original/'; Removed = 'removidos'; Kept = 'mantidos ao lado da saida' }
    $details = @(Get-VideoCountDetails $originalCounts $labels)
    return "Originais: $($details -join '; ')."
}

function Get-VideoStorageSummary {
    <# .SYNOPSIS Separa ganho de tamanho do saldo das conversoes aceitas no disco. .EXAMPLE Get-VideoStorageSummary $counts $formatter #>
    [OutputType([string[]])]
    param([hashtable] $Counts, [scriptblock] $FormatBytes)
    if ($Counts.Accepted -eq 0) { return @() }
    [long] $difference = $Counts.OriginalBytes - $Counts.ConvertedBytes
    [double] $percent = 100.0 * [math]::Abs($difference) / $Counts.OriginalBytes
    $changeLabel = if ($difference -ge 0) { 'Reducao' } else { 'Aumento' }
    [long] $diskChange = $Counts.ConvertedBytes - $Counts.RemovedBytes
    $diskLabel = if ($diskChange -ge 0) { 'Espaco adicional ocupado' } else { 'Espaco liberado' }
    $keptNote = if ($Counts.RemovedBytes -eq 0) { '; originais mantidos' } elseif ($Counts.Removed -lt $Counts.Accepted) { '; parte dos originais mantida' } else { '' }
    @(
        '', "Conversoes aceitas: $(& $FormatBytes $Counts.OriginalBytes) -> $(& $FormatBytes $Counts.ConvertedBytes)."
        ("{0} dos arquivos: {1} ({2:N2}%)." -f $changeLabel, (& $FormatBytes ([math]::Abs($difference))), $percent)
        "$($diskLabel): $(& $FormatBytes ([math]::Abs($diskChange)))$keptNote."
    )
    if ($Counts.FastStartApplied -gt 0) { 'O saldo de disco acima considera apenas conversoes aceitas, sem o remux dos rejeitados.' }
}

function Get-VideoRunSummary {
    <# .SYNOPSIS Apresenta resultado compacto e detalhes somente quando relevantes. .EXAMPLE Get-VideoRunSummary $counts 5 'manter' $formatter #>
    [OutputType([string[]])]
    param([hashtable] $Counts, [decimal] $MinimumSavings,
        [ValidateSet('manter','mover','remover')][string] $OriginalMode, [scriptblock] $FormatBytes)
    $failures = $Counts.SourceErrors + $Counts.EncodeErrors + $Counts.ValidationErrors + $Counts.RejectionErrors + $Counts.OriginalActionErrors + $Counts.FastStartErrors
    $status = if ($failures -eq 0) { 'sem erros' } else { 'com falhas' }
    @(
        '', "Processamento finalizado, $status.", ''
        Get-VideoOutcomeSummary $Counts $MinimumSavings
        Get-VideoFailureSummary $Counts
        Get-VideoOriginalSummary $Counts $OriginalMode
        Get-VideoStorageSummary $Counts $FormatBytes
        Get-VideoFastStartSummary $Counts
    )
}
