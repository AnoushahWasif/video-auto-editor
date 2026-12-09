"""Whisper models: pinned to a Hugging Face commit, checked by SHA-256 before every load.

    path = ensure("small")          # downloads into models/small the first time

A model file is code-adjacent: a swapped model.bin would run inside this process. So the
revision is pinned and every file is hashed, not just trusted because it's on disk.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parents[2] / "models"


class ModelError(RuntimeError):
    pass


@dataclass(frozen=True)
class Model:
    repo: str
    revision: str
    files: dict[str, str]  # file name -> sha256


_SHARED = {
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}

MODELS = {
    "tiny": Model(
        "Systran/faster-whisper-tiny",
        "d90ca5fe260221311c53c58e660288d3deb8d356",
        {
            "config.json": "a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8",
            "model.bin": "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1",
            **_SHARED,
        },
    ),
    "base": Model(
        "Systran/faster-whisper-base",
        "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
        {
            "config.json": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
            "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
            **_SHARED,
        },
    ),
    "small": Model(
        "Systran/faster-whisper-small",
        "536b0662742c02347bc0e980a01041f333bce120",
        {
            "config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
            "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
            **_SHARED,
        },
    ),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def verify(name: str, root: Path = MODELS_DIR) -> Path:
    """Return the model folder if every file is present and matches its hash."""
    model = _get(name)
    folder = root / name
    for file, expected in model.files.items():
        path = folder / file
        if not path.is_file():
            raise ModelError(f"model {name!r} is missing {file}; run `vidcut models get {name}`")
        actual = sha256(path)
        if actual != expected:
            raise ModelError(
                f"model {name!r}: {file} has hash {actual[:12]}…, expected {expected[:12]}…"
            )
    return folder


def ensure(name: str, root: Path = MODELS_DIR) -> Path:
    """Download any missing files at the pinned revision, then verify all of them."""
    from huggingface_hub import hf_hub_download  # network code only when a download is needed

    model = _get(name)
    folder = root / name
    for file in model.files:
        if not (folder / file).is_file():
            hf_hub_download(model.repo, file, revision=model.revision, local_dir=folder)
    return verify(name, root)


def _get(name: str) -> Model:
    if name not in MODELS:
        raise ModelError(f"unknown model {name!r}; choose from {', '.join(MODELS)}")
    return MODELS[name]
