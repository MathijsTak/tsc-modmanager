"""S6-01: localisation fragment parsing for cUserLocalisedString data.

Covers the required example table, English fallback precedence, mappings and
record lists, pasted blocks, Unicode/NFC, malformed input, false-positive
version cases and idempotence. Fixtures are synthetic.
"""
from __future__ import annotations

import json
import unicodedata
import unittest
from pathlib import Path

from tscmod.localisation import parse_display_string, parse_fragment

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "localisation"
RESULT_KEYS = {
    "raw",
    "english",
    "language_used",
    "fallback_used",
    "name",
    "version",
    "version_raw",
    "segments",
}


def load_json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def load_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class DisplayStringExampleTests(unittest.TestCase):
    def test_required_example_table(self):
        cases = [
            ("[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht",
             "Apeldoorn -> Amersfoort -> Utrecht", "2.0"),
            ("'t Hart van Nederland V2.0", "'t Hart van Nederland", "2.0"),
            ("[v1.2.3] Foo", "Foo", "1.2.3"),
            ("Foo", "Foo", ""),
            ("V2.0", "", "2.0"),
            ("Village Line", "Village Line", ""),
        ]
        for text, name, version in cases:
            with self.subTest(text=text):
                result = parse_display_string(text)
                self.assertEqual(result["name"], name)
                self.assertEqual(result["version"], version)
                self.assertIsInstance(result["segments"], list)

    def test_required_example_segments_and_raw_version(self):
        result = parse_display_string(
            "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(
            result["segments"], ["Apeldoorn", "Amersfoort", "Utrecht"])
        self.assertEqual(result["version_raw"], "V2.0")

        result = parse_display_string("'t Hart van Nederland V2.0")
        self.assertEqual(result["segments"], ["'t Hart van Nederland"])
        self.assertEqual(result["version_raw"], "V2.0")

    def test_fixture_table(self):
        for case in load_json("display_cases.json"):
            with self.subTest(input=case["input"]):
                result = parse_display_string(case["input"])
                self.assertEqual(result["name"], case["name"])
                self.assertEqual(result["version"], case["version"])
                self.assertEqual(result["version_raw"], case["version_raw"])
                self.assertEqual(result["segments"], case["segments"])

    def test_result_has_all_keys(self):
        for result in (
            parse_display_string("Foo"),
            parse_display_string(""),
            parse_display_string(None),
            parse_fragment("Foo V1.0"),
            parse_fragment(None),
        ):
            with self.subTest(result=result):
                self.assertEqual(set(result), RESULT_KEYS)

    def test_version_token_variants(self):
        cases = {
            "[V2.0] Foo": ("2.0", "V2.0"),
            "[v2.0] Foo": ("2.0", "v2.0"),
            "[V 2.0] Foo": ("2.0", "V 2.0"),
            "[Version 2.0] Foo": ("2.0", "Version 2.0"),
            "[2.0] Foo": ("2.0", "2.0"),
            "[v1.2.3] Foo": ("1.2.3", "v1.2.3"),
            "[ v1.2.3 ] Foo": ("1.2.3", "v1.2.3"),
            "Foo V2.0": ("2.0", "V2.0"),
            "Foo v2.0": ("2.0", "v2.0"),
            "Foo Version 2.0": ("2.0", "Version 2.0"),
            "Foo ver 2.0": ("2.0", "ver 2.0"),
        }
        for text, (version, version_raw) in cases.items():
            with self.subTest(text=text):
                result = parse_display_string(text)
                self.assertEqual(result["version"], version)
                self.assertEqual(result["version_raw"], version_raw)
                self.assertEqual(result["name"], "Foo")

    def test_version_only_strings_have_empty_name(self):
        for text in ("V2.0", "Version 2.0", "[V2.0]", "[v1.2.3]", "[2.0]",
                     "[V2.0] ->", "  Version 2.0  "):
            with self.subTest(text=text):
                result = parse_display_string(text)
                self.assertEqual(result["name"], "")
                self.assertNotEqual(result["version"], "")
                self.assertEqual(result["segments"], [])

    def test_bracketed_bare_number_requires_a_dot(self):
        # A year in brackets is not a version; a dotted bracketed number is.
        self.assertEqual(parse_display_string("[2024] Route")["version"], "")
        self.assertEqual(parse_display_string("[2024] Route")["name"],
                         "[2024] Route")
        self.assertEqual(parse_display_string("[2.0] Route")["version"], "2.0")

    def test_false_positive_versions(self):
        texts = [
            "Village",
            "Village Line",
            "Route 2024",
            "Foo 2024",
            "2024",
            "REV2.0 Route",
            "HV2.0",
            "Upgrade V2Fuel",
            "Foo 2.0",
            "2.0",
            "[2024] Route",
            "Version",
            "V",
            "Route V2Alpha",
            "Foo V2.0 Beta",
            "[Route] Foo",
        ]
        for text in texts:
            with self.subTest(text=text):
                result = parse_display_string(text)
                self.assertEqual(result["version"], "")
                self.assertEqual(result["version_raw"], "")

    def test_separators_and_empty_segments(self):
        cases = {
            "[V2.0] -> -> ->": ("", []),
            "-> -> Foo -> ->": ("Foo", ["Foo"]),
            "A->B->C": ("A -> B -> C", ["A", "B", "C"]),
            "[V2.0] -> A->B": ("A -> B", ["A", "B"]),
            "  Foo  ->   Bar  ": ("Foo -> Bar", ["Foo", "Bar"]),
            "Foo -> -> Bar": ("Foo -> Bar", ["Foo", "Bar"]),
        }
        for text, (name, segments) in cases.items():
            with self.subTest(text=text):
                result = parse_display_string(text)
                self.assertEqual(result["name"], name)
                self.assertEqual(result["segments"], segments)

    def test_trailing_arrow_before_version_is_removed(self):
        result = parse_display_string("Foo -> -> V2.0")
        self.assertEqual(result["name"], "Foo")
        self.assertEqual(result["segments"], ["Foo"])
        self.assertEqual(result["version"], "2.0")

    def test_apostrophes_are_preserved(self):
        cases = {
            "'t Hart van Nederland V2.0": "'t Hart van Nederland",
            "'t Hart -> 's-Hertogenbosch V1.0": "'t Hart -> 's-Hertogenbosch",
            "Rock 'n' Roll V2.0": "Rock 'n' Roll",
            "D'Angelo's Route V1.2": "D'Angelo's Route",
        }
        for text, name in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_display_string(text)["name"], name)

    def test_unicode_is_nfc_and_whitespace_collapsed(self):
        result = parse_display_string("Cafe\u0301   Route\tV2.0")
        self.assertEqual(result["name"], "Caf\u00e9 Route")
        self.assertTrue(unicodedata.is_normalized("NFC", result["name"]))
        self.assertNotIn("\u0301", result["name"])
        self.assertEqual(result["version"], "2.0")

        result = parse_display_string("Nederland\u00a0Route V1.0")
        self.assertEqual(result["name"], "Nederland Route")

        result = parse_display_string("\ufeff[V2.0] Foo")
        self.assertEqual(result["name"], "Foo")
        self.assertEqual(result["version"], "2.0")

    def test_idempotence(self):
        for case in load_json("display_cases.json"):
            name = case["name"]
            with self.subTest(name=name):
                again = parse_display_string(name)
                self.assertEqual(again["name"], name)
                self.assertEqual(again["version"], "")
                self.assertEqual(again["version_raw"], "")
        for name in ("'t Hart van Nederland", "Foo", "Village Line",
                     "Apeldoorn -> Amersfoort -> Utrecht", ""):
            with self.subTest(name=name):
                self.assertEqual(parse_display_string(name)["name"], name)
                self.assertEqual(parse_display_string(name)["version"], "")

    def test_non_string_and_empty_display_input_never_raises(self):
        for value in (None, 42, 3.14, b"Foo V1.0", [], {}, object(), set(),
                      "", "   ", "\n\t ", "\ufeff"):
            with self.subTest(value=repr(value)):
                result = parse_display_string(value)
                self.assertEqual(result["name"], "")
                self.assertEqual(result["version"], "")
                self.assertEqual(result["version_raw"], "")
                self.assertEqual(result["segments"], [])


class FragmentFallbackTests(unittest.TestCase):
    def test_single_display_string(self):
        text = "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht"
        result = parse_fragment(text)
        self.assertEqual(result["raw"], text)
        self.assertEqual(result["english"], text)
        self.assertEqual(result["language_used"], "")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["name"],
                         "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(result["version"], "2.0")
        self.assertEqual(result["version_raw"], "V2.0")
        self.assertEqual(result["segments"],
                         ["Apeldoorn", "Amersfoort", "Utrecht"])

    def test_bare_display_string_is_normalised(self):
        result = parse_fragment("  't Hart   van Nederland V2.0 ")
        self.assertEqual(result["raw"], "  't Hart   van Nederland V2.0 ")
        self.assertEqual(result["english"], "'t Hart van Nederland V2.0")
        self.assertEqual(result["name"], "'t Hart van Nederland")
        self.assertEqual(result["version"], "2.0")
        self.assertEqual(result["language_used"], "")
        self.assertFalse(result["fallback_used"])

    def test_exact_en_beats_input_order(self):
        result = parse_fragment({
            "de": "Deutschland V1.0",
            "en": "Netherlands V2.0",
        })
        self.assertEqual(result["language_used"], "en")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["english"], "Netherlands V2.0")
        self.assertEqual(result["name"], "Netherlands")
        self.assertEqual(result["version"], "2.0")
        self.assertEqual(result["raw"], "Netherlands V2.0")

    def test_exact_en_beats_en_region(self):
        result = parse_fragment({
            "en-GB": "Britain V1.0",
            "en": "England V2.0",
        })
        self.assertEqual(result["language_used"], "en")
        self.assertEqual(result["english"], "England V2.0")

    def test_en_region_is_case_insensitive_and_first_in_order(self):
        result = parse_fragment({
            "de": "Deutschland V1.0",
            "EN-us": "United States V2.0",
            "en-gb": "United Kingdom V3.0",
        })
        self.assertEqual(result["language_used"], "EN-us")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["english"], "United States V2.0")
        self.assertEqual(result["name"], "United States")

    def test_english_tag(self):
        result = parse_fragment({
            "de": "Deutschland V1.0",
            "English": "England V2.0",
        })
        self.assertEqual(result["language_used"], "English")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["english"], "England V2.0")

    def test_en_region_beats_english_tag_even_if_english_is_first(self):
        result = parse_fragment({
            "english": "England V1.0",
            "en-GB": "Britain V2.0",
        })
        self.assertEqual(result["language_used"], "en-GB")
        self.assertEqual(result["english"], "Britain V2.0")

    def test_whitespace_only_values_are_ignored(self):
        result = parse_fragment({
            "en": "   ",
            "en-GB": "Britain V2.0",
        })
        self.assertEqual(result["language_used"], "en-GB")
        self.assertEqual(result["english"], "Britain V2.0")

        result = parse_fragment({"en": "\t\n\u00a0", "nl": "Nederland V3.0"})
        self.assertEqual(result["language_used"], "nl")
        self.assertTrue(result["fallback_used"])
        self.assertEqual(result["name"], "Nederland")
        self.assertEqual(result["version"], "3.0")

    def test_german_only_uses_fallback(self):
        result = parse_fragment({"de": "Deutschland V2.5"})
        self.assertEqual(result["language_used"], "de")
        self.assertTrue(result["fallback_used"])
        self.assertEqual(result["english"], "Deutschland V2.5")
        self.assertEqual(result["name"], "Deutschland")
        self.assertEqual(result["version"], "2.5")
        self.assertEqual(result["segments"], ["Deutschland"])

    def test_mixed_map_uses_english(self):
        result = parse_fragment({
            "fr": "Paris V1.0",
            "en": "London V2.0",
            "de": "Berlin V3.0",
        })
        self.assertEqual(result["language_used"], "en")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["name"], "London")
        self.assertEqual(result["version"], "2.0")

    def test_empty_language_and_unknown_tag_report_fallback(self):
        result = parse_fragment({"": "Foo V1.0"})
        self.assertEqual(result["language_used"], "")
        self.assertTrue(result["fallback_used"])
        self.assertEqual(result["name"], "Foo")

        result = parse_fragment({"xx": "Bar V2.0"})
        self.assertEqual(result["language_used"], "xx")
        self.assertTrue(result["fallback_used"])
        self.assertEqual(result["name"], "Bar")

    def test_malformed_mappings_do_not_raise(self):
        for source in (
            {},
            {"en": None},
            {"en": 5},
            {1: "one V1.0"},
            {"en": ["nested"]},
            {None: "none V1.0"},
        ):
            with self.subTest(source=source):
                result = parse_fragment(source)
                self.assertEqual(result["name"], "")
                self.assertEqual(result["version"], "")
                self.assertEqual(result["segments"], [])


class FragmentRecordListTests(unittest.TestCase):
    def test_fixture_records_prefer_en_region_over_whitespace_en(self):
        result = parse_fragment(load_json("records_mixed.json"))
        self.assertEqual(result["language_used"], "en-GB")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["english"], "United Kingdom V2.0")
        self.assertEqual(result["name"], "United Kingdom")
        self.assertEqual(result["version"], "2.0")

    def test_list_records_prefer_exact_en(self):
        result = parse_fragment([
            {"language": "de", "text": "Berlin V2.0"},
            {"language": "en", "text": "London V3.0"},
        ])
        self.assertEqual(result["language_used"], "en")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["name"], "London")
        self.assertEqual(result["version"], "3.0")

    def test_list_aliases_and_pairs_are_tolerated(self):
        result = parse_fragment([
            {"lang": "de", "value": "Berlin V1.0"},
            {"locale": "en-GB", "display": "Britain V2.0"},
        ])
        self.assertEqual(result["language_used"], "en-GB")
        self.assertEqual(result["name"], "Britain")

        result = parse_fragment([("de", "Berlin V1.0"), ("en", "London V2.0")])
        self.assertEqual(result["language_used"], "en")
        self.assertEqual(result["name"], "London")

    def test_malformed_records_are_ignored(self):
        result = parse_fragment([
            None,
            7,
            {},
            {"language": "en"},
            {"text": "orphan V1.0"},
            {"language": 3, "text": "wrong type"},
            {"language": "en", "text": 5},
            "plain string",
            ["en"],
        ])
        self.assertEqual(result["name"], "")
        self.assertEqual(result["version"], "")
        self.assertEqual(result["segments"], [])


class FragmentBlockTests(unittest.TestCase):
    def test_block_fixture_en_nl(self):
        result = parse_fragment(load_text("block_en_nl.txt"))
        self.assertEqual(result["language_used"], "en")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["english"],
                         "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(result["name"],
                         "Apeldoorn -> Amersfoort -> Utrecht")
        self.assertEqual(result["version"], "2.0")
        self.assertEqual(result["raw"],
                         "[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht")

    def test_block_fixture_german_only(self):
        result = parse_fragment(load_text("block_german_only.txt"))
        self.assertEqual(result["language_used"], "de")
        self.assertTrue(result["fallback_used"])
        self.assertEqual(result["english"], "Deutschland V2.5")
        self.assertEqual(result["name"], "Deutschland")
        self.assertEqual(result["version"], "2.5")

    def test_block_with_comments_escapes_and_malformed_lines(self):
        result = parse_fragment(load_text("block_malformed.txt"))
        self.assertEqual(result["language_used"], "en")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["english"], 'Say "Hello" -> World V1.5')
        self.assertEqual(result["name"], 'Say "Hello" -> World')
        self.assertEqual(result["version"], "1.5")
        self.assertEqual(result["segments"], ['Say "Hello"', "World"])

    def test_block_single_line_without_header(self):
        result = parse_fragment('en = "Apeldoorn V1.0"')
        self.assertEqual(result["language_used"], "en")
        self.assertEqual(result["name"], "Apeldoorn")
        self.assertEqual(result["version"], "1.0")

    def test_block_unquoted_value_and_quoted_tag(self):
        result = parse_fragment('cUserLocalisedString\n{\n"en" = Apeldoorn V2.0\n}')
        self.assertEqual(result["language_used"], "en")
        self.assertEqual(result["name"], "Apeldoorn")
        self.assertEqual(result["version"], "2.0")

    def test_block_hash_inside_quotes_is_kept(self):
        result = parse_fragment('en = "Route #1 V1.0" # trailing comment')
        self.assertEqual(result["name"], "Route #1")
        self.assertEqual(result["version"], "1.0")

    def test_block_slashes_inside_quotes_are_kept(self):
        result = parse_fragment('en = "http://example.test/route V1.0" // note')
        self.assertEqual(result["name"], "http://example.test/route")
        self.assertEqual(result["version"], "1.0")

    def test_block_unicode_value(self):
        result = parse_fragment('en = "Cafe\u0301 -> Nederland V1.0"')
        self.assertEqual(result["name"], "Caf\u00e9 -> Nederland")
        self.assertTrue(unicodedata.is_normalized("NFC", result["name"]))
        self.assertEqual(result["version"], "1.0")

    def test_block_with_header_but_no_entries_is_empty(self):
        for text in (
            "cUserLocalisedString",
            "cUserLocalisedString\n{\n}",
            "cUserLocalisedString\n// only a comment\n# and another\n",
            "cUserLocalisedString\n{\n    this is not an assignment\n}",
        ):
            with self.subTest(text=text):
                result = parse_fragment(text)
                self.assertEqual(result["name"], "")
                self.assertEqual(result["version"], "")
                self.assertEqual(result["segments"], [])

    def test_block_with_malformed_values_does_not_raise(self):
        for text in (
            'en = ""',
            "en =",
            'en = "unterminated',
            "en = \"\"\"\"",
            "en = 12.0",
            "en = V2.0",
        ):
            with self.subTest(text=text):
                result = parse_fragment(text)
                self.assertIsInstance(result["name"], str)
                self.assertIsInstance(result["version"], str)
                self.assertIsInstance(result["segments"], list)


class FragmentRobustnessTests(unittest.TestCase):
    def test_none_and_non_collection_inputs(self):
        for source in (None, 0, 3.14, object(), set(), frozenset()):
            with self.subTest(source=repr(source)):
                result = parse_fragment(source)
                self.assertEqual(result["name"], "")
                self.assertEqual(result["version"], "")
                self.assertEqual(result["english"], "")
                self.assertEqual(result["raw"], "")
                self.assertEqual(result["language_used"], "")
                self.assertFalse(result["fallback_used"])
                self.assertEqual(result["segments"], [])

    def test_empty_strings_and_whitespace(self):
        for source in ("", "   ", "\n\t ", "\ufeff", "\u00a0"):
            with self.subTest(source=repr(source)):
                result = parse_fragment(source)
                self.assertEqual(result["name"], "")
                self.assertEqual(result["version"], "")
                self.assertEqual(result["segments"], [])

    def test_bytes_are_decoded(self):
        result = parse_fragment(b"\xef\xbb\xbf[V2.0] Foo")
        self.assertEqual(result["name"], "Foo")
        self.assertEqual(result["version"], "2.0")

        result = parse_fragment(b"\xff\xfe\x00broken")
        self.assertIsInstance(result["name"], str)
        self.assertIsInstance(result["segments"], list)

    def test_empty_results_do_not_share_mutable_state(self):
        first = parse_fragment(None)
        first["segments"].append("mutated")
        second = parse_fragment(None)
        self.assertEqual(second["segments"], [])

    def test_never_raises_over_mixed_garbage(self):
        sources = [
            None,
            42,
            b"\x00\xff",
            [],
            {},
            [None, {}, [], ("en",), {"language": "en"}],
            {"en": None, "nl": object()},
            "cUserLocalisedString\n{\n\"unclosed = value\n}",
            "[[[[",
            "-> -> -> ->",
            "[V2.0] -> ",
            "'t Hart van Nederland V2.0",
        ]
        for source in sources:
            with self.subTest(source=repr(source)[:60]):
                result = parse_fragment(source)
                self.assertEqual(set(result), RESULT_KEYS)
                self.assertIsInstance(result["segments"], list)


if __name__ == "__main__":
    unittest.main()
