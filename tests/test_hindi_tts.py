import base64
import io
import wave

import pytest

from hindi_tts import (
    SARVAM_TTS_MAX_CHARS,
    SarvamTTS,
    SarvamTTSConfigurationError,
    SarvamTTSRequestError,
    _validate_pronunciations,
    formula_to_speech,
    split_text,
)


def _wav_bytes(frames: bytes = b"\x00\x00" * 32) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(22050)
        audio.writeframes(frames)
    return output.getvalue()


class _FakeResponse:
    def __init__(self, payload, status_code=200, text=""):
        self._payload = payload
        self.status_code = status_code
        self.text = text

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


def test_formula_to_speech_handles_common_algebra_and_tex():
    assert formula_to_speech("x^2 + y^2 = z^2") == (
        "x squared plus y squared equals z squared"
    )
    assert formula_to_speech(r"\frac{a}{b} + \sqrt{x}") == (
        "a divided by b plus square root of x"
    )
    assert formula_to_speech("a ≤ b and c ≠ d") == (
        "a less than or equal to b and c not equal to d"
    )


def test_formula_to_speech_preserves_english_technical_terms():
    assert formula_to_speech("API latency = 2 ms") == (
        "API latency equals 2 ms"
    )


def test_formula_to_speech_does_not_break_hyphenated_english_or_urls():
    assert formula_to_speech(
        "Use the real-time API and visit https://example.com"
    ) == "Use the real-time API and visit link"


def test_formula_to_speech_reads_spaced_minus_and_division_operators():
    assert formula_to_speech("a - b / c") == "a minus b divided by c"


def test_formula_to_speech_rejects_non_string():
    with pytest.raises(TypeError):
        formula_to_speech(None)


def test_split_text_respects_sarvam_rest_limit():
    text = "alpha beta " * 300
    chunks = split_text(text, max_chars=SARVAM_TTS_MAX_CHARS)
    assert len(chunks) > 1
    assert all(0 < len(chunk) <= SARVAM_TTS_MAX_CHARS for chunk in chunks)
    assert " ".join(chunks).split() == text.split()


def test_split_text_splits_a_single_oversized_token():
    chunks = split_text("x" * 30, max_chars=10)
    assert chunks == ["x" * 10, "x" * 10, "x" * 10]


def test_split_text_empty_input():
    assert split_text("   ") == []


def test_missing_api_key_is_a_clear_configuration_error(monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    with pytest.raises(SarvamTTSConfigurationError, match="SARVAM_API_KEY"):
        SarvamTTS()


def test_synthesize_posts_code_mixed_text_and_saves_audio(tmp_path):
    audio = _wav_bytes()
    session = _FakeSession([_FakeResponse({"request_id": "req-1", "audios": [
        base64.b64encode(audio).decode("ascii")
    ]})])
    service = SarvamTTS(api_key="test-key", session=session)
    destination = tmp_path / "voice.wav"

    saved = service.synthesize_to_file(
        "नमस्ते! Your API is ready.",
        output_path=destination,
        dict_id="p_1234abcd",
    )

    assert saved == destination
    assert saved.read_bytes() == audio
    method, url, kwargs = session.calls[0]
    assert method == "POST"
    assert url.endswith("/text-to-speech")
    assert kwargs["headers"]["api-subscription-key"] == "test-key"
    assert kwargs["json"]["language_code"] == "hi-IN"
    assert kwargs["json"]["model"] == "bulbul:v4-flash"
    assert kwargs["json"]["speaker"] == "shubh_enhi_ads"
    assert kwargs["json"]["enable_preprocessing"] is False
    assert kwargs["json"]["dict_id"] == "p_1234abcd"
    assert kwargs["json"]["text"] == "नमस्ते! Your API is ready."


def test_long_text_is_synthesized_in_chunks_and_merged(tmp_path):
    audio1 = _wav_bytes(b"\x01\x00" * 8)
    audio2 = _wav_bytes(b"\x02\x00" * 8)
    session = _FakeSession([
        _FakeResponse({"audios": [base64.b64encode(audio1).decode("ascii")]}),
        _FakeResponse({"audios": [base64.b64encode(audio2).decode("ascii")]}),
    ])
    service = SarvamTTS(api_key="test-key", session=session)
    saved = service.synthesize_to_file(
        "word " * 700, output_path=tmp_path / "merged.wav"
    )

    assert len(session.calls) == 2
    with wave.open(str(saved), "rb") as audio:
        assert audio.getnframes() == 16


def test_bulbul_v3_uses_a_compatible_default_speaker(monkeypatch):
    monkeypatch.delenv("SARVAM_TTS_SPEAKER", raising=False)
    service = SarvamTTS(api_key="test-key", model="bulbul:v3")
    assert service.speaker == "shubh"


def test_service_restores_per_call_overrides_after_request(tmp_path):
    audio = _wav_bytes()
    session = _FakeSession([_FakeResponse({"audios": [
        base64.b64encode(audio).decode("ascii")
    ]})])
    service = SarvamTTS(api_key="test-key", session=session)
    service.synthesize_to_file(
        "Hello", output_path=tmp_path / "voice.wav",
        language_code="en-IN", speaker="shubh",
    )
    assert service.language_code == "hi-IN"
    assert service.speaker == "shubh_enhi_ads"


def test_invalid_sarvam_response_is_rejected(tmp_path):
    session = _FakeSession([_FakeResponse({"audios": ["not-base64"]})])
    service = SarvamTTS(api_key="test-key", session=session)
    with pytest.raises(SarvamTTSRequestError, match="base64"):
        service.synthesize_to_file("Hello", output_path=tmp_path / "bad.wav")


def test_provider_http_error_does_not_leak_api_key(tmp_path):
    session = _FakeSession([_FakeResponse(
        {"message": "invalid request"}, status_code=401, text="unauthorized"
    )])
    service = SarvamTTS(api_key="do-not-print-this-key", session=session)
    with pytest.raises(SarvamTTSRequestError) as error:
        service.synthesize_to_file("Hello", output_path=tmp_path / "bad.wav")
    assert "do-not-print-this-key" not in str(error.value)


def test_pronunciation_dictionary_validation():
    normalized = _validate_pronunciations({
        "hi-IN": {"NOVA": "नोवा"},
        "en-IN": {"API": "A P I"},
    })
    assert normalized["hi-IN"]["NOVA"] == "नोवा"
    with pytest.raises(ValueError, match="language code"):
        _validate_pronunciations({"hi-in": {"NOVA": "नोवा"}})


def test_dictionary_upload_uses_application_json_multipart(tmp_path):
    session = _FakeSession([_FakeResponse({"dictionary_id": "p_1234abcd"})])
    service = SarvamTTS(api_key="test-key", session=session)
    dictionary_id = service.create_pronunciation_dictionary({
        "hi-IN": {"NOVA": "नोवा", "RAG": "आर ए जी"}
    })

    assert dictionary_id == "p_1234abcd"
    assert service.dict_id == dictionary_id
    _, url, kwargs = session.calls[0]
    assert url.endswith("/text-to-speech/pronunciation-dictionary")
    filename, data, content_type = kwargs["files"]["file"]
    assert filename == "pronunciations.json"
    assert content_type == "application/json"
    assert b"नोवा" in data


def test_dictionary_rejects_more_than_100_entries_per_language():
    entries = {f"term-{index}": f"spoken-{index}" for index in range(101)}
    with pytest.raises(ValueError, match="100 entries"):
        _validate_pronunciations({"en-IN": entries})


def test_dictionary_id_is_validated_before_request():
    session = _FakeSession([])
    service = SarvamTTS(api_key="test-key", session=session)
    with pytest.raises(ValueError, match="dict_id"):
        service.get_pronunciation_dictionary("../../bad")
    assert session.calls == []
