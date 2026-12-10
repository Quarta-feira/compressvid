# Future Plans (`compressvid`)

Ideas and enhancements deliberately kept **out of the initial Python portability scope** to keep the migration focused and ensure solid parity before adding complexity.

---

## 1. Parallel Processing (`--jobs <N>`)
- **Motivation**: on multi-core VPS machines running CPU encoding (`libx264`), processing one file at a time can underutilize available cores (especially for lower-resolution videos or during `ffprobe`/`faststart` stages).
- **Technical direction**: `concurrent.futures.ThreadPoolExecutor` with `--jobs 1` as default (since the heavy work runs in external `ffmpeg` processes, Python's GIL does not block parallelism).
- **Key considerations**:
  - Avoid interleaved `ffmpeg` terminal output across workers (requires per-worker log capture or consolidated progress reporting).
  - Clean cancellation of all active `ffmpeg` processes and cleanup of all pending `.part` files on `SIGINT`/`SIGTERM`.
  - Cap concurrency when `--use-gpu` is enabled (consumer NVIDIA GPUs enforce concurrent NVENC session limits).

## 2. Additional Linux Hardware Accelerators (`VAAPI` / `QSV`)
- **Motivation**: Linux machines, VPS instances, or mini-PCs with Intel or AMD GPUs do not support `h264_nvenc`, but can accelerate H.264 via `h264_vaapi` or `h264_qsv`.
- **Technical direction**: evolve `--use-gpu` to support explicit backend selection or auto-detection (`--gpu auto|nvenc|vaapi|qsv`), keeping `libx264` as a safe fallback and enforcing the exact same output validation rules (`High@L4.1`, `yuv420p`, size policy).

## 3. `width×height` Naming Convention
- **Motivation**: the current suffix only records height (`-720p-optimized`), which does not distinguish vertical/square videos from 16:9 landscape videos.
- **Technical direction**: gradual migration recognizing both the legacy format (`-\d+p-`) and the new format (`-\d+x\d+-`), plus an optional utility to migrate existing collections without re-encoding.

## 4. Structured Output / Run Report (`--json-summary` or `--log-file`)
- **Motivation**: for VPS automation (cron, systemd, ingestion pipelines), writing a machine-readable JSON summary per run enables auditing, alerting, and tracking disk savings over time.

## 5. Default Configuration File
- **Motivation**: allow per-machine or per-directory defaults (e.g., `.compressvid.toml` or `~/.config/compressvid/config.toml`) so users do not have to repeat flags like `--crf`, `--max-height`, or `--move-original` on every run.
- **Note**: starting in Python 3.11, `tomllib` is included in the standard library (keeping zero external runtime dependencies).

## 6. CLI Output & UX Improvements
- **Motivation**: the current CLI output is functional for personal/power-user workflows, but can feel noisy or cryptic for less technical users (for example, raw `ffmpeg` decode warnings interleaving with `-stats`, long full paths on every line, or lack of clear overall batch progress).
- **Planned enhancements**:
  - Concise startup banner showing the active encoder (NVENC CQ vs. CPU CRF/preset), target directory, and total files discovered.
  - Cleaner per-file progress (e.g., `[3/17]`, relative paths, progress percentage / ETA) and better separation/summarization of noisy `ffmpeg` decode errors on partially corrupted inputs.
  - Clearer, friendlier explanations of policy decisions (`already ready`, `skip-size`, `skip-ok`, `faststart` remux) so new users immediately understand why a file was skipped or kept.

## 7. Optional GUI Evaluation
- **Motivation**: a graphical interface would make `compressvid` much more approachable for users unfamiliar with terminal flags, while still leveraging the exact same core logic (`runner.py`, `policy.py`, `faststart.py`).
- **Decision / trade-offs to evaluate**:
  - Keep the core CLI package strictly zero-dependency (stdlib only); any GUI should be an **optional extra or separate frontend** calling the Python core.
  - Candidate approaches:
    - **Built-in `tkinter`**: zero extra dependencies (ships with standard Python on Windows/macOS), quick folder picker + preset toggles + live log, though dated visuals.
    - **Local web UI (`http.server` + browser)** or **desktop wrapper (`PySide6` / `Tauri` / `Electron`)**: modern drag-and-drop UX, progress bars, and visual size comparisons, at the cost of extra packaging/maintenance.
  - Decide whether to ship an optional GUI extra (`compressvid[gui]`) or keep the project CLI-only once core CLI UX stabilizes.

## 8. Alternative Packaging / Distribution
- Publish to PyPI (enabling `uv tool install compressvid` / `pipx install compressvid` without a GitHub URL) or native package managers (`winget`, `brew`).
- Evaluate `zipapp` (single cross-platform `.pyz` archive) if a need arises to copy a single file into restricted environments that already have Python installed without `pip`/`uv`.
