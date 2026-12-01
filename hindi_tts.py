"""Sarvam AI Hindi-English text-to-speech service for NOVA.

The service intentionally uses Sarvam's documented REST API and the existing
requests dependency. It keeps API keys out of source files and never logs them.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import os
import re
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import requests


SARVAM_API_BASE_URL = "https://api.sarvam.ai"
SARVAM_TTS_MODEL = "bulbul:v4-flash"
SARVAM_TTS_SPEAKER = "shubh_enhi_ads"
SARVAM_TTS_LANGUAGE = "hi-IN"
SARVAM_TTS_MAX_CHARS = 2500
SARVAM_TTS_TIMEOUT = (10, 120)
SARVAM_LANGUAGES = {
    "hi-IN", "en-IN", "bn-IN", "ta-IN", "te-IN", "gu-IN",
    "kn-IN", "ml-IN", "mr-IN", "pa-IN", "od-IN",
}
_DICT_ID_RE = re.compile(r"^p_[0-9a-f]{8}$")


class SarvamTTSException(RuntimeError):
    """Base exception for Sarvam TTS failures."""


class SarvamTTSConfigurationError(SarvamTTSException):
    """Raised when required local configuration is missing or invalid."""


class SarvamTTSRequestError(SarvamTTSException):
    """Raised when Sarvam rejects a request or returns an invalid response."""


def formula_to_speech(formula: str) -> str:
    """Convert common algebra/calculus symbols and simple TeX into spoken words.

    This is deliberately a small, deterministic notation normalizer, not a
    general-purpose LaTeX parser. It preserves variable names and English
    technical terms while expanding common operators.
    """
    if not isinstance(formula, str):
        raise TypeError("formula must be a string")

    text = formula.strip()
    if not text:
        return ""

    # Remove formatting that is not meant to be spoken before expanding operators.
    text = re.sub(r"```[\s\S]*?```", " code block ", text)
    text = re.sub(r"https?://\S+", " link ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)

    # Remove common math delimiters without dropping the expression.
    text = re.sub(r"\\(?:\(|\)|\[|\])", " ", text)
    text = text.replace("$$", " ").replace("$", " ")

    # Expand common TeX commands before punctuation/operators are processed.
    text = re.sub(r"\\frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}",
                  r" \1 divided by \2 ", text)
    text = re.sub(r"\\sqrt\s*\{([^{}]+)\}", r" square root of \1 ", text)
    text = re.sub(r"\\sqrt\s+([A-Za-z0-9]+)", r" square root of \1 ", text)
    text = re.sub(r"\\mathrm\s*\{([^{}]+)\}", r" \1 ", text)
    text = re.sub(r"\\text\s*\{([^{}]+)\}", r" \1 ", text)

    text = text.replace(r"\cdots", " and so on ")
    tex_words = {
        r"\times": " multiplied by ",
        r"\cdot": " times ",
        r"\div": " divided by ",
        r"\pm": " plus or minus ",
        r"\leq": " less than or equal to ",
        r"\le": " less than or equal to ",
        r"\geq": " greater than or equal to ",
        r"\ge": " greater than or equal to ",
        r"\neq": " not equal to ",
        r"\approx": " approximately equal to ",
        r"\pi": " pi ",
        r"\theta": " theta ",
        r"\alpha": " alpha ",
        r"\beta": " beta ",
        r"\sum": " summation of ",
        r"\int": " integral of ",
        r"\infty": " infinity ",
        r"\partial": " partial derivative ",
        r"\Delta": " delta ",
        r"\cdots": " and so on ",
        r"\left": " ",
        r"\right": " ",
    }
    for token, spoken in tex_words.items():
        text = text.replace(token, spoken)

    # Exponents: x^2 -> x squared, x^3 -> x cubed, x^{n} -> x to the power of n.
    def _speak_exponent(match: re.Match[str]) -> str:
        base, exponent = match.group(1), match.group(2).strip()
        if exponent == "2":
            return f" {base} squared "
        if exponent == "3":
            return f" {base} cubed "
        return f" {base} to the power of {exponent} "

    text = re.sub(
        r"([A-Za-z0-9)\]])\s*\^\s*\{?([A-Za-z0-9+\-]+)\}?",
        _speak_exponent,
        text,
    )

    # Subscripts are read explicitly; common Unicode superscripts are expanded.
    text = re.sub(r"([A-Za-z0-9)\]])\s*_\s*\{?([A-Za-z0-9+\-]+)\}?",
                  r" \1 subscript \2 ", text)
    text = text.translate(str.maketrans({
        "²": " squared ", "³": " cubed ", "π": " pi ",
        "θ": " theta ", "α": " alpha ", "β": " beta ",
        "Δ": " delta ", "∞": " infinity ",
    }))

    text = re.sub(r"\s+-\s+", " minus ", text)
    text = re.sub(r"\s+/\s+", " divided by ", text)

    symbols = {
        "+": " plus ",
        "−": " minus ",
        "×": " multiplied by ",
        "*": " multiplied by ",
        "÷": " divided by ",
        "=": " equals ",
        "≤": " less than or equal to ",
        "≥": " greater than or equal to ",
        "≠": " not equal to ",
        "≈": " approximately equal to ",
        "<": " less than ",
        ">": " greater than ",
        "√": " square root of ",
        "∑": " summation of ",
        "∫": " integral of ",
        "∂": " partial derivative ",
        "∴": " therefore ",
        "∝": " proportional to ",
        "(": " ",
        ")": " ",
        "{": " ",
        "}": " ",
    }
    for symbol, spoken in symbols.items():
        text = text.replace(symbol, spoken)

    # Strip remaining TeX command markers and normalize whitespace.
    text = re.sub(r"\\[A-Za-z]+", " ", text)
    text = text.replace("\\", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def split_text(text: str, max_chars: int = SARVAM_TTS_MAX_CHARS) -> list[str]:
    """Split text at whitespace boundaries so every REST request fits the limit."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if max_chars < 1:
        raise ValueError("max_chars must be positive")

    remaining = text.strip()
    if not remaining:
        return []
    if len(remaining) <= max_chars:
        return [remaining]

    chunks: list[str] = []
    current = ""
    for token in re.findall(r"\S+\s*", remaining):
        token = token.strip()
        if not token:
            continue
        if len(token) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            for offset in range(0, len(token), max_chars):
                chunks.append(token[offset:offset + max_chars])
            continue
        candidate = f"{current} {token}".strip() if current else token
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = token
    if current:
        chunks.append(current)
    return chunks


def _validate_pronunciations(
    pronunciations: Mapping[str, Mapping[str, str]],
) -> dict[str, dict[str, str]]:
    if not isinstance(pronunciations, Mapping) or not pronunciations:
        raise ValueError("pronunciations must be a non-empty language mapping")

    normalized: dict[str, dict[str, str]] = {}
    for language, entries in pronunciations.items():
        if language not in SARVAM_LANGUAGES:
            raise ValueError(f"Unsupported Sarvam language code: {language}")
        if not isinstance(entries, Mapping) or not entries:
            raise ValueError(f"{language} pronunciation entries must be a non-empty mapping")
        if len(entries) > 100:
            raise ValueError(f"{language} supports at most 100 entries per dictionary")
        language_entries: dict[str, str] = {}
        for word, spoken in entries.items():
            if not isinstance(word, str) or not word.strip():
                raise ValueError("pronunciation keys must be non-empty strings")
            if not isinstance(spoken, str) or not spoken.strip():
                raise ValueError("pronunciation values must be non-empty strings")
            language_entries[word] = spoken
        normalized[language] = language_entries

    encoded = json.dumps(
        {"pronunciations": normalized}, ensure_ascii=False
    ).encode("utf-8")
    if len(encoded) > 1_000_000:
        raise ValueError("pronunciation dictionary must not exceed 1 MB")
    return normalized


def _merge_wav_audio(audio_blobs: list[bytes]) -> bytes:
    """Join complete WAV responses into one valid WAV file."""
    if not audio_blobs:
        raise SarvamTTSRequestError("Sarvam returned no audio data")

    frame_params = None
    frame_data: list[bytes] = []
    for blob in audio_blobs:
        try:
            with wave.open(io.BytesIO(blob), "rb") as audio:
                params = audio.getparams()
                frames = audio.readframes(audio.getnframes())
        except (wave.Error, EOFError) as exc:
            raise SarvamTTSRequestError("Sarvam returned invalid WAV audio") from exc

        current_params = (params.nchannels, params.sampwidth, params.framerate,
                          params.comptype, params.compname)
        if frame_params is None:
            frame_params = current_params
        elif current_params != frame_params:
            raise SarvamTTSRequestError("Sarvam WAV chunks have incompatible audio formats")
        frame_data.append(frames)

    output = io.BytesIO()
    with wave.open(output, "wb") as merged:
        merged.setnchannels(frame_params[0])
        merged.setsampwidth(frame_params[1])
        merged.setframerate(frame_params[2])
        merged.setcomptype(frame_params[3], frame_params[4])
        merged.writeframes(b"".join(frame_data))
    return output.getvalue()


class SarvamTTS:
    """Synthesize code-mixed Hindi-English speech and manage dictionaries."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        model: str | None = None,
        speaker: str | None = None,
        language_code: str | None = None,
        dict_id: str | None = None,
        base_url: str | None = None,
        timeout: tuple[int, int] = SARVAM_TTS_TIMEOUT,
        session: requests.Session | None = None,
    ) -> None:
        self.api_key = (api_key or os.getenv("SARVAM_API_KEY", "")).strip()
        if not self.api_key:
            raise SarvamTTSConfigurationError(
                "SARVAM_API_KEY is not configured. Set it in the environment."
            )

        self.model = model or os.getenv("SARVAM_TTS_MODEL", SARVAM_TTS_MODEL)
        default_speaker = "shubh" if self.model == "bulbul:v3" else SARVAM_TTS_SPEAKER
        self.speaker = speaker or os.getenv("SARVAM_TTS_SPEAKER") or default_speaker
        self.language_code = language_code or os.getenv(
            "SARVAM_TTS_LANGUAGE", SARVAM_TTS_LANGUAGE
        )
        self.dict_id = dict_id or os.getenv("SARVAM_TTS_DICT_ID") or None
        self.base_url = (base_url or os.getenv(
            "SARVAM_API_BASE_URL", SARVAM_API_BASE_URL
        )).rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()

        if self.language_code not in SARVAM_LANGUAGES:
            raise SarvamTTSConfigurationError(
                f"Unsupported language_code: {self.language_code}"
            )
        if self.model not in {"bulbul:v3", "bulbul:v4-flash"}:
            raise SarvamTTSConfigurationError(
                "SARVAM_TTS_MODEL must be bulbul:v3 or bulbul:v4-flash"
            )

    @property
    def _headers(self) -> dict[str, str]:
        return {"api-subscription-key": self.api_key}

    def _request_json(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = self.session.request(
                method, url, headers=self._headers, timeout=self.timeout, **kwargs
            )
        except requests.RequestException as exc:
            raise SarvamTTSRequestError(
                f"Sarvam request failed: {exc.__class__.__name__}"
            ) from exc

        if not 200 <= response.status_code < 300:
            detail = (getattr(response, "text", "") or "").strip()[:400]
            suffix = f": {detail}" if detail else ""
            raise SarvamTTSRequestError(
                f"Sarvam returned HTTP {response.status_code}{suffix}"
            )
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise SarvamTTSRequestError("Sarvam returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise SarvamTTSRequestError("Sarvam returned an unexpected response")
        return payload

    def _request_audio(self, text: str, dict_id: str | None = None) -> list[bytes]:
        payload: dict[str, Any] = {
            "text": text,
            "language_code": self.language_code,
            "model": self.model,
            "speaker": self.speaker,
            "output_audio_codec": "wav",
            "enable_preprocessing": False,
        }
        selected_dict = dict_id or self.dict_id
        if selected_dict:
            if not _DICT_ID_RE.fullmatch(selected_dict):
                raise ValueError("dict_id must match p_ followed by eight lowercase hex digits")
            payload["dict_id"] = selected_dict

        response = self._request_json(
            "POST", f"{self.base_url}/text-to-speech", json=payload
        )
        encoded_audios = response.get("audios")
        if not isinstance(encoded_audios, list) or not encoded_audios:
            raise SarvamTTSRequestError("Sarvam response did not contain audio")
        decoded: list[bytes] = []
        for encoded in encoded_audios:
            if not isinstance(encoded, str):
                raise SarvamTTSRequestError("Sarvam returned an invalid audio item")
            try:
                audio = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise SarvamTTSRequestError("Sarvam returned invalid base64 audio") from exc
            if not audio:
                raise SarvamTTSRequestError("Sarvam returned empty audio")
            decoded.append(audio)
        return decoded

    def synthesize_to_file(
        self,
        text: str,
        output_path: str | os.PathLike[str] | None = None,
        *,
        language_code: str | None = None,
        speaker: str | None = None,
        model: str | None = None,
        dict_id: str | None = None,
    ) -> Path:
        """Generate a persistent WAV file; long text is split and merged safely."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")

        old_language, old_speaker, old_model = (
            self.language_code, self.speaker, self.model
        )
        try:
            if language_code is not None:
                if language_code not in SARVAM_LANGUAGES:
                    raise ValueError(f"Unsupported language_code: {language_code}")
                self.language_code = language_code
            if speaker is not None:
                self.speaker = speaker
            if model is not None:
                if model not in {"bulbul:v3", "bulbul:v4-flash"}:
                    raise ValueError("model must be bulbul:v3 or bulbul:v4-flash")
                self.model = model

            chunks = split_text(text)
            audio_blobs: list[bytes] = []
            for chunk in chunks:
                audio_blobs.extend(self._request_audio(chunk, dict_id=dict_id))
            wav_data = _merge_wav_audio(audio_blobs)
        finally:
            self.language_code, self.speaker, self.model = (
                old_language, old_speaker, old_model
            )

        if output_path is None:
            audio_dir = Path(os.getenv(
                "NOVA_AUDIO_DIR", str(Path.home() / ".nova" / "audio")
            )).expanduser()
            audio_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            target = audio_dir / f"sarvam_{timestamp}_{uuid.uuid4().hex[:8]}.wav"
        else:
            target = Path(output_path).expanduser()
            if target.suffix.lower() != ".wav":
                raise ValueError("Sarvam WAV output_path must use a .wav extension")
            target.parent.mkdir(parents=True, exist_ok=True)

        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_bytes(wav_data)
            os.replace(temporary, target)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        return target

    def create_pronunciation_dictionary(
        self, pronunciations: Mapping[str, Mapping[str, str]]
    ) -> str:
        """Upload language-scoped word-to-spoken-form mappings to Sarvam."""
        normalized = _validate_pronunciations(pronunciations)
        document = json.dumps(
            {"pronunciations": normalized}, ensure_ascii=False
        ).encode("utf-8")
        files = {
            "file": ("pronunciations.json", document, "application/json")
        }
        payload = self._request_json(
            "POST",
            f"{self.base_url}/text-to-speech/pronunciation-dictionary",
            files=files,
        )
        dictionary_id = payload.get("dictionary_id")
        if not isinstance(dictionary_id, str) or not _DICT_ID_RE.fullmatch(dictionary_id):
            raise SarvamTTSRequestError(
                "Sarvam did not return a valid pronunciation dictionary ID"
            )
        self.dict_id = dictionary_id
        return dictionary_id

    def list_pronunciation_dictionaries(self) -> list[str]:
        payload = self._request_json(
            "GET", f"{self.base_url}/text-to-speech/pronunciation-dictionary"
        )
        dictionaries = payload.get("dictionaries")
        if not isinstance(dictionaries, list) or not all(
            isinstance(item, str) and _DICT_ID_RE.fullmatch(item)
            for item in dictionaries
        ):
            raise SarvamTTSRequestError("Sarvam returned an invalid dictionary list")
        return dictionaries

    def get_pronunciation_dictionary(self, dict_id: str) -> dict[str, dict[str, str]]:
        self._validate_dict_id(dict_id)
        payload = self._request_json(
            "GET",
            f"{self.base_url}/text-to-speech/pronunciation-dictionary/{dict_id}",
        )
        result = payload.get("pronunciations")
        if not isinstance(result, dict):
            raise SarvamTTSRequestError("Sarvam returned an invalid dictionary")
        return result

    def update_pronunciation_dictionary(
        self, dict_id: str, pronunciations: Mapping[str, Mapping[str, str]]
    ) -> dict[str, Any]:
        self._validate_dict_id(dict_id)
        normalized = _validate_pronunciations(pronunciations)
        document = json.dumps(
            {"pronunciations": normalized}, ensure_ascii=False
        ).encode("utf-8")
        payload = self._request_json(
            "PUT",
            f"{self.base_url}/text-to-speech/pronunciation-dictionary",
            params={"dict_id": dict_id},
            files={"file": ("pronunciations.json", document, "application/json")},
        )
        return payload

    def delete_pronunciation_dictionary(self, dict_id: str) -> dict[str, Any]:
        self._validate_dict_id(dict_id)
        return self._request_json(
            "DELETE",
            f"{self.base_url}/text-to-speech/pronunciation-dictionary",
            params={"dict_id": dict_id},
        )

    @staticmethod
    def _validate_dict_id(dict_id: str) -> None:
        if not isinstance(dict_id, str) or not _DICT_ID_RE.fullmatch(dict_id):
            raise ValueError("dict_id must match p_ followed by eight lowercase hex digits")
