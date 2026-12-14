import json

import pytest

import vocabulary


@pytest.fixture()
def appdir(tmp_path, monkeypatch):
    monkeypatch.setattr(vocabulary, "app_dir", lambda: tmp_path)
    return tmp_path


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_no_files_gives_empty_vocabulary(appdir):
    vocab, problems = vocabulary.load({})
    assert problems == []
    assert vocab["terms"] == [] and vocab["replacements"] == [] and vocab["snippets"] == {}


def test_files_merge_in_order_and_user_file_wins(appdir):
    write(appdir / "pack.json", {
        "name": "Pack", "prompt": "Arztbrief.", "terms": ["Gonarthrose", "Metamizol"],
        "replacements": [{"from": "a", "to": "b"}], "snippets": {"Gruß": "MfG", "X": "pack"},
    })
    write(appdir / "vocabulary.json", {
        "terms": ["metamizol", "Dr. Okonkwo"], "snippets": {"X": "eigen"},
        "replacements": [{"from": "c", "to": "d"}, "kaputt"],
    })
    vocab, problems = vocabulary.load({"vocabulary_files": ["pack.json"]})
    assert problems == []
    assert vocab["names"] == ["Pack"]
    assert vocab["terms"] == ["Gonarthrose", "Metamizol", "Dr. Okonkwo"]
    assert vocab["snippets"] == {"Gruß": "MfG", "X": "eigen"}
    assert vocab["replacements"] == [{"from": "a", "to": "b"}, {"from": "c", "to": "d"}]


def test_custom_terms_come_first_and_accept_a_string(appdir):
    write(appdir / "vocabulary.json", {"terms": ["Alpha", "Beta"]})
    vocab, _ = vocabulary.load({"custom_terms": "beta, Gamma\nDelta"})
    assert vocab["terms"] == ["beta", "Gamma", "Delta", "Alpha"]


def test_broken_and_missing_files_are_reported_not_fatal(appdir):
    (appdir / "bad.json").write_text("{ nope", encoding="utf-8")
    (appdir / "list.json").write_text("[1]", encoding="utf-8")
    write(appdir / "good.json", {"terms": ["Ok"]})
    vocab, problems = vocabulary.load(
        {"vocabulary_files": "bad.json; fehlt.json; list.json; good.json"})
    assert vocab["terms"] == ["Ok"]
    assert len(problems) == 3
    assert any("bad.json: line 1" in p for p in problems)
    assert any("fehlt.json: file not found" in p for p in problems)


def test_bom_from_windows_notepad_is_accepted(appdir):
    (appdir / "vocabulary.json").write_bytes(b"\xef\xbb\xbf" + b'{"terms": ["Bom"]}')
    vocab, problems = vocabulary.load({})
    assert problems == [] and vocab["terms"] == ["Bom"]


def test_ensure_user_file_creates_template_once(appdir):
    path = vocabulary.ensure_user_file()
    assert json.loads(path.read_text(encoding="utf-8"))["terms"] == []
    path.write_text('{"terms": ["bleibt"]}', encoding="utf-8")
    vocabulary.ensure_user_file()
    assert "bleibt" in path.read_text(encoding="utf-8")


def test_decode_hints_respects_budget():
    vocab = {"prompt": "Wort " * 100, "terms": [f"Begriff{i:03d}" for i in range(100)]}
    prompt, hotwords, dropped = vocabulary.decode_hints(vocab, budget=200)
    assert len(prompt) <= 100
    assert len(prompt) + len(hotwords) <= 200
    assert dropped == 100 - len(hotwords.split(", "))
    assert hotwords.startswith("Begriff000, Begriff001")


def test_batch_prompt_joins_prompt_and_terms():
    assert vocabulary.batch_prompt({"prompt": "Arztbrief.", "terms": ["A", "B"]}) == "Arztbrief. A, B"
    assert vocabulary.batch_prompt(vocabulary.empty()) == ""
