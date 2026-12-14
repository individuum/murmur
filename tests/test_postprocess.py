import pytest

from postprocess import (
    Pipeline, Rule, apply_replacements, apply_spoken_commands, expand_snippets,
    strip_hallucinations, tidy,
)


# ── hallucinations ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "Untertitel der Amara.org-Community",
    "Untertitelung des ZDF, 2020",
    "Untertitel im Auftrag des ZDF für funk, 2017",
    "Vielen Dank fürs Zuschauen!",
    "Thanks for watching!",
    "Thank you for watching.",
])
def test_hallucination_alone_is_dropped(text):
    assert strip_hallucinations(text) == ""


def test_hallucination_is_cut_from_the_end():
    text = "Der Befund ist unauffällig. Untertitel der Amara.org-Community"
    assert strip_hallucinations(text) == "Der Befund ist unauffällig."


def test_stacked_hallucinations():
    text = "Kontrolle in vier Wochen. Vielen Dank fürs Zuschauen. Untertitelung des ZDF, 2020"
    assert strip_hallucinations(text) == "Kontrolle in vier Wochen."


@pytest.mark.parametrize("text", [
    "Vielen Dank.",
    "Vielen Dank für Ihre Überweisung.",
    "Der Untertitel der Arbeit lautet anders.",
    "Bis zum nächsten Mal.",
])
def test_ordinary_sentences_survive(text):
    assert strip_hallucinations(text) == text


# ── spoken commands: structure ──────────────────────────────────────────────

def test_paragraph_keeps_sentence_end_and_swallows_own_period():
    text = "Der Patient ist stabil. Neuer Absatz. Befund unauffällig."
    assert apply_spoken_commands(text, "structure") == "Der Patient ist stabil.\n\nBefund unauffällig."


def test_paragraph_drops_whisper_comma():
    text = "Der Patient ist stabil, neuer Absatz, Befund unauffällig."
    assert apply_spoken_commands(text, "structure") == "Der Patient ist stabil\n\nBefund unauffällig."


def test_new_line_variants():
    assert apply_spoken_commands("Eins neue Zeile zwei", "structure") == "Eins\nZwei"
    assert apply_spoken_commands("Eins. Nächste Zeile. Zwei", "structure") == "Eins.\nZwei"
    assert apply_spoken_commands("One. New line. Two", "structure") == "One.\nTwo"


def test_command_alone_yields_just_the_break():
    assert apply_spoken_commands("Neuer Absatz.", "structure") == "\n\n"


def test_line_then_paragraph_collapse():
    assert apply_spoken_commands("A. Neue Zeile. Neuer Absatz. B", "structure") == "A.\n\nB"


def test_structure_level_leaves_punctuation_words_alone():
    text = "Der wichtigste Punkt ist das Komma."
    assert apply_spoken_commands(text, "structure") == text


def test_off_is_identity():
    text = "Neuer Absatz. Punkt."
    assert apply_spoken_commands(text, "off") == text


def test_legal_absatz_is_not_a_command():
    text = "Nach Paragraph 203 Absatz 3 StGB"
    assert apply_spoken_commands(text, "full") == text


# ── spoken commands: full ───────────────────────────────────────────────────

@pytest.mark.parametrize("spoken,expected", [
    ("Der Patient ist stabil Punkt Befund unauffällig Punkt",
     "Der Patient ist stabil. Befund unauffällig."),
    ("Der Patient ist stabil, Punkt. Befund unauffällig, Punkt.",
     "Der Patient ist stabil. Befund unauffällig."),
    ("Der Patient ist stabil. Punkt. Befund", "Der Patient ist stabil. Befund"),
    ("Diagnose Doppelpunkt Gonarthrose", "Diagnose: Gonarthrose"),
    ("Kommt er wieder Fragezeichen", "Kommt er wieder?"),
    ("Schmerzen Klammer auf links Klammer zu seit Montag",
     "Schmerzen (links) seit Montag"),
    ("Schmerzen, Klammer auf, links, Klammer zu, seit Montag",
     "Schmerzen (links) seit Montag"),
    ("Er sagte Anführungszeichen auf nein Anführungszeichen zu",
     "Er sagte „nein“"),
    ("und Schrägstrich oder", "und/oder"),
    ("Hals Bindestrich Nasen Bindestrich Ohren", "Hals-Nasen-Ohren"),
    ("stabil Gedankenstrich vorerst", "stabil – vorerst"),
    ("Erstens Komma zweitens", "Erstens, zweitens"),
])
def test_full_german(spoken, expected):
    assert apply_spoken_commands(spoken, "full", ("de",)) == expected


def test_decimal_comma_is_a_number():
    assert apply_spoken_commands("Kreatinin 1 Komma 2", "full", ("de",)) == "Kreatinin 1,2"
    assert apply_spoken_commands("Kreatinin 1, Komma, 2", "full", ("de",)) == "Kreatinin 1,2"


def test_compound_words_are_untouched():
    text = "Der Tagesordnungspunkt und die Punktion"
    assert apply_spoken_commands(text, "full", ("de",)) == text


@pytest.mark.parametrize("spoken,expected", [
    ("The patient is stable period new paragraph Findings colon none",
     "The patient is stable.\n\nFindings: none"),
    ("pain open parenthesis left close parenthesis", "pain (left)"),
    ("and slash or", "and/or"),
])
def test_full_english(spoken, expected):
    assert apply_spoken_commands(spoken, "full", ("en",)) == expected


def test_language_restriction():
    assert apply_spoken_commands("stable period", "full", ("de",)) == "stable period"


# ── snippets ────────────────────────────────────────────────────────────────

SNIPPETS = {
    "Normalbefund": "Herz und Lunge auskultatorisch unauffällig.",
    "Normalbefund Abdomen": "Abdomen weich, kein Druckschmerz.",
    "MfG": "Mit freundlichen kollegialen Grüßen",
}


def test_snippet_expands():
    text = "Textbaustein Normalbefund."
    assert expand_snippets(text, SNIPPETS) == SNIPPETS["Normalbefund"]


def test_longest_snippet_name_wins():
    text = "Textbaustein Normalbefund Abdomen"
    assert expand_snippets(text, SNIPPETS) == SNIPPETS["Normalbefund Abdomen"]


def test_snippet_inside_a_sentence_and_case():
    text = "Untersuchung: textbaustein normalbefund Weiter mit Labor."
    assert expand_snippets(text, SNIPPETS) == (
        "Untersuchung: Herz und Lunge auskultatorisch unauffällig. Weiter mit Labor."
    )


def test_unknown_snippet_is_left_alone():
    text = "Textbaustein Gibtesnicht"
    assert expand_snippets(text, SNIPPETS) == text


def test_snippet_name_without_trigger_is_left_alone():
    text = "Der Normalbefund wurde besprochen."
    assert expand_snippets(text, SNIPPETS) == text


def test_snippet_text_with_backslashes_is_literal():
    assert expand_snippets("Textbaustein Pfad", {"Pfad": r"C:\1\g<0>"}) == r"C:\1\g<0>"


# ── replacements ────────────────────────────────────────────────────────────

def rules(*specs):
    return [r for r in (Rule.build(s) for s in specs) if r]


def test_literal_rule_ignores_case_and_split_spelling():
    rs = rules({"from": "Ibu profen", "to": "Ibuprofen"},
               {"from": ["Meta Mizol", "Metamizole"], "to": "Metamizol"})
    assert apply_replacements("ibu-profen, IBUPROFEN und Meta-Mizol", rs) == (
        "Ibuprofen, Ibuprofen und Metamizol"
    )
    assert apply_replacements("metamizole", rs) == "Metamizol"


def test_literal_rule_needs_whole_word():
    rs = rules({"from": "ASS", "to": "ASS 100"})
    assert apply_replacements("Der Assistent gibt ASS", rs) == "Der Assistent gibt ASS 100"


def test_regex_rule_with_groups():
    rs = rules({"from": r"\bParagra(?:ph|f)\s+(\d+)", "to": r"§ \1", "regex": True})
    assert apply_replacements("nach Paragraph 203 und Paragraf 5", rs) == "nach § 203 und § 5"


def test_literal_target_is_not_a_regex_template():
    rs = rules({"from": "Pfad", "to": r"C:\1"})
    assert apply_replacements("Pfad", rs) == r"C:\1"


def test_broken_rules_are_skipped():
    assert rules({"from": "(", "to": "x", "regex": True}, {"to": "x"}, {"from": 5}) == []


def test_regex_rule_with_bad_group_reference_does_not_crash():
    rs = rules({"from": "a", "to": r"\9", "regex": True})
    assert apply_replacements("a", rs) == "a"


# ── tidy & pipeline ─────────────────────────────────────────────────────────

def test_tidy():
    assert tidy("das ist gut .  wirklich\n neu") == "das ist gut. wirklich\nneu"


def test_abbreviations_are_not_treated_as_sentence_ends():
    rs = rules({"from": "Zustand nach", "to": "Z. n."}, {"from": "beziehungsweise", "to": "bzw."})
    p = Pipeline(rules=rs, command_level="full", command_languages=("de",))
    assert p.process("Zustand nach Sturz beziehungsweise Unfall Punkt weiter") == (
        "Z. n. Sturz bzw. Unfall. Weiter"
    )


def test_capital_after_spoken_sentence_end_and_break_only():
    assert apply_spoken_commands("gut Punkt weiter Komma dann neue Zeile ende", "full", ("de",)) == (
        "gut. Weiter, dann\nEnde"
    )


def test_pipeline_untouched_text_is_returned_verbatim():
    p = Pipeline.from_config({"spoken_commands": "full"})
    text = "ein satz ohne befehle  mit doppeltem leerzeichen"
    assert p.process(text) == text


def test_pipeline_all_stages():
    vocab = {
        "replacements": [{"from": r"\bParagra(?:ph|f)\s+(\d+)", "to": r"§ \1", "regex": True}],
        "snippets": {"Gruß": "Mit freundlichen Grüßen"},
    }
    cfg = {"spoken_commands": "full", "language": "de", "trailing_space": True}
    p = Pipeline.from_config(cfg, vocab)
    text = ("gemäß Paragraph 5 ist das zulässig Punkt neuer Absatz "
            "Textbaustein Gruß. Untertitel der Amara.org-Community")
    assert p.process(text) == "gemäß § 5 ist das zulässig.\n\nMit freundlichen Grüßen "


def test_pipeline_preview_keeps_trailing_text_and_adds_nothing():
    p = Pipeline.from_config({"trailing_space": True, "spoken_commands": "structure"})
    assert p.process("Vielen Dank fürs Zuschauen", final=False) == "Vielen Dank fürs Zuschauen"
    assert p.process("Eins neue Zeile zwei", final=False) == "Eins\nZwei"


def test_pipeline_drops_pure_hallucination():
    assert Pipeline.from_config({}).process("Untertitel der Amara.org-Community") == ""


def test_pipeline_invalid_level_falls_back_to_off():
    p = Pipeline.from_config({"spoken_commands": "banana"})
    assert p.command_level == "off"


def test_pipeline_language_selects_command_set():
    assert Pipeline.from_config({"language": "de"}).command_languages == ("de",)
    assert Pipeline.from_config({"language": "auto"}).command_languages == ("de", "en")
    assert Pipeline.from_config({"language": "fr"}).command_languages == ("de", "en")
