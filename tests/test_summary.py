"""Tests for compressvid.summary, porting tests/_compress_vid_summary.Tests.ps1."""

import sys
import unittest
from decimal import Decimal
from pathlib import Path

# Keep direct script execution (`python3 tests/test_summary.py`) working without PYTHONPATH=src.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from compressvid.summary import RunCounts, build_run_summary, format_size


def make_counts(**overrides):
    """Base counters mirroring the Pester ``BeforeEach`` block."""

    values = dict(
        found=80, accepted=2, optimized_skipped=32, rejected_skipped=46, existing_skipped=0,
        source_errors=0, encode_errors=0, validation_errors=0, rejection_errors=0,
        original_action_errors=0, size_rejected=0, savings_rejected=0,
        faststart_existing=0, faststart_applied=0, faststart_errors=0, faststart_not_applicable=0,
        moved=2, removed=0, original_bytes=1000, converted_bytes=400,
        moved_bytes=1000, removed_bytes=0,
    )
    values.update(overrides)
    return RunCounts(**values)


class FormatSizeTests(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(format_size(0), "0 B")
        self.assertEqual(format_size(1), "1 B")
        self.assertEqual(format_size(1023), "1023 B")
        self.assertEqual(format_size(1024), "1.00 KB")
        self.assertEqual(format_size(1536), "1.50 KB")
        self.assertEqual(format_size(1024 ** 2), "1.00 MB")
        self.assertEqual(format_size(1024 ** 2 + 1024 ** 2 // 2), "1.50 MB")
        self.assertEqual(format_size(1024 ** 3), "1.00 GB")
        self.assertEqual(format_size(1024 ** 3 + 1024 ** 3 // 2), "1.50 GB")

    def test_matches_ps1_examples(self):
        self.assertEqual(format_size(1000), "1000 B")
        self.assertEqual(format_size(400), "400 B")


class RunCountsTests(unittest.TestCase):
    def test_defaults_are_zero(self):
        counts = RunCounts()
        for field_name in (
            "found", "accepted", "optimized_skipped", "rejected_skipped", "existing_skipped",
            "source_errors", "encode_errors", "validation_errors", "rejection_errors",
            "original_action_errors", "size_rejected", "savings_rejected",
            "faststart_existing", "faststart_applied", "faststart_errors", "faststart_not_applicable",
            "moved", "removed", "original_bytes", "converted_bytes", "moved_bytes", "removed_bytes",
        ):
            self.assertEqual(getattr(counts, field_name), 0, field_name)

    def test_total_failures_includes_faststart_errors(self):
        counts = RunCounts(faststart_errors=1)
        self.assertEqual(counts.total_failures, 1)
        counts = RunCounts(
            source_errors=1, encode_errors=2, validation_errors=3,
            rejection_errors=4, original_action_errors=5, faststart_errors=6,
        )
        self.assertEqual(counts.total_failures, 21)


class PortugueseParityTests(unittest.TestCase):
    """Portuguese assertions lifted from the Pester suite."""

    def setUp(self):
        self.counts = make_counts()

    def build(self, min_savings=Decimal(5), original_mode="mover", **overrides):
        return build_run_summary(make_counts(**overrides), min_savings, original_mode, lang="pt")

    def test_omits_zero_categories_and_notes_unevaluated_skips(self):
        lines = self.build()
        text = "\n".join(lines)
        self.assertIn("sem erros", text)
        self.assertIn("80 arquivos, 2 convertidos, 78 ignorados", text)
        self.assertIn("ja otimizados: 32; rejeitados anteriormente: 46", text)
        self.assertEqual(
            lines[-3:], [
                "",
                "Faststart dos rejeitados: nenhuma nova fonte para verificar.",
                "Arquivos skip anteriores nao foram reavaliados.",
            ],
        )
        self.assertNotIn("Falhas:", text)
        self.assertNotIn("saida ja existente", text)
        self.assertNotIn(": 0", text)
        self.assertLess(len([line for line in lines if line]), 11)

    def test_faststart_four_outcomes_on_new_rejections(self):
        text = "\n".join(self.build(
            size_rejected=10, faststart_existing=3, faststart_applied=2,
            faststart_errors=1, faststart_not_applicable=4,
        ))
        self.assertIn(
            "Faststart dos rejeitados nesta execucao: "
            "ja tinham faststart: 3; aplicado agora: 2; falhas ao aplicar: 1",
            text,
        )
        self.assertIn("sem faststart, remux nao previsto para a extensao: 4", text)

    def test_omits_faststart_without_eligible_sources_or_skips(self):
        text = "\n".join(self.build(rejected_skipped=0, savings_rejected=1, min_savings=Decimal("12.5")))
        self.assertNotIn("Faststart", text)
        self.assertIn("economia menor que 12.5%: 1", text)

    def test_highlights_only_failing_steps(self):
        text = "\n".join(self.build(
            source_errors=1, encode_errors=2, validation_errors=3,
            rejection_errors=4, original_action_errors=5,
        ))
        self.assertIn("com falhas", text)
        self.assertIn("leitura da fonte: 1; codificacao: 2; validacao da saida: 3", text)
        self.assertIn("preservacao da fonte rejeitada: 4; mover/remover original: 5", text)

    def test_faststart_error_blocks_no_error_header(self):
        text = "\n".join(self.build(size_rejected=1, faststart_errors=1))
        self.assertIn("com falhas", text)
        self.assertIn("falhas ao aplicar: 1", text)

    def test_keep_occupies_result_size(self):
        text = "\n".join(self.build(moved=0, moved_bytes=0, original_mode="manter"))
        self.assertIn("mantidos ao lado da saida: 2", text)
        self.assertIn("Espaco adicional ocupado: 400 B; originais mantidos", text)
        self.assertNotIn("movidos para", text)
        self.assertNotIn("Espaco liberado", text)

    def test_move_reports_destination_without_claiming_freed_space(self):
        text = "\n".join(self.build(original_mode="mover"))
        self.assertIn("Originais: movidos para original/: 2", text)
        self.assertIn("Espaco adicional ocupado: 400 B; originais mantidos", text)

    def test_partial_removal_keeps_real_counts_and_balance(self):
        text = "\n".join(self.build(
            moved=0, removed=1, removed_bytes=700, original_action_errors=1,
            original_mode="remover",
        ))
        self.assertIn("removidos: 1; mantidos ao lado da saida: 1", text)
        self.assertIn("Espaco liberado: 300 B; parte dos originais mantida", text)

    def test_full_removal_omits_kept_originals_note(self):
        text = "\n".join(self.build(moved=0, removed=2, removed_bytes=1000, original_mode="remover"))
        self.assertIn("Espaco liberado: 600 B", text)
        self.assertNotIn("originais mantidos", text)
        self.assertNotIn("parte dos originais", text)

    def test_accepted_growth_uses_positive_increase(self):
        text = "\n".join(self.build(converted_bytes=1100, removed=2, removed_bytes=1000))
        self.assertIn("Aumento dos arquivos: 100 B", text)
        self.assertIn("Espaco adicional ocupado: 100 B", text)
        self.assertNotIn("Reducao dos arquivos", text)

    def test_no_conversions_omits_size_and_destination_without_division_by_zero(self):
        text = "\n".join(self.build(
            accepted=0, original_bytes=0, converted_bytes=0, moved=0, min_savings=Decimal(0),
        ))
        self.assertIn("0 convertidos", text)
        for forbidden in ("Conversoes aceitas:", "Originais:", "Espaco", "Reducao"):
            self.assertNotIn(forbidden, text)

    def test_remux_only_does_not_report_false_conversion_balance(self):
        text = "\n".join(self.build(
            accepted=0, size_rejected=1, faststart_applied=1, original_mode="remover",
        ))
        self.assertIn("aplicado agora: 1", text)
        self.assertNotIn("Espaco liberado", text)
        self.assertNotIn("Espaco adicional", text)

    def test_remux_note_accompanies_balance_only_when_needed(self):
        text = "\n".join(self.build(faststart_applied=1))
        self.assertIn("sem o remux dos rejeitados", text)
        # Only remux, no accepted conversions: the balance block is absent.
        remux_only = "\n".join(self.build(accepted=0, size_rejected=1, faststart_applied=1))
        self.assertNotIn("sem o remux dos rejeitados", remux_only)


class EnglishSummaryTests(unittest.TestCase):
    def setUp(self):
        self.counts = make_counts()

    def build(self, min_savings=Decimal(5), original_mode="move", **overrides):
        return build_run_summary(make_counts(**overrides), min_savings, original_mode, lang="en")

    def test_default_structure(self):
        lines = self.build()
        text = "\n".join(lines)
        self.assertEqual(lines[0], "")
        self.assertEqual(lines[1], "Processing finished, no errors.")
        self.assertEqual(lines[2], "")
        self.assertIn("This run: 80 files, 2 converted, 78 ignored.", text)
        self.assertIn("Ignored: already optimized: 32; previously rejected: 46.", text)
        self.assertIn(
            "Faststart for rejected: no new sources to check.\n"
            "Previously skipped files were not re-evaluated.",
            text,
        )
        self.assertNotIn("Failures:", text)

    def test_failures_line(self):
        text = "\n".join(self.build(
            source_errors=1, encode_errors=2, validation_errors=3,
            rejection_errors=4, original_action_errors=5,
        ))
        self.assertIn("Processing finished, with failures.", text)
        self.assertIn(
            "Failures: source reading: 1; encoding: 2; output validation: 3; "
            "rejected source preservation: 4; moving/removing original: 5.",
            text,
        )

    def test_storage_lines(self):
        text = "\n".join(self.build())
        self.assertIn("Originals: moved to original/: 2.", text)
        self.assertIn("Accepted conversions: 1000 B -> 400 B.", text)
        self.assertIn("Reduction of files: 600 B (60.00%).", text)
        self.assertIn("Additional disk space occupied: 400 B; originals kept.", text)

    def test_partial_removal_frees_space(self):
        text = "\n".join(self.build(
            moved=0, removed=1, removed_bytes=700, original_action_errors=1,
        ))
        self.assertIn("removed: 1; kept alongside output: 1", text)
        self.assertIn("Disk space freed: 300 B; some originals kept.", text)

    def test_growth_uses_increase(self):
        text = "\n".join(self.build(converted_bytes=1100, removed=2, removed_bytes=1000))
        self.assertIn("Increase of files: 100 B (10.00%).", text)
        self.assertIn("Additional disk space occupied: 100 B.", text)

    def test_min_savings_formatting(self):
        text = "\n".join(self.build(savings_rejected=3, min_savings=12.5))
        self.assertIn("savings below 12.5%: 3", text)
        text = "\n".join(self.build(savings_rejected=3, min_savings=Decimal("5")))
        self.assertIn("savings below 5%: 3", text)

    def test_remux_disclaimer(self):
        text = "\n".join(self.build(faststart_applied=1))
        self.assertIn(
            "The disk balance above counts only accepted conversions, "
            "not the remux of rejected files.",
            text,
        )

    def test_no_conversions(self):
        text = "\n".join(self.build(accepted=0, original_bytes=0, converted_bytes=0, moved=0))
        self.assertIn("0 converted", text)
        for forbidden in ("Accepted conversions:", "Originals:", "Disk space", "Reduction"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
