"""Download and validate the local router weights without starting the app."""

from app.local_models import LocalModels, prepare_models
from app.settings import Settings


def main():
    root = Settings().model_dir
    prepare_models(root)
    LocalModels(root)
    print("DeBERTa and MiniLM are ready for CPU inference.")


if __name__ == "__main__":
    main()
