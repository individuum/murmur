from __future__ import annotations

import requests


class TranscribeError(RuntimeError):
    pass


def transcribe(
    wav_bytes: bytes,
    server_url: str,
    model: str,
    language: str = "auto",
    timeout: float = 60.0,
    prompt: str = "",
    api_key: str = "",
    ca_file: str = "",
) -> str:
    """POST audio to an OpenAI-compatible /v1/audio/transcriptions endpoint.

    `prompt` carries vocabulary hints. `api_key` is sent as a Bearer token
    and `ca_file` is the certificate to trust — both for a shared server on
    the office network that sits behind a TLS proxy.
    """
    url = server_url.rstrip("/") + "/v1/audio/transcriptions"
    files = {"file": ("speech.wav", wav_bytes, "audio/wav")}
    data = {"model": model, "response_format": "json"}
    if language and language.lower() != "auto":
        data["language"] = language
    if prompt:
        data["prompt"] = prompt
    try:
        resp = requests.post(
            url, files=files, data=data, timeout=timeout,
            headers=auth_headers(api_key), verify=ca_file or True,
        )
    except requests.RequestException as exc:
        raise TranscribeError(f"network error: {exc}") from exc
    if resp.status_code != 200:
        raise TranscribeError(f"server {resp.status_code}: {resp.text[:200]}")
    payload = resp.json()
    text = (payload.get("text") or "").strip()
    return text


def auth_headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def list_models(
    server_url: str, timeout: float = 5.0, api_key: str = "", ca_file: str = "",
) -> list[str]:
    url = server_url.rstrip("/") + "/v1/models"
    try:
        resp = requests.get(
            url, timeout=timeout, headers=auth_headers(api_key), verify=ca_file or True,
        )
        resp.raise_for_status()
        return sorted(m["id"] for m in resp.json().get("data", []))
    except (requests.RequestException, ValueError, KeyError, TypeError, OSError):
        return []
