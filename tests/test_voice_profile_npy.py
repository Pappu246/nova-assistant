"""BUG-03: the voice profile is stored as .npy (no pickle); old .pkl is migrated once.

Loading a pickle can run arbitrary code, so whoever could replace
boss_voice.pkl could run code inside NOVA. Now:
- register_voice() writes boss_voice.npy with allow_pickle=False (atomic,
  owner-only, read back);
- the loader reads .npy with allow_pickle=False only;
- an old boss_voice.pkl is read ONCE through an unpickler that can only rebuild
  numpy arrays, converted to .npy, and renamed to boss_voice.pkl.migrated.

All files live in tmp_path (conftest also redirects the real paths).
"""
import ast
import io
import os
import pickle
from pathlib import Path

import numpy as np
import pytest

import voice_id

ROOT = Path(__file__).resolve().parents[1]
VEC = np.linspace(0.1, 1.0, 192, dtype=np.float32)


@pytest.fixture
def paths(monkeypatch, tmp_path):
    folder = tmp_path / "voice"           # own folder: other fixtures also use tmp_path
    folder.mkdir()
    p = {"npy": folder / "boss_voice.npy", "pkl": folder / "boss_voice.pkl",
         "migrated": folder / "boss_voice.pkl.migrated"}
    monkeypatch.setattr(voice_id, "VOICE_DB", str(p["npy"]))
    monkeypatch.setattr(voice_id, "LEGACY_VOICE_DB", str(p["pkl"]))
    monkeypatch.setattr(voice_id, "MIGRATED_VOICE_DB", str(p["migrated"]))
    return p


def _unit(v):
    v = np.asarray(v, dtype=np.float64).reshape(-1)
    return v / np.linalg.norm(v)


class _Remove:
    """A pickle that would delete `path` when unpickled by a plain pickle.load."""

    def __init__(self, path):
        self.path = str(path)

    def __reduce__(self):
        return (os.remove, (self.path,))


# ---------------- register_voice ----------------

def test_register_writes_npy_not_pickle(paths, monkeypatch):
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: VEC.copy())
    assert voice_id.register_voice(np.zeros(16000, dtype=np.int16)) is True
    data = paths["npy"].read_bytes()
    assert data.startswith(b"\x93NUMPY")
    loaded = np.load(io.BytesIO(data), allow_pickle=False)
    assert np.allclose(loaded, _unit(VEC))
    assert not paths["pkl"].exists() and not paths["migrated"].exists()
    assert voice_id.is_enrolled() and voice_id.profile_usable()
    assert [p.name for p in paths["npy"].parent.iterdir()] == ["boss_voice.npy"]   # no tmp left


def test_register_retires_an_old_pickle(paths, monkeypatch):
    old = pickle.dumps(np.ones(192, dtype=np.float32))
    paths["pkl"].write_bytes(old)
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: VEC.copy())
    assert voice_id.register_voice(np.zeros(16000, dtype=np.int16)) is True
    assert not paths["pkl"].exists() and paths["migrated"].read_bytes() == old
    assert np.allclose(voice_id._load_profile(), _unit(VEC))


def test_retired_copy_is_restricted_before_rename(paths, monkeypatch):
    import file_security
    calls = []

    def fake_harden(path, *a, **k):
        calls.append(os.path.basename(path))
        return True, "test"

    paths["pkl"].write_bytes(pickle.dumps(VEC.copy()))
    monkeypatch.setattr(file_security, "harden_file", fake_harden)
    assert voice_id._load_profile() is not None
    assert "boss_voice.pkl" in calls                   # the old file itself, before the rename
    assert paths["migrated"].exists() and not paths["pkl"].exists()


@pytest.mark.parametrize("legacy_harden", [
    lambda *_a, **_k: (False, "chmod-weak"),
    lambda *_a, **_k: (_ for _ in ()).throw(OSError("icacls")),
])
def test_unprotectable_old_copy_is_deleted_not_kept(paths, monkeypatch, legacy_harden):
    import file_security
    real = file_security.harden_file

    def harden(path, *a, **k):
        if os.path.basename(path) == "boss_voice.pkl":
            return legacy_harden(path)
        return real(path, *a, **k)

    paths["pkl"].write_bytes(pickle.dumps(VEC.copy()))
    monkeypatch.setattr(file_security, "harden_file", harden)
    assert voice_id._load_profile() is not None
    assert paths["npy"].exists()
    assert not paths["pkl"].exists() and not paths["migrated"].exists()


@pytest.mark.parametrize("emb", [None, np.ones(7, dtype=np.float32),
                                 np.zeros(192, dtype=np.float32),
                                 np.full(192, np.nan, dtype=np.float32)])
def test_register_refuses_unusable_embedding(paths, monkeypatch, emb):
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: emb)
    assert voice_id.register_voice(np.zeros(16000, dtype=np.int16)) is False
    assert not paths["npy"].exists()


def test_profile_is_hardened_before_it_becomes_visible(paths, monkeypatch):
    import file_security
    seen = []

    def fake_harden(path, *a, **k):
        seen.append((path, os.path.exists(str(paths["npy"])), os.path.getsize(path)))
        return True, "test"

    monkeypatch.setattr(file_security, "harden_file", fake_harden)
    assert voice_id._save_profile(VEC) is True
    assert len(seen) == 1
    tmp_path, final_existed, size_at_harden = seen[0]
    assert tmp_path.startswith(str(paths["npy"]) + ".tmp-") and final_existed is False
    assert size_at_harden == 0, "restricted BEFORE any voice-print byte was written"


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_tmp_is_created_owner_only_on_posix(paths, monkeypatch):
    import file_security
    import stat
    modes = []

    def fake_harden(path, *a, **k):
        modes.append(stat.S_IMODE(os.stat(path).st_mode))
        return True, "test"

    monkeypatch.setattr(file_security, "harden_file", fake_harden)
    old_umask = os.umask(0)
    try:
        assert voice_id._save_profile(VEC) is True
    finally:
        os.umask(old_umask)
    assert modes == [0o600]


def test_existing_tmp_name_is_never_reused(paths, monkeypatch):
    """O_EXCL + random suffix: a pre-planted tmp file is not written through."""
    planted = []
    real_open = os.open

    def spy_open(path, flags, *a):
        # os.open is global: on Windows the icacls subprocess also uses it
        # (e.g. for os.devnull), so only look at the profile's tmp file.
        if str(path).startswith(str(paths["npy"]) + ".tmp-"):
            planted.append(path)
            assert flags & os.O_EXCL
        return real_open(path, flags, *a)

    monkeypatch.setattr(voice_id.os, "open", spy_open)
    assert voice_id._save_profile(VEC) is True
    assert voice_id._save_profile(VEC) is True
    assert len(set(planted)) == 2


@pytest.mark.parametrize("harden", [
    lambda *_a, **_k: (False, "chmod-weak"),          # Windows ACL failed
    lambda *_a, **_k: (False, ""),
    lambda *_a, **_k: (_ for _ in ()).throw(OSError("icacls missing")),
])
def test_hardening_failure_publishes_nothing(paths, monkeypatch, capsys, harden):
    """Biometric data: no restricted permissions -> no profile file at all."""
    import file_security
    monkeypatch.setattr(file_security, "harden_file", harden)
    assert voice_id._save_profile(VEC) is False
    assert "permissions not restricted" in capsys.readouterr().out
    assert list(paths["npy"].parent.iterdir()) == []          # no profile, no tmp


def test_register_fails_and_keeps_old_pickle_when_hardening_fails(paths, monkeypatch):
    import file_security
    old = pickle.dumps(np.ones(192, dtype=np.float32))
    paths["pkl"].write_bytes(old)
    monkeypatch.setattr(file_security, "harden_file", lambda *_a, **_k: (False, "chmod-weak"))
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: VEC.copy())
    assert voice_id.register_voice(np.zeros(16000, dtype=np.int16)) is False
    assert not paths["npy"].exists() and paths["pkl"].read_bytes() == old
    assert not paths["migrated"].exists()


def test_migration_with_hardening_failure_retries_next_start(paths, monkeypatch):
    import file_security
    old = pickle.dumps(VEC.copy())
    paths["pkl"].write_bytes(old)
    monkeypatch.setattr(file_security, "harden_file", lambda *_a, **_k: (False, "chmod-weak"))
    assert np.allclose(voice_id._load_profile(), _unit(VEC))     # this run still works
    assert not paths["npy"].exists() and paths["pkl"].read_bytes() == old
    monkeypatch.setattr(file_security, "harden_file", lambda *_a, **_k: (True, "acls"))
    assert voice_id._load_profile() is not None
    assert not paths["npy"].exists()                              # no retry in the same run
    monkeypatch.setattr(voice_id, "_legacy_cache", None)          # = NOVA restarted
    assert voice_id._load_profile() is not None
    assert paths["npy"].exists() and paths["migrated"].read_bytes() == old


def test_failed_replace_leaves_no_tmp_and_no_profile(paths, monkeypatch):
    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(voice_id.os, "replace", boom)
    assert voice_id._save_profile(VEC) is False
    assert list(paths["npy"].parent.iterdir()) == []


def test_read_back_mismatch_is_a_failed_save(paths, monkeypatch):
    monkeypatch.setattr(voice_id, "_read_npy", lambda _p: np.ones(192))
    assert voice_id._save_profile(VEC) is False
    monkeypatch.setattr(voice_id, "_read_npy", lambda _p: (_ for _ in ()).throw(OSError("io")))
    assert voice_id._save_profile(VEC) is False


# ---------------- legacy migration ----------------

def _numpy1_style(arr):
    """Protocol-2 pickle as written by numpy 1.x (numpy.core.multiarray path)."""
    data = pickle.dumps(arr, protocol=2)
    return data.replace(b"numpy._core.multiarray", b"numpy.core.multiarray")


@pytest.mark.parametrize("make", [
    lambda a: pickle.dumps(a, protocol=2),
    lambda a: pickle.dumps(a, protocol=4),
    lambda a: pickle.dumps(a, protocol=5),
    lambda a: pickle.dumps(a.reshape(1, 1, 192), protocol=4),
    _numpy1_style,
])
def test_old_pickle_is_migrated_once(paths, monkeypatch, make):
    old = make(VEC.copy())
    paths["pkl"].write_bytes(old)
    assert voice_id.is_enrolled() is True
    first = voice_id._load_profile()
    assert first is not None and np.allclose(first, _unit(VEC))
    assert paths["npy"].read_bytes().startswith(b"\x93NUMPY")
    assert not paths["pkl"].exists() and paths["migrated"].read_bytes() == old

    def no_pickle(*_a, **_k):
        raise AssertionError("the pickle must never be read again")

    monkeypatch.setattr(voice_id, "_read_legacy_pickle", no_pickle)
    assert np.allclose(voice_id._load_profile(), first)


def test_migration_through_startup_readiness(paths, monkeypatch):
    import voice_auth
    paths["pkl"].write_bytes(pickle.dumps(VEC.copy()))
    monkeypatch.setattr(voice_id, "_SB", True)
    monkeypatch.setattr(voice_id, "get_classifier", lambda: object())
    assert voice_auth.readiness() == (True, "")
    assert paths["npy"].exists() and paths["migrated"].exists()


@pytest.mark.parametrize("payload", [
    lambda s: pickle.dumps(_Remove(s)),
    lambda s: pickle.dumps([_Remove(s)]),
    lambda s: pickle.dumps(np.array([_Remove(s)], dtype=object)),
    lambda s: pickle.dumps(_Remove(s), protocol=0),
])
def test_malicious_pickle_never_runs(paths, payload, tmp_path):
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("still here", encoding="utf-8")
    data = payload(sentinel)
    paths["pkl"].write_bytes(data)
    assert voice_id._load_profile() is None
    assert voice_id.profile_usable() is False
    assert sentinel.read_text(encoding="utf-8") == "still here"
    assert paths["pkl"].read_bytes() == data               # left in place, untouched
    assert not paths["npy"].exists() and not paths["migrated"].exists()


@pytest.mark.parametrize("obj", ["text", {"emb": [1, 2]}, np.ones(7, dtype=np.float32),
                                 np.zeros(192, dtype=np.float32)])
def test_unusable_old_pickle_is_not_migrated(paths, obj):
    data = pickle.dumps(obj)
    paths["pkl"].write_bytes(data)
    assert voice_id._load_profile() is None
    assert paths["pkl"].read_bytes() == data and not paths["npy"].exists()


def test_broken_npy_never_falls_back_to_old_pickle(paths):
    paths["npy"].write_bytes(b"\x93NUMPY broken")
    good_old = pickle.dumps(VEC.copy())
    paths["pkl"].write_bytes(good_old)
    assert voice_id._load_profile() is None
    assert paths["pkl"].read_bytes() == good_old and not paths["migrated"].exists()


def test_npy_containing_pickled_objects_is_refused(paths, tmp_path):
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("x", encoding="utf-8")
    buf = io.BytesIO()
    np.save(buf, np.array([_Remove(sentinel)], dtype=object), allow_pickle=True)
    paths["npy"].write_bytes(buf.getvalue())
    assert voice_id._load_profile() is None
    assert sentinel.exists()


@pytest.mark.parametrize("which", ["npy", "pkl"])
def test_oversized_profile_is_refused_before_parsing(paths, monkeypatch, which):
    paths[which].write_bytes(b"\0" * (voice_id._MAX_PROFILE_BYTES + 1))
    monkeypatch.setattr(voice_id.np, "load",
                        lambda *_a, **_k: pytest.fail("must not parse an oversized file"))
    monkeypatch.setattr(voice_id._LegacyProfileUnpickler, "load",
                        lambda *_a, **_k: pytest.fail("must not parse an oversized file"))
    assert voice_id._load_profile() is None


def test_npy_save_failure_still_uses_old_profile_this_run(paths, monkeypatch):
    old = pickle.dumps(VEC.copy())
    paths["pkl"].write_bytes(old)
    monkeypatch.setattr(voice_id, "_save_profile", lambda _v: False)
    assert np.allclose(voice_id._load_profile(), _unit(VEC))
    assert paths["pkl"].read_bytes() == old and not paths["migrated"].exists()


def test_rename_failure_keeps_npy_authoritative(paths, monkeypatch):
    paths["pkl"].write_bytes(pickle.dumps(VEC.copy()))
    real_replace = os.replace

    def picky(src, dst):
        if str(dst) == str(paths["migrated"]):
            raise PermissionError("locked")
        return real_replace(src, dst)

    monkeypatch.setattr(voice_id.os, "replace", picky)
    assert voice_id._load_profile() is not None
    assert paths["npy"].exists() and paths["pkl"].exists()
    monkeypatch.setattr(voice_id, "_read_legacy_pickle",
                        lambda *_a: pytest.fail("npy exists: pickle must be ignored"))
    assert voice_id._load_profile() is not None


# ---------------- enrolment state / reset ----------------

def test_is_enrolled_states(paths):
    assert voice_id.is_enrolled() is False and voice_id.has_voice() is False
    paths["pkl"].write_bytes(b"x")
    assert voice_id.is_enrolled() is True
    paths["pkl"].unlink()
    paths["migrated"].write_bytes(b"x")
    assert voice_id.is_enrolled() is False        # a retired pickle is not a profile
    paths["npy"].write_bytes(b"x")
    assert voice_id.is_enrolled() is True and voice_id.has_voice() is True


def test_reset_removes_every_profile_file(paths):
    for p in paths.values():
        p.write_bytes(b"x")
    assert voice_id.reset_voice() is True
    assert not any(p.exists() for p in paths.values())
    assert voice_id.reset_voice() is False


def test_is_boss_with_only_old_pickle_migrates_then_compares(paths, monkeypatch):
    paths["pkl"].write_bytes(pickle.dumps(VEC.copy()))
    monkeypatch.setattr(voice_id, "_embed", lambda *_a, **_k: VEC.copy())
    assert voice_id.is_boss(np.zeros(16000, dtype=np.int16)) is True
    assert paths["npy"].exists()


# ---------------- static guarantees ----------------

def test_source_never_calls_plain_pickle_load():
    tree = ast.parse((ROOT / "voice_id.py").read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "pickle" \
                    and node.func.attr in ("load", "loads", "dump", "dumps", "Unpickler"):
                bad.append(node.func.attr)
            if node.func.attr in ("load", "save") and isinstance(node.func.value, ast.Name) \
                    and node.func.value.id == "np":
                kw = {k.arg: k.value for k in node.keywords}
                assert "allow_pickle" in kw and isinstance(kw["allow_pickle"], ast.Constant) \
                    and kw["allow_pickle"].value is False, ast.dump(node)
    assert bad == [], bad


def test_restricted_unpickler_allows_only_array_rebuilders():
    allowed = voice_id._LEGACY_PICKLE_ALLOWED
    modules = {m for m, _n in allowed}
    assert modules <= {"numpy", "numpy.core.multiarray", "numpy._core.multiarray",
                       "numpy.core.numeric", "numpy._core.numeric", "_codecs"}
    for bad in (("os", "system"), ("builtins", "eval"), ("builtins", "exec"),
                ("subprocess", "Popen"), ("builtins", "getattr"), ("numpy", "load")):
        assert bad not in allowed
        with pytest.raises(pickle.UnpicklingError):
            voice_id._LegacyProfileUnpickler(io.BytesIO(b"")).find_class(*bad)


def test_conftest_redirects_real_profile_paths():
    for name in ("VOICE_DB", "LEGACY_VOICE_DB", "MIGRATED_VOICE_DB"):
        assert not str(getattr(voice_id, name)).startswith(str(ROOT)), name


def test_gitignore_covers_every_profile_file():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for rule in ("boss_voice.npy", "boss_voice.pkl", "boss_voice.pkl.migrated", "*.npy.tmp-*"):
        assert rule in lines, rule


def test_persistent_ids_are_refused():
    with pytest.raises(pickle.UnpicklingError, match="persistent"):
        voice_id._LegacyProfileUnpickler(io.BytesIO(b"Pany-id\n.")).load()


def test_every_test_gets_its_own_profile_paths(tmp_path):
    """Per-test isolation (not only the collection-level redirect)."""
    for name in ("VOICE_DB", "LEGACY_VOICE_DB", "MIGRATED_VOICE_DB"):
        assert str(getattr(voice_id, name)).startswith(str(tmp_path)), name



# ---------------- .npy header checks (no allocation from the header) ----------------

def _npy_bytes(header_dict, data=b"", version=(1, 0)):
    from numpy.lib import format as npy_format
    buf = io.BytesIO()
    if version == (1, 0):
        npy_format.write_array_header_1_0(buf, header_dict)
    else:
        npy_format.write_array_header_2_0(buf, header_dict)
    return buf.getvalue() + data


@pytest.mark.parametrize("header,data", [
    ({"descr": "<f8", "fortran_order": False, "shape": (10 ** 12,)}, b"\0" * 1536),   # huge claim
    ({"descr": "<f8", "fortran_order": False, "shape": (2 ** 31, 2 ** 31)}, b""),
    ({"descr": "|O", "fortran_order": False, "shape": (192,)}, b"\0" * 1536),
    ({"descr": "<i4", "fortran_order": False, "shape": (192,)}, b"\0" * 768),
    ({"descr": [("a", "<f8")], "fortran_order": False, "shape": (192,)}, b"\0" * 1536),
    ({"descr": "<f8", "fortran_order": False, "shape": (191,)}, b"\0" * 1528),
    ({"descr": "<f8", "fortran_order": False, "shape": (192,)}, b"\0" * 1535),       # short
    ({"descr": "<f8", "fortran_order": False, "shape": (192,)}, b"\0" * 1537),       # trailing
    ({"descr": "<f2", "fortran_order": False, "shape": (192,)}, b"\0" * 384),
])
def test_bad_npy_header_is_refused_without_allocating(paths, monkeypatch, header, data):
    paths["npy"].write_bytes(_npy_bytes(header, data))
    monkeypatch.setattr(voice_id.np, "load", lambda *_a, **_k: pytest.fail("np.load must not be used"))
    monkeypatch.setattr(voice_id.np, "empty", lambda *_a, **_k: pytest.fail("no allocation from header"))
    assert voice_id._load_profile() is None


_REAL = VEC.astype("<f8").tobytes()            # non-zero data: only the header check can refuse


@pytest.mark.parametrize("header,data,why", [
    ({"descr": "<f8", "fortran_order": False, "shape": (10 ** 12,)}, _REAL, "shape"),
    ({"descr": "<f8", "fortran_order": False, "shape": (96, 3)}, _REAL, "shape"),
    ({"descr": "<i8", "fortran_order": False, "shape": (192,)}, _REAL, "dtype"),
    ({"descr": "<c8", "fortran_order": False, "shape": (192,)}, _REAL, "dtype"),
    ({"descr": "<f8", "fortran_order": False, "shape": (192,)}, _REAL[:-8], "length"),
    ({"descr": "<f8", "fortran_order": False, "shape": (192,)}, _REAL + _REAL[:8], "length"),
])
def test_read_npy_rejects_by_header(paths, header, data, why):
    paths["npy"].write_bytes(_npy_bytes(header, data))
    with pytest.raises(ValueError, match=why):
        voice_id._read_npy(str(paths["npy"]))


@pytest.mark.parametrize("descr,shape,version", [
    ("<f8", (192,), (1, 0)), ("<f4", (192,), (1, 0)), (">f8", (1, 1, 192), (1, 0)),
    ("<f8", (192,), (2, 0)),
])
def test_good_npy_variants_load(paths, descr, shape, version):
    vec = VEC.astype(np.dtype(descr))
    header = {"descr": descr, "fortran_order": False, "shape": shape}
    paths["npy"].write_bytes(_npy_bytes(header, vec.tobytes(), version))
    assert np.allclose(voice_id._load_profile(), _unit(VEC))


def test_unknown_npy_version_is_refused(paths):
    data = bytearray(_npy_bytes({"descr": "<f8", "fortran_order": False, "shape": (192,)},
                                VEC.astype("<f8").tobytes()))
    data[6:8] = bytes([9, 0])
    paths["npy"].write_bytes(bytes(data))
    assert voice_id._load_profile() is None


def test_npy_reader_does_not_call_np_load():
    src = (ROOT / "voice_id.py").read_text(encoding="utf-8")
    assert "np.load(" not in src


# ---------------- one attempt per run ----------------

def test_failed_save_is_not_retried_on_every_voice_check(paths, monkeypatch):
    paths["pkl"].write_bytes(pickle.dumps(VEC.copy()))
    reads, saves = [], []
    real_read = voice_id._read_legacy_pickle
    monkeypatch.setattr(voice_id, "_read_legacy_pickle", lambda p: reads.append(p) or real_read(p))
    monkeypatch.setattr(voice_id, "_save_profile", lambda v: saves.append(1) or False)
    for _ in range(5):
        assert np.allclose(voice_id._load_profile(), _unit(VEC))
    assert len(reads) == 1 and len(saves) == 1


def test_cached_vector_is_a_copy(paths, monkeypatch):
    paths["pkl"].write_bytes(pickle.dumps(VEC.copy()))
    monkeypatch.setattr(voice_id, "_save_profile", lambda v: False)
    for _ in range(3):
        got = voice_id._load_profile()
        assert np.allclose(got, _unit(VEC))
        got[:] = 0                                     # a caller scribbling on it


def test_refused_pickle_is_parsed_once_per_run(paths, monkeypatch, tmp_path):
    sentinel = tmp_path / "s.txt"
    sentinel.write_text("x", encoding="utf-8")
    paths["pkl"].write_bytes(pickle.dumps(_Remove(sentinel)))
    reads = []
    real_read = voice_id._read_legacy_pickle
    monkeypatch.setattr(voice_id, "_read_legacy_pickle", lambda p: reads.append(p) or real_read(p))
    for _ in range(4):
        assert voice_id._load_profile() is None
    assert len(reads) == 1 and sentinel.exists()


def test_changed_old_file_is_tried_again(paths, monkeypatch):
    paths["pkl"].write_bytes(pickle.dumps("not a vector"))
    assert voice_id._load_profile() is None
    paths["pkl"].write_bytes(pickle.dumps(VEC.copy()) + b"")       # different size/mtime
    os.utime(paths["pkl"], ns=(1, 1))
    assert voice_id._load_profile() is not None
    assert paths["npy"].exists()
