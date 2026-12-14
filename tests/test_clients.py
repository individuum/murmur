"""transcribe.py and streaming.py against small fake servers on localhost."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import transcribe
from streaming import StreamingError, WhisperLiveClient


class _Handler(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *args):
        pass

    def _reply(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer geheim":
            return self._reply(401, {"error": "unauthorized"})
        self._reply(200, {"data": [{"id": "b"}, {"id": "a"}]})

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        _Handler.seen.append((dict(self.headers), body))
        if self.headers.get("Authorization") != "Bearer geheim":
            return self._reply(401, {"error": "unauthorized"})
        self._reply(200, {"text": "  Hallo Welt  "})


@pytest.fixture()
def http_server():
    _Handler.seen = []
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_batch_sends_key_prompt_and_language(http_server):
    text = transcribe.transcribe(
        b"RIFFfake", http_server, "model-x", language="de",
        prompt="Gonarthrose, Metamizol", api_key="geheim",
    )
    assert text == "Hallo Welt"
    headers, body = _Handler.seen[0]
    assert headers["Authorization"] == "Bearer geheim"
    assert b'name="prompt"' in body and b"Gonarthrose, Metamizol" in body
    assert b'name="language"' in body


def test_batch_omits_prompt_and_auth_when_empty(http_server):
    with pytest.raises(transcribe.TranscribeError) as err:
        transcribe.transcribe(b"RIFFfake", http_server, "model-x")
    assert "401" in str(err.value)
    headers, body = _Handler.seen[0]
    assert "Authorization" not in headers
    assert b'name="prompt"' not in body and b'name="language"' not in body


def test_list_models_with_and_without_key(http_server):
    assert transcribe.list_models(http_server, api_key="geheim") == ["a", "b"]
    assert transcribe.list_models(http_server) == []
    assert transcribe.list_models("http://127.0.0.1:9") == []


class _FakeWhisperLive:
    def __init__(self):
        self.configs, self.headers, self.audio_bytes = [], [], 0
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(5)

    def _run(self):
        import websockets

        async def handler(ws):
            self.headers.append(ws.request.headers.get("Authorization"))
            config = json.loads(await ws.recv())
            self.configs.append(config)
            await ws.send(json.dumps({"uid": config["uid"], "message": "SERVER_READY"}))
            async for message in ws:
                if message == b"END_OF_AUDIO":
                    await ws.send(json.dumps({"uid": config["uid"], "segments": [
                        {"text": " Der Befund", "completed": True},
                        {"text": "ist unauffällig. ", "completed": True},
                    ]}))
                else:
                    self.audio_bytes += len(message)

        async def main():
            async with websockets.serve(handler, "127.0.0.1", 0) as server:
                self.port = server.sockets[0].getsockname()[1]
                self._ready.set()
                await asyncio.Future()

        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(main())


@pytest.fixture(scope="module")
def ws_server():
    return _FakeWhisperLive()


def test_streaming_roundtrip_with_hints_and_key(ws_server):
    import numpy as np

    updates = []
    cli = WhisperLiveClient(
        f"ws://127.0.0.1:{ws_server.port}", language="de", model="small", timeout=5,
        initial_prompt="Arztbrief.", hotwords="Gonarthrose, Metamizol", api_key="geheim",
    )
    cli.set_on_text(lambda text, final: updates.append((text, final)))
    cli.connect()
    cli.send_audio_int16(np.zeros(1600, dtype=np.int16), 16000)
    assert cli.end(flush_wait_ms=3000) == "Der Befund ist unauffällig."
    assert updates == [("Der Befund ist unauffällig.", True)]
    config = ws_server.configs[-1]
    assert config["initial_prompt"] == "Arztbrief."
    assert config["hotwords"] == "Gonarthrose, Metamizol"
    assert config["language"] == "de"
    assert ws_server.headers[-1] == "Bearer geheim"
    assert ws_server.audio_bytes == 1600 * 4


def test_streaming_without_hints_sends_no_hint_keys(ws_server):
    cli = WhisperLiveClient(f"ws://127.0.0.1:{ws_server.port}", timeout=5)
    cli.connect()
    cli.close()
    config = ws_server.configs[-1]
    assert "initial_prompt" not in config and "hotwords" not in config
    assert ws_server.headers[-1] is None


def test_streaming_connect_failure_is_a_streaming_error():
    with pytest.raises(StreamingError):
        WhisperLiveClient("ws://127.0.0.1:9", timeout=1).connect()
