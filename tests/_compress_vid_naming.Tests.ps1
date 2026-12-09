param([string] $ScriptPath)
. (Join-Path (Split-Path -Parent $ScriptPath) 'compress_vid_policy.ps1')
Describe 'resolution naming' {
    It 'remove etiquetas finais repetidas preservando titulo' {
        Get-VideoNameStem 'sRAn4Cop_720p-720p' | Should Be 'sRAn4Cop'
        Get-VideoNameStem 'SHRFpkaV_720p' | Should Be 'SHRFpkaV'
        Get-VideoNameStem 'clip-1080p_720p 480P' | Should Be 'clip'
        Get-VideoNameStem '720p tutorial parte 2' | Should Be '720p tutorial parte 2'
        Get-VideoNameStem 'id720p' | Should Be 'id720p'
        Get-VideoNameStem 'episodio_2026' | Should Be 'episodio_2026'
    }
    It 'rejeita etiqueta sem titulo com mensagem especifica' {
        $message = ''
        try { Get-VideoNameStem '_720p' } catch { $message = $_.Exception.Message }
        $message | Should Match "_720p.*esperado titulo nao vazio"
    }
    It 'saida usa altura fornecida sem duplicacao' {
        $clip = [IO.FileInfo]::new((Join-Path $TestDrive 'SHRFpkaV_720p.mp4'))
        Split-Path -Leaf (Get-VideoOptimizedDestination $clip 440) | Should Be 'SHRFpkaV-440p-optimized.mp4'
        Split-Path -Leaf (Get-VideoOptimizedDestination $clip 180) | Should Be 'SHRFpkaV-180p-optimized.mp4'
    }
    It 'skip usa altura da fonte e sufixo detectavel' {
        $clip = [IO.FileInfo]::new((Join-Path $TestDrive 'sRAn4Cop_720p.mp4'))
        Split-Path -Leaf (Get-VideoSkippedDestination $clip 720 'size') | Should Be 'sRAn4Cop-720p-skip-size.mp4'
        Split-Path -Leaf (Get-VideoSkippedDestination $clip 440 'ok') | Should Be 'sRAn4Cop-440p-skip-ok.mp4'
    }
    It 'colisao normalizada nao substitui fonte anterior' {
        $clip = [IO.FileInfo]::new((Join-Path $TestDrive 'SHRFpkaV_720p.mkv'))
        Set-Content -LiteralPath (Join-Path $TestDrive 'SHRFpkaV-440p-skip-size.mkv') 'anterior'
        Split-Path -Leaf (Get-VideoSkippedDestination $clip 440 'size') | Should Be 'SHRFpkaV (1)-440p-skip-size.mkv'
        Get-Content -LiteralPath (Join-Path $TestDrive 'SHRFpkaV-440p-skip-size.mkv') | Should Be 'anterior'
    }
    It 'altura planejada respeita limite impar e nao amplia' {
        Get-VideoTargetHeight @{ width = 1280; height = 720 } 719 | Should Be 718
        Get-VideoTargetHeight @{ width = 640; height = 359 } 720 | Should Be 358
        Get-VideoTargetHeight @{ width = 320; height = 180 } 720 | Should Be 180
        Get-VideoTargetHeight @{ width = 2; height = 2 } 2 | Should Be 2
    }
    It 'autorrotacao considera noventa graus nos dois sentidos' {
        foreach ($angle in @(90,-90,270)) {
            $picture = @{ width = 640; height = 360; side_data_list = @(@{ side_data_type = 'Display Matrix'; rotation = $angle }) }
            Get-VideoTargetHeight $picture 720 | Should Be 640
        }
        Get-VideoTargetHeight @{ width = 640; height = 360; side_data_list = @(@{ side_data_type = 'Display Matrix'; rotation = 180 }) } 720 | Should Be 360
    }
}
