"""Fail-closed boundary for voice-controlled assistant input."""


def _is_strict_true(value):
    """Only a real boolean True (Python or NumPy) counts as a positive verdict."""
    if value is True:
        return True
    # numpy.bool_ without importing numpy here: exact type name and module.
    kind = type(value)
    return (kind.__name__ in ("bool_", "bool") and kind.__module__ == "numpy"
            and bool(value) is True)


def is_authorized_speaker(audio_np):
    """Return True only when the voice verifier explicitly authorizes input.

    Missing verifier dependencies, import errors, runtime errors and any verdict
    that is not a real boolean True (None, 1, "yes", objects) all deny voice
    input. This function intentionally has no environment override.
    """
    try:
        from voice_id import is_boss
    except Exception as exc:
        print(
            "[voice_id] Verifier unavailable; rejecting voice input: "
            + type(exc).__name__
        )
        return False

    try:
        verdict = is_boss(audio_np)
    except Exception as exc:
        print(
            "[voice_id] Verification failed; rejecting voice input: "
            + type(exc).__name__
        )
        return False
    if not _is_strict_true(verdict):
        if verdict is not False:
            print("[voice_id] Verifier gave a non-boolean verdict; rejecting voice input.")
        return False
    return True


def readiness():
    """(ready, reason) for voice verification.

    Checks, cheapest first: verifier import, SpeechBrain/torch, a registered
    voice, a profile that really loads, and finally the speaker model itself
    (loaded once here and cached by voice_id, so the first command does not pay
    for it again). ready=False means every voice command will be ignored (fail
    closed); the reason tells the user why. It never authorizes anything.
    """
    try:
        import voice_id
    except Exception as exc:
        return False, "voice verifier load nahi hua (" + type(exc).__name__ + ")"
    if not getattr(voice_id, "_SB", False):
        return False, "speechbrain/torch install nahi hai"
    try:
        enrolled = bool(voice_id.is_enrolled())
    except Exception as exc:
        return False, "voice profile check fail (" + type(exc).__name__ + ")"
    if not enrolled:
        return False, "Boss ki awaaz registered nahi hai"
    # Existence is not enough: a corrupt/unreadable profile rejects every
    # buffer later, so it must load the same way verification loads it.
    check = getattr(voice_id, "profile_usable", None)
    if not callable(check):
        return False, "voice profile check available nahi hai"
    try:
        usable = check() is True
    except Exception as exc:
        return False, "voice profile check fail (" + type(exc).__name__ + ")"
    if not usable:
        return False, "voice profile kharab hai ya padha nahi ja saka, dobara register karo"
    # Model init can fail even with the packages installed (missing/unreadable
    # cache, no download): then every buffer is rejected, so say it now.
    load_model = getattr(voice_id, "get_classifier", None)
    if not callable(load_model):
        return False, "voice model check available nahi hai"
    try:
        model = load_model()
    except Exception as exc:
        return False, "voice model load fail (" + type(exc).__name__ + ")"
    if model is None:
        return False, "voice model load nahi hua (speechbrain model cache/download check karo)"
    return True, ""


def startup_notice():
    """Message to show/speak at startup when voice commands cannot be accepted.

    None when verification is ready. Voice input stays rejected either way
    until the verifier positively accepts the speaker.
    """
    ready, reason = readiness()
    if ready:
        return None
    return ("Voice verification ready nahi hai: " + reason + ". Tab tak bolkar diye "
            "commands ignore honge. Setup: 'python voice_id.py' chala ke awaaz register karo.")
