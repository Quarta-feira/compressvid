"""Compact end-of-run summary with 1024-based size formatting.

Ported from ``src/compress_vid_summary.ps1``: zero categories are omitted,
rejected-file faststart handling gets its own block (including the special
two-line note when nothing new was size-rejected but previously rejected
files were skipped), converted-file size reduction is reported separately
from the net disk-space balance, and faststart remux failures count toward
the run failure status.
"""

from dataclasses import dataclass
from decimal import Decimal

from .i18n import translate


MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "status_no_errors": "Processing finished, no errors.",
        "status_with_failures": "Processing finished, with failures.",
        "outcome_line": "This run: {found} files, {accepted} converted, {ignored} ignored.",
        "ignored_line": "Ignored: {details}.",
        "rejected_line": "Rejected this run: {details}. Sources preserved with skip.",
        "failures_line": "Failures: {details}.",
        "originals_line": "Originals: {details}.",
        "conversions_line": "Accepted conversions: {original} -> {converted}.",
        "file_change_line": "{change} of files: {size} ({percent}%).",
        "disk_line": "{label}: {size}{note}.",
        "remux_note": "The disk balance above counts only accepted conversions, "
                      "not the remux of rejected files.",
        "faststart_none_line": "Faststart for rejected: no new sources to check.",
        "faststart_not_reevaluated": "Previously skipped files were not re-evaluated.",
        "faststart_details_line": "Faststart for rejected this run: {details}.",
        "ignored_optimized": "already optimized",
        "ignored_previously_rejected": "previously rejected",
        "ignored_existing_output": "output already exists",
        "rejected_excessive_size": "excessive size",
        "rejected_low_savings": "savings below {min}%",
        "failure_source_reading": "source reading",
        "failure_encoding": "encoding",
        "failure_output_validation": "output validation",
        "failure_rejected_preservation": "rejected source preservation",
        "failure_original_actions": "moving/removing original",
        "originals_moved": "moved to original/",
        "originals_removed": "removed",
        "originals_kept": "kept alongside output",
        "change_reduction": "Reduction",
        "change_increase": "Increase",
        "disk_occupied": "Additional disk space occupied",
        "disk_freed": "Disk space freed",
        "note_originals_kept": "; originals kept",
        "note_partial_originals_kept": "; some originals kept",
        "faststart_already_had": "already had faststart",
        "faststart_applied_now": "applied now",
        "faststart_failed_to_apply": "failed to apply",
        "faststart_not_applicable": "no faststart, remux not planned for this extension",
    },
    "pt": {
        "status_no_errors": "Processamento finalizado, sem erros.",
        "status_with_failures": "Processamento finalizado, com falhas.",
        "outcome_line": "Nesta execucao: {found} arquivos, {accepted} convertidos, {ignored} ignorados.",
        "ignored_line": "Ignorados: {details}.",
        "rejected_line": "Rejeitados nesta execucao: {details}. Fontes preservadas com skip.",
        "failures_line": "Falhas: {details}.",
        "originals_line": "Originais: {details}.",
        "conversions_line": "Conversoes aceitas: {original} -> {converted}.",
        "file_change_line": "{change} dos arquivos: {size} ({percent}%).",
        "disk_line": "{label}: {size}{note}.",
        "remux_note": "O saldo de disco acima considera apenas conversoes aceitas, "
                      "sem o remux dos rejeitados.",
        "faststart_none_line": "Faststart dos rejeitados: nenhuma nova fonte para verificar.",
        "faststart_not_reevaluated": "Arquivos skip anteriores nao foram reavaliados.",
        "faststart_details_line": "Faststart dos rejeitados nesta execucao: {details}.",
        "ignored_optimized": "ja otimizados",
        "ignored_previously_rejected": "rejeitados anteriormente",
        "ignored_existing_output": "saida ja existente",
        "rejected_excessive_size": "tamanho excessivo",
        "rejected_low_savings": "economia menor que {min}%",
        "failure_source_reading": "leitura da fonte",
        "failure_encoding": "codificacao",
        "failure_output_validation": "validacao da saida",
        "failure_rejected_preservation": "preservacao da fonte rejeitada",
        "failure_original_actions": "mover/remover original",
        "originals_moved": "movidos para original/",
        "originals_removed": "removidos",
        "originals_kept": "mantidos ao lado da saida",
        "change_reduction": "Reducao",
        "change_increase": "Aumento",
        "disk_occupied": "Espaco adicional ocupado",
        "disk_freed": "Espaco liberado",
        "note_originals_kept": "; originais mantidos",
        "note_partial_originals_kept": "; parte dos originais mantida",
        "faststart_already_had": "ja tinham faststart",
        "faststart_applied_now": "aplicado agora",
        "faststart_failed_to_apply": "falhas ao aplicar",
        "faststart_not_applicable": "sem faststart, remux nao previsto para a extensao",
    },
}


@dataclass
class RunCounts:
    """Per-run counters consumed by :func:`build_run_summary`."""

    found: int = 0
    accepted: int = 0
    optimized_skipped: int = 0
    rejected_skipped: int = 0
    existing_skipped: int = 0
    source_errors: int = 0
    encode_errors: int = 0
    validation_errors: int = 0
    rejection_errors: int = 0
    original_action_errors: int = 0
    size_rejected: int = 0
    savings_rejected: int = 0
    faststart_existing: int = 0
    faststart_applied: int = 0
    faststart_errors: int = 0
    faststart_not_applicable: int = 0
    moved: int = 0
    removed: int = 0
    original_bytes: int = 0
    converted_bytes: int = 0
    moved_bytes: int = 0
    removed_bytes: int = 0

    @property
    def total_failures(self) -> int:
        """Failure count that makes the run exit with the per-file error code."""

        return (self.source_errors + self.encode_errors + self.validation_errors
                + self.rejection_errors + self.original_action_errors
                + self.faststart_errors)


def format_size(num_bytes: int) -> str:
    """Format ``num_bytes`` with binary units (``B``, ``KB``, ``MB``, ``GB``).

    Matches the PowerShell ``Format-Size``: two decimals for ``KB``/``MB``/``GB``
    and a plain integer for bytes below ``1024``.
    """

    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / 1024 ** 3:.2f} GB"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / 1024 ** 2:.2f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.2f} KB"
    return f"{num_bytes} B"


def _format_min_savings(min_savings: Decimal | float) -> str:
    """Render the savings threshold without trailing zeros (``5``, ``12.5``)."""

    if isinstance(min_savings, Decimal):
        return format(min_savings.normalize(), "f")
    if isinstance(min_savings, float):
        return f"{min_savings:g}"
    return str(min_savings)


def _tr(key: str, lang: str | None, **kwargs: object) -> str:
    return translate(MESSAGES, key, lang=lang, **kwargs)


def _count_details(entries: list[tuple[str, int]], lang: str | None, **label_kwargs: object) -> str:
    """Join ``"label: count"`` pairs for non-zero counters, in order."""

    parts = [
        f"{_tr(key, lang, **label_kwargs)}: {count}"
        for key, count in entries
        if count > 0
    ]
    return "; ".join(parts)


def _outcome_lines(counts: RunCounts, min_savings: Decimal | float, lang: str | None) -> list[str]:
    ignored = counts.optimized_skipped + counts.rejected_skipped + counts.existing_skipped
    lines = [_tr("outcome_line", lang, found=counts.found, accepted=counts.accepted, ignored=ignored)]
    ignored_details = _count_details([
        ("ignored_optimized", counts.optimized_skipped),
        ("ignored_previously_rejected", counts.rejected_skipped),
        ("ignored_existing_output", counts.existing_skipped),
    ], lang)
    if ignored_details:
        lines.append(_tr("ignored_line", lang, details=ignored_details))
    rejected_details = _count_details([
        ("rejected_excessive_size", counts.size_rejected),
        ("rejected_low_savings", counts.savings_rejected),
    ], lang, min=_format_min_savings(min_savings))
    if rejected_details:
        lines.append(_tr("rejected_line", lang, details=rejected_details))
    return lines


def _failure_lines(counts: RunCounts, lang: str | None) -> list[str]:
    details = _count_details(
        [
            ("failure_source_reading", counts.source_errors),
            ("failure_encoding", counts.encode_errors),
            ("failure_output_validation", counts.validation_errors),
            ("failure_rejected_preservation", counts.rejection_errors),
            ("failure_original_actions", counts.original_action_errors),
        ],
        lang,
    )
    if details:
        return [_tr("failures_line", lang, details=details)]
    return []


def _original_lines(counts: RunCounts, lang: str | None) -> list[str]:
    if counts.accepted == 0:
        return []
    kept = counts.accepted - counts.moved - counts.removed
    details = _count_details(
        [
            ("originals_moved", counts.moved),
            ("originals_removed", counts.removed),
            ("originals_kept", kept),
        ],
        lang,
    )
    return [_tr("originals_line", lang, details=details)]


def _originals_kept_note(counts: RunCounts, lang: str | None) -> str:
    if counts.removed_bytes == 0:
        return _tr("note_originals_kept", lang)
    if counts.removed < counts.accepted:
        return _tr("note_partial_originals_kept", lang)
    return ""


def _storage_lines(counts: RunCounts, lang: str | None) -> list[str]:
    if counts.accepted == 0:
        return []
    difference = counts.original_bytes - counts.converted_bytes
    percent = abs(difference) * 100.0 / counts.original_bytes if counts.original_bytes else 0.0
    change = _tr("change_reduction" if difference >= 0 else "change_increase", lang)
    disk_change = counts.converted_bytes - counts.removed_bytes
    disk = _tr("disk_occupied" if disk_change >= 0 else "disk_freed", lang)
    lines = [
        "",
        _tr("conversions_line", lang, original=format_size(counts.original_bytes), converted=format_size(counts.converted_bytes)),
        _tr("file_change_line", lang, change=change, size=format_size(abs(difference)), percent=f"{percent:.2f}"),
        _tr("disk_line", lang, label=disk, size=format_size(abs(disk_change)), note=_originals_kept_note(counts, lang)),
    ]
    if counts.faststart_applied > 0:
        lines.append(_tr("remux_note", lang))
    return lines


def _faststart_lines(counts: RunCounts, lang: str | None) -> list[str]:
    if counts.size_rejected == 0:
        if counts.rejected_skipped > 0:
            return [
                "",
                _tr("faststart_none_line", lang),
                _tr("faststart_not_reevaluated", lang),
            ]
        return []
    details = _count_details(
        [
            ("faststart_already_had", counts.faststart_existing),
            ("faststart_applied_now", counts.faststart_applied),
            ("faststart_failed_to_apply", counts.faststart_errors),
            ("faststart_not_applicable", counts.faststart_not_applicable),
        ],
        lang,
    )
    return ["", _tr("faststart_details_line", lang, details=details)]


def build_run_summary(
    counts: RunCounts, min_savings: Decimal | float, original_mode: str, *, lang: str | None = None,
) -> list[str]:
    """Build compact summary lines, omitting zero categories.

    Example: ``build_run_summary(RunCounts(), 5, "manter", lang="en")``
    """
    status_key = "status_no_errors" if counts.total_failures == 0 else "status_with_failures"
    lines: list[str] = ["", _tr(status_key, lang), ""]
    lines.extend(_outcome_lines(counts, min_savings, lang))
    lines.extend(_failure_lines(counts, lang))
    lines.extend(_original_lines(counts, lang))
    lines.extend(_storage_lines(counts, lang))
    lines.extend(_faststart_lines(counts, lang))
    return lines
