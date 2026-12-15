"""Azure Whisper audio transcription, separate from Azure OpenAI chat and embeddings."""
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import HTTPException, UploadFile

from . import config

MAX_AUDIO_BYTES = 25_000_000
AUDIO_CONTENT_TYPES = {
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".mp4": "audio/mp4",
    ".mpeg": "audio/mpeg",
    ".mpga": "audio/mpeg",
    ".wav": "audio/wav",
    ".webm": "audio/webm",
}


def transcription_url() -> str:
    deployment = quote(config.WHISPER_DEPLOYMENT_NAME, safe="")
    return f"{config.WHISPER_ENDPOINT}/openai/deployments/{deployment}/audio/transcriptions"


def _raise_provider_error(status_code: int) -> None:
    if status_code in (401, 403):
        raise HTTPException(502, "Azure Whisper authentication failed. Check the Whisper API key and resource permissions.")
    if status_code == 404:
        raise HTTPException(
            502,
            f"Azure Whisper deployment was not found (deployment '{config.WHISPER_DEPLOYMENT_NAME}', "
            f"model version '{config.WHISPER_MODEL}'). Check the endpoint, deployment name, and API version.",
        )
    if status_code == 429:
        raise HTTPException(429, "Azure Whisper rate limit or quota exceeded. Retry later or check the resource quota.")
    if status_code == 400:
        raise HTTPException(422, "Azure Whisper rejected the audio. Check the file encoding and API version.")
    raise HTTPException(502, f"Azure Whisper request failed with HTTP {status_code}.")


async def transcribe_audio(file: UploadFile) -> dict[str, str]:
    if not config.whisper_is_configured():
        raise HTTPException(
            503,
            "Azure Whisper is not configured. Set AZURE_WHISPER_DEPLOYMENT_NAME, AZURE_WHISPER_MODEL, "
            "AZURE_WHISPER_ENDPOINT, AZURE_WHISPER_API_KEY, and AZURE_WHISPER_API_VERSION.",
        )

    filename = Path(file.filename or "").name
    extension = Path(filename).suffix.lower()
    content_type = AUDIO_CONTENT_TYPES.get(extension)
    if not content_type:
        supported = ", ".join(sorted(AUDIO_CONTENT_TYPES))
        raise HTTPException(415, f"Unsupported audio format. Supported extensions: {supported}.")

    audio = await file.read(MAX_AUDIO_BYTES + 1)
    if not audio:
        raise HTTPException(400, "The uploaded audio file is empty.")
    if len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Audio file exceeds the 25 MB upload limit.")

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
            response = await client.post(
                transcription_url(),
                params={"api-version": config.WHISPER_API_VERSION},
                headers={"api-key": config.WHISPER_API_KEY},
                files={"file": (filename, audio, content_type)},
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "Azure Whisper request timed out. Try a shorter audio file or retry.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(502, "Could not reach Azure Whisper. Check the endpoint and network connection.") from exc

    if not response.is_success:
        _raise_provider_error(response.status_code)

    try:
        payload = response.json()
    except ValueError as exc:
        raise HTTPException(502, "Azure Whisper returned an invalid response.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
        raise HTTPException(502, "Azure Whisper response did not contain transcription text.")
    return {"text": payload["text"]}
