"""Fail-closed boundary for voice-controlled assistant input."""


def is_authorized_speaker(audio_np):
    """Return True only when the voice verifier explicitly authorizes input.

    Missing verifier dependencies, import errors, and runtime errors all deny
    voice input. This function intentionally has no environment override.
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
        return bool(is_boss(audio_np))
    except Exception as exc:
        print(
            "[voice_id] Verification failed; rejecting voice input: "
            + type(exc).__name__
        )
        return False
