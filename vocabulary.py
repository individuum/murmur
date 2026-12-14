"""Vocabulary files: specialist terms, replacement rules and text snippets.

A vocabulary file is plain JSON, so a practice can edit it in Notepad and an
IT provider can roll one file out to every seat:

    {
      "name": "Kanzlei Muster",
      "prompt": "Diktat eines Rechtsanwalts.",
      "terms": ["Rechtsschutzversicherung", "Dr. Okonkwo"],
      "replacements": [
        {"from": "Paragra(?:ph|f) (\\d+)", "to": "§ \\1", "regex": true},
        {"from": ["B G B", "Be Ge Be"], "to": "BGB"}
      ],
      "snippets": {"Gruß": "Mit freundlichen kollegialen Grüßen"}
    }

- `terms`  are handed to Whisper as hints, so it spells them right while
  decoding. Whisper only has room for a few dozen; see `decode_hints`.
- `replacements` fix what Whisper still gets wrong, after decoding.
- `snippets` are expanded when the speaker says "Textbaustein <name>".

Files listed in `vocabulary_files` are merged in order; the user's own
`vocabulary.json` next to the app is merged last and wins on conflicts.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from paths import app_dir

log = logging.getLogger("murmur.vocabulary")

USER_FILE = "vocabulary.json"

# Whisper's prompt window is 224 tokens, shared by prompt and hint words, and
# rare German compounds cost several tokens each. Staying near 600 characters
# keeps us inside it without shipping a tokenizer.
HINT_CHAR_BUDGET = 600

USER_TEMPLATE: dict[str, Any] = {
    "name": "My vocabulary",
    "prompt": "",
    "terms": [],
    "replacements": [],
    "snippets": {},
}


def empty() -> dict[str, Any]:
    return {"names": [], "prompt": "", "terms": [], "replacements": [], "snippets": {},
            "snippet_triggers": []}


def resolve(path: str) -> Path:
    p = Path(path).expanduser()
    return p if p.is_absolute() else app_dir() / p


def user_file() -> Path:
    return app_dir() / USER_FILE


def ensure_user_file() -> Path:
    """Create the user's vocabulary file with an empty template if missing."""
    path = user_file()
    if not path.exists():
        path.write_text(json.dumps(USER_TEMPLATE, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    return path


def read_file(path: Path) -> dict[str, Any]:
    """Read one vocabulary file. Raises ValueError with a readable message."""
    try:
        with path.open("r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except FileNotFoundError as exc:
        raise ValueError(f"{path.name}: file not found") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name}: line {exc.lineno}: {exc.msg}") from exc
    except OSError as exc:
        raise ValueError(f"{path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: expected a JSON object at the top level")
    return data


def merge(into: dict[str, Any], data: dict[str, Any]) -> None:
    name = data.get("name")
    if isinstance(name, str) and name:
        into["names"].append(name)
    prompt = data.get("prompt")
    if isinstance(prompt, str) and prompt.strip():
        into["prompt"] = (into["prompt"] + " " + prompt.strip()).strip()
    terms = data.get("terms")
    if isinstance(terms, list):
        seen = {t.casefold() for t in into["terms"]}
        for term in terms:
            if isinstance(term, str) and term.strip() and term.casefold() not in seen:
                into["terms"].append(term.strip())
                seen.add(term.casefold())
    replacements = data.get("replacements")
    if isinstance(replacements, list):
        into["replacements"] += [r for r in replacements if isinstance(r, dict)]
    snippets = data.get("snippets")
    if isinstance(snippets, dict):
        for key, value in snippets.items():
            if isinstance(key, str) and isinstance(value, str):
                into["snippets"][key] = value
    triggers = data.get("snippet_triggers")
    if isinstance(triggers, list):
        into["snippet_triggers"] = [t for t in triggers if isinstance(t, str) and t]


def load(cfg: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Merge every configured vocabulary file. Returns (vocabulary, problems);
    a broken file is skipped and reported instead of stopping dictation."""
    vocab = empty()
    problems: list[str] = []
    paths: list[Path] = []
    listed = cfg.get("vocabulary_files") or []
    if isinstance(listed, str):
        listed = [p.strip() for p in listed.split(";") if p.strip()]
    for entry in listed:
        if isinstance(entry, str) and entry.strip():
            paths.append(resolve(entry.strip()))
    own = user_file()
    if own.exists() and own not in paths:
        paths.append(own)
    for path in paths:
        try:
            merge(vocab, read_file(path))
        except ValueError as exc:
            problems.append(str(exc))
            log.warning("Vocabulary skipped — %s", exc)
    # Terms typed into Settings come first: they are the user's own priority.
    custom = cfg.get("custom_terms") or []
    if isinstance(custom, str):
        custom = [t.strip() for t in custom.replace("\n", ",").split(",")]
    custom = [t for t in custom if isinstance(t, str) and t.strip()]
    if custom:
        rest = [t for t in vocab["terms"] if t.casefold() not in {c.casefold() for c in custom}]
        vocab["terms"] = [c.strip() for c in custom] + rest
    return vocab, problems


def decode_hints(vocab: dict[str, Any], budget: int = HINT_CHAR_BUDGET) -> tuple[str, str, int]:
    """Return (prompt, hotwords, dropped) sized for Whisper's prompt window.

    The prompt gets at most half the budget; terms fill what is left, in
    order, and `dropped` says how many did not fit.
    """
    prompt = (vocab.get("prompt") or "").strip()
    if len(prompt) > budget // 2:
        prompt = prompt[: budget // 2].rsplit(" ", 1)[0]
    room = budget - len(prompt)
    kept: list[str] = []
    used = 0
    terms = vocab.get("terms") or []
    for term in terms:
        cost = len(term) + 2
        if used + cost > room:
            break
        kept.append(term)
        used += cost
    return prompt, ", ".join(kept), len(terms) - len(kept)


def batch_prompt(vocab: dict[str, Any]) -> str:
    """Single prompt string for OpenAI-compatible servers, which have no
    separate hotword field."""
    prompt, hotwords, _ = decode_hints(vocab)
    return " ".join(p for p in (prompt, hotwords) if p)
