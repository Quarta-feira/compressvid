# compressvid

> 🇧🇷 [Leia em Português](README.pt-BR.md)

Batch-compress videos into MP4 (`H.264` + `AAC`, with `faststart`) from the command line, on **Windows, WSL2, and Linux VPS**. It processes `.mp4`, `.mov`, `.mkv`, `.avi`, `.webm`, and `.m4v`, optionally accelerates with an NVIDIA GPU (`h264_nvenc`), falls back automatically to CPU (`libx264`), enforces a size/savings policy, and fully validates the output before keeping or replacing anything.

The tool is pure Python 3 (standard library only), so there is nothing to build: install it once and call `compressvid` from any folder.

![Terminal output from compressvid converting three sample videos and reporting total size savings](docs/demo.svg)

---

## Prerequisites

- **Python 3.10 or newer** (no third-party runtime dependencies).
- **`ffmpeg` and `ffprobe` on `PATH`**. `ffprobe` is required to inspect sources, resolutions, and to validate output.
  - Windows: `winget install Gyan.FFmpeg` (or download from <https://ffmpeg.org/download.html>).
  - WSL2 / Debian / Ubuntu: `sudo apt update && sudo apt install ffmpeg`.
  - For GPU encoding, see [Platform Notes](#platform-notes).

---

## Installation & Upgrading

Pick **one** package manager and stick with it — mixing installers creates duplicate `compressvid` executables on `PATH`. `compressvid --version` warns when it detects such duplicates.

Every command below points at the canonical repository, `https://github.com/Quarta-feira/compressvid.git`.

### `uv` (recommended)

```bash
# Install from GitHub (HTTPS archive — works even without git on PATH or behind wrappers like Socket Firewall / sfw)
uv tool install https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip

# Or install via Git URL (requires git on PATH)
uv tool install git+https://github.com/Quarta-feira/compressvid.git

# Editable install for development (from a local checkout)
uv tool install --editable .

# One-off run without installing
uvx --from https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip compressvid --help

# Upgrade (archive install vs. Git install)
uv tool install --reinstall https://github.com/Quarta-feira/compressvid/archive/refs/heads/main.zip
uv tool upgrade compressvid
```

### `pipx`

```bash
# Install from GitHub
pipx install git+https://github.com/Quarta-feira/compressvid.git

# Editable install for development
pipx install -e .

# Upgrade
pipx upgrade compressvid
```

### `pip`

```bash
# Install (user site-packages, no admin rights needed)
python -m pip install --user .

# Install from a clone of GitHub
python -m pip install --user git+https://github.com/Quarta-feira/compressvid.git

# Upgrade (configurable install, e.g. from a local checkout)
python -m pip install --user --upgrade .

# Upgrade (from GitHub)
python -m pip install --user --upgrade git+https://github.com/Quarta-feira/compressvid.git
```

On systems with externally-managed Python (PEP 668), add `--user --break-system-packages` only if you understand the trade-off, or prefer `uv`/`pipx`.

### Without installing

```bash
# From the repository root, no packaging step needed
python -m compressvid --help
python -m compressvid . --use-gpu
```

For editable (`-e`/`--editable`) installs an upgrade is just `git pull` in the checkout.

### Migrating from the old `$PROFILE` shortcut (Windows)

Earlier versions told you to add a `compressvid` function to your PowerShell profile. **Remove it**, because in PowerShell a function shadows a real executable of the same name on `PATH` — your new install would silently never run.

1. Open your profile: `notepad $PROFILE`
2. Delete the entire block that defines `function compressvid { ... }` (and the old `.ps1` path).
3. Save, then reload the profile: `. $PROFILE`
4. Verify the new install: `Get-Command compressvid`, then `compressvid --version`.

On WSL2 and Linux servers, the equivalent cleanup is removing any old `alias compressvid=...` or shell `function` from `.bashrc`, `.zshrc`, or `.profile`.

### Versioning and updates

| Command | What it does |
| --- | --- |
| `compressvid --version` | Prints installed version, detected install method, and warns about duplicate executables on `PATH`. |
| `compressvid --check-update` | Queries the latest GitHub release now (bypasses the cache), reporting any newer version. Handles offline/404/rate-limit cleanly. |
| `compressvid --update` | Upgrades using the **same** package manager it was installed with (`uv tool upgrade`, `pipx upgrade`, `python -m pip install --upgrade`, or `git pull` for editable installs). On Windows, PowerShell waits for `compressvid.exe` to exit and then runs the update. Keep the terminal open for the result. A zero exit code from the launcher only confirms that PowerShell started. |
| `compressvid --no-update-check` | Skips the automatic post-run check for this run. Equivalent to `COMPRESSVID_NO_UPDATE_CHECK=1`. |

After a run, `compressvid` performs a **cached** update check (24-hour TTL, short backoff on failures) and prints a non-intrusive notice if a newer release exists. The notice is suppressed automatically under `--quiet`, non-TTY stdout, `--dry-run`, `--no-update-check`, or when `COMPRESSVID_NO_UPDATE_CHECK=1` is set.

---

## Usage

```bash
compressvid [directory] [options]
```

The optional `directory` defaults to the current working directory (`.`). A missing or non-directory target exits with code `1`. `original/` backups are always anchored under `<directory>/original/`.

```bash
# Compress the current folder on CPU
compressvid

# Compress another folder with the GPU
compressvid ~/Videos/incoming --use-gpu

# See what would happen, without touching disk
compressvid . --recurse --dry-run

# Aggressive preset, move originals to backup
compressvid . --crf 20 --preset medium --move-original --recurse
```

### Options

| Option | Default | Description |
| --- | --- | --- |
| `--crf <int>` | `23` | Quality on CPU (`libx264`) and base for the GPU CQ. |
| `--preset <name>` | `slow` | CPU preset (`libx264`). On GPU the tool uses preset `p7` with `tune hq` and `spatial-aq`. |
| `--max-height <int>` | `720` | Maximum height in pixels without upscaling (minimum `2`). |
| `--gpu-cq-offset <int>` | `5` | `CQ = crf + offset`, clamped to `0..51` (defaults yield NVENC CQ `28`). |
| `--use-gpu` | off | Try `h264_nvenc` (High@L4.1); on failure, fall back to CPU. |
| `--recurse` | off | Include subfolders, ignoring `original/`. |
| `--move-original` | off | Move accepted originals to `original/`, preserving the hierarchy and avoiding collisions. |
| `--delete-original` | off | Delete accepted originals after validation (including a full decode check with `-xerror`). Mutually exclusive with `--move-original`. Without either flag, originals stay next to the output. |
| `--max-size-ratio <decimal>` | `1.10` | Size limit (`1` to `10`). Allows up to `110%` of the source when the source needs fixing. |
| `--min-savings-percent <decimal>` | `5` | Minimum savings (`0` to `100`) required when the source is already ready. |
| `--dry-run` | off | Read-only inspection: classify each file and show planned destinations. Runs no `ffmpeg`, writes nothing, skips the post-run update check. |
| `--quiet` | off | Hide per-file `ffmpeg` output and the update notice; print only errors/warnings and the summary. |
| `--verbose` | off | Pass `-loglevel info` to `ffmpeg` (legacy verbosity). Mutually exclusive with `--quiet`. |
| `--lang <en\|pt>` | auto | Force the CLI language. Default is automatic from the OS locale, or `COMPRESSVID_LANG`. |
| `--version` | — | Print version, install method, and `PATH` conflicts. |
| `--check-update` | — | Query the latest release now. |
| `--update` | — | Upgrade with the same package manager that installed it. |
| `--no-update-check` | — | Skip the post-run update check. |
| `-h`, `--help` | — | Show the full manual and exit without processing files. |

Output language defaults to English and switches to **Portuguese** automatically when the OS reports a Portuguese locale. Override with `--lang pt` / `--lang en` or `COMPRESSVID_LANG`.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success — including files skipped or rejected by the size/savings policy. |
| `1` | CLI usage or prerequisite error (`ffmpeg`/`ffprobe` missing, invalid directory, incompatible flags). |
| `2` | Processing finished with one or more per-file failures (source, encode, validation, size-policy, original-action, or faststart errors). |
| `130` | Interrupted by `SIGINT` (`Ctrl+C`). |
| `143` | Interrupted by `SIGTERM` (POSIX only). |

Warnings and errors go to `stderr`; progress and the summary go to `stdout`.

---

## How It Works

- **Video and compatibility**: produces H.264 (`High@L4.1`, `yuv420p`, or `yuvj420p` with a consistent full range), even dimensions, and square pixels (`setsar=1`, normalizing anamorphic inputs). CPU encoding uses `-crf` + `-preset` with a fixed GOP; GPU uses NVENC `p7`, `tune hq`, VBR with `cq`, `maxrate 20M`.
- **Audio**: preserves audio (`-c:a copy`) when there is a single `AAC-LC` stream, mono/stereo, `44.1` or `48 kHz`, up to `128 kbps`. Otherwise converts to `AAC-LC` stereo, `48 kHz`, target `128 kbps` (validation tolerates up to `160 kbps` average in VBR).
- **Size policy and naming**:
  - A single attempt; rejected outputs are never re-encoded.
  - The suffix uses the **actual pixel height** (`-<height>p-optimized.mp4`, `-<height>p-skip-size.<ext>`, or `-<height>p-skip-ok.<ext>`), replacing repeated trailing tags such as `_720p` or `-1080p`.
  - Already-marked files (`-optimized`, `-skip-size`, `-skip-ok`) are ignored on later runs; remove the suffix to reprocess.
  - **Already-ready source**: MP4/M4V, H.264 4:2:0 8-bit, `level <= 4.1`, SAR ~`1:1`, even dimensions within the limit, `faststart`, and compatible (or no) audio. Ready sources must still save the minimum percentage (`--min-savings-percent`).
- **Faststart without re-encoding**: when a `.mp4` is rejected for size (`skip-size`) and does not yet have `moov` before `mdat`, the tool remuxes it with `-c copy` (all streams and metadata) and validates integrity with a SHA-256 `streamhash` before atomically replacing the file.
- **Compact summary**: omits zeroed categories, separates new/previous rejections, reports failures by stage and faststart status, and distinguishes file-size reduction from net disk space freed (`--move-original` keeps backups and does not count as freed space).

---

## Platform Notes

### WSL2 with NVIDIA (NVENC)

GPU encoding in WSL2 needs both pieces:

1. A **Windows NVIDIA driver** (with WSL CUDA/NVENC support) installed on the Windows host.
2. A **Linux `ffmpeg` compiled with `h264_nvenc`**. Confirm with:
   ```bash
   ffmpeg -hide_banner -encoders | grep h264_nvenc
   ```
   If it prints nothing, install a newer `ffmpeg` or a build that includes NVENC.

If NVENC is unavailable or fails mid-encode, `--use-gpu` falls back to CPU automatically.

### WSL2 I/O

Avoid heavy batches run directly over `/mnt/c` — cross-filesystem I/O from WSL2 is slow. Either copy the batch to the Linux filesystem (`~/Videos`) first, or use a **native Windows install** of `compressvid` for folders on `C:\`.

### Linux VPS / servers

- With no GPU present, `--use-gpu` falls back to CPU automatically — no special flags required.
- For cron or systemd, run with `--quiet --no-update-check` and rely on the semantic exit codes:
  ```bash
  compressvid /srv/videos --recurse --quiet --no-update-check
  ```
  A cron entry can alert on exit code `2` (per-file failures) while treating `0` as success.

---

## Testing

Tests use temporary directories and synthetic media (`ffmpeg -f lavfi`), so they never touch your files. With [pytest](https://docs.pytest.org/):

```bash
pip install -e .[dev]
pytest -v
```

Or, with only the standard library:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

If no NVIDIA GPU is available, scenarios using `--use-gpu` automatically validate the CPU fallback.

See [`docs/future.md`](docs/future.md) for planned features.

---

## Project Structure

```text
compressvid/
├── pyproject.toml
├── README.md               # English
├── README.pt-BR.md         # Portuguese
├── docs/
│   └── future.md
├── src/compressvid/        # stdlib-only package (cli, runner, policy, faststart, summary, i18n, updater)
└── tests/                  # pytest unit + integration suites
```
