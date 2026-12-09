param([string] $ScriptPath = (Join-Path (Split-Path -Parent $PSScriptRoot) 'src/_compress_vid.ps1'))
$ErrorActionPreference = 'Stop'
$videoRoot = Split-Path -Parent $PSScriptRoot
foreach ($videoTestFile in @($ScriptPath, (Join-Path $videoRoot 'src/compress_vid_policy.ps1'), (Join-Path $videoRoot 'src/compress_vid_faststart.ps1'), (Join-Path $videoRoot 'src/compress_vid_summary.ps1'), (Join-Path $videoRoot 'tests/_compress_vid_naming.Tests.ps1'), (Join-Path $videoRoot 'tests/_compress_vid_summary.Tests.ps1'), (Join-Path $videoRoot 'tests/_compress_vid.Tests.ps1'))) {
    $videoTokens = $null
    $videoParseErrors = $null
    $videoParsePath = $videoTestFile
    [System.Management.Automation.Language.Parser]::ParseFile(
        $videoParsePath, [ref]$videoTokens, [ref]$videoParseErrors
    ) | Out-Null
    if ($videoParseErrors.Count -gt 0) {
        throw "Parser rejeitou '$videoParsePath'; esperado PowerShell valido: $($videoParseErrors.Message)"
    }
}
Import-Module Pester -RequiredVersion 3.4.0
$videoTestResult = Invoke-Pester -Script @{ Path = (Join-Path $PSScriptRoot '_compress_vid.Tests.ps1'); Parameters = @{ ScriptPath = $ScriptPath } } -PassThru
if ($videoTestResult.FailedCount -gt 0) {
    throw "Falhas: $($videoTestResult.FailedCount); esperado zero falhas."
}
$summaryResult = Invoke-Pester -Script @{ Path = (Join-Path $PSScriptRoot '_compress_vid_summary.Tests.ps1'); Parameters = @{ ScriptPath = $ScriptPath } } -PassThru
if ($summaryResult.FailedCount -gt 0) { throw "Falhas do resumo: '$($summaryResult.FailedCount)'; esperado zero." }
$namingResult = Invoke-Pester -Script @{ Path = (Join-Path $PSScriptRoot '_compress_vid_naming.Tests.ps1'); Parameters = @{ ScriptPath = $ScriptPath } } -PassThru
if ($namingResult.FailedCount -gt 0) { throw "Falhas de nomes: '$($namingResult.FailedCount)'; esperado zero." }
& (Join-Path $PSScriptRoot 'run_compress_vid_integration.ps1') -ScriptPath $ScriptPath

& (Join-Path $PSScriptRoot 'run_compress_vid_policy_integration.ps1') -ScriptPath $ScriptPath
