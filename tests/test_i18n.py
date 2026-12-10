"""Tests for compressvid.i18n language detection, resolution, and translation."""

import os
import unittest
from unittest import mock

from compressvid import i18n


class FakeKernel32:
    """Minimal kernel32 stand-in exposing a Windows UI language ID."""

    def __init__(self, lcid: int) -> None:
        self._lcid = lcid

    def GetUserDefaultUILanguage(self) -> int:
        return self._lcid


class FakeLocaleNameKernel32:
    """Minimal kernel32 stand-in that only answers GetUserDefaultLocaleName."""

    def __init__(self, locale_name: str) -> None:
        self._locale_name = locale_name

    def GetUserDefaultLocaleName(self, buffer: object, size: int) -> int:
        buffer.value = self._locale_name  # type: ignore[attr-defined]
        return len(self._locale_name) + 1


class NormalizeLanguageTests(unittest.TestCase):
    def test_maps_supported_variants(self) -> None:
        cases = {
            "en": "en",
            "EN": "en",
            "en_US": "en",
            "en-US": "en",
            "en_US.UTF-8": "en",
            "English_United States": "en",
            "pt": "pt",
            "pt_BR": "pt",
            "pt-BR": "pt",
            "pt_BR.UTF-8": "pt",
            "Portuguese_Brazil": "pt",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(i18n.normalize_language(raw), expected)

    def test_returns_none_for_unknown_or_empty(self) -> None:
        for raw in (None, "", "   ", "C", "C.UTF-8", "de_DE", "fr"):
            with self.subTest(raw=raw):
                self.assertIsNone(i18n.normalize_language(raw))


class DetectSystemLanguageTests(unittest.TestCase):
    def detect(self, environment: dict[str, str]) -> str:
        with mock.patch.object(i18n.sys, "platform", "linux"), mock.patch.dict(
            os.environ, environment, clear=True
        ):
            return i18n.detect_system_language()

    def test_lc_all_wins_over_every_other_variable(self) -> None:
        detected = self.detect(
            {"LC_ALL": "pt_BR.UTF-8", "LC_MESSAGES": "en_US", "LANGUAGE": "en", "LANG": "en_US"}
        )
        self.assertEqual(detected, "pt")

    def test_lc_messages_wins_when_lc_all_is_unset(self) -> None:
        detected = self.detect({"LC_MESSAGES": "pt_BR", "LANGUAGE": "en", "LANG": "en_US"})
        self.assertEqual(detected, "pt")

    def test_language_wins_over_lang(self) -> None:
        detected = self.detect({"LANGUAGE": "pt_BR:en", "LANG": "en_US"})
        self.assertEqual(detected, "pt")

    def test_lang_is_used_last(self) -> None:
        self.assertEqual(self.detect({"LANG": "pt_BR.UTF-8"}), "pt")

    def test_language_preference_list_uses_first_supported_entry(self) -> None:
        self.assertEqual(self.detect({"LANGUAGE": "de_DE:en_US:pt_BR"}), "en")

    def test_falls_back_to_locale_then_english(self) -> None:
        with mock.patch.object(i18n, "_locale_language", return_value=None):
            self.assertEqual(self.detect({}), "en")

    def test_windows_lcid_detection_uses_kernel32(self) -> None:
        fake = FakeKernel32(0x0416)  # pt-BR
        with mock.patch.object(i18n.sys, "platform", "win32"), mock.patch.object(
            i18n, "_load_windows_kernel32", return_value=fake
        ), mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(i18n.detect_system_language(), "pt")

    def test_windows_unknown_lcid_falls_back_to_locale_name(self) -> None:
        fake = FakeLocaleNameKernel32("en-US")
        self.assertEqual(i18n._windows_language_from_kernel32(fake), "en")


class WindowsLanguageTests(unittest.TestCase):
    def test_portuguese_brazil_ui_language(self) -> None:
        self.assertEqual(i18n._windows_language_from_kernel32(FakeKernel32(0x0416)), "pt")

    def test_english_united_states_ui_language(self) -> None:
        self.assertEqual(i18n._windows_language_from_kernel32(FakeKernel32(0x0409)), "en")

    def test_unknown_language_returns_none(self) -> None:
        self.assertIsNone(i18n._windows_language_from_kernel32(FakeKernel32(0x040C)))

    def test_locale_name_is_normalized(self) -> None:
        fake = FakeLocaleNameKernel32("pt-BR")
        self.assertEqual(i18n._windows_language_from_kernel32(fake), "pt")

    def test_kernel32_without_helpers_returns_none(self) -> None:
        self.assertIsNone(i18n._windows_language_from_kernel32(object()))


class ResolveLanguageTests(unittest.TestCase):
    def test_explicit_value_wins(self) -> None:
        with mock.patch.dict(os.environ, {"COMPRESSVID_LANG": "pt"}, clear=True):
            self.assertEqual(i18n.resolve_language("en_US"), "en")

    def test_environment_variable_wins_over_detection(self) -> None:
        with mock.patch.dict(os.environ, {"COMPRESSVID_LANG": "en"}, clear=True), mock.patch.object(
            i18n, "detect_system_language", return_value="pt"
        ):
            self.assertEqual(i18n.resolve_language(), "en")

    def test_invalid_environment_variable_is_ignored(self) -> None:
        with mock.patch.dict(os.environ, {"COMPRESSVID_LANG": "de_DE"}, clear=True), mock.patch.object(
            i18n, "detect_system_language", return_value="pt"
        ):
            self.assertEqual(i18n.resolve_language(), "pt")

    def test_explicit_invalid_value_raises(self) -> None:
        with self.assertRaises(ValueError) as raised:
            i18n.resolve_language("de_DE")
        message = str(raised.exception)
        self.assertIn("de_DE", message)
        self.assertIn("'en'", message)
        self.assertIn("'pt'", message)

    def test_detection_is_used_when_nothing_is_configured(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            i18n, "detect_system_language", return_value="pt"
        ):
            self.assertEqual(i18n.resolve_language(), "pt")


class ActiveLanguageTests(unittest.TestCase):
    def tearDown(self) -> None:
        i18n.set_language("en")

    def test_set_and_get_round_trip(self) -> None:
        self.assertEqual(i18n.set_language("pt_BR"), "pt")
        self.assertEqual(i18n.get_language(), "pt")

    def test_set_rejects_unsupported_language(self) -> None:
        with self.assertRaises(ValueError):
            i18n.set_language("es")


class TranslateTests(unittest.TestCase):
    CATALOG = {
        "en": {"done": "Done in {seconds}s", "only_en": "English only"},
        "pt": {"done": "Feito em {seconds}s"},
    }

    def tearDown(self) -> None:
        i18n.set_language("en")

    def test_uses_active_language(self) -> None:
        i18n.set_language("pt")
        self.assertEqual(i18n.translate(self.CATALOG, "done", seconds=3), "Feito em 3s")

    def test_explicit_language_overrides_active(self) -> None:
        i18n.set_language("pt")
        self.assertEqual(i18n.translate(self.CATALOG, "done", lang="en", seconds=1), "Done in 1s")

    def test_falls_back_to_english_catalog(self) -> None:
        i18n.set_language("pt")
        self.assertEqual(i18n.translate(self.CATALOG, "only_en"), "English only")

    def test_returns_key_when_missing_everywhere(self) -> None:
        self.assertEqual(i18n.translate(self.CATALOG, "unknown_key"), "unknown_key")

    def test_formats_placeholders_only_when_arguments_are_given(self) -> None:
        self.assertEqual(i18n.translate(self.CATALOG, "only_en"), "English only")

    def test_explicit_invalid_language_raises(self) -> None:
        with self.assertRaises(ValueError):
            i18n.translate(self.CATALOG, "done", lang="xx")


if __name__ == "__main__":
    unittest.main()
