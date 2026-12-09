param([string] $ScriptPath)
. (Join-Path (Split-Path -Parent $ScriptPath) 'compress_vid_summary.ps1')
$syntax = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$null, [ref]$null)
$formatter = $syntax.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Format-Size' }, $true)
. ([scriptblock]::Create($formatter.Extent.Text))
Describe 'compact summary and defaults' {
    BeforeEach {
        $counts = @{
            Found = 80; Accepted = 2; OptimizedSkipped = 32; RejectedSkipped = 46; ExistingSkipped = 0
            SourceErrors = 0; EncodeErrors = 0; ValidationErrors = 0; RejectionErrors = 0; OriginalActionErrors = 0
            SizeRejected = 0; SavingsRejected = 0
            FastStartExisting = 0; FastStartApplied = 0; FastStartErrors = 0; FastStartNotApplicable = 0
            Moved = 2; Removed = 0
            OriginalBytes = [long]1000; ConvertedBytes = [long]400; MovedBytes = [long]1000; RemovedBytes = [long]0
        }
        $formatBytes = ${function:Format-Size}
    }
    It 'inclui somente contadores positivos mantendo ordem' {
        (Get-VideoCountDetails @{ A = 1; B = 0; C = 2 } ([ordered]@{ A = 'a'; B = 'b'; C = 'c' })) -join ', ' | Should Be 'a: 1, c: 2'
    }
    It 'resume execucao sem zeros e esclarece faststart nao reavaliado' {
        $lines = @(Get-VideoRunSummary $counts 5 'mover' $formatBytes)
        $text = $lines -join [Environment]::NewLine
        $text | Should Match 'sem erros'
        $text | Should Match '80 arquivos, 2 convertidos, 78 ignorados'
        $text | Should Match 'ja otimizados: 32; rejeitados anteriormente: 46'
        $text | Should Match 'nenhuma nova fonte para verificar'
        $text | Should Match 'skip anteriores nao foram reavaliados'
        $text | Should Not Match 'Falhas:|saida ja existente|: 0'
        ($lines | Where-Object { $_ }).Count | Should BeLessThan 11
    }
    It 'mostra os quatro resultados do faststart nas novas rejeicoes' {
        $counts.SizeRejected = 10; $counts.FastStartExisting = 3; $counts.FastStartApplied = 2
        $counts.FastStartErrors = 1; $counts.FastStartNotApplicable = 4
        $text = (Get-VideoFastStartSummary $counts) -join ' '
        $text | Should Match 'ja tinham faststart: 3; aplicado agora: 2; falhas ao aplicar: 1'
        $text | Should Match 'remux nao previsto para a extensao: 4'
    }
    It 'omite faststart quando nao ha fontes elegiveis nem skips' {
        $counts.RejectedSkipped = 0; $counts.SavingsRejected = 1
        @(Get-VideoFastStartSummary $counts).Count | Should Be 0
        (Get-VideoOutcomeSummary $counts 12.5) -join ' ' | Should Match 'economia menor que 12.5%: 1'
    }
    It 'destaca somente etapas com falha' {
        $counts.SourceErrors = 1; $counts.EncodeErrors = 2; $counts.ValidationErrors = 3
        $counts.RejectionErrors = 4; $counts.OriginalActionErrors = 5
        $text = (Get-VideoRunSummary $counts 5 'mover' $formatBytes) -join ' '
        $text | Should Match 'com falhas'
        $text | Should Match 'leitura da fonte: 1; codificacao: 2; validacao da saida: 3'
        $text | Should Match 'preservacao da fonte rejeitada: 4; mover/remover original: 5'
    }
    It 'falha de remux tambem impede cabecalho sem erros' {
        $counts.SizeRejected = 1; $counts.FastStartErrors = 1
        $text = (Get-VideoRunSummary $counts 5 'mover' $formatBytes) -join ' '
        $text | Should Match 'com falhas'
        $text | Should Match 'falhas ao aplicar: 1'
    }
    It 'manter ocupa o tamanho dos resultados' {
        $counts.Moved = 0; $counts.MovedBytes = 0
        $text = (Get-VideoRunSummary $counts 5 'manter' $formatBytes) -join ' '
        $text | Should Match 'mantidos ao lado da saida: 2'
        $text | Should Match 'Espaco adicional ocupado: 400 B; originais mantidos'
        $text | Should Not Match 'movidos para|Espaco liberado'
    }
    It 'mover informa destino efetivo sem declarar espaco liberado' {
        $text = (Get-VideoRunSummary $counts 5 'mover' $formatBytes) -join ' '
        $text | Should Match 'Originais: movidos para original/: 2'
        $text | Should Match 'Espaco adicional ocupado: 400 B; originais mantidos'
    }
    It 'falha parcial de remocao preserva contagem e saldo reais' {
        $counts.Moved = 0; $counts.Removed = 1; $counts.RemovedBytes = 700; $counts.OriginalActionErrors = 1
        $text = (Get-VideoRunSummary $counts 5 'remover' $formatBytes) -join ' '
        $text | Should Match 'removidos: 1; mantidos ao lado da saida: 1'
        $text | Should Match 'Espaco liberado: 300 B; parte dos originais mantida'
    }
    It 'remocao total omite nota de originais mantidos' {
        $counts.Moved = 0; $counts.Removed = 2; $counts.RemovedBytes = 1000
        $text = (Get-VideoStorageSummary $counts $formatBytes) -join ' '
        $text | Should Match 'Espaco liberado: 600 B'
        $text | Should Not Match 'originais mantidos|parte dos originais'
    }
    It 'crescimento aceito usa aumento positivo' {
        $counts.ConvertedBytes = 1100; $counts.RemovedBytes = 1000
        $text = (Get-VideoStorageSummary $counts $formatBytes) -join ' '
        $text | Should Match 'Aumento dos arquivos: 100 B'
        $text | Should Match 'Espaco adicional ocupado: 100 B'
        $text | Should Not Match 'Reducao dos arquivos'
    }
    It 'sem conversoes omite tamanho e destino sem divisao por zero' {
        $counts.Accepted = 0; $counts.OriginalBytes = 0; $counts.ConvertedBytes = 0
        $text = (Get-VideoRunSummary $counts 0 'manter' $formatBytes) -join ' '
        $text | Should Match '0 convertidos'
        $text | Should Not Match 'Conversoes aceitas:|Originais:|Espaco|Reducao'
    }
    It 'somente remux nao apresenta saldo falso de conversoes' {
        $counts.Accepted = 0; $counts.SizeRejected = 1; $counts.FastStartApplied = 1
        $text = (Get-VideoRunSummary $counts 5 'remover' $formatBytes) -join ' '
        $text | Should Match 'aplicado agora: 1'
        $text | Should Not Match 'Espaco liberado|Espaco adicional'
    }
    It 'nota de remux acompanha o saldo somente quando necessario' {
        $counts.FastStartApplied = 1
        (Get-VideoStorageSummary $counts $formatBytes) -join ' ' | Should Match 'sem o remux dos rejeitados'
    }
    It 'help declara padroes e semantica dos nomes sem processar' {
        $manual = (& $ScriptPath -Help) -join [Environment]::NewLine
        foreach ($expected in @('-Crf.*\(23\)', '-Preset.*\(slow\)', '-MaxHeight.*\(720\)', '-GpuCqOffset.*\(5\)',
            '-MaxSizeRatio.*\(1.10\)', '-MinSavingsPercent.*\(5\)', '-UseGpu.*\(desligado\)', '-Recurse.*\(desligado\)',
            '-MoveOriginal.*\(desligado\)', '-DeleteOriginal.*\(desligado\)')) { $manual | Should Match $expected }
        $manual | Should Match 'altura real em pixels'
        $manual | Should Not Match 'Processando:|Processamento finalizado'
        (& $ScriptPath -h) -join [Environment]::NewLine | Should Be $manual
    }
}
