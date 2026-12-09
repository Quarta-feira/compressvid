# compressvid

Script em PowerShell para compactar vídeos em lote na **pasta de trabalho atual** para MP4 (`H.264` + `AAC`, com `faststart`). Processa `.mp4`, `.mov`, `.mkv`, `.avi`, `.webm` e `.m4v`, com aceleração opcional via GPU NVIDIA (`h264_nvenc`), fallback automático para CPU (`libx264`), política de tamanho/economia e validação completa antes de aceitar ou substituir o arquivo original.

## Pré-requisitos

- **PowerShell 7** (`pwsh`)
- **`ffmpeg` e `ffprobe`** disponíveis no `PATH` (o `ffprobe` é obrigatório para inspecionar fonte, resolução e validar a saída)
- **Pester `3.4.0`** (apenas para rodar os testes unitários `*.Tests.ps1`)

## Uso

O script sempre processa a **pasta atual** onde é chamado (não a pasta onde o script está salvo).

### Execução direta

```powershell
& 'C:\caminho\para\compressvid\src\_compress_vid.ps1' -h
& 'C:\caminho\para\compressvid\src\_compress_vid.ps1' -UseGpu
& 'C:\caminho\para\compressvid\src\_compress_vid.ps1' -Recurse -MoveOriginal
```

### Atalho no perfil do PowerShell (`$PROFILE`)

Para chamar simplesmente `compressvid` de qualquer pasta:

1. Abra seu perfil do PowerShell:
   ```powershell
   notepad $PROFILE
   ```
2. Adicione a função apontando para onde você salvou o projeto:
   ```powershell
   function compressvid {
       & 'C:\caminho\para\compressvid\src\_compress_vid.ps1' @args
   }
   ```
3. Recarregue o perfil:
   ```powershell
   . $PROFILE
   ```
4. Exemplos de uso com o atalho:
   ```powershell
   compressvid -h
   compressvid -UseGpu
   compressvid -Recurse -MoveOriginal
   compressvid -UseGpu -DeleteOriginal -Recurse
   ```

## Opções

| Parâmetro | Padrão | Descrição |
| --- | --- | --- |
| `-Crf <int>` | `23` | Qualidade na CPU (`libx264`) e base do CQ na GPU. |
| `-Preset <nome>` | `slow` | Preset da CPU (`libx264`). Na GPU, usa preset `p7` com `tune hq` e `spatial-aq`. |
| `-MaxHeight <int>` | `720` | Altura máxima em pixels sem ampliar (mínimo `2`). |
| `-GpuCqOffset <int>` | `5` | `CQ = Crf + offset`, limitado a `0..51` (com padrões, NVENC usa CQ `28`). |
| `-UseGpu` | desligado | Tenta `h264_nvenc` (High@L4.1); se indisponível ou falhar, recua para CPU. |
| `-Recurse` | desligado | Inclui subpastas, ignorando `original/`. |
| `-MoveOriginal` | desligado | Move originais aceitos para `original/` preservando a hierarquia e evitando colisões. |
| `-DeleteOriginal` | desligado | Remove originais aceitos após validação (incluindo decodificação completa com `-xerror`). Incompatível com `-MoveOriginal`. Sem ambos, mantém originais ao lado da saída. |
| `-MaxSizeRatio <decimal>` | `1.10` | Limite de tamanho (`1` a `10`). Aceita até `110%` quando a fonte precisa de ajustes. |
| `-MinSavingsPercent <decimal>` | `5` | Economia mínima (`0` a `100`) exigida quando a fonte já está pronta. |
| `-Help` / `-h` | desligado | Exibe o manual completo no terminal sem processar arquivos. |

## Como funciona

- **Vídeo e compatibilidade**: gera H.264 (`High@L4.1`, `yuv420p` ou `yuvj420p` com faixa completa coerente), dimensões pares e pixels quadrados (`setsar=1`, normalizando entradas anamórficas).
- **Áudio**: preserva (`-c:a copy`) quando há uma única faixa `AAC-LC` mono/estéreo, `44,1` ou `48 kHz`, até `128 kbps`. Caso contrário, converte para `AAC-LC` estéreo, `48 kHz`, alvo de `128 kbps` (validação tolera até `160 kbps` médio em VBR).
- **Política de tamanho e nomenclatura**:
  - Faz apenas uma tentativa; resultados rejeitados não disparam nova recodificação.
  - O sufixo usa a **altura real em pixels** (`-<altura>p-optimized.mp4`, `-<altura>p-skip-size.<ext>` ou `-<altura>p-skip-ok.<ext>`), substituindo etiquetas finais repetidas como `_720p` ou `-1080p`.
  - Arquivos já marcados (`-optimized`, `-skip-size`, `-skip-ok`) são ignorados em execuções futuras; remova o sufixo se quiser reprocessar.
  - **Fonte pronta**: MP4/M4V, H.264 4:2:0 de 8 bits, `level <= 4.1`, SAR ~`1:1`, dimensões pares no limite, `faststart` e áudio compatível (ou sem áudio). Para fonte pronta, exige economia mínima (`-MinSavingsPercent`).
- **Faststart sem recodificar**: quando um `.mp4` é rejeitado por tamanho (`skip-size`) e ainda não tem `moov` antes de `mdat`, o script tenta aplicar `faststart` copiando todas as faixas e metadados (`-c copy`) e valida integridade com `streamhash` SHA-256 antes de substituir atomicamente.
- **Resumo compacto**: ao final, omite categorias zeradas, separa rejeições novas/anteriores, falhas por etapa, status do `faststart` e distingue redução dos arquivos do saldo real liberado em disco (`-MoveOriginal` guarda backups e não conta como espaço liberado).

## Estrutura do projeto

Mantenha os quatro arquivos dentro de `src/` juntos — `_compress_vid.ps1` carrega os três auxiliares via `$PSScriptRoot`.

- `src/`
  - `_compress_vid.ps1` — script principal (CLI, descoberta de arquivos, codificação GPU/CPU, validação e ação nos originais).
  - `compress_vid_policy.ps1` — inspeção com `ffprobe`, leitura de átomos MP4 (`moov`/`mdat`), regras de compatibilidade, cálculo de altura/rotação e política de tamanho/nomenclatura.
  - `compress_vid_faststart.ps1` — remux para `faststart` em MP4 rejeitado com verificação de layout e `streamhash` SHA-256.
  - `compress_vid_summary.ps1` — formatação do resumo final compacto.
- `tests/`
  - `run_compress_vid_tests.ps1` — *runner* principal: valida sintaxe via AST e executa todos os testes unitários e de integração.
  - `_compress_vid_naming.Tests.ps1` — testes unitários de nomenclatura, colisões e altura-alvo (incluindo rotação `90°`/`-90°`/`270°`).
  - `_compress_vid_summary.Tests.ps1` — testes unitários do resumo final e do `-Help`.
  - `_compress_vid.Tests.ps1` — testes de regressão com *fakes* de `ffmpeg`/`ffprobe`, `Mock` de I/O, valores-limite, parsing binário MP4 e validações pontuais com `ffmpeg` real.
  - `run_compress_vid_integration.ps1` — integração end-to-end com mídia sintética (`ffmpeg -f lavfi`), `ffprobe`, hash de áudio e idempotência.
  - `run_compress_vid_policy_integration.ps1` — integração da política de rejeição (`skip-size`/`skip-ok`), `faststart` sem recodificar e preservação das faixas via `streamhash`.

## Testes

Instale o Pester `3.4.0` caso ainda não tenha:

```powershell
Install-Module Pester -RequiredVersion 3.4.0 -Scope CurrentUser
```

Execute a partir da raiz do repositório:

```powershell
# Suíte completa (AST + unitários + integração)
pwsh -NoProfile -File .\tests\run_compress_vid_tests.ps1
```

Ou apenas os testes de integração (não dependem do Pester):

```powershell
pwsh -NoProfile -File .\tests\run_compress_vid_integration.ps1
pwsh -NoProfile -File .\tests\run_compress_vid_policy_integration.ps1
```

Os testes usam diretórios temporários e vídeos sintéticos, sem alterar arquivos locais. Se não houver GPU NVIDIA disponível, os cenários com `-UseGpu` validam automaticamente o fallback para CPU.
