import os
from pathlib import Path

import pytest

from jobagent.settings import Settings
from jobagent.storage import files
from jobagent.storage.files import (
    FileStore,
    FileStoreError,
    InvalidKeyError,
    KeyNotFoundError,
    LocalFileStore,
    file_store_from_settings,
    validate_key,
)

# chmod-based permission errors do not occur for root (e.g. inside some CI containers).
needs_non_root = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores file permissions"
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def store(root: Path) -> LocalFileStore:
    return LocalFileStore(root)


# --- read / write -------------------------------------------------------------------------


def test_put_then_get_round_trips_bytes(store):
    payload = bytes(range(256)) + "通知信".encode()

    store.put("alerts/msg-1.eml", payload)

    assert store.get("alerts/msg-1.eml") == payload


def test_put_creates_intermediate_directories(store, root):
    store.put("a/b/c/d.txt", b"x")

    assert (root / "a" / "b" / "c" / "d.txt").read_bytes() == b"x"


def test_put_overwrites_existing(store):
    store.put("k.txt", b"old")
    store.put("k.txt", b"new")

    assert store.get("k.txt") == b"new"


def test_put_empty_bytes(store):
    store.put("empty.bin", b"")

    assert store.exists("empty.bin")
    assert store.get("empty.bin") == b""


def test_put_rejects_non_bytes(store):
    with pytest.raises(TypeError):
        store.put("k.txt", "text")  # type: ignore[arg-type]


def test_root_is_created(tmp_path):
    LocalFileStore(tmp_path / "new" / "root")

    assert (tmp_path / "new" / "root").is_dir()


def test_get_missing_raises_key_not_found(store):
    with pytest.raises(KeyNotFoundError):
        store.get("nope.txt")


def test_get_directory_raises_key_not_found(store):
    store.put("alerts/x.eml", b"x")

    with pytest.raises(KeyNotFoundError):
        store.get("alerts")


def test_exists(store):
    assert not store.exists("a/b.txt")
    store.put("a/b.txt", b"x")
    assert store.exists("a/b.txt")
    assert not store.exists("a")


def test_put_where_a_directory_of_keys_exists_fails(store):
    store.put("a/b.txt", b"x")

    with pytest.raises(FileStoreError):
        store.put("a", b"y")
    assert store.get("a/b.txt") == b"x"


def test_put_below_an_existing_file_fails(store):
    store.put("a", b"x")

    with pytest.raises(FileStoreError):
        store.put("a/b.txt", b"y")
    assert store.get("a") == b"x"


# --- atomic writes ------------------------------------------------------------------------


def test_failed_write_keeps_old_content_and_leaves_no_temp_file(store, root, monkeypatch):
    store.put("k.txt", b"old")

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(files.os, "replace", boom)
    with pytest.raises(FileStoreError) as exc_info:
        store.put("k.txt", b"new")

    assert str(exc_info.value) == "cannot write key 'k.txt': OSError"

    assert store.get("k.txt") == b"old"
    assert os.listdir(root) == ["k.txt"]


def test_write_goes_through_temp_file_in_same_directory(store, root, monkeypatch):
    seen = []
    real_replace = os.replace

    def spy(src, dst):
        seen.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(files.os, "replace", spy)
    store.put("alerts/a.eml", b"x")

    [(src, dst)] = seen
    assert src.parent == dst.parent == (root / "alerts").resolve()
    assert src.name.startswith(".jobagent-tmp-")


def test_leftover_temp_files_are_not_listed(store, root):
    store.put("alerts/a.eml", b"x")
    (root / "alerts" / ".jobagent-tmp-abc").write_bytes(b"partial")

    assert store.list() == ["alerts/a.eml"]


# --- list ---------------------------------------------------------------------------------


def test_list_returns_sorted_keys(store):
    for key in ["b.txt", "alerts/2.eml", "alerts/1.eml", "pdf/r.pdf"]:
        store.put(key, b"x")

    assert store.list() == ["alerts/1.eml", "alerts/2.eml", "b.txt", "pdf/r.pdf"]


def test_list_with_prefix_is_a_plain_string_prefix(store):
    for key in ["alerts/1.eml", "alerts-old/2.eml", "pdf/r.pdf"]:
        store.put(key, b"x")

    assert store.list("alerts/") == ["alerts/1.eml"]
    assert store.list("alerts") == ["alerts-old/2.eml", "alerts/1.eml"]
    assert store.list("pdf/r.pdf") == ["pdf/r.pdf"]
    assert store.list("zzz") == []


def test_list_empty_store(store):
    assert store.list() == []


@pytest.mark.parametrize("prefix", ["../", "/etc", "a\\b", "a//", "a/../b", "\x00"])
def test_list_rejects_unsafe_prefix(store, prefix):
    with pytest.raises(InvalidKeyError):
        store.list(prefix)


# --- delete -------------------------------------------------------------------------------


def test_delete_removes_file(store):
    store.put("alerts/1.eml", b"x")
    store.put("alerts/2.eml", b"y")

    store.delete("alerts/1.eml")

    assert not store.exists("alerts/1.eml")
    assert store.list() == ["alerts/2.eml"]


def test_delete_prunes_empty_directories_but_not_root(store, root):
    store.put("a/b/c.txt", b"x")

    store.delete("a/b/c.txt")

    assert not (root / "a").exists()
    assert root.is_dir()


def test_delete_missing_raises_key_not_found(store):
    with pytest.raises(KeyNotFoundError):
        store.delete("nope.txt")


def test_delete_directory_raises_key_not_found(store):
    store.put("a/b.txt", b"x")

    with pytest.raises(KeyNotFoundError):
        store.delete("a")
    assert store.exists("a/b.txt")


# --- key validation and path escapes -------------------------------------------------------

UNSAFE_KEYS = {
    "empty": "",
    "dotdot": "..",
    "dotdot_prefix": "../secret.txt",
    "dotdot_middle": "alerts/../../secret.txt",
    "dotdot_end": "alerts/..",
    "dot_segment": "./a.txt",
    "absolute": "/etc/passwd",
    "backslash": "alerts\\a.eml",
    "backslash_dotdot": "..\\secret.txt",
    "nul": "alerts/a\x00.eml",
    "double_slash": "alerts//a.eml",
    "trailing_slash": "alerts/",
    "temp_name": "alerts/.jobagent-tmp-x",
    "uppercase": "cases/Report.pdf",
    "uppercase_dir": "Alerts/a.eml",
    "non_ascii_nfc": "caf\u00e9.txt",
    "non_ascii_nfd": "cafe\u0301.txt",
    "cjk": "pdf/履歷.pdf",
    "space": "alerts/a b.eml",
    "colon": "alerts/a:b.eml",
    "tab": "alerts/a\tb.eml",
    "newline": "alerts/a\nb.eml",
    "segment_too_long": "a" * 201,
    "key_too_long": "/".join(["a" * 200] * 5) + "/" + "b" * 20,  # 1025 characters
}


@pytest.mark.parametrize("key", UNSAFE_KEYS.values(), ids=UNSAFE_KEYS.keys())
@pytest.mark.parametrize("operation", ["put", "get", "exists", "delete"])
def test_unsafe_keys_rejected_by_every_operation(store, root, key, operation):
    args = (key, b"x") if operation == "put" else (key,)

    with pytest.raises(InvalidKeyError):
        getattr(store, operation)(*args)


def test_non_string_key_rejected():
    with pytest.raises(InvalidKeyError):
        validate_key(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "key",
    [
        "a",
        "alerts/18f2c0a9b1d3e4f5.eml",
        "pdf/2026/resume_42-v2.pdf",
        "a.b/c..d",
        "...",
        ".hidden",
        "a" * 200,
        "/".join(["a" * 200] * 5) + "/" + "b" * 19,  # exactly 1024 characters
    ],
)
def test_safe_keys_accepted(key):
    assert validate_key(key) == key


def test_symlinked_directory_escaping_root_is_rejected(store, root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    (root / "link").symlink_to(outside, target_is_directory=True)

    with pytest.raises(InvalidKeyError):
        store.get("link/secret.txt")
    with pytest.raises(InvalidKeyError):
        store.put("link/new.txt", b"x")
    with pytest.raises(InvalidKeyError):
        store.delete("link/secret.txt")
    with pytest.raises(InvalidKeyError):
        store.exists("link/secret.txt")
    assert not (outside / "new.txt").exists()
    assert (outside / "secret.txt").read_bytes() == b"secret"
    assert store.list() == []


def test_symlinked_file_escaping_root_is_rejected(store, root, tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_bytes(b"secret")
    (root / "leak.txt").symlink_to(outside)

    with pytest.raises(InvalidKeyError):
        store.get("leak.txt")
    with pytest.raises(InvalidKeyError):
        store.put("leak.txt", b"overwrite")
    assert outside.read_bytes() == b"secret"
    assert store.list() == []


def test_symlink_inside_root_is_allowed(store, root):
    store.put("real/a.txt", b"x")
    (root / "alias").symlink_to(root / "real", target_is_directory=True)

    assert store.get("alias/a.txt") == b"x"


def test_root_given_through_a_symlink_works(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "via").symlink_to(real, target_is_directory=True)
    store = LocalFileStore(tmp_path / "via")

    store.put("a.txt", b"x")

    assert (real / "a.txt").read_bytes() == b"x"
    assert store.list() == ["a.txt"]


# --- configuration -------------------------------------------------------------------------


def test_file_store_from_settings_uses_data_dir(tmp_path):
    settings = Settings(database_url="postgresql://u:p@db/x", data_dir=tmp_path / "d")

    store = file_store_from_settings(settings)

    assert isinstance(store, FileStore)
    store.put("k.txt", b"x")
    assert (tmp_path / "d" / "k.txt").read_bytes() == b"x"


def test_interface_does_not_expose_paths():
    public = [name for name in vars(FileStore) if not name.startswith("_")]

    assert sorted(public) == ["delete", "exists", "get", "list", "put"]


def test_case_variants_cannot_overwrite_each_other(store):
    # On case-insensitive file systems these would be the same file; only one is a valid key.
    store.put("cases/report.pdf", b"lower")

    with pytest.raises(InvalidKeyError):
        store.put("cases/Report.pdf", b"upper")
    assert store.get("cases/report.pdf") == b"lower"


def test_long_key_error_does_not_echo_the_key():
    with pytest.raises(InvalidKeyError) as exc_info:
        validate_key("x" * 5000)

    assert "x" * 50 not in str(exc_info.value)
    assert "5000" in str(exc_info.value)


def test_list_skips_files_whose_names_are_not_valid_keys(store, root):
    store.put("alerts/a.eml", b"x")
    (root / "alerts" / "Upper.eml").write_bytes(b"x")
    (root / "alerts" / "caf\u00e9.eml").write_bytes(b"x")
    (root / "notes with space.txt").write_bytes(b"x")

    assert store.list() == ["alerts/a.eml"]


@needs_non_root
def test_read_error_is_wrapped_without_host_path(store, root):
    store.put("alerts/a.eml", b"x")
    (root / "alerts" / "a.eml").chmod(0)
    try:
        with pytest.raises(FileStoreError) as exc_info:
            store.get("alerts/a.eml")
    finally:
        (root / "alerts" / "a.eml").chmod(0o600)

    message = str(exc_info.value)
    assert message == "cannot read key 'alerts/a.eml': Permission denied"
    assert str(root) not in message
    assert exc_info.value.__cause__ is None


@needs_non_root
def test_directory_creation_error_is_wrapped_without_host_path(store, root):
    store.put("locked/a.eml", b"x")
    (root / "locked").chmod(0o500)
    try:
        with pytest.raises(FileStoreError) as exc_info:
            store.put("locked/sub/b.eml", b"y")
    finally:
        (root / "locked").chmod(0o700)

    assert str(exc_info.value) == "cannot write key 'locked/sub/b.eml': Permission denied"


@needs_non_root
def test_temp_file_creation_error_is_wrapped(store, root):
    store.put("locked/a.eml", b"x")
    (root / "locked").chmod(0o500)
    try:
        with pytest.raises(FileStoreError) as exc_info:
            store.put("locked/b.eml", b"y")
    finally:
        (root / "locked").chmod(0o700)

    assert str(exc_info.value) == "cannot write key 'locked/b.eml': Permission denied"
    assert str(root) not in str(exc_info.value)


@needs_non_root
def test_delete_error_is_wrapped_without_host_path(store, root):
    store.put("locked/a.eml", b"x")
    (root / "locked").chmod(0o500)
    try:
        with pytest.raises(FileStoreError) as exc_info:
            store.delete("locked/a.eml")
    finally:
        (root / "locked").chmod(0o700)

    assert str(exc_info.value) == "cannot delete key 'locked/a.eml': Permission denied"
    assert store.exists("locked/a.eml")


def test_write_error_during_fsync_is_wrapped(store, root, monkeypatch):
    def full(fd):
        raise OSError(28, "No space left on device", str(root / "k.txt"))

    monkeypatch.setattr(files.os, "fsync", full)
    with pytest.raises(FileStoreError) as exc_info:
        store.put("k.txt", b"x")

    assert str(exc_info.value) == "cannot write key 'k.txt': No space left on device"
    assert str(root) not in str(exc_info.value)
    assert store.list() == []
    assert os.listdir(root) == []


def test_symlink_loop_is_a_file_store_error(store, root):
    (root / "loop").symlink_to(root / "loop")

    with pytest.raises(FileStoreError) as exc_info:
        store.get("loop/a.txt")

    assert str(root) not in str(exc_info.value)


def test_list_skips_self_referencing_symlink(store, root):
    store.put("alerts/a.eml", b"x")
    (root / "alerts" / "loop.eml").symlink_to(root / "alerts" / "loop.eml")
    (root / "pair-a").symlink_to(root / "pair-b")
    (root / "pair-b").symlink_to(root / "pair-a")

    assert store.list() == ["alerts/a.eml"]
    assert store.list("alerts/") == ["alerts/a.eml"]
