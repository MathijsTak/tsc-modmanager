"""Localisation parsing for Train Simulator ``cUserLocalisedString`` fragments.

Pure, stdlib-only helpers; no I/O, no database access, no third-party
dependencies. Both public functions accept arbitrary input and never raise.

``parse_fragment(source)``
--------------------------
Accepts any of:

* a single display string, e.g. ``"[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht"``;
* a mapping of language tag to text, e.g. ``{"en": "Apeldoorn V2.0"}``;
* a list of ``{language, text}`` records (aliases such as ``lang``/``value``
  are tolerated);
* a pasted ``cUserLocalisedString``-style block::

      cUserLocalisedString
      {
          # English first
          en = "Apeldoorn -> Amersfoort -> Utrecht"
          nl = "Apeldoorn -> Amersfoort -> Utrecht"
      }

  The header and braces are optional; ``#`` and ``//`` comments and quoted
  values are understood. Malformed lines are ignored.

It returns a flat dict::

    {
        "raw": ...,             # chosen localisation text exactly as supplied
        "english": ...,         # chosen text after NFC and whitespace cleanup
        "language_used": ...,   # chosen language tag as written ("" if none)
        "fallback_used": ...,   # True when the chosen tag is not English
        "name": ...,
        "version": ...,
        "version_raw": ...,
        "segments": [...],
    }

English fallback precedence is: exact ``en`` tag, then ``en-*`` (all
case-insensitive, first in input order), then ``english``; then the first
non-empty language in input order; then ``""``. Whitespace-only values are
ignored. A bare display string has no language tag (``language_used == ""``
and ``fallback_used is False``).

``parse_display_string(text)``
------------------------------
Normalises to NFC, trims, collapses internal whitespace, and extracts a
version and a display name. The result uses the same eight keys as above.

Version rules:

* a leading bracketed version: ``[V2.0]``, ``[v2.0]``, ``[V 2.0]``,
  ``[Version 2.0]``, ``[2.0]``, optionally followed by ``->``;
* otherwise a trailing standalone ``V2.0`` / ``v2.0`` / ``Version 2.0``;
* ``version`` is the numeric part (``2.0``); ``version_raw`` preserves the
  written token without brackets (``V2.0``, ``v1.2.3``, ``Version 2.0``);
* ``Village``, ``V2`` inside a word, a year such as ``2024`` and a bare
  ``2.0`` without brackets are not versions.

The name is the remaining text with leading/trailing ``->`` removed. Chains
are split on ``->``, empty pieces dropped, and the non-empty segments joined
with ``" -> "``; the pieces are returned in ``segments``. Apostrophes are
preserved and parsing an already-clean name does not invent a version.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping

__all__ = ["parse_fragment", "parse_display_string"]

# Whitespace collapse for display strings. Python's Unicode \s includes
# no-break space and the line/paragraph separators emitted by Windows tools.
_SPACE_RE = re.compile(r"\s+")

# Leading "[V2.0]", "[v1.2.3]", "[V 2.0]", "[Version 2.0]", "[2.0]". A bare
# bracketed number (no prefix) must contain a dot so "[2024]" is not a version.
_LEADING_VERSION_RE = re.compile(
    r"^\[\s*(?P<inner>"
    r"(?:version|ver\.?|v)\s*\d+(?:\.\d+)*"
    r"|"
    r"\d+\.\d+(?:\.\d+)*"
    r")\s*\]\s*(?:->\s*)?",
    re.IGNORECASE,
)

# The same token shape used for version parsing after a bracketed or trailing
# token has been located.
_VERSION_TOKEN_RE = re.compile(
    r"^(?:(?P<prefix>version|ver\.?|v)\s*)?(?P<num>\d+(?:\.\d+)*)$",
    re.IGNORECASE,
)

# Trailing standalone "V2.0", "v2.0", "Version 2.0". The prefix must be at the
# start of the string or after whitespace, so "V2" inside a word is not a
# version and a bare number ("2.0", "2024") is never matched.
_TRAILING_VERSION_RE = re.compile(
    r"(?:^|\s)(?P<token>(?:version|ver\.?|v)\s*\d+(?:\.\d+)*)\s*$",
    re.IGNORECASE,
)

# One "tag = value" line of a pasted localisation block. The tag may be
# quoted ("en" = "..."); values may be quoted or unquoted.
_ASSIGN_RE = re.compile(
    r"^(?:\"(?P<dq>[^\"]+)\"|'(?P<sq>[^']+)'|(?P<tag>[A-Za-z][A-Za-z0-9_-]{0,31}))"
    r"\s*=\s*(?P<val>.*)$"
)

_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    '"': '"',
    "'": "'",
    "\\": "\\",
}

# Common ISO 639 codes and spelled-out language names. Any two-letter tag is
# accepted; three-letter codes and names must be in this set so that a plain
# display string containing "=" is not mistaken for a localisation block.
_KNOWN_LANGUAGE_TAGS = {
    "en", "eng", "english", "nl", "nld", "dut", "dutch",
    "de", "deu", "ger", "german", "fr", "fra", "fre", "french",
    "es", "spa", "spanish", "it", "ita", "italian", "pt", "por", "portuguese",
    "pl", "pol", "polish", "ru", "rus", "russian", "cs", "ces", "cze", "czech",
    "sk", "slk", "slo", "slovak", "sv", "swe", "swedish", "no", "nor", "norwegian",
    "nb", "nn", "da", "dan", "danish", "fi", "fin", "finnish", "tr", "tur", "turkish",
    "uk", "ukr", "ukrainian", "hu", "hun", "hungarian", "ro", "ron", "rum", "romanian",
    "bg", "bul", "bulgarian", "el", "ell", "greek", "he", "heb", "hebrew",
    "ar", "ara", "arabic", "hi", "hin", "hindi", "ja", "jpn", "japanese",
    "ko", "kor", "korean", "zh", "zho", "chi", "chinese", "id", "ind", "indonesian",
    "vi", "vie", "vietnamese", "th", "tha", "thai", "ca", "cat", "catalan",
    "hr", "hrv", "croatian", "sl", "slv", "slovenian", "et", "est", "estonian",
    "lv", "lav", "latvian", "lt", "lit", "lithuanian", "is", "isl", "icelandic",
    "ga", "gle", "irish", "cy", "cym", "welsh", "sr", "srp", "serbian",
    "fa", "fas", "persian", "farsi", "ms", "msa", "malay", "tl", "fil", "filipino",
}

_ENGLISH_NAME_TAGS = {"english"}


def _empty_result() -> dict:
    return {
        "raw": "",
        "english": "",
        "language_used": "",
        "fallback_used": False,
        "name": "",
        "version": "",
        "version_raw": "",
        "segments": [],
    }


def _normalise(value: str) -> str:
    """NFC-normalise, remove BOMs, trim and collapse internal whitespace."""
    text = unicodedata.normalize("NFC", value)
    text = text.replace("\ufeff", "")
    text = _SPACE_RE.sub(" ", text)
    return text.strip()


def _parse_version_token(token: str) -> tuple[str, str]:
    """Return (version, version_raw) for a version token, or ("", "")."""
    cleaned = unicodedata.normalize("NFC", token).strip()
    match = _VERSION_TOKEN_RE.match(cleaned)
    if not match:
        return "", ""
    return match.group("num"), cleaned


def _split_segments(text: str) -> list[str]:
    """Split on ``->``, drop empty pieces and return trimmed segments."""
    segments = []
    for piece in text.split("->"):
        piece = piece.strip()
        if piece:
            segments.append(piece)
    return segments


def parse_display_string(text) -> dict:
    """Parse a display string into name, version and ``->`` segments.

    See the module docstring for the version and separator rules. Non-string
    input returns an empty result rather than raising.
    """
    result = _empty_result()
    if not isinstance(text, str):
        return result

    result["raw"] = text
    normalised = _normalise(text)
    if not normalised:
        return result

    result["english"] = normalised
    rest = normalised
    version = ""
    version_raw = ""

    leading = _LEADING_VERSION_RE.match(rest)
    if leading:
        version, version_raw = _parse_version_token(leading.group("inner"))
        if version:
            rest = rest[leading.end():]

    if not version:
        trailing = _TRAILING_VERSION_RE.search(rest)
        if trailing:
            version, version_raw = _parse_version_token(trailing.group("token"))
            if version:
                rest = rest[:trailing.start()]

    rest = rest.strip()
    segments = _split_segments(rest)

    result["name"] = " -> ".join(segments)
    result["version"] = version
    result["version_raw"] = version_raw
    result["segments"] = segments
    return result


def _tag_key(tag: str) -> str:
    return unicodedata.normalize("NFC", tag).strip().replace("_", "-").casefold()


def _is_english_tag(tag: str) -> bool:
    key = _tag_key(tag)
    return key == "en" or key.startswith("en-") or key in _ENGLISH_NAME_TAGS


def _is_language_tag(tag: str) -> bool:
    key = _tag_key(tag)
    if not key:
        return False
    if key in _KNOWN_LANGUAGE_TAGS:
        return True
    if re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]{2,8})*", key):
        return True
    return False


def _strip_comment(line: str) -> str:
    """Remove a ``#`` or ``//`` comment that is outside quotes."""
    quote = None
    escaped = False
    index = 0
    while index < len(line):
        char = line[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif quote is not None:
            if char == quote:
                quote = None
        elif char in ('"', "'"):
            quote = char
        elif char == "#":
            return line[:index]
        elif char == "/" and index + 1 < len(line) and line[index + 1] == "/":
            return line[:index]
        index += 1
    return line


def _unquote(value: str) -> str:
    """Return the value of one block assignment, unescaping quoted text.

    Tolerates a missing closing quote and trailing commas/semicolons so a
    slightly malformed paste still yields a usable value.
    """
    value = value.strip()
    if not value:
        return ""
    if value[0] in ('"', "'"):
        quote = value[0]
        chars = []
        escaped = False
        index = 1
        while index < len(value):
            char = value[index]
            if escaped:
                chars.append(_ESCAPES.get(char, char))
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                break
            else:
                chars.append(char)
            index += 1
        if escaped:
            chars.append("\\")
        return "".join(chars)
    return value.rstrip(",;").strip()


def _parse_block(text: str) -> tuple[bool, list[tuple[str, str]]]:
    """Parse a pasted cUserLocalisedString block.

    Returns ``(is_block, entries)``. ``is_block`` is true when the header was
    seen or at least one valid ``language = value`` line was parsed. Lines
    that do not match are ignored.
    """
    header_seen = False
    entries: list[tuple[str, str]] = []

    for raw_line in text.splitlines():
        line = _strip_comment(raw_line).strip()
        if not line:
            continue
        if "cuserlocalisedstring" in line.casefold():
            header_seen = True
            continue
        # Brace/punctuation-only lines (opening, closing, "}," etc.).
        if not line.strip("{};,"):
            continue

        match = _ASSIGN_RE.match(line)
        if not match:
            continue

        tag = next(
            (group for group in (match.group("dq"), match.group("sq"), match.group("tag")) if group),
            "",
        )
        tag = tag.strip()
        if not _is_language_tag(tag):
            continue

        entries.append((tag, _unquote(match.group("val"))))

    return (header_seen or bool(entries)), entries


def _entries_from_mapping(source: Mapping) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for key, value in source.items():
        if isinstance(key, str) and isinstance(value, str):
            entries.append((key.strip(), value))
    return entries


def _entries_from_list(items) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for item in items:
        if isinstance(item, Mapping):
            tag = None
            for key in ("language", "lang", "locale", "tag", "code", "culture",
                        "languageCode", "language_code"):
                candidate = item.get(key)
                if isinstance(candidate, str):
                    tag = candidate
                    break
            text = None
            for key in ("text", "value", "string", "display", "display_name",
                        "displayName", "name"):
                candidate = item.get(key)
                if isinstance(candidate, str):
                    text = candidate
                    break
            if tag is not None and isinstance(text, str):
                entries.append((tag.strip(), text))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            tag, text = item
            if isinstance(tag, str) and isinstance(text, str):
                entries.append((tag.strip(), text))
    return entries


def _resolve(entries: list[tuple[str, str]]) -> dict:
    """Apply the English fallback precedence and parse the chosen text."""
    result = _empty_result()
    usable = []
    for tag, value in entries:
        if not isinstance(tag, str) or not isinstance(value, str):
            continue
        if not _normalise(value):
            continue
        usable.append((tag.strip(), value))

    if not usable:
        return result

    chosen = None
    for tag, value in usable:
        if _tag_key(tag) == "en":
            chosen = (tag, value)
            break
    if chosen is None:
        for tag, value in usable:
            key = _tag_key(tag)
            if key.startswith("en-") and len(key) > 3:
                chosen = (tag, value)
                break
    if chosen is None:
        for tag, value in usable:
            if _tag_key(tag) in _ENGLISH_NAME_TAGS:
                chosen = (tag, value)
                break
    if chosen is None:
        chosen = usable[0]

    tag, raw_value = chosen
    parsed = parse_display_string(_normalise(raw_value))
    result["raw"] = raw_value
    result["english"] = parsed["english"]
    result["language_used"] = tag
    result["fallback_used"] = not _is_english_tag(tag)
    result["name"] = parsed["name"]
    result["version"] = parsed["version"]
    result["version_raw"] = parsed["version_raw"]
    result["segments"] = parsed["segments"]
    return result


def parse_fragment(source) -> dict:
    """Parse a localisation fragment; see the module docstring.

    Accepts a display string, a ``{language: text}`` mapping, a list of
    ``{language, text}`` records, or a pasted ``cUserLocalisedString`` block.
    Any other input, including ``None`` and malformed text, yields an empty
    result instead of raising.
    """
    if source is None:
        return _empty_result()

    if isinstance(source, (bytes, bytearray)):
        try:
            source = bytes(source).decode("utf-8-sig", errors="replace")
        except Exception:
            return _empty_result()

    if isinstance(source, str):
        if not _normalise(source):
            return _empty_result()
        is_block, entries = _parse_block(source)
        if is_block:
            return _resolve(entries)
        return parse_display_string(source)

    if isinstance(source, Mapping):
        return _resolve(_entries_from_mapping(source))

    if isinstance(source, (list, tuple)):
        return _resolve(_entries_from_list(source))

    return _empty_result()
