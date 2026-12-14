"""The dictation path of App, from recorded audio to the pasted text, with a
fake recorder and a fake batch server. Needs a display for the Tk imports."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" and not os.environ.get("DISPLAY"), reason="needs a display",
)

ROOT = Path(__file__).resolve().parent.parent


class _Server(BaseHTTPRequestHandler):
    reply = "Hallo"
    bodies: list = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        _Server.bodies.append(self.rfile.read(int(self.headers["Content-Length"])))
        body = json.dumps({"text": _Server.reply}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Recorder:
    effective_rate = 16000
    effective_device = None

    def stop(self):
        return b"RIFF" + b"\0" * 4000, 2.0, -20.0


@pytest.fixture()
def harness(tmp_path, monkeypatch):
    pytest.importorskip("customtkinter")
    try:
        import app
    except Exception as exc:  # no tray backend on this machine
        pytest.skip(f"app cannot be imported here: {exc}")
    import vocabulary

    server = HTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Server.bodies = []

    monkeypatch.setattr(vocabulary, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(app, "LAST_RECORDING", tmp_path / "last-recording.wav")
    pasted, statuses = [], []
    monkeypatch.setattr(app.injector, "inject", lambda text, method="paste": pasted.append(text))
    monkeypatch.setattr(app.sounds, "cue_stop", lambda: None)

    def make(**overrides):
        cfg = json.loads((ROOT / "config.default.json").read_text())
        cfg.update(server_host="127.0.0.1", server_port=server.server_port, play_sounds=False)
        cfg.update(overrides)
        a = app.App.__new__(app.App)
        a.cfg = cfg
        a.recorder = _Recorder()
        a.root = a.tray = a._status_window = None
        a._streaming_client = a._streaming_pipe = a._streaming_listener = None
        a._streaming_connecting = False
        a._session_stop = None
        a._last_stage = "idle"
        a.show_status = lambda stage, sub="": statuses.append((stage, sub))
        a.show_preview = lambda text: statuses.append(("done", text))
        a._load_text_tools()
        return a

    yield make, pasted, statuses, tmp_path
    server.shutdown()


def test_plain_dictation_is_pasted_unchanged(harness):
    make, pasted, _, tmp = harness
    _Server.reply = "Der Befund ist unauffällig."
    make()._transcribe_and_inject(2000)
    assert pasted == ["Der Befund ist unauffällig."]
    assert (tmp / "last-recording.wav").exists()
    assert b'name="prompt"' not in _Server.bodies[-1]


def test_vocabulary_commands_and_hints_reach_server_and_text(harness):
    make, pasted, _, tmp = harness
    (tmp / "vocabulary.json").write_text(json.dumps({
        "terms": ["Gonarthrose"],
        "replacements": [{"from": r"Paragra(?:ph|f) (\d+)", "to": r"§ \1", "regex": True}],
        "snippets": {"Gruß": "Mit freundlichen Grüßen"},
    }), encoding="utf-8")
    _Server.reply = "nach Paragraph 5 zulässig Punkt neuer Absatz Textbaustein Gruß"
    make(spoken_commands="full", language="de", trailing_space=True,
         custom_terms=["Dr. Okonkwo"])._transcribe_and_inject(2000)
    assert pasted == ["Nach § 5 zulässig.\n\nMit freundlichen Grüßen "]
    assert "Dr. Okonkwo, Gonarthrose".encode() in _Server.bodies[-1]


def test_pure_hallucination_pastes_nothing(harness):
    make, pasted, statuses, _ = harness
    _Server.reply = "Untertitel der Amara.org-Community"
    make()._transcribe_and_inject(2000)
    assert pasted == []
    assert statuses[-1] == ("done", "(no speech detected)")


def test_lone_paragraph_command_is_pasted(harness):
    make, pasted, statuses, _ = harness
    _Server.reply = "Neuer Absatz."
    make(spoken_commands="structure")._transcribe_and_inject(2000)
    assert pasted == ["\n\n"]


def test_recording_is_not_kept_and_old_one_is_removed(harness):
    make, pasted, _, tmp = harness
    (tmp / "last-recording.wav").write_bytes(b"alt")
    _Server.reply = "Text"
    make(keep_last_recording=False)._transcribe_and_inject(2000)
    assert pasted == ["Text"]
    assert not (tmp / "last-recording.wav").exists()


def test_transcript_stays_out_of_the_log_when_disabled(harness, caplog):
    make, _, _, _ = harness
    _Server.reply = "Patientin Erika Mustermann"
    with caplog.at_level("DEBUG"):
        make(log_transcripts=False)._transcribe_and_inject(2000)
    assert "Mustermann" not in caplog.text
    with caplog.at_level("DEBUG"):
        make(log_transcripts=True)._transcribe_and_inject(2000)
    assert "Mustermann" in caplog.text


def test_local_only_blocks_a_public_server_before_any_upload(harness):
    make, pasted, statuses, _ = harness
    import netguard
    netguard.clear_cache()
    before = len(_Server.bodies)
    a = make(local_only=True, server_host="8.8.8.8")
    a._transcribe_and_inject(2000)
    assert pasted == []
    assert len(_Server.bodies) == before
    assert statuses[-1][0] == "error" and "Local-only" in statuses[-1][1]


def test_local_only_allows_localhost(harness):
    make, pasted, _, _ = harness
    _Server.reply = "Lokal"
    make(local_only=True)._transcribe_and_inject(2000)
    assert pasted == ["Lokal"]
