"""Localized CLI manual text and batch runner messages (English and Portuguese)."""

MANUAL_EN = """\
compressvid
  Batch-compresses videos to MP4 H.264, with the height limited by
  --max-height (default: 720).

USAGE
  compressvid [directory] [options]

EXAMPLES
  compressvid
  compressvid ~/Videos --use-gpu --delete-original
  compressvid . --recurse --move-original --crf 21
  compressvid --dry-run --verbose

OPTIONS (default values in parentheses)
  directory                 Target directory (.). A missing or invalid
                            directory exits with code 1.
  --crf <int>               Quality on CPU and the CQ base on GPU (23).
  --preset <name>           CPU x264 preset (slow); GPU always uses p7.
  --max-height <int>        Maximum height without upscaling (720); minimum 2.
  --gpu-cq-offset <int>     CQ = crf + offset, clamped to 0..51 (5).
                            With the defaults, NVENC uses CQ 28.
  --use-gpu                 Tries NVENC; falls back to CPU when unavailable (off).
  --recurse                 Includes subfolders, excluding original/ (off).
  --move-original           Moves accepted originals to <target>/original/ (off).
  --delete-original         Deletes accepted originals after validation (off).
                            Mutually exclusive with --move-original.
                            Without either, originals stay beside the output.
  --max-size-ratio <dec>    Size limit, from 1 to 10 (1.10).
                            Accepts up to 110% when the source needs fixes.
  --min-savings-percent <n> Minimum savings for a ready source, 0 to 100 (5).
  --dry-run                 Read-only inspection: classifies files and shows
                            planned destinations without encoding anything (off).
  --quiet                   Suppresses per-file ffmpeg output and the update
                            notice; prints only warnings, errors, and the
                            compact summary (off).
  --verbose                 Passes -loglevel info to ffmpeg (off).
                            Mutually exclusive with --quiet.
  --lang <en|pt>            Forces the output language; the default follows the
                            OS locale (en, pt on Portuguese systems).
  --version                 Prints the version and the detected install method.
  --check-update            Checks GitHub for a newer release.
  --update                  Upgrades with the package manager used to install
                            compressvid.
  --no-update-check         Disables the automatic post-run update check (off).
  -h, --help                Shows this manual without processing files.

SIZE
  One attempt per file; a rejected result never triggers another encode.
  The source is preserved and renamed: -<height>p-skip-size or -<height>p-skip-ok.
  Those suffixes are skipped; remove the suffix to try again.
  Names use the real pixel height, not the --max-height limit.
  Trailing tags such as _720p or -1080p are replaced, never stacked.
  Here <height>p reports the height; it does not guarantee 16:9 HD.
  ffprobe is required to validate source, resolution, and result.
  A ready source is MP4/M4V with H.264 (High/Main/Baseline, level <= 41),
  8-bit 4:2:0 (yuv420p, or yuvj420p with full range), even dimensions
  within the limit, square pixels, faststart, and compatible AAC audio
  or no audio at all.
  With --delete-original, the full decode of the output is verified too.
  An MP4 rejected for size gets a faststart remux attempt when it lacks one;
  all tracks and metadata are copied without re-encoding audio or video.
  On remux failure the original content is preserved with the skip-size name.
  On read, encode, or validation failure the source keeps its name.

AUDIO
  Keeps AAC-LC mono/stereo at 44.1/48 kHz up to 128 kbps with a single track.
  Otherwise re-encodes to AAC-LC stereo, 48 kHz, targeting 128 kbps.
  Validation tolerates average VBR bitrates up to 160 kbps.

SUMMARY
  Prints a compact result; empty categories are omitted.
  Separates new and previous rejections, failures, and original disposition.
  Faststart distinguishes sources that already had it, new applications,
  and failures.
  The size reduction counts only accepted conversions.
  --move-original keeps backups and does not free the space of those originals.
  The disk balance counts only confirmed removals of accepted sources.

EXIT CODES
  0    Success, including policy rejections and skipped files.
  1    CLI usage or prerequisite error (invalid directory, missing
       ffmpeg/ffprobe, incompatible flags).
  2    Finished with one or more per-file failures.
  130  Interrupted by SIGINT (Ctrl+C).
  143  Interrupted by SIGTERM.
"""

MANUAL_PT = """\
compressvid
  Compacta videos para MP4 H.264, com altura limitada por --max-height
  (padrao: 720).

USO
  compressvid [diretorio] [opcoes]

EXEMPLOS
  compressvid
  compressvid ~/Videos --use-gpu --delete-original
  compressvid . --recurse --move-original --crf 21
  compressvid --dry-run --verbose

OPCOES (valores padrao entre parenteses)
  diretorio                 Diretorio de destino (.). Diretorio ausente ou
                            invalido encerra com codigo 1.
  --crf <int>               Qualidade na CPU e base do CQ na GPU (23).
  --preset <nome>           Preset da CPU (slow); GPU usa p7.
  --max-height <int>        Altura maxima sem ampliar (720); minimo 2.
  --gpu-cq-offset <int>     CQ = crf + offset, limitado a 0..51 (5).
                            Com os padroes, NVENC usa CQ 28.
  --use-gpu                 Tenta NVENC; falha recua para CPU (desligado).
  --recurse                 Inclui subpastas, excluindo original/ (desligado).
  --move-original           Move originais aceitos para <destino>/original/ (desligado).
  --delete-original         Remove originais aceitos apos validar (desligado).
                            Incompativel com --move-original.
                            Sem ambos, mantem originais ao lado da saida.
  --max-size-ratio <dec>    Limite de tamanho, de 1 a 10 (1.10).
                            Aceita ate 110% quando a fonte precisa de ajustes.
  --min-savings-percent <n> Economia minima para fonte pronta, de 0 a 100 (5).
  --dry-run                 Inspecao somente leitura: classifica arquivos e
                            mostra destinos planejados sem codificar nada
                            (desligado).
  --quiet                   Suprime a saida ffmpeg por arquivo e o aviso de
                            atualizacao; imprime apenas avisos, erros e o
                            resumo compacto (desligado).
  --verbose                 Passa -loglevel info ao ffmpeg (desligado).
                            Incompativel com --quiet.
  --lang <en|pt>            Forca o idioma da saida; o padrao segue a
                            localidade do sistema (en, pt em sistemas em
                            portugues).
  --version                 Mostra a versao e o metodo de instalacao detectado.
  --check-update            Verifica no GitHub se existe versao mais nova.
  --update                  Atualiza com o gerenciador de pacotes que instalou
                            o compressvid.
  --no-update-check         Desativa a verificacao automatica pos-execucao
                            (desligado).
  -h, --help                Mostra este manual sem processar arquivos.

TAMANHO
  Uma tentativa por arquivo; resultado rejeitado nao provoca outra codificacao.
  Preserva e renomeia a fonte: -<altura>p-skip-size ou -<altura>p-skip-ok.
  Esses sufixos sao ignorados; remova o sufixo para tentar novamente.
  O nome usa a altura real em pixels, nao o limite de --max-height.
  Etiquetas finais como _720p ou -1080p sao substituidas, sem acumular.
  Aqui <altura>p informa a altura; nao garante o formato HD 16:9.
  ffprobe e obrigatorio para verificar fonte, resolucao e resultado.
  Fonte pronta: MP4/M4V, H.264 (High/Main/Baseline, level <= 41),
  4:2:0 de 8 bits (yuv420p, ou yuvj420p com faixa completa coerente),
  dimensoes pares no limite, pixels quadrados, faststart e AAC compativel
  ou ausencia de audio.
  Com --delete-original, verifica tambem a decodificacao completa da saida.
  MP4 rejeitado por tamanho recebe tentativa de faststart se ainda nao tiver;
  copia todas as faixas e metadados, sem recodificar audio/video.
  Em falha de remux, preserva o conteudo original com o nome skip-size.
  Em falha de leitura, codificacao ou validacao, preserva o nome da fonte.

AUDIO
  Preserva AAC-LC mono/estereo, 44,1/48 kHz, ate 128 kbps, com uma unica faixa.
  Caso contrario, converte para AAC-LC estereo, 48 kHz, alvo de 128 kbps.
  A validacao tolera bitrate medio de ate 160 kbps no AAC VBR.

RESUMO
  Mostra resultado compacto; categorias vazias sao omitidas.
  Separa rejeicoes novas e anteriores, falhas e destino dos originais.
  Faststart distingue fontes que ja tinham, aplicacoes novas e falhas.
  A reducao de tamanho considera somente as conversoes aceitas.
  --move-original guarda backups e nao libera o espaco desses originais.
  O saldo de disco considera apenas remocoes confirmadas das fontes aceitas.

CODIGOS DE SAIDA
  0    Sucesso, incluindo rejeicoes por politica e arquivos ignorados.
  1    Erro de uso ou pre-requisito (diretorio invalido, ffmpeg/ffprobe
       ausentes, opcoes incompativeis).
  2    Concluido com uma ou mais falhas por arquivo.
  130  Interrompido por SIGINT (Ctrl+C).
  143  Interrompido por SIGTERM.
"""

RUNNER_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "invalid_directory": "Expected an existing directory: {path}",
        "original_flags": "Use only one of --move-original and --delete-original.",
        "missing_command": "{command} was not found on PATH.",
        "scan_error": "Could not list videos in '{path}': {error}",
        "optimized": "Skipping '{path}' (already optimized).",
        "previously_rejected": "Skipping '{path}' (previously rejected).",
        "existing": "Skipping '{path}' (output already exists).",
        "source_error": "Could not verify source '{path}': {error}",
        "would_encode": "Would encode: {path} -> {destination}",
        "ready": "Already ready: {path}. Would encode and check savings -> {destination}",
        "processing": "Processing: {path} -> {destination}",
        "copy_audio": "Preserving compatible AAC audio.",
        "gpu_unavailable": "ffmpeg did not report h264_nvenc. Using CPU (libx264).",
        "gpu_failed": "NVENC failed for '{path}': {error}. Retrying on CPU.",
        "encode_error": "Could not encode '{path}': {error}",
        "exit_status": "ffmpeg exited with code {code}",
        "no_faststart": "Expected moov before mdat in '{path}'.",
        "decode_error": "Full decode check failed (exit {code}).",
        "output_conflict": "Output already exists: '{path}'.",
        "validation_error": "Could not accept output for '{path}': {error}",
        "rejection_error": "Could not preserve rejected source '{path}': {error}",
        "rejected": "Rejected ({reason}): {before} -> {after}. Source preserved as {path}",
        "size": "excessive size",
        "ok": "insufficient savings",
        "faststart_error": "Faststart warning: {error}",
        "faststart_applied": "Applied faststart without re-encoding: {path}",
        "complete": "Finished: {path} ({before} -> {after})",
        "original_error": "Could not move or remove original '{path}': {error}",
        "moved": "Original moved to {path}",
        "removed": "Original removed: {path}",
        "cleanup_error": "Could not remove temporary file '{path}': {error}",
        "interrupted": "Interrupted by {signal}.",
    },
    "pt": {
        "invalid_directory": "Esperada uma pasta existente: {path}",
        "original_flags": "Use apenas uma das opções --move-original e --delete-original.",
        "missing_command": "{command} não encontrado no PATH.",
        "scan_error": "Não foi possível listar os vídeos em '{path}': {error}",
        "optimized": "Ignorando '{path}' (já otimizado).",
        "previously_rejected": "Ignorando '{path}' (rejeitado anteriormente).",
        "existing": "Ignorando '{path}' (a saída já existe).",
        "source_error": "Não foi possível verificar a fonte '{path}': {error}",
        "would_encode": "Codificação prevista: {path} -> {destination}",
        "ready": "Fonte já pronta: {path}. Codificação e verificação de economia previstas -> {destination}",
        "processing": "Processando: {path} -> {destination}",
        "copy_audio": "Preservando áudio AAC compatível.",
        "gpu_unavailable": "O ffmpeg não reportou h264_nvenc. Usando CPU (libx264).",
        "gpu_failed": "NVENC falhou em '{path}': {error}. Tentando novamente com CPU.",
        "encode_error": "Não foi possível codificar '{path}': {error}",
        "exit_status": "ffmpeg terminou com código {code}",
        "no_faststart": "Esperado moov antes de mdat em '{path}'.",
        "decode_error": "A verificação de decodificação falhou (código {code}).",
        "output_conflict": "A saída já existe: '{path}'.",
        "validation_error": "Não foi possível aceitar a saída de '{path}': {error}",
        "rejection_error": "Não foi possível preservar a fonte rejeitada '{path}': {error}",
        "rejected": "Rejeitado ({reason}): {before} -> {after}. Fonte preservada em {path}",
        "size": "tamanho excessivo",
        "ok": "economia insuficiente",
        "faststart_error": "Aviso de faststart: {error}",
        "faststart_applied": "Faststart aplicado sem recodificar: {path}",
        "complete": "Concluído: {path} ({before} -> {after})",
        "original_error": "Não foi possível mover ou remover o original '{path}': {error}",
        "moved": "Original movido para {path}",
        "removed": "Original removido: {path}",
        "cleanup_error": "Não foi possível remover o arquivo temporário '{path}': {error}",
        "interrupted": "Interrompido por {signal}.",
    },
}
