"""The container starts Bindarr as PUID:PGID, not root (bindarr/container.py).

The calls that change users are recorded, not made, so this runs anywhere."""

from pathlib import Path

import pytest

from bindarr import container


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Record what starting would do, as root unless a test says otherwise."""
    calls: list[tuple] = []
    owners: dict[str, tuple[int, int]] = {}
    data = tmp_path / "data"
    monkeypatch.setenv("BINDARR_DATA_DIR", str(data))
    monkeypatch.setenv("HOME", str(tmp_path))  # main() sets it; put it back afterwards
    for name in ("PUID", "PGID", "UMASK", "BINDARR_LIBRARY_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(container.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(container.os, "umask", lambda m: calls.append(("umask", m)) or 0o022)
    monkeypatch.setattr(
        container.os, "lchown", lambda p, u, g: calls.append(("chown", Path(p), u, g)), raising=False
    )
    monkeypatch.setattr(container.os, "setgroups", lambda g: calls.append(("setgroups", g)), raising=False)
    monkeypatch.setattr(container.os, "setgid", lambda g: calls.append(("setgid", g)), raising=False)
    monkeypatch.setattr(container.os, "setuid", lambda u: calls.append(("setuid", u)), raising=False)
    monkeypatch.setattr(container.os, "execvp", lambda f, a: calls.append(("exec", list(a))))
    monkeypatch.setattr(container, "_owner", lambda p: owners.get(str(Path(p)), (0, 0)))
    return calls, owners, data


def kinds(calls):
    return [c[0] for c in calls]


def test_starts_bindarr_as_1000_and_hands_it_a_root_owned_data_folder(started, monkeypatch):
    calls, owners, data = started
    data.mkdir()
    (data / "bindarr.db").write_bytes(b"db")
    (data / "library" / "Author").mkdir(parents=True)
    (data / "library" / "Author" / "book.epub").write_bytes(b"book")
    container.main(["bindarr"])
    chowned = {c[1] for c in calls if c[0] == "chown"}
    assert chowned == {
        data,
        data / "bindarr.db",
        data / "library",
        data / "library" / "Author",
        data / "library" / "Author" / "book.epub",
    }
    assert all(c[2:] == (1000, 1000) for c in calls if c[0] == "chown")
    assert kinds(calls)[-4:] == ["setgroups", "setgid", "setuid", "exec"]
    assert ("setgroups", []) in calls and ("setgid", 1000) in calls and ("setuid", 1000) in calls
    assert calls[-1] == ("exec", ["bindarr"])
    assert container.os.environ["HOME"] == str(data)


def test_a_folder_that_is_already_theirs_is_left_alone(started):
    calls, owners, data = started
    data.mkdir()
    (data / "bindarr.db").write_bytes(b"db")
    owners[str(data)] = owners[str(data / "bindarr.db")] = (1000, 1000)
    container.main(["bindarr"])
    assert "chown" not in kinds(calls)
    assert kinds(calls) == ["umask", "setgroups", "setgid", "setuid", "exec"]


def test_a_new_data_folder_is_made_and_given_to_them(started):
    calls, owners, data = started
    container.main(["bindarr"])
    assert data.is_dir()
    assert ("chown", data, 1000, 1000) in calls


def test_puid_pgid_and_umask_come_from_the_environment(started, monkeypatch):
    calls, owners, data = started
    monkeypatch.setenv("PUID", "1026")
    monkeypatch.setenv("PGID", "100")
    monkeypatch.setenv("UMASK", "002")
    container.main(["bindarr"])
    assert calls[0] == ("umask", 0o002)
    assert ("setgid", 100) in calls and ("setuid", 1026) in calls
    assert ("chown", data, 1026, 100) in calls


def test_puid_0_keeps_running_as_root(started, monkeypatch):
    calls, owners, data = started
    monkeypatch.setenv("PUID", "0")
    container.main(["bindarr"])
    assert kinds(calls) == ["umask", "exec"]


def test_started_as_another_user_there_is_nothing_to_switch(started, monkeypatch):
    calls, owners, data = started
    monkeypatch.setattr(container.os, "geteuid", lambda: 1000, raising=False)
    container.main(["bindarr"])
    assert kinds(calls) == ["umask", "exec"]


@pytest.mark.parametrize(
    ("name", "value"), [("PUID", "abc"), ("PGID", "-1"), ("UMASK", "999"), ("UMASK", "1777")]
)
def test_a_wrong_setting_stops_with_a_plain_message(started, monkeypatch, name, value):
    calls, owners, data = started
    monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit, match=name):
        container.main(["bindarr"])
    assert "exec" not in kinds(calls)
    assert "setuid" not in kinds(calls)


def test_no_command_means_bindarr(started):
    calls, owners, data = started
    container.main([])
    assert calls[-1] == ("exec", ["bindarr"])


def test_outside_library_not_writable_gets_a_warning(started, monkeypatch, tmp_path, capsys):
    calls, owners, data = started
    lib = tmp_path / "books"
    lib.mkdir()
    monkeypatch.setenv("BINDARR_LIBRARY_DIR", str(lib))
    monkeypatch.setattr(container.os, "access", lambda p, m: False)
    container.main(["bindarr"])
    assert "can't write to" in capsys.readouterr().err
    assert not any(c[0] == "chown" and c[1] == lib for c in calls)  # never changed
    assert calls[-1] == ("exec", ["bindarr"])


def test_outside_library_writable_is_quiet(started, monkeypatch, tmp_path, capsys):
    calls, owners, data = started
    lib = tmp_path / "books"
    lib.mkdir()
    monkeypatch.setenv("BINDARR_LIBRARY_DIR", str(lib))
    monkeypatch.setattr(container.os, "access", lambda p, m: True)
    container.main(["bindarr"])
    assert "can't write" not in capsys.readouterr().err


def test_library_inside_the_data_folder_is_handed_over_with_it(started, monkeypatch, capsys):
    calls, owners, data = started
    (data / "library" / "Author").mkdir(parents=True)
    monkeypatch.setenv("BINDARR_LIBRARY_DIR", str(data / "library"))
    monkeypatch.setattr(container.os, "access", lambda p, m: False)
    container.main(["bindarr"])
    assert ("chown", data / "library" / "Author", 1000, 1000) in calls
    assert "can't write" not in capsys.readouterr().err


def test_only_bindarrs_own_files_are_handed_over(started):
    """Logs, backups and the database are Bindarr's; a downloads folder in /data isn't."""
    calls, owners, data = started
    for folder in ("logs", "backups", "downloads/done"):
        (data / folder).mkdir(parents=True)
    (data / "bindarr.db-wal").write_bytes(b"wal")
    (data / "logs" / "bindarr.log").write_bytes(b"log")
    (data / "backups" / "bindarr-1.db").write_bytes(b"db")
    (data / "downloads" / "done" / "book.epub").write_bytes(b"book")
    container.main(["bindarr"])
    chowned = {c[1] for c in calls if c[0] == "chown"}
    assert {data, data / "bindarr.db-wal", data / "logs", data / "logs" / "bindarr.log",
            data / "backups", data / "backups" / "bindarr-1.db"} <= chowned
    assert not any(str(p).startswith(str(data / "downloads")) for p in chowned)


def test_hardlinked_imports_keep_the_download_clients_owner(started):
    """A library file owned by the download client is its torrent under another name:
    handing it over would change the client's own copy too. Only root's files move."""
    calls, owners, data = started
    author = data / "library" / "Author"
    author.mkdir(parents=True)
    (author / "copied.epub").write_bytes(b"made by an old root image")
    (author / "linked.epub").write_bytes(b"hardlink of the client's file")
    for p in (data, data / "library"):
        owners[str(p)] = (1000, 1000)
    owners[str(author / "linked.epub")] = (1050, 100)  # the download client's user
    container.main(["bindarr"])
    chowned = {c[1] for c in calls if c[0] == "chown"}
    assert author / "copied.epub" in chowned and author in chowned
    assert author / "linked.epub" not in chowned


def test_a_second_start_changes_nothing(started):
    """Once handed over, a start with the client's files in the library chowns nothing."""
    calls, owners, data = started
    author = data / "library" / "Author"
    author.mkdir(parents=True)
    (author / "linked.epub").write_bytes(b"x")
    (data / "bindarr.db").write_bytes(b"db")
    for p in (data, data / "library", author, data / "bindarr.db"):
        owners[str(p)] = (1000, 1000)
    owners[str(author / "linked.epub")] = (1050, 100)
    container.main(["bindarr"])
    assert "chown" not in kinds(calls)
