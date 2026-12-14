"""Text post-processing between the Whisper server and the paste.

Everything here is pure string work with no I/O, so it can be unit-tested
without a microphone, a server or Windows.

Stages, in order (each one is optional):

    1. hallucination filter  — drop the subtitle credits Whisper invents on
                               silence ("Untertitel der Amara.org-Community")
    2. snippets              — "Textbaustein Normalbefund" → stored text
    3. spoken commands       — "neuer Absatz", "Punkt", "Klammer auf" …
    4. replacements          — user / profession vocabulary ("Paragraph 5" → "§ 5")
    5. tidy                  — spacing around punctuation, capitals after a
                               sentence end, optional trailing space

Use `Pipeline.from_config(cfg, vocabulary)` and call `.process(text)`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional


# ───────────────────────── 1. hallucination filter ──────────────────────────

# Whisper was trained on subtitled video, so on silence or noise it tends to
# emit subtitle credits and sign-offs. These phrases are specific enough that
# nobody dictates them on purpose; they are removed wherever they end a text.
_HALLUCINATIONS = [
    r"untertitel(?:ung)?\s+(?:der|von|des|im auftrag des)\s+[^.!?\n]{0,60}?(?:amara\.org|zdf|ard|wdr|swr|ndr|br|funk)[^.!?\n]{0,30}",
    r"untertitel\s+der\s+amara\.org-community",
    r"untertitelung\.?\s*br\s*\d{4}",
    r"copyright\s+(?:wdr|swr|ndr|zdf|ard)\s*\d{4}",
    r"vielen\s+dank\s+f(?:ü|ue)rs\s+zuschauen",
    r"danke\s+f(?:ü|ue)rs\s+zuschauen",
    r"thanks?\s+(?:you\s+)?for\s+watching",
    r"thank\s+you\s+for\s+watching",
    r"please\s+subscribe(?:\s+to\s+(?:my|the|our)\s+channel)?",
    r"subtitles\s+by\s+the\s+amara\.org\s+community",
]
_HALLUCINATION_RE = re.compile(
    r"(?:^|(?<=[\s.!?]))(?:" + "|".join(_HALLUCINATIONS) + r")\s*[.!?…]*\s*$",
    re.IGNORECASE,
)


def strip_hallucinations(text: str) -> str:
    """Remove known Whisper silence artefacts from the end of `text`."""
    previous = None
    while text and text != previous:
        previous = text
        text = _HALLUCINATION_RE.sub("", text).rstrip()
    return text


# ───────────────────────── 3. spoken commands ───────────────────────────────

# Private-use code points mark where a command was spoken. They cannot occur
# in Whisper output, so they survive the later stages untouched until `_render`.
_MARK = ""
_END = ""

# kind: how the symbol attaches to its neighbours.
#   close  — glued to the word before, space after           (. , : ; ? ! ) “)
#   open   — space before, glued to the word after           ( „)
#   join   — glued on both sides                             (/ -)
#   dash   — space on both sides                             (–)
#   line   — line break, paragraph — replace surrounding space
_STRUCTURE = {
    "de": [
        (r"neuer\s+absatz|n(?:ä|ae)chster\s+absatz", "para", "\n\n"),
        (r"neue\s+zeile|n(?:ä|ae)chste\s+zeile|zeilenumbruch", "line", "\n"),
    ],
    "en": [
        (r"new\s+paragraph|next\s+paragraph", "para", "\n\n"),
        (r"new\s+line|next\s+line|line\s+break", "line", "\n"),
    ],
}
_PUNCTUATION = {
    "de": [
        (r"doppelpunkt", "close", ":"),
        (r"strichpunkt|semikolon", "close", ";"),
        (r"fragezeichen", "close", "?"),
        (r"ausrufezeichen", "close", "!"),
        (r"klammer\s+auf", "open", "("),
        (r"klammer\s+zu", "close", ")"),
        (r"anf(?:ü|ue)hrungszeichen\s+(?:auf|unten|anfang)", "open", "„"),
        (r"anf(?:ü|ue)hrungszeichen\s+(?:zu|oben|ende)", "close", "“"),
        (r"schr(?:ä|ae)gstrich", "join", "/"),
        (r"bindestrich", "join", "-"),
        (r"gedankenstrich", "dash", "–"),
        (r"punkt", "close", "."),
        (r"komma", "close", ","),
    ],
    "en": [
        (r"full\s+stop|period", "close", "."),
        (r"comma", "close", ","),
        (r"semicolon", "close", ";"),
        (r"colon", "close", ":"),
        (r"question\s+mark", "close", "?"),
        (r"exclamation\s+(?:mark|point)", "close", "!"),
        (r"open\s+(?:parenthesis|bracket)", "open", "("),
        (r"close\s+(?:parenthesis|bracket)", "close", ")"),
        (r"open\s+quotes?", "open", "“"),
        (r"close\s+quotes?", "close", "”"),
        (r"forward\s+slash|slash", "join", "/"),
        (r"hyphen", "join", "-"),
        (r"dash", "dash", "–"),
    ],
}

COMMAND_LEVELS = ("off", "structure", "full")

_DECIMAL_DE = re.compile(r"(\d)[ \t]*,?[ \t]*komma[ \t]*,?[ \t]*(\d)", re.IGNORECASE)
_DECIMAL_EN = re.compile(r"(\d)[ \t]+point[ \t]+(\d)", re.IGNORECASE)


def _command_table(level: str, languages: Iterable[str]) -> list[tuple[str, str, str]]:
    table: list[tuple[str, str, str]] = []
    for lang in languages:
        table += _STRUCTURE.get(lang, [])
        if level == "full":
            table += _PUNCTUATION.get(lang, [])
    return table


def _mark_commands(text: str, level: str, languages: Iterable[str]) -> str:
    """Replace each spoken command with `MARK kind|symbol END`.

    Whisper punctuates on its own, so a spoken "Punkt" can arrive as
    "stabil Punkt Befund", "stabil, Punkt. Befund" or "stabil. Punkt." — the
    punctuation Whisper glued to the command word is swallowed here, because
    the command itself says what belongs at that place.
    """
    table = _command_table(level, languages)
    if not table:
        return text
    if level == "full":
        # Decimal numbers: "3 Komma 5" is a number, not a clause.
        if "de" in languages:
            text = _DECIMAL_DE.sub(r"\1,\2", text)
        if "en" in languages:
            text = _DECIMAL_EN.sub(r"\1.\2", text)
    by_phrase = {}
    alternatives = []
    for idx, (phrase, kind, symbol) in enumerate(table):
        name = f"c{idx}"
        by_phrase[name] = (kind, symbol)
        alternatives.append(f"(?P<{name}>{phrase})")
    pattern = re.compile(
        r"(?P<lead>[ \t]*[,.;:!?]?[ \t]*)(?<!\w)(?:" + "|".join(alternatives) + r")(?!\w)"
        r"(?P<trail>[ \t]*[,.;:!?]?)",
        re.IGNORECASE,
    )

    def repl(match: re.Match) -> str:
        name = next(n for n in by_phrase if match.group(n) is not None)
        kind, symbol = by_phrase[name]
        lead = match.group("lead")
        lead_punct = lead.strip()
        keep = ""
        if kind in ("para", "line"):
            # A sentence end before the break is the speaker's; a comma is
            # Whisper guessing that the command was a sub-clause.
            if lead_punct and lead_punct != ",":
                keep = lead_punct
        elif kind in ("open", "dash", "join"):
            if lead_punct and lead_punct != ",":
                keep = lead_punct
        # kind == "close": the spoken mark replaces whatever Whisper put there.
        return f"{keep}{_MARK}{kind}|{symbol}{_END}"

    return pattern.sub(repl, text)


_TOKEN_RE = re.compile(_MARK + r"(\w+)\|([^" + _END + r"]*)" + _END)


def _render(text: str) -> str:
    """Turn command markers into symbols with the right spacing."""
    out: list[str] = []
    pos = 0
    glue_next = False      # next text chunk attaches without a space
    cap_next = False       # a spoken sentence end or break came before
    for match in _TOKEN_RE.finditer(text):
        chunk = text[pos:match.start()]
        pos = match.end()
        kind, symbol = match.group(1), match.group(2)
        chunk = chunk.strip(" \t")
        if chunk:
            if out and not glue_next and not out[-1].endswith(("\n", " ")):
                out.append(" ")
            out.append(_capitalize(chunk) if cap_next else chunk)
            cap_next = False
        glue_next = False
        if kind in ("para", "line"):
            # Collapse "line" directly after "para" etc. into the larger break.
            while out and out[-1] in (" ",):
                out.pop()
            if out and out[-1].endswith("\n"):
                if symbol == "\n\n" and not out[-1].endswith("\n\n"):
                    out[-1] = out[-1].rstrip("\n") + "\n\n"
            else:
                out.append(symbol)
            glue_next = True
            cap_next = True
        elif kind == "close":
            if out and out[-1] == " ":
                out.pop()
            # Same mark twice in a row ("stabil. Punkt") → once.
            if not (out and out[-1].endswith(symbol)):
                out.append(symbol)
            if symbol in ".?!":
                cap_next = True
        elif kind == "open":
            if out and not out[-1].endswith(("\n", " ", "(", "„", "“")):
                out.append(" ")
            out.append(symbol)
            glue_next = True
        elif kind == "join":
            if out and out[-1] == " ":
                out.pop()
            out.append(symbol)
            glue_next = True
        elif kind == "dash":
            if out and not out[-1].endswith(("\n", " ")):
                out.append(" ")
            out.append(symbol)
    tail = text[pos:].strip(" \t")
    if tail:
        if out and not glue_next and not out[-1].endswith(("\n", " ")):
            out.append(" ")
        out.append(_capitalize(tail) if cap_next else tail)
    return "".join(out)


def apply_spoken_commands(
    text: str, level: str = "structure", languages: Iterable[str] = ("de", "en"),
) -> str:
    """Apply dictation commands. `level` is "off", "structure" or "full".

    "structure" only understands line and paragraph breaks, which are hardly
    ever meant literally. "full" adds punctuation words; like every dictation
    system this cannot tell "Punkt" the command from "Punkt" the noun.
    """
    if level not in ("structure", "full") or not text:
        return text
    marked = _mark_commands(text, level, tuple(languages))
    if _MARK not in marked:
        return marked
    return _render(marked)


# ───────────────────────── 2. snippets ──────────────────────────────────────


def expand_snippets(
    text: str, snippets: dict[str, str], triggers: Iterable[str] = ("Textbaustein", "snippet"),
) -> str:
    """Replace "<trigger> <name>" with the stored snippet text.

    Names are matched case-insensitively and may contain spaces. Longer names
    win, so "Normalbefund Lunge" is tried before "Normalbefund".
    """
    if not snippets or not text:
        return text
    names = sorted(snippets, key=len, reverse=True)
    lookup = {_fold(n): snippets[n] for n in names}
    trigger_re = "|".join(re.escape(t) for t in triggers if t)
    if not trigger_re:
        return text
    name_re = "|".join(_flex(n) for n in names)
    pattern = re.compile(
        rf"(?<!\w)(?:{trigger_re})[ \t]*[,:]?[ \t]+(?P<name>{name_re})(?!\w)(?:[ \t]*[.,])?",
        re.IGNORECASE,
    )
    return pattern.sub(lambda m: lookup[_fold(m.group("name"))], text)


def _fold(name: str) -> str:
    return re.sub(r"[\s\-]+", " ", name).strip().casefold()


def _flex(literal: str) -> str:
    """Regex for `literal` that tolerates Whisper's spacing and hyphenation."""
    parts = [re.escape(p) for p in re.split(r"[\s\-]+", literal.strip()) if p]
    return r"[\s\-]*".join(parts) if parts else re.escape(literal)


# ───────────────────────── 4. replacements ──────────────────────────────────


@dataclass
class Rule:
    """One vocabulary rule. Literal rules match whole words and ignore case;
    where the rule has a space or hyphen, the heard text may have a space, a
    hyphen or nothing ("Ibu profen" also matches "Ibu-Profen" and "ibuprofen").
    `from` may be a list of heard spellings. Regex rules are used as written."""

    pattern: re.Pattern
    to: str
    is_regex: bool = False

    @classmethod
    def build(cls, spec: dict[str, Any]) -> Optional["Rule"]:
        source = spec.get("from")
        target = spec.get("to", "")
        if isinstance(source, list) and not spec.get("regex"):
            # Several heard spellings for one written form.
            variants = [v for v in source if isinstance(v, str) and v.strip()]
            if not variants or not isinstance(target, str):
                return None
            variants.sort(key=len, reverse=True)
            flags = 0 if spec.get("case_sensitive") else re.IGNORECASE
            body = "|".join(_flex(v) for v in variants)
            return cls(re.compile(rf"(?<!\w)(?:{body})(?!\w)", flags), target, False)
        if not source or not isinstance(source, str) or not isinstance(target, str):
            return None
        if spec.get("regex"):
            flags = 0 if spec.get("case_sensitive") else re.IGNORECASE
            try:
                return cls(re.compile(source, flags), target, True)
            except re.error:
                return None
        flags = 0 if spec.get("case_sensitive") else re.IGNORECASE
        return cls(re.compile(rf"(?<!\w){_flex(source)}(?!\w)", flags), target, False)

    def apply(self, text: str) -> str:
        if self.is_regex:
            try:
                return self.pattern.sub(self.to, text)
            except (re.error, IndexError):
                return text
        return self.pattern.sub(lambda _m: self.to, text)


def apply_replacements(text: str, rules: Iterable[Rule]) -> str:
    for rule in rules:
        text = rule.apply(text)
    return text


# ───────────────────────── 5. tidy ──────────────────────────────────────────

_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([,.;:!?)])")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_SPACE_AROUND_NEWLINE = re.compile(r"[ \t]*\n[ \t]*")


def tidy(text: str) -> str:
    """Spacing only. Capitals are left to Whisper, except right after a
    spoken sentence end or break (see `_render`): a dot is not always a
    sentence end ("Z. n.", "Abs. 2", "bzw."), so guessing here would damage
    abbreviations."""
    text = _SPACE_AROUND_NEWLINE.sub("\n", text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    text = _MULTI_SPACE.sub(" ", text)
    return text


def _capitalize(chunk: str) -> str:
    return chunk[:1].upper() + chunk[1:] if chunk[:1] != "ß" else chunk


# ───────────────────────── pipeline ─────────────────────────────────────────


@dataclass
class Pipeline:
    filter_hallucinations: bool = True
    command_level: str = "off"
    command_languages: tuple[str, ...] = ("de", "en")
    rules: list[Rule] = field(default_factory=list)
    snippets: dict[str, str] = field(default_factory=dict)
    snippet_triggers: tuple[str, ...] = ("Textbaustein", "snippet")
    trailing_space: bool = False

    @classmethod
    def from_config(cls, cfg: dict[str, Any], vocabulary: Optional[dict[str, Any]] = None) -> "Pipeline":
        vocabulary = vocabulary or {}
        level = str(cfg.get("spoken_commands", "off") or "off").lower()
        if level not in COMMAND_LEVELS:
            level = "off"
        language = str(cfg.get("language", "auto") or "auto").lower()
        languages = ("de", "en") if language not in ("de", "en") else (language,)
        rules = [r for r in (Rule.build(s) for s in vocabulary.get("replacements", [])) if r]
        triggers = vocabulary.get("snippet_triggers") or ("Textbaustein", "snippet")
        return cls(
            filter_hallucinations=bool(cfg.get("filter_hallucinations", True)),
            command_level=level,
            command_languages=languages,
            rules=rules,
            snippets=dict(vocabulary.get("snippets", {})),
            snippet_triggers=tuple(triggers),
            trailing_space=bool(cfg.get("trailing_space", False)),
        )

    @property
    def is_noop(self) -> bool:
        return not (
            self.filter_hallucinations or self.rules or self.snippets
            or self.command_level != "off" or self.trailing_space
        )

    def process(self, text: str, final: bool = True) -> str:
        """Run all stages. `final=False` is for live previews: nothing is
        appended and a half-spoken text is not judged as a hallucination."""
        if not text:
            return text
        original = text
        if self.filter_hallucinations and final:
            text = strip_hallucinations(text)
            if not text:
                return ""
        text = expand_snippets(text, self.snippets, self.snippet_triggers)
        text = apply_spoken_commands(text, self.command_level, self.command_languages)
        text = apply_replacements(text, self.rules)
        if text != original:
            text = tidy(text)
        if final and self.trailing_space and text and not text[-1].isspace():
            text += " "
        return text
