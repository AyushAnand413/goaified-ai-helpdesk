from functools import lru_cache
from io import BytesIO
from threading import Lock

from fastapi import HTTPException, Request
from starlette.formparsers import MultiPartException, MultiPartParser

from app.settings import Settings

LIMIT = 5_000_000
INFERENCE = Lock()


class AudioParser(MultiPartParser):
    spool_max_size = LIMIT + 16384


async def upload(request: Request) -> bytes:
    async def stream():
        total = 0
        async for part in request.stream():
            total += len(part)
            if total > LIMIT + 16384:
                raise HTTPException(413, "Record a smaller clip.")
            yield part

    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(415, "Send a WebM or WAV file.")
    try:
        form = await AudioParser(
            request.headers, stream(), max_files=1, max_fields=0
        ).parse()
    except (MultiPartException, ValueError):
        raise HTTPException(422, "Send one recording.") from None
    try:
        audio = form.get("audio")
        if not audio or (audio.content_type or "").split(";")[0] not in (
            "audio/webm",
            "audio/wav",
            "audio/x-wav",
        ):
            raise HTTPException(415, "Send a WebM or WAV file.")
        data = await audio.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise HTTPException(413, "Record a smaller clip.")
        return data
    finally:
        await form.close()


def decode(audio: bytes):
    import av
    import numpy as np

    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        fmt = "wav"
    elif audio.startswith(bytes.fromhex("1a45dfa3")):
        fmt = "webm"
    else:
        raise ValueError("Unsupported recording")
    frames = []
    samples = 0
    with av.open(BytesIO(audio), format=fmt) as container:
        if len(container.streams) != 1 or not container.streams.audio:
            raise ValueError("Audio required")
        if fmt == "webm" and container.streams.audio[0].codec_context.name != "opus":
            raise ValueError("Use Opus")
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        for frame in container.decode(audio=0):
            for chunk in resampler.resample(frame):
                samples += chunk.samples
                if samples > 122 * 16000:  # Allow for scheduling and Opus padding.
                    raise ValueError("Recording too long")
                frames.append(chunk.to_ndarray().ravel())
    if not frames:
        raise ValueError("Empty recording")
    signal = np.concatenate(frames)
    if not np.isfinite(signal).all() or np.max(np.abs(signal)) < 0.005:
        raise ValueError("No speech")
    return signal


@lru_cache(maxsize=1)
def model():
    from faster_whisper import WhisperModel

    settings = Settings()
    return WhisperModel(
        settings.whisper_model,
        device="cpu",
        compute_type="int8",
        cpu_threads=4,
        local_files_only=True,
        download_root=str(settings.model_dir),
    )


def transcribe(audio: bytes) -> str:
    with INFERENCE:
        signal = decode(audio)
        segments, _ = model().transcribe(
            signal, language="en", beam_size=1, vad_filter=True
        )
        return " ".join(s.text.strip() for s in segments).strip()
