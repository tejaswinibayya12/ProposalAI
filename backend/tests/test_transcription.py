import asyncio
import io
import sys
from types import SimpleNamespace
import wave

import httpx
import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from app import config, llm, transcription


@pytest.fixture
def whisper_config(monkeypatch):
    monkeypatch.setattr(config, "WHISPER_DEPLOYMENT_NAME", "whisper")
    monkeypatch.setattr(config, "WHISPER_MODEL", "001")
    monkeypatch.setattr(config, "WHISPER_ENDPOINT", "https://foundryeval.cognitiveservices.azure.com")
    monkeypatch.setattr(config, "WHISPER_API_KEY", "test-whisper-key")
    monkeypatch.setattr(config, "WHISPER_API_VERSION", "2024-06-01")
    monkeypatch.setattr(config, "WHISPER_ENABLED", True)


def sample_wav() -> bytes:
    data = io.BytesIO()
    with wave.open(data, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 160)
    return data.getvalue()


def install_transport(monkeypatch, handler):
    original_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        transcription.httpx,
        "AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )


def test_transcribes_audio_using_whisper_settings_and_multipart(whisper_config, monkeypatch):
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(200, json={"text": "sample transcript"})

    install_transport(monkeypatch, handler)
    upload = UploadFile(filename="sample.wav", file=io.BytesIO(sample_wav()))

    result = asyncio.run(transcription.transcribe_audio(upload))

    request = captured["request"]
    assert str(request.url) == (
        "https://foundryeval.cognitiveservices.azure.com/openai/deployments/whisper/"
        "audio/transcriptions?api-version=2024-06-01"
    )
    assert request.headers["api-key"] == "test-whisper-key"
    assert "multipart/form-data" in request.headers["content-type"]
    assert b'name="file"' in request.content
    assert sample_wav()[:12] in request.content
    assert result == {"text": "sample transcript"}


def test_chat_and_embeddings_keep_using_azure_openai_settings(monkeypatch):
    calls = {}
    monkeypatch.setattr(config, "AOAI_ENDPOINT", "https://chat.example.test/")
    monkeypatch.setattr(config, "AOAI_KEY", "test-openai-key")
    monkeypatch.setattr(config, "AOAI_VERSION", "v1")
    monkeypatch.setattr(config, "AOAI_CHAT", "chat-deployment")
    monkeypatch.setattr(config, "AOAI_EMBED", "text-embedding-3-large")
    monkeypatch.setattr(config, "EMBED_DIMS", 1536)

    class FakeChat:
        def __init__(self, **kwargs):
            calls["chat"] = kwargs

    class FakeEmbeddings:
        def __init__(self, **kwargs):
            calls["embeddings"] = kwargs

        def embed_documents(self, texts):
            return [[0.1] for _ in texts]

    monkeypatch.setitem(
        sys.modules,
        "langchain_openai",
        SimpleNamespace(AzureChatOpenAI=FakeChat, AzureOpenAIEmbeddings=FakeEmbeddings),
    )

    llm._chat()
    assert llm.embed(["sample"]) == [[0.1]]
    assert calls["chat"]["azure_endpoint"] == "https://chat.example.test/"
    assert calls["chat"]["api_key"] == "test-openai-key"
    assert calls["chat"]["azure_deployment"] == "chat-deployment"
    assert calls["embeddings"]["azure_endpoint"] == "https://chat.example.test/"
    assert calls["embeddings"]["api_key"] == "test-openai-key"
    assert calls["embeddings"]["azure_deployment"] == "text-embedding-3-large"
    assert calls["embeddings"]["dimensions"] == 1536

    monkeypatch.setattr(config, "AOAI_EMBED", "ada-002")
    llm.embed(["sample"])
    assert "dimensions" not in calls["embeddings"]


def test_transcription_requires_whisper_configuration(monkeypatch):
    monkeypatch.setattr(config, "WHISPER_API_KEY", "")
    upload = UploadFile(filename="sample.wav", file=io.BytesIO(sample_wav()))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(transcription.transcribe_audio(upload))

    assert exc.value.status_code == 503
    assert "AZURE_WHISPER_API_KEY" in exc.value.detail


def test_placeholder_whisper_key_is_not_treated_as_configured(whisper_config, monkeypatch):
    monkeypatch.setattr(config, "WHISPER_API_KEY", "<NEW_WHISPER_API_KEY>")

    assert not config.whisper_is_configured()


def test_transcription_rejects_unsupported_audio_format(whisper_config):
    upload = UploadFile(filename="sample.txt", file=io.BytesIO(b"not audio"))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(transcription.transcribe_audio(upload))

    assert exc.value.status_code == 415


def test_transcription_rejects_oversized_audio(whisper_config, monkeypatch):
    monkeypatch.setattr(transcription, "MAX_AUDIO_BYTES", 3)
    upload = UploadFile(filename="sample.wav", file=io.BytesIO(b"1234"))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(transcription.transcribe_audio(upload))

    assert exc.value.status_code == 413


@pytest.mark.parametrize(
    ("provider_status", "expected_status", "expected_text"),
    [
        (401, 502, "authentication failed"),
        (404, 502, "deployment was not found"),
        (429, 429, "quota exceeded"),
        (500, 502, "HTTP 500"),
    ],
)
def test_transcription_maps_provider_errors(whisper_config, monkeypatch, provider_status, expected_status, expected_text):
    install_transport(monkeypatch, lambda request: httpx.Response(provider_status, json={"error": "details"}))
    upload = UploadFile(filename="sample.wav", file=io.BytesIO(sample_wav()))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(transcription.transcribe_audio(upload))

    assert exc.value.status_code == expected_status
    assert expected_text in exc.value.detail


def test_transcription_maps_provider_timeout(whisper_config, monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("request timed out")

    install_transport(monkeypatch, handler)
    upload = UploadFile(filename="sample.wav", file=io.BytesIO(sample_wav()))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(transcription.transcribe_audio(upload))

    assert exc.value.status_code == 504
    assert "timed out" in exc.value.detail
