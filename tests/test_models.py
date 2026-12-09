import hashlib

import pytest

from vidcut import models
from vidcut.models import Model, ModelError


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A two-file model with known hashes, so no download is needed."""
    files = {"model.bin": b"weights", "config.json": b"{}"}
    folder = tmp_path / "fake"
    folder.mkdir()
    for name, data in files.items():
        (folder / name).write_bytes(data)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    monkeypatch.setitem(models.MODELS, "fake", Model("x/fake", "0" * 40, hashes))
    return tmp_path


def test_verify_returns_the_folder(fake):
    assert models.verify("fake", fake) == fake / "fake"


def test_changed_file_is_refused(fake):
    (fake / "fake" / "model.bin").write_bytes(b"weights, but swapped")
    with pytest.raises(ModelError, match="model.bin has hash"):
        models.verify("fake", fake)


def test_missing_file_is_refused(fake):
    (fake / "fake" / "config.json").unlink()
    with pytest.raises(ModelError, match="missing config.json"):
        models.verify("fake", fake)


def test_unknown_model(tmp_path):
    with pytest.raises(ModelError, match="unknown model 'huge'"):
        models.verify("huge", tmp_path)


def test_ensure_downloads_only_missing_files(fake, monkeypatch):
    import huggingface_hub

    (fake / "fake" / "config.json").unlink()
    calls = []

    def download(repo, file, revision, local_dir):
        calls.append((repo, file, revision))
        (local_dir / file).write_bytes(b"{}")

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    assert models.ensure("fake", fake) == fake / "fake"
    assert calls == [("x/fake", "config.json", "0" * 40)]


def test_every_model_is_pinned_to_a_commit_and_hashed():
    for name, m in models.MODELS.items():
        assert len(m.revision) == 40, name
        assert set(m.files) == {"config.json", "model.bin", "tokenizer.json", "vocabulary.txt"}
        assert all(len(h) == 64 for h in m.files.values()), name
