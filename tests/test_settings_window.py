"""Opens the real settings window. Needs a display (xvfb-run on Linux)."""
import json
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" and not os.environ.get("DISPLAY"), reason="needs a display",
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def window(tmp_path, monkeypatch):
    ctk = pytest.importorskip("customtkinter")
    import settings_window
    import vocabulary

    monkeypatch.setattr(vocabulary, "app_dir", lambda: tmp_path)
    cfg = json.loads((ROOT / "config.default.json").read_text())
    saved = []
    root = ctk.CTk()
    root.withdraw()
    win = settings_window.SettingsWindow(root, cfg, on_save=saved.append)
    root.update()
    yield win, saved, root
    try:
        root.destroy()
    except Exception:
        pass


def test_save_with_defaults_round_trips(window):
    win, saved, root = window
    win._save()
    assert len(saved) == 1, win.server_status_var.get()
    defaults = json.loads((ROOT / "config.default.json").read_text())
    assert saved[0] == defaults


def test_new_fields_are_saved(window):
    win, saved, root = window
    win.commands_var.set("full")
    win.terms_var.set("Gonarthrose,  Dr. Okonkwo ,")
    win.vocab_files_var.set("packs/recht.json; packs/kanzlei.json")
    win.trailing_space_var.set(True)
    win.local_only_var.set(True)
    win.keep_recording_var.set(False)
    win.log_transcripts_var.set(False)
    win.api_key_var.set(" geheim ")
    win.streaming_task_var.set("translate")
    win._save()
    cfg = saved[0]
    assert cfg["spoken_commands"] == "full"
    assert cfg["custom_terms"] == ["Gonarthrose", "Dr. Okonkwo"]
    assert cfg["vocabulary_files"] == ["packs/recht.json", "packs/kanzlei.json"]
    assert cfg["trailing_space"] and cfg["local_only"]
    assert not cfg["keep_last_recording"] and not cfg["log_transcripts"]
    assert cfg["server_api_key"] == "geheim"
    assert cfg["streaming_task"] == "translate"


def test_local_only_refuses_to_save_a_public_server(window):
    win, saved, root = window
    win.local_only_var.set(True)
    win.host_var.set("8.8.8.8")
    win._save()
    assert saved == []
    assert "local-only" in win.server_status_var.get()
