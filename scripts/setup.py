import json

import httpx

from app.settings import EMBEDDING, Settings


def ensure_ollama(settings: Settings):
    with httpx.Client(base_url=settings.ollama_url, timeout=180) as client:
        inventory = client.get("/api/tags").raise_for_status().json()["models"]
        if any(m["name"] == settings.ollama_model for m in inventory):
            return
        print("Downloading", settings.ollama_model)
        with client.stream(
            "POST", "/api/pull", json={"model": settings.ollama_model}
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                event = json.loads(line)
                if "error" in event:
                    raise RuntimeError("Ollama pull failed")
                if event.get("status") == "success":
                    return
            raise RuntimeError("Incomplete model download")


def main():
    from fastembed import TextEmbedding
    from faster_whisper import WhisperModel

    from scripts.database import initialize

    initialize()
    settings = Settings()
    if settings.routing_version in ("b", "c"):
        from app.local_models import prepare_models

        prepare_models(settings.model_dir)
    if settings.llm_provider == "ollama":
        ensure_ollama(settings)
    print("Preparing", EMBEDDING)
    encoder = TextEmbedding(EMBEDDING, cache_dir=str(settings.model_dir), threads=2)
    next(encoder.embed(["Check embedding model"]))
    from pathlib import Path

    from scripts.index import index_policies

    del encoder
    print(index_policies(Path("data/policies")), "sections ready")
    print("Preparing Whisper", settings.whisper_model)
    WhisperModel(
        settings.whisper_model,
        device="cpu",
        compute_type="int8",
        download_root=str(settings.model_dir),
    )
    print("Setup complete")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(
            f"Setup failed ({type(error).__name__}). Check database and model downloads."
        ) from None
