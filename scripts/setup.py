from app.settings import EMBEDDING, Settings


def main():
    from fastembed import TextEmbedding
    from faster_whisper import WhisperModel

    from app.local_models import prepare_models
    from scripts.database import initialize

    initialize()
    settings = Settings()
    prepare_models(settings.model_dir)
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
