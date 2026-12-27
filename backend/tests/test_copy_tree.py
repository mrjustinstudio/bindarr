"""_copy_tree: hardlink-when-possible, copy-when-not."""

from __future__ import annotations

import os

from pathlib import Path


from bindarr.services.import_pipeline import _copy_tree


def _file_size_on_disk(path: Path) -> int:
    """Apparent size — hardlinks share storage, so two paths to one
    inode each report the same size but actual disk usage is one copy."""
    return path.stat().st_size


def test_copy_tree_single_file_hardlinks_when_possible(tmp_path):
    src = tmp_path / "src.m4b"
    src.write_bytes(b"x" * 1024)
    dst = tmp_path / "out" / "out.m4b"

    _copy_tree(src, dst)

    assert dst.exists()
    assert dst.read_bytes() == b"x" * 1024
    # Same inode → hardlinked, not copied.
    assert src.stat().st_ino == dst.stat().st_ino


def test_copy_tree_directory_hardlinks_each_file(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "01.m4b").write_bytes(b"a" * 100)
    (src / "02.m4b").write_bytes(b"b" * 200)
    sub = src / "extras"
    sub.mkdir()
    (sub / "cover.jpg").write_bytes(b"img")
    dst = tmp_path / "library" / "Author" / "audiobooks" / "Title"

    _copy_tree(src, dst)

    assert (dst / "01.m4b").stat().st_ino == (src / "01.m4b").stat().st_ino
    assert (dst / "02.m4b").stat().st_ino == (src / "02.m4b").stat().st_ino
    assert (dst / "extras" / "cover.jpg").stat().st_ino == (sub / "cover.jpg").stat().st_ino


def test_copy_tree_idempotent_when_destination_exists(tmp_path):
    src = tmp_path / "src.epub"
    src.write_bytes(b"new")
    dst = tmp_path / "out" / "out.epub"
    dst.parent.mkdir(parents=True)
    dst.write_bytes(b"existing")

    _copy_tree(src, dst)

    # Pre-existing destination not clobbered — idempotent for retries.
    assert dst.read_bytes() == b"existing"


def test_copy_tree_falls_back_to_copy_on_exdev(tmp_path, monkeypatch):
    """Cross-device hardlink raises OSError(EXDEV); the fallback is
    shutil.copy2 so the import still succeeds even when library_dir
    is on a different volume from the download dir."""
    src = tmp_path / "src.m4b"
    src.write_bytes(b"x" * 1024)
    dst = tmp_path / "out" / "out.m4b"

    # Force os.link to fail; verify the file still lands.
    real_link = os.link

    def fake_link(*args, **kwargs):
        raise OSError("simulated EXDEV")

    monkeypatch.setattr(os, "link", fake_link)
    _copy_tree(src, dst)

    assert dst.exists()
    assert dst.read_bytes() == b"x" * 1024
    # Different inodes — copied not linked.
    assert src.stat().st_ino != dst.stat().st_ino

    # Restore for cleanliness.
    monkeypatch.setattr(os, "link", real_link)
