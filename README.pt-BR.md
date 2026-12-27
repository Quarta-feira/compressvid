# compressvid

> 🇺🇸 [Read in English](README.md)

Compacta vídeos em lote para MP4 (`H.264` + `AAC`, com `faststart`) direto da linha de comando, no **Windows, WSL2 e em VPS Linux**. Processa `.mp4`, `.mov`, `.mkv`, `.avi`, `.webm` e `.m4v`, com aceleração opcional via GPU NVIDIA (`h264_nvenc`), fallback automático para CPU (`libx264`), política de tamanho/economia e validação completa antes de manter ou substituir qualquer arquivo.

É Python 3 puro (somente biblioteca padrão), então não há nada para compilar: instale uma vez e chame `compressvid` de qualquer pasta.

![Saída do terminal com o compressvid convertendo três vídeos de exemplo e mostrando a redução total de tamanho](docs/demo.svg)

---

## Pré-requisitos

- **Python 3.10 ou mais recente** (sem dependências de terceiros em tempo de execução).
- **`ffmpeg` e `ffprobe` no `PATH`**. O `ffprobe` é obrigatório para inspecionar a fonte, descobrir a resolução e validar a saída.
  - Windows: `winget install Gyan.FFmpeg` (ou baixe em <https://ffmpeg.org/download.html>).
  - WSL2 / Debian / Ubuntu: `sudo apt update && sudo apt install ffmpeg`.
  - Para codificação por GPU, veja [Notas de plataforma](#notas-de-plataforma).

---

## Instalação e atualização

Escolha **um** gerenciador de pacotes e fique com ele — misturar instaladores cria executáveis `compressvid` duplicados no `PATH`. O `compressvid --version` avisa quando detecta essas duplicatas.

Todos os comandos abaixo apontam para o repositório oficial, `https://github.com/Quarta-feira/compressvid.git`.

### `uv` (recomendado)

```bash
# Instalar pelo GitHub (arquivo .zip HTTPS — funciona mesmo sem git no PATH ou sob wrappers como Socket Firewall / sfw)
uv tool install https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip

# Ou instalar via URL Git (exige git no PATH)
uv tool install git+https://github.com/Quarta-feira/compressvid.git

# Instalação editável para desenvolvimento (a partir de um clone local)
uv tool install --editable .

# Execução avulsa, sem instalar
uvx --from https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip compressvid --help

# Atualizar (instalação via arquivo .zip HTTPS vs. via Git)
uv tool install --reinstall https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip
uv tool upgrade compressvid
```

### `pipx`

```bash
# Instalar pelo GitHub
pipx install git+https://github.com/Quarta-feira/compressvid.git

# Instalação editável para desenvolvimento
pipx install -e .

# Atualizar
pipx upgrade compressvid
```

### `pip`

```bash
# Instalar (user site-packages, sem precisar de administrador)
python -m pip install --user .

# Instalar a partir do GitHub
python -m pip install --user git+https://github.com/Quarta-feira/compressvid.git

# Atualizar (instalação a partir de um diretório local)
python -m pip install --user --upgrade .

# Atualizar (a partir do GitHub)
python -m pip install --user --upgrade git+https://github.com/Quarta-feira/compressvid.git
```

Em sistemas com Python gerenciado externamente (PEP 668), use `--user --break-system-packages` apenas se entender o custo, ou prefira `uv`/`pipx`.

### Sem instalar

```bash
# A partir da raiz do repositório, sem etapa de empacotamento
python -m compressvid --help
python -m compressvid . --use-gpu
```

Nas instalações editáveis (`-e`/`--editable`), atualizar é apenas `git pull` no clone.

### Migrando do antigo atalho no `$PROFILE` (Windows)

Versões anteriores pediam uma função `compressvid` no perfil do PowerShell. **Remova-a**, pois no PowerShell uma função tem precedência sobre um executável de mesmo nome no `PATH` — sua nova instalação simplesmente nunca seria executada.

1. Abra o perfil: `notepad $PROFILE`
2. Apague o bloco inteiro que define `function compressvid { ... }` (e o caminho antigo do `.ps1`).
3. Salve e recarregue o perfil: `. $PROFILE`
4. Confirme a nova instalação: `Get-Command compressvid` e depois `compressvid --version`.

No WSL2 e em servidores Linux, a limpeza equivalente é remover qualquer `alias compressvid=...` ou `function` antigos do `.bashrc`, `.zshrc` ou `.profile`.

### Versão e atualizações

| Comando | O que faz |
| --- | --- |
| `compressvid --version` | Mostra a versão instalada, o método de instalação detectado, e avisa sobre executáveis duplicados no `PATH`. |
| `compressvid --check-update` | Consulta o último release do GitHub agora (ignora o cache) e informa se há versão nova. Trata offline/404/limite de requisições sem quebrar. |
| `compressvid --update` | Atualiza usando o **mesmo** gerenciador de pacotes da instalação (`uv tool upgrade`, `pipx upgrade`, `python -m pip install --upgrade`, ou `git pull` em instalações editáveis). No Windows, o PowerShell aguarda o encerramento do `compressvid.exe` e executa a atualização. Mantenha o terminal aberto até ver o resultado. O código de saída zero do executável só confirma que o PowerShell foi iniciado. |
| `compressvid --no-update-check` | Ignora a verificação automática após a execução. Equivale a `COMPRESSVID_NO_UPDATE_CHECK=1`. |

Depois de cada execução, o `compressvid` faz uma verificação de atualização **em cache** (validade de 24 horas, com espera curta em caso de falha) e exibe um aviso discreto se houver release novo. O aviso é suprimido automaticamente com `--quiet`, stdout não interativo, `--dry-run`, `--no-update-check`, ou quando `COMPRESSVID_NO_UPDATE_CHECK=1` está definido.

---

## Uso

```bash
compressvid [diretório] [opções]
```

O `diretório` opcional usa a pasta atual (`.`) por padrão. Um alvo inexistente ou que não seja diretório encerra com código `1`. Os backups em `original/` ficam sempre sob `<diretório>/original/`.

```bash
# Compacta a pasta atual na CPU
compressvid

# Compacta outra pasta com a GPU
compressvid ~/Vídeos/entrada --use-gpu

# Mostra o que aconteceria, sem alterar o disco
compressvid . --recurse --dry-run

# Preset mais agressivo, movendo os originais para backup
compressvid . --crf 20 --preset medium --move-original --recurse
```

### Opções

| Opção | Padrão | Descrição |
| --- | --- | --- |
| `--crf <int>` | `23` | Qualidade na CPU (`libx264`) e base do CQ na GPU. |
| `--preset <nome>` | `slow` | Preset da CPU (`libx264`). Na GPU, usa preset `p7` com `tune hq` e `spatial-aq`. |
| `--max-height <int>` | `720` | Altura máxima em pixels sem ampliar (mínimo `2`). |
| `--gpu-cq-offset <int>` | `5` | `CQ = crf + offset`, limitado a `0..51` (com padrões, NVENC usa CQ `28`). |
| `--use-gpu` | desligado | Tenta `h264_nvenc` (High@L4.1); se falhar, recua para CPU. |
| `--recurse` | desligado | Inclui subpastas, ignorando `original/`. |
| `--move-original` | desligado | Move originais aceitos para `original/`, preservando a hierarquia e evitando colisões. |
| `--delete-original` | desligado | Remove originais aceitos após validação (incluindo decodificação completa com `-xerror`). Incompatível com `--move-original`. Sem nenhum dos dois, os originais ficam ao lado da saída. |
| `--max-size-ratio <decimal>` | `1.10` | Limite de tamanho (`1` a `10`). Aceita até `110%` quando a fonte precisa de ajustes. |
| `--min-savings-percent <decimal>` | `5` | Economia mínima (`0` a `100`) exigida quando a fonte já está pronta. |
| `--dry-run` | desligado | Inspeção somente leitura: classifica cada arquivo e mostra os destinos previstos. Não executa `ffmpeg`, não grava nada e ignora a verificação de atualização. |
| `--quiet` | desligado | Esconde a saída do `ffmpeg` por arquivo e o aviso de atualização; mostra apenas erros/avisos e o resumo. |
| `--verbose` | desligado | Passa `-loglevel info` ao `ffmpeg` (verbosidade legada). Incompatível com `--quiet`. |
| `--lang <en\|pt>` | auto | Força o idioma da CLI. O padrão é automático pela localidade do sistema, ou por `COMPRESSVID_LANG`. |
| `--version` | — | Mostra versão, método de instalação e conflitos no `PATH`. |
| `--check-update` | — | Consulta o último release agora. |
| `--update` | — | Atualiza com o mesmo gerenciador de pacotes da instalação. |
| `--no-update-check` | — | Ignora a verificação de atualização após a execução. |
| `-h`, `--help` | — | Exibe o manual completo e encerra sem processar arquivos. |

O idioma da saída é inglês por padrão e passa automaticamente para **português** quando o sistema reporta uma localidade portuguesa. Force com `--lang pt` / `--lang en` ou `COMPRESSVID_LANG`.

### Códigos de saída

| Código | Significado |
| --- | --- |
| `0` | Sucesso — incluindo arquivos ignorados ou rejeitados pela política de tamanho/economia. |
| `1` | Erro de uso da CLI ou de pré-requisito (`ffmpeg`/`ffprobe` ausentes, diretório inválido, flags incompatíveis). |
| `2` | Processamento concluído com uma ou mais falhas por arquivo (fonte, codificação, validação, política de tamanho, ação nos originais ou faststart). |
| `130` | Interrompido por `SIGINT` (`Ctrl+C`). |
| `143` | Interrompido por `SIGTERM` (somente POSIX). |

Avisos e erros vão para `stderr`; o progresso e o resumo vão para `stdout`.

---

## Como funciona

- **Vídeo e compatibilidade**: gera H.264 (`High@L4.1`, `yuv420p`, ou `yuvj420p` com faixa completa coerente), dimensões pares e pixels quadrados (`setsar=1`, normalizando entradas anamórficas). A CPU usa `-crf` + `-preset` com GOP fixo; a GPU usa NVENC `p7`, `tune hq`, VBR com `cq`, `maxrate 20M`.
- **Áudio**: preserva (`-c:a copy`) quando há uma única faixa `AAC-LC` mono/estéreo, `44,1` ou `48 kHz`, até `128 kbps`. Caso contrário, converte para `AAC-LC` estéreo, `48 kHz`, alvo de `128 kbps` (validação tolera até `160 kbps` médio em VBR).
- **Política de tamanho e nomenclatura**:
  - Faz apenas uma tentativa; resultados rejeitados não disparam nova recodificação.
  - O sufixo usa a **altura real em pixels** (`-<altura>p-optimized.mp4`, `-<altura>p-skip-size.<ext>` ou `-<altura>p-skip-ok.<ext>`), substituindo etiquetas finais repetidas como `_720p` ou `-1080p`.
  - Arquivos já marcados (`-optimized`, `-skip-size`, `-skip-ok`) são ignorados em execuções futuras; remova o sufixo se quiser reprocessar.
  - **Fonte pronta**: MP4/M4V, H.264 4:2:0 de 8 bits, `level <= 4.1`, SAR ~`1:1`, dimensões pares no limite, `faststart` e áudio compatível (ou sem áudio). Para fonte pronta, exige economia mínima (`--min-savings-percent`).
- **Faststart sem recodificar**: quando um `.mp4` é rejeitado por tamanho (`skip-size`) e ainda não tem `moov` antes de `mdat`, a ferramenta tenta aplicar `faststart` copiando todas as faixas e metadados (`-c copy`) e valida a integridade com `streamhash` SHA-256 antes de substituir atomicamente.
- **Resumo compacto**: omite categorias zeradas, separa rejeições novas/anteriores, reporta falhas por etapa e o status do `faststart`, e distingue redução dos arquivos do saldo real liberado em disco (`--move-original` guarda backups e não conta como espaço liberado).

---

## Notas de plataforma

### WSL2 com NVIDIA (NVENC)

A codificação por GPU no WSL2 precisa dos dois itens:

1. Um **driver NVIDIA do Windows** (com suporte a CUDA/NVENC no WSL) instalado no host.
2. Um **`ffmpeg` Linux compilado com `h264_nvenc`**. Confirme com:
   ```bash
   ffmpeg -hide_banner -encoders | grep h264_nvenc
   ```
   Se não aparecer nada, instale um `ffmpeg` mais novo ou uma build que inclua NVENC.

Se o NVENC não estiver disponível ou falhar durante a codificação, `--use-gpu` recua automaticamente para a CPU.

### I/O no WSL2

Evite lotes pesados rodando diretamente sobre `/mnt/c` — o I/O entre sistemas de arquivos no WSL2 é lento. Copie o lote para o filesystem Linux (`~/Vídeos`) antes, ou use uma **instalação nativa no Windows** do `compressvid` para pastas em `C:\`.

### VPS / servidores Linux

- Sem GPU presente, `--use-gpu` recua automaticamente para a CPU — nenhuma flag especial é necessária.
- Para cron ou systemd, rode com `--quiet --no-update-check` e conte com os códigos de saída semânticos:
  ```bash
  compressvid /srv/videos --recurse --quiet --no-update-check
  ```
  Uma entrada de cron pode alertar no código de saída `2` (falhas por arquivo) e tratar `0` como sucesso.

---

## Testes

Os testes usam diretórios temporários e mídia sintética (`ffmpeg -f lavfi`), então nunca alteram seus arquivos. Com [pytest](https://docs.pytest.org/):

```bash
pip install -e .[dev]
pytest -v
```

Ou só com a biblioteca padrão:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Se não houver GPU NVIDIA disponível, os cenários com `--use-gpu` validam automaticamente o fallback para CPU.

Veja [`docs/future.md`](docs/future.md) para funcionalidades planejadas.

---

## Estrutura do projeto

```text
compressvid/
├── pyproject.toml
├── README.md               # Inglês
├── README.pt-BR.md         # Português
├── docs/
│   └── future.md
├── src/compressvid/        # pacote só com biblioteca padrão (cli, runner, policy, faststart, summary, i18n, updater)
└── tests/                  # suítes unitárias + integração com pytest
```
