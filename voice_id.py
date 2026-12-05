"""
NOVA Voice ID v3 - speechbrain ECAPA.

Profile storage (BUG-03): the voice print lives in `boss_voice.npy`, written and
read with numpy's `allow_pickle=False`, so loading it can never run code. An
old `boss_voice.pkl` is read ONCE through a restricted unpickler that only
rebuilds plain numpy arrays (any other global is refused), converted to
`boss_voice.npy`, and renamed to `boss_voice.pkl.migrated`. After that the
pickle is never loaded again.
"""
import os
import pickle
import numpy as np

try:
    import torch
    from speechbrain.inference.speaker import EncoderClassifier
    _SB = True
except Exception as e:
    print(f"[voice_id] speechbrain import fail: {e}")
    _SB = False

_HERE = os.path.dirname(os.path.abspath(__file__))
VOICE_DB = os.path.join(_HERE, "boss_voice.npy")            # current profile (no pickle)
LEGACY_VOICE_DB = os.path.join(_HERE, "boss_voice.pkl")     # old pickle, migrated once
MIGRATED_VOICE_DB = LEGACY_VOICE_DB + ".migrated"          # old pickle after migration
# A 192-value profile is ~1.6 KB (npy) / ~1 KB (pickle). Anything far bigger is
# not a voice print and is refused before parsing.
_MAX_PROFILE_BYTES = 64 * 1024
# speechbrain/spkrec-ecapa-voxceleb speaker embeddings have exactly 192 values.
PROFILE_DIM = 192

# Cosine similarity a voice must EXCEED to count as Boss. Measured on Boss's PC
# (Dec 2026, Realtek mic, fresh registration): Boss 0.50-0.68, other people
# 0.17-0.34, background/NOVA's own voice below 0.10. The old 0.25 let other
# people through. NOVA_VOICE_THRESHOLD may only make the check STRICTER: values
# below this floor (or unreadable values) are ignored.
VOICE_MATCH_THRESHOLD = 0.40
_MAX_VOICE_THRESHOLD = 0.95
_classifier = None


def match_threshold():
    """Similarity threshold in use: the floor, or a stricter NOVA_VOICE_THRESHOLD."""
    raw = os.environ.get("NOVA_VOICE_THRESHOLD", "").strip()
    if not raw:
        return VOICE_MATCH_THRESHOLD
    try:
        value = float(raw)
    except ValueError:
        return VOICE_MATCH_THRESHOLD
    if not np.isfinite(value):
        return VOICE_MATCH_THRESHOLD
    return min(max(value, VOICE_MATCH_THRESHOLD), _MAX_VOICE_THRESHOLD)


def get_classifier():
    global _classifier
    if _classifier is None and _SB:
        try:
            print("[voice_id] Model load ho raha hai...")
            _classifier = EncoderClassifier.from_hparams(
                source="speechbrain/spkrec-ecapa-voxceleb",
                savedir=os.path.join(
                    os.path.expanduser("~"),
                    "AppData", "Local", "nova_speechbrain"
                ),
                run_opts={"device": "cpu"},
            )
            print("[voice_id] Ready")
        except Exception as e:
            print(f"[voice_id] load fail: {e}")
    return _classifier


def _embed(audio_np, sample_rate=16000):
    clf = get_classifier()
    if clf is None:
        return None
    audio_float = audio_np.astype(np.float32) / 32768.0
    if len(audio_float.shape) > 1:
        audio_float = audio_float.flatten()
    try:
        wav = torch.from_numpy(audio_float).unsqueeze(0)
        emb = clf.encode_batch(wav)
        return emb.squeeze().detach().numpy()
    except Exception as e:
        print(f"[voice_id] embed fail: {e}")
        return None


def register_voice(audio_np, sample_rate=16000):
    emb = _embed(audio_np, sample_rate)
    if emb is None:
        return False
    vec = _validated(emb, "new embedding")
    if vec is None or not _save_profile(vec):
        return False
    _retire_legacy()     # a fresh registration must never be overridden by the old pickle
    return True


# ---- profile file I/O (no pickle for the current format) ----

# Exactly the callables numpy itself uses to pickle a plain ndarray (numpy 1.x
# and 2.x module paths). Nothing else - no os/subprocess/builtins/eval.
_LEGACY_PICKLE_ALLOWED = frozenset({
    ("numpy.core.multiarray", "_reconstruct"),
    ("numpy._core.multiarray", "_reconstruct"),
    ("numpy.core.numeric", "_frombuffer"),
    ("numpy._core.numeric", "_frombuffer"),
    ("numpy", "ndarray"),
    ("numpy", "dtype"),
    ("_codecs", "encode"),     # protocol 0-2 store bytes as _codecs.encode(text, "latin1")
})


class _LegacyProfileUnpickler(pickle.Unpickler):
    """Unpickler for the old boss_voice.pkl that can only rebuild numpy arrays."""

    def find_class(self, module, name):
        if (module, name) in _LEGACY_PICKLE_ALLOWED:
            return super().find_class(module, name)
        raise pickle.UnpicklingError("blocked global in voice profile: %s.%s" % (module, name))

    def persistent_load(self, pid):
        raise pickle.UnpicklingError("persistent ids are not allowed in a voice profile")


def _read_limited(path):
    if os.path.getsize(path) > _MAX_PROFILE_BYTES:
        raise ValueError("profile file too large")
    with open(path, "rb") as f:
        data = f.read(_MAX_PROFILE_BYTES + 1)
    if len(data) > _MAX_PROFILE_BYTES:
        raise ValueError("profile file too large")
    return data


def _read_npy(path):
    """Parse a .npy profile WITHOUT np.load: the header is checked first, so a
    crafted header can neither allocate a huge array nor carry objects."""
    import io
    import math
    from numpy.lib import format as npy_format
    fp = io.BytesIO(_read_limited(path))
    version = npy_format.read_magic(fp)
    if version == (1, 0):
        shape, _fortran, dtype = npy_format.read_array_header_1_0(fp)
    elif version == (2, 0):
        shape, _fortran, dtype = npy_format.read_array_header_2_0(fp)
    else:
        raise ValueError("unsupported .npy version %r" % (version,))
    if dtype.hasobject or dtype.kind != "f" or dtype.itemsize not in (4, 8):
        raise ValueError("profile dtype must be float32/float64")
    if (not isinstance(shape, tuple) or len(shape) > 4
            or any(not isinstance(d, int) or d < 0 for d in shape)
            or math.prod(shape) != PROFILE_DIM):
        raise ValueError("profile shape must hold exactly %d values" % PROFILE_DIM)
    data = fp.read()
    if len(data) != PROFILE_DIM * dtype.itemsize:
        raise ValueError("profile data length does not match its header")
    return np.frombuffer(data, dtype=dtype).copy()


def _read_legacy_pickle(path):
    import io
    return _LegacyProfileUnpickler(io.BytesIO(_read_limited(path))).load()


def _validated(raw, what):
    """float64 unit vector of exactly PROFILE_DIM values, or None (with a reason)."""
    try:
        arr = np.asarray(raw, dtype=np.float64).reshape(-1)
    except Exception as e:
        print(f"[voice_id] {what} unusable: {type(e).__name__}")
        return None
    if arr.size != PROFILE_DIM:
        print(f"[voice_id] {what} unusable: {arr.size} values, {PROFILE_DIM} chahiye")
        return None
    unit = _unit(arr)
    if unit is None:
        print(f"[voice_id] {what} unusable (non-finite / zero / overflowing norm)")
        return None
    return unit


def _save_profile(vec):
    """Write `vec` to VOICE_DB atomically (tmp + replace), owner-only, then read it back.

    The voice print is biometric data: if the tmp file cannot be restricted to
    the current user (Windows ACL / POSIX chmod), it is deleted and nothing is
    published (fail closed).
    """
    import secrets
    arr = np.asarray(vec, dtype=np.float64).reshape(-1)
    tmp = "%s.tmp-%d-%s" % (VOICE_DB, os.getpid(), secrets.token_hex(4))
    try:
        # Create the tmp file EMPTY and exclusively (owner-only mode on POSIX),
        # restrict it (Windows ACL / chmod) and only THEN write the voice print:
        # no other account can read the bytes at any moment.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        os.close(fd)
        if not _harden(tmp):
            raise PermissionError("profile permissions not restricted")
        with open(tmp, "r+b") as f:
            np.save(f, arr, allow_pickle=False)
            f.truncate()
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, VOICE_DB)
    except Exception as e:
        print(f"[voice_id] profile save fail: {type(e).__name__}: {str(e)[:80]}")
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    try:
        back = _validated(_read_npy(VOICE_DB), "saved profile")
    except Exception as e:
        print(f"[voice_id] saved profile read-back fail: {type(e).__name__}")
        return False
    if back is None or not np.allclose(back, arr / np.linalg.norm(arr)):
        print("[voice_id] saved profile read-back mismatch")
        return False
    return True


def _harden(path):
    """Owner-only permissions for `path` (Windows ACL / POSIX chmod); True only on success."""
    try:
        import file_security
        hardened, how = file_security.harden_file(path)
    except Exception as e:
        hardened, how = False, type(e).__name__
    if not hardened:
        print(f"[voice_id] permissions not restricted for {os.path.basename(path)} ({how or 'fail'})")
    return bool(hardened)


def _retire_legacy():
    """Old pickle -> boss_voice.pkl.migrated (owner-only), so it is never loaded again.

    The old writer never restricted it; a copy that cannot be restricted is
    deleted instead (boss_voice.npy already holds the current voice print).
    """
    if not os.path.exists(LEGACY_VOICE_DB):
        return True
    try:
        if _harden(LEGACY_VOICE_DB):
            os.replace(LEGACY_VOICE_DB, MIGRATED_VOICE_DB)
        else:
            os.remove(LEGACY_VOICE_DB)
            print("[voice_id] old boss_voice.pkl could not be protected, so it was deleted "
                  "(boss_voice.npy has the profile)")
        return True
    except OSError as e:
        print(f"[voice_id] WARNING: old boss_voice.pkl not retired ({type(e).__name__}); "
              f"boss_voice.npy is used, the pickle is ignored")
        return False


# Outcome of the last legacy attempt in THIS run: (file identity, vector or None).
# A refused pickle or a failed save is not retried on every voice check (each
# retry would re-parse the pickle and re-run the save/icacls steps) - only after
# a restart, or when the file itself changes.
_legacy_cache = None


def _legacy_identity():
    st = os.stat(LEGACY_VOICE_DB)
    return (os.path.abspath(LEGACY_VOICE_DB), st.st_mtime_ns, st.st_size)


def _migrate_legacy():
    """Old boss_voice.pkl -> boss_voice.npy, through the restricted unpickler only."""
    global _legacy_cache
    try:
        ident = _legacy_identity()
    except OSError:
        return None
    if _legacy_cache is not None and _legacy_cache[0] == ident:
        cached = _legacy_cache[1]
        return None if cached is None else cached.copy()
    try:
        raw = _read_legacy_pickle(LEGACY_VOICE_DB)
    except Exception as e:
        print(f"[voice_id] old boss_voice.pkl not loaded safely ({type(e).__name__}); "
              f"python voice_id.py se dobara register karo")
        _legacy_cache = (ident, None)
        return None
    vec = _validated(raw, "old boss_voice.pkl")
    if vec is None:
        _legacy_cache = (ident, None)
        return None
    if _save_profile(vec):
        _legacy_cache = None
        _retire_legacy()
        print("[voice_id] purana profile boss_voice.npy me badal diya (pickle ab load nahi hoga)")
    else:
        _legacy_cache = (ident, vec.copy())
        print("[voice_id] WARNING: boss_voice.npy save nahi hua; is run me purana profile use ho raha hai, "
              "agle start par phir try hoga")
    return vec


def _unit(vec):
    """float64 unit vector of `vec`, or None when it is empty, non-finite, zero
    or its norm overflows (float64 math: no float32 overflow to inf)."""
    try:
        arr = np.asarray(vec, dtype=np.float64).reshape(-1)
    except Exception:
        return None
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        return None
    with np.errstate(over="ignore", invalid="ignore"):
        norm = float(np.linalg.norm(arr))
    if not np.isfinite(norm) or norm <= 0.0:
        return None
    return arr / norm


def _load_profile():
    """The registered voice print as a usable float64 UNIT vector, or None.

    None when the file is missing, unreadable, corrupt, non-numeric, not
    exactly PROFILE_DIM values (the model's embedding size), non-finite, all
    zeros or with a norm that overflows. The same loader serves verification
    and the startup readiness check, so "ready" means the profile really
    loads and can be compared.

    boss_voice.npy wins whenever it exists (even if it is broken: then the
    answer is None, never a fallback to an older pickle). Only when it is
    absent is an old boss_voice.pkl migrated.
    """
    if os.path.exists(VOICE_DB):
        try:
            raw = _read_npy(VOICE_DB)
        except Exception as e:
            print(f"[voice_id] profile load fail: {type(e).__name__}")
            return None
        return _validated(raw, "profile")
    if os.path.exists(LEGACY_VOICE_DB):
        return _migrate_legacy()
    return None


def profile_usable():
    """True only when the registered voice print exists AND loads as a usable vector."""
    return _load_profile() is not None


QUIET_BELOW = 0.2          # similarity under this = clearly not a voice (noise, TV)
last_quiet_reject = False  # True when the last rejection was such quiet noise


def is_boss(audio_np, threshold=None):
    """True only when the audio matches the registered voice.

    `threshold` can only raise the bar: anything below the configured
    threshold (VOICE_MATCH_THRESHOLD / NOVA_VOICE_THRESHOLD) is ignored.
    """
    global last_quiet_reject
    last_quiet_reject = False
    limit = match_threshold()
    if threshold is not None:
        try:
            requested = float(threshold)
        except (TypeError, ValueError):
            requested = limit
        if np.isfinite(requested):
            limit = min(max(limit, requested), _MAX_VOICE_THRESHOLD)
    if not is_enrolled():
        print("[voice_id] SECURITY: no voice print. Fail closed.")
        return False
    boss_emb = _load_profile()
    if boss_emb is None:
        print("[voice_id] SECURITY: voice print unusable. Fail closed.")
        return False
    emb = _embed(audio_np)
    if emb is None:
        print("[voice_id] SECURITY: embed failed. Fail closed.")
        return False
    try:
        emb_unit = _unit(emb)
        if emb_unit is None or emb_unit.size != boss_emb.size:
            print("[voice_id] SECURITY: embedding unusable. Fail closed.")
            return False
        sim = float(np.dot(emb_unit, boss_emb))   # both unit vectors: cosine
        if not np.isfinite(sim):
            print("[voice_id] SECURITY: similarity not finite. Fail closed.")
            return False
        last_quiet_reject = False
        if sim > limit:
            print(f"[voice_id] similarity: {sim:.2f} (> {limit:.2f}) - Boss ki awaaz")
            return True
        # Background noise / TV (similarity < QUIET_BELOW) is rejected silently -
        # one log line per noise burst only cluttered Boss's console.
        last_quiet_reject = sim < QUIET_BELOW
        if not last_quiet_reject:
            print(f"[voice_id] similarity: {sim:.2f} (limit {limit:.2f}) - awaaz match nahi hui, ignore")
        return False
    except Exception as e:
        print(f"[voice_id] compare fail: {e}")
        return False


def is_enrolled():
    """Check if user voice is registered (new .npy or a not-yet-migrated .pkl)."""
    return os.path.exists(VOICE_DB) or os.path.exists(LEGACY_VOICE_DB)


def has_voice():
    return is_enrolled()


def reset_voice():
    """Forget the voice: current profile, old pickle and its migrated copy."""
    removed = False
    for path in (VOICE_DB, LEGACY_VOICE_DB, MIGRATED_VOICE_DB):
        if os.path.exists(path):
            os.remove(path)
            removed = True
    return removed


if __name__ == "__main__":
    import sounddevice as sd
    import stt_utils

    _mic = stt_utils.mic_device(sd)
    print("=" * 55)
    print("  NOVA VOICE ID - Registration")
    print("=" * 55)
    get_classifier()
    print()
    print("Boss, 3 baar bolo: 'Main Boss hoon, mera naam Pappu hai'")
    print()

    samples = []
    i = 0
    while i < 3:
        input(f"Enter dabao - Recording {i+1}/3...")
        audio = sd.rec(int(5 * 16000), samplerate=16000,
                       channels=1, dtype="int16", device=_mic)
        sd.wait()
        peak = float(np.abs(audio).max())
        print(f"  Peak: {peak:.0f}")
        if peak < 500:
            print("  WEAK - dobara bolo")
            continue
        samples.append(audio.flatten())
        print("  OK")
        i += 1

    if len(samples) >= 2:
        combined = np.concatenate(samples)
        print("\nRegistering...")
        if register_voice(combined):
            print("SUCCESS - Boss voice save ho gayi!")
        else:
            print("FAIL - voice save nahi hui (upar [voice_id] ka message dekho)")
    else:
        print("Kam se kam 2 samples chahiye")
