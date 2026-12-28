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

An explicit name from the requested context wins. Otherwise the first usable
value wins in this order: exact ``en``, ``en-*``, ``english``, then other
languages in input order. An explicit or bare display string has no language
tag (``language_used == ""`` and ``fallback_used is False``).

``parse_display_string(text)``
------------------------------
Normalises to NFC, trims, collapses internal whitespace, and extracts a
version and a display name. The result uses the same eight keys as above.

Version rules:

* a leading bracketed version: ``[V2.0]``, ``[v2.0]``, ``[V 2.0]``,
  ``[Version 2.0]``, ``[2.0]``, optionally followed by ``->``;
* a trailing bracketed version or a standalone ``V2.0`` / ``Version 2.0``;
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

import html
import re
import unicodedata
from collections.abc import Mapping
from itertools import islice

__all__ = ["parse_fragment", "parse_display_string", "metadata_display_name", "display_name"]

MAX_FRAGMENT = 65_536
MAX_METADATA = 200_000
MAX_NAME = 200
_MAX_ENTRIES = 256

# Whitespace collapse for display strings. Python's Unicode \s includes
# no-break space and the line/paragraph separators emitted by Windows tools.
_SPACE_RE = re.compile(r"\s+")

# Leading "[V2.0]", "[v1.2.3]", "[V 2.0]", "[Version 2.0]", "[2.0]". A bare
# bracketed number (no prefix) must contain a dot so "[2024]" is not a version.
_BRACKETED_VERSION = (
    r"\[\s*(?P<inner>(?:version|ver\.?|v)\s*\d+(?:\.\d+)*|\d+\.\d+(?:\.\d+)*)\s*\]"
)
_LEADING_VERSION_RE = re.compile(r"^" + _BRACKETED_VERSION + r"\s*(?:->\s*)?", re.IGNORECASE)
_TRAILING_BRACKET_RE = re.compile(_BRACKETED_VERSION + r"$", re.IGNORECASE)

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
_LOCALISATION_KEYS = {"localisation", "localization", "localisedstring", "localizedstring",
                      "cuserlocalisedstring", "cuserlocalizedstring", "languages"}
_BAD_SEPARATOR_RE = re.compile(r"-\s+>|->\s*>|--+>")
_XML_TOKEN_RE = re.compile(
    r"<!--.*?(?:-->|$)|<!\[CDATA\[.*?(?:\]\]>|$)|<\?.*?(?:\?>|$)|"
    r"<(?P<end>/)?(?P<tag>[A-Za-z_][\w.:-]*)(?=\s|/?>)(?:[^<>]*?)(?P<self>/)?>",
    re.DOTALL,
)


def _field_key(tag: str) -> str:
    return tag[:128].strip().replace("_", "").replace("-", "").casefold()


def _name_fields(context: str) -> tuple[str, ...]:
    return (context + "name", context + "displayname", "displayname", "name")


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
    text = "".join(c for c in text if c != "\ufeff" and (c.isprintable() or c.isspace()
                   or c in "\u200c\u200d"))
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

    text = text[:MAX_FRAGMENT]
    result["raw"] = text
    normalised = _normalise(html.unescape(text))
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

    trailing = _TRAILING_BRACKET_RE.search(rest) or _TRAILING_VERSION_RE.search(rest)
    if trailing:
        trailing_version, trailing_raw = _parse_version_token(trailing.group(1))
        if trailing_version:
            if not version:
                version, version_raw = trailing_version, trailing_raw
            rest = rest[:trailing.start()]

    rest = rest.strip()
    segments = []
    # '>' is only accepted as part of a chain arrow, not as raw/broken markup.
    if "<" not in rest and ">" not in rest.replace("->", "") and not _BAD_SEPARATOR_RE.search(rest):
        segments = _split_segments(rest)
        if not any(ch.isalnum() for piece in segments for ch in piece):
            segments = []
        joined = " -> ".join(segments)
        if len(joined) > MAX_NAME:
            segments = _split_segments(joined[:MAX_NAME].rstrip(" - >"))

    result["name"] = " -> ".join(segments)
    result["version"] = version
    result["version_raw"] = version_raw
    result["segments"] = segments
    return result


def _tag_key(tag: str) -> str:
    return unicodedata.normalize("NFC", tag[:128]).strip().replace("_", "-").casefold()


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


def _block_statements(text: str):
    """Split assignment lines and inline semicolons outside quoted values."""
    for raw_line in text.splitlines():
        line = _strip_comment(raw_line).strip()
        header = re.match(r"^cUserLocali[sz]edString\b", line, re.IGNORECASE)
        if header:
            yield "cUserLocalisedString"
            line = line[header.end():].lstrip().lstrip("{").lstrip()
        elif line.startswith("{"):
            line = line[1:].lstrip()
        quote = ""
        escaped = False
        start = 0
        for index, char in enumerate(line):
            if escaped:
                escaped = False
            elif quote:
                if char == "\\":
                    escaped = True
                elif char == quote:
                    quote = ""
            elif char in "\"'" and (index == start or line[index - 1] in " \t="):
                quote = char
            elif char in ";}":
                yield line[start:index].strip()
                start = index + 1
        yield line[start:].strip()


def _parse_block(text: str) -> tuple[bool, list[tuple[str, str]]]:
    """Parse a pasted cUserLocalisedString block.

    Returns ``(is_block, entries)``. ``is_block`` is true when the header was
    seen or at least one valid ``language = value`` line was parsed. Lines
    that do not match are ignored.
    """
    header_seen = False
    entries: list[tuple[str, str]] = []

    for line in _block_statements(text):
        if not line:
            continue
        if line == "cUserLocalisedString":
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
        if not _is_language_tag(tag) and _field_key(tag) not in (*_name_fields("route"), *_name_fields("scenario")):
            continue

        entries.append((tag, _unquote(match.group("val"))))
        if len(entries) >= _MAX_ENTRIES:
            break

    return (header_seen or bool(entries)), entries


def _entries_from_mapping(source: Mapping) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for key, value in islice(source.items(), _MAX_ENTRIES):
        if isinstance(key, str) and isinstance(value, str):
            entries.append((key[:128].strip(), value))
    return entries


def _entries_from_list(items) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for item in islice(items, _MAX_ENTRIES):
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
                entries.append((tag[:128].strip(), text))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            tag, text = item
            if isinstance(tag, str) and isinstance(text, str):
                entries.append((tag[:128].strip(), text))
    return entries


def _language_rank(tag: str) -> int:
    key = _tag_key(tag)
    if key == "en":
        return 0
    if key.startswith("en-") and len(key) > 3:
        return 1
    return 2 if key in _ENGLISH_NAME_TAGS else 3


def _resolve(entries: list[tuple[str, str]], context: str) -> dict:
    """Pick explicit names first, then the highest-priority usable language."""
    names = _name_fields(context)
    other_fields = set(_name_fields("route") + _name_fields("scenario")) - set(names)
    metadata = None
    precedence = {name: rank for rank, name in enumerate(names)}
    ordered = sorted(entries, key=lambda entry: precedence.get(_field_key(entry[0]), 4 + _language_rank(entry[0])))
    for tag, value in ordered:
        field = _field_key(tag)
        if field in other_fields or field in _LOCALISATION_KEYS:
            continue
        explicit = field in names
        parsed = parse_display_string(value)
        parsed["language_used"] = "" if explicit else tag
        parsed["fallback_used"] = not explicit and not _is_english_tag(tag)
        if parsed["name"]:
            return parsed
        if parsed["version"] and metadata is None:
            metadata = parsed
    return metadata if metadata is not None else _empty_result()


def _xml_result(text: str, context: str) -> dict:
    """Read designated name/language leaves, including truncated XML tails.

    No XML expansion or recovery of arbitrary nested text: an opening tag
    followed by character data is sufficient, even without its closing tag.
    """
    fields = _name_fields(context)
    property_tags = {"c" + context + "properties", context + "properties"}
    allowed_parents = property_tags | set(fields) | _LOCALISATION_KEYS
    foreign_fields = set(_name_fields("route") + _name_fields("scenario")) - set(fields)
    foreign_contexts = foreign_fields | ({"cscenarioproperties", "scenarioproperties"} if context == "route"
                                         else {"crouteproperties", "routeproperties"})
    entries: dict[str, list[tuple[str, str]]] = {}
    entry_count = 0
    stack: list[str] = []
    for match in _XML_TOKEN_RE.finditer(text):
        if not match.group("tag"):
            continue
        tag = match.group("tag").rsplit(":", 1)[-1]
        key = _field_key(tag)
        if match.group("end"):
            if key in stack:
                del stack[len(stack) - 1 - stack[::-1].index(key):]
            continue
        if match.group("self"):
            continue
        parent = stack[-1] if stack else ""
        in_context = not any(p in foreign_contexts for p in stack)
        named = in_context and key in fields and (not stack or parent in allowed_parents
                                                  or key != "name" and len(stack) == 1)
        language = in_context and (_is_language_tag(tag) or key == "other") and (
            not stack or parent in fields or parent in _LOCALISATION_KEYS and all(
                p in allowed_parents for p in stack[1:]
            )
        )
        if named or language:
            start = match.end()
            if text.startswith("<![CDATA[", start):
                start += len("<![CDATA[")
                end = text.find("]]>", start)
            else:
                end = text.find("<", start)
            value = text[start:end if end != -1 else None]
            if value.strip():
                group = key if named else next((p for p in reversed(stack) if p in fields), "")
                entries.setdefault(group, []).append((tag, value.strip()))
                entry_count += 1
                if entry_count >= _MAX_ENTRIES:
                    break
        if len(stack) >= 128:
            break
        stack.append(key)
    candidates = [
        _resolve(entries.get(key, []), context) for key in (*fields[:2], "name", "displayname", "")
    ]
    return next((result for result in candidates if result["name"]),
                next((result for result in candidates if result["version"]), _empty_result()))


def metadata_display_name(xml: str, *, context: str = "route") -> str:
    """Return only the bounded, human-facing name from route/scenario XML."""
    return _xml_result(xml[:MAX_METADATA], context)["name"]


def parse_fragment(source, *, context: str = "route") -> dict:
    """Parse a display string, language collection, pasted block, or XML."""
    if isinstance(source, (bytes, bytearray)):
        source = bytes(source[:MAX_FRAGMENT]).decode("utf-8-sig", errors="replace")

    if isinstance(source, str):
        source = source[:MAX_FRAGMENT]
        if not source.strip():
            return _empty_result()
        probe = source.lstrip("\ufeff \t\r\n")
        if probe.startswith(("&lt;", "&#60;", "&#x3c;", "&#x3C;")):
            probe = html.unescape(probe)
        if probe.startswith("<"):
            return _xml_result(probe, context)
        is_block, entries = _parse_block(source)
        if is_block:
            return _resolve(entries, context)
        return parse_display_string(source)

    if isinstance(source, Mapping):
        entries = _entries_from_mapping(source)
        # Flatten one explicitly designated localisation wrapper only; do
        # not recursively traverse arbitrary objects or incidental metadata.
        for key, value in islice(source.items(), _MAX_ENTRIES):
            if not isinstance(key, str) or _field_key(key) not in _LOCALISATION_KEYS:
                continue
            if isinstance(value, Mapping):
                entries.extend(_entries_from_mapping(value))
            elif isinstance(value, (list, tuple)):
                entries.extend(_entries_from_list(value))
            elif isinstance(value, str):
                candidate = parse_fragment(value, context=context)
                if candidate["name"]:
                    entries.append((candidate["language_used"] or "", candidate["raw"]))
            break
        return _resolve(entries, context)

    if isinstance(source, (list, tuple)):
        return _resolve(_entries_from_list(source), context)

    return _empty_result()


def display_name(source, *, context: str = "route") -> str:
    """Use the same display-name contract for imports and stored labels."""
    return parse_fragment(source, context=context)["name"]
