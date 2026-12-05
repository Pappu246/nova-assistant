import time
import sounddevice as sd
import numpy as np
from scipy.io.wavfile import write as write_wav
import whisper
import tempfile
import os
import re

from voice_auth import is_authorized_speaker
import stt_utils

SAMPLE_RATE = 16000
# None = Windows default mic. Set NOVA_MIC_DEVICE (index or part of the name,
# e.g. "Realtek") to pick another one.
MIC_DEVICE = stt_utils.mic_device(sd)
CALIB_SECONDS = 2
MAX_RECORD_SECONDS = 60
SILENCE_AFTER_VOICE = 2.0
CHUNK = 0.08

print("Whisper model load ho raha hai (medium - accurate)...")
_model = whisper.load_model("medium")
print("Whisper ready hai.")

try:
    if MIC_DEVICE is None:
        _dev = sd.query_devices(kind="input")
        print("MIC: [default] " + _dev["name"][:50])
    else:
        _dev = sd.query_devices(MIC_DEVICE)
        print("MIC: [" + str(MIC_DEVICE) + "] " + _dev["name"][:50])
except Exception:
    print("MIC: [" + ("default" if MIC_DEVICE is None else str(MIC_DEVICE)) + "]")

print(str(CALIB_SECONDS) + " second chup raho...")
_calib = sd.rec(int(CALIB_SECONDS * SAMPLE_RATE), samplerate=SAMPLE_RATE,
                channels=1, dtype="int16", device=MIC_DEVICE)
sd.wait()
AMBIENT = float(np.abs(_calib).mean())
VOICE_START = max(AMBIENT * 1.8, 2500)
SILENCE_LEVEL = max(AMBIENT * 1.2, 1500)
print("Calibrated: ambient=" + str(int(AMBIENT)))

_HINT = ("mera naam pappu hai. mera dost sahid pinkesh gopal jahid hai. "
         "time kya hai. chrome kholo. youtube kholo. gaana bajao. "
         "screenshot lo. volume badhao. volume kam karo. mute karo. "
         "bye. stop. ruko. kya kar rahe ho. kaise ho. theek hai.")

_DEVANAGARI_MAP = stt_utils.DEVANAGARI_MAP

_HALLUCINATIONS = [
    "song play", "play song", "subscribe", "thanks for watching",
    "thank you", "please subscribe", "amara.org", "subtitle",
    "subtitles", "www.", "caption", "captions", "editor",
    "amazing", "yeah", "hmm", "okay", "hello everyone",
    "fourth verse", "list of men",
]

STOP_WORDS = ["stop", "ruko", "chup", "bas", "shut up", "band karo",
              "रुको", "स्टॉप", "चुप", "बंद"]


def _log_rejected():
    """One line per rejected sound - except quiet background noise that
    voice_id already classed as clearly not a voice."""
    try:
        import voice_id
        if getattr(voice_id, "last_quiet_reject", False):
            return
    except Exception:
        pass
    print("[voice_id] Boss ki awaaz verify nahi hui - audio ignore kiya.")


def _fix_transcription(text):
    return stt_utils.fix_transcription(text)


def _transcribe(tmp_path, prompt, beam_size=5, best_of=3):
    """Whisper transcription that never returns Urdu script for Hindi speech.

    The first pass auto-detects the language (Hinglish often comes out in
    Latin letters as "en"). If Whisper guessed anything other than English or
    Hindi - usually Urdu, which is written in Arabic script that NOVA cannot
    act on (a spoken "haan" would not count as yes) - the same audio is
    transcribed again as Hindi.
    """
    common = dict(fp16=False, task="transcribe", initial_prompt=prompt,
                  beam_size=beam_size, best_of=best_of,
                  condition_on_previous_text=False, temperature=0.0)
    result = _model.transcribe(tmp_path, language=None, **common)
    retry = stt_utils.retry_language(result.get("language"))
    if retry:
        print("[stt] language '" + str(result.get("language")) + "' -> dobara '" + retry + "' me")
        result = _model.transcribe(tmp_path, language=retry, **common)
    return result


def _is_gibberish(text):
    if not text:
        return True
    low = text.lower().strip()
    if len(low) < 2:
        return True
    if not re.search(r"[a-zA-Z\u0900-\u097F]", low):
        return True
    words = low.split()
    if len(words) < 2:
        return False
    if len(set(words)) / len(words) < 0.35 and len(words) > 5:
        return True
    if re.search(r"[\u4e00-\u9fff\u3040-\u30ff]", text):
        return True
    return False


def _is_repetition(text):
    words = text.lower().split()
    if len(words) < 6:
        return False
    if len(set(words)) / len(words) < 0.4:
        return True
    return False


def listen():

    print()
    print("BOLO ABHI...")
    chunks = []
    chunk_samples = int(CHUNK * SAMPLE_RATE)
    voice_started = False
    silence_time = 0.0
    total_time = 0.0
    peak_all = 0

    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                            dtype="int16", blocksize=chunk_samples,
                            device=MIC_DEVICE)
    stream.start()
    try:
        while True:
            data, _ = stream.read(chunk_samples)
            flat = data.flatten()
            peak = float(np.abs(flat).max())
            rms = float(np.abs(flat).mean())
            if peak > peak_all:
                peak_all = peak
            total_time += CHUNK

            if not voice_started:
                if peak > VOICE_START:
                    voice_started = True
                    print("(sun raha hoon...)")
                    chunks.append(flat)
            else:
                chunks.append(flat)
                if rms < SILENCE_LEVEL and peak < VOICE_START * 0.7:
                    silence_time += CHUNK
                    if silence_time >= SILENCE_AFTER_VOICE:
                        break
                else:
                    silence_time = 0.0

            if total_time >= MAX_RECORD_SECONDS:
                break
    finally:
        stream.stop()
        stream.close()

    if not chunks:
        return ""

    audio = np.concatenate(chunks)

    if len(audio) < SAMPLE_RATE * 0.5:
        return ""

    duration = len(audio) / SAMPLE_RATE
    peak = float(np.abs(audio).max())
    print("Sun liya (" + str(round(duration, 1)) + "s) - samajh raha hoon...")

    if peak < VOICE_START:
        return ""

    if not is_authorized_speaker(audio):
        _log_rejected()
        return ""

    flat = audio.astype(np.float32)
    gain = min(20000.0 / max(peak, 1), 10.0)
    boosted = np.clip(flat * gain, -32768, 32767).astype(np.int16)

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        write_wav(tmp.name, SAMPLE_RATE, boosted)
        tmp_path = tmp.name

    try:
        result = _transcribe(tmp_path, _HINT)
        text = result["text"].strip()
        text = _fix_transcription(text)
    finally:
        try:
            os.remove(tmp_path)
        except Exception:
            pass

    low = text.lower().strip()
    if stt_utils.has_foreign_script(text):
        print("(samajh nahi aaya - Urdu/CJK script: " + text[:40] + ")")
        return ""
    if _is_gibberish(low):
        print("(gibberish: " + text[:40] + ")")
        return ""
    if _is_repetition(low):
        print("(repetition: " + text[:40] + ")")
        return ""
    if any(h in low for h in _HALLUCINATIONS):
        print("(hallucination: " + text[:40] + ")")
        return ""

    return text


def listen_continuous(chunk_sec=4.0):

    CHUNK_SIZE = int(0.1 * SAMPLE_RATE)
    MAX_SEC = 15
    SILENCE_AFTER = 1.2
    VOICE_START_MIN = max(VOICE_START, 1500)

    chunks = []
    voice_started = False
    silence_time = 0.0
    total_time = 0.0
    peak_all = 0

    try:
        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                                dtype="int16", blocksize=CHUNK_SIZE,
                                device=MIC_DEVICE)
        stream.start()
    except Exception as e:
        print("[continuous] stream fail: " + str(e)[:60])
        return "", False

    try:
        while total_time < MAX_SEC:
            try:
                data, _ = stream.read(CHUNK_SIZE)
            except Exception:
                break
            flat = data.flatten()
            peak = float(np.abs(flat).max())
            rms = float(np.abs(flat).mean())
            if peak > peak_all:
                peak_all = peak
            total_time += 0.1

            if not voice_started:
                if peak > VOICE_START_MIN:
                    voice_started = True
                    silence_time = 0.0
                    chunks.append(flat)
            else:
                chunks.append(flat)
                if rms < 400 and peak < VOICE_START_MIN * 0.7:
                    silence_time += 0.1
                    if silence_time >= SILENCE_AFTER:
                        break
                else:
                    silence_time = 0.0

        if not voice_started or len(chunks) < 3:
            return "", False
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass

    audio = np.concatenate(chunks)

    if len(audio) < SAMPLE_RATE * 1.0:
        return "", False

    peak = float(np.abs(audio).max())

    if peak < 1500:
        return "", False

    if not is_authorized_speaker(audio):
        _log_rejected()
        return "", False

    gain = min(20000.0 / max(peak, 1), 10.0)
    boosted = np.clip(audio.astype(np.float32) * gain, -32768, 32767).astype(np.int16)

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        write_wav(tmp.name, SAMPLE_RATE, boosted)
        tmp_path = tmp.name

    text = ""
    try:
        result = _transcribe(tmp_path, _HINT)
        text = result["text"].strip()
        text = _fix_transcription(text)
    except Exception as e:
        print("[continuous] transcribe err: " + str(e)[:60])
        return "", False
    finally:
        try:
            os.remove(tmp_path)
        except Exception:
            pass

    if not text:
        return "", True

    dur = len(audio) / SAMPLE_RATE
    print("[heard " + str(round(dur, 1)) + "s] " + text[:100])

    low = text.lower().strip()

    if len(low) < 2:
        return "", True

    words = low.split()
    if len(words) >= 4:
        unique = set(words)
        if len(unique) <= 2 and len(words) > 4:
            print("[continuous] repetition skip")
            return "", True
        from collections import Counter
        most_common = Counter(words).most_common(1)[0]
        if most_common[1] >= 3 and len(words) > 5:
            print("[continuous] repetition skip")
            return "", True

    if stt_utils.has_foreign_script(text):
        # Urdu/Arabic or CJK script even after the Hindi retry: not a command
        # NOVA can understand safely (it would e.g. search YouTube for it).
        print("[continuous] samajh nahi aaya (Urdu/CJK script) - skip")
        return "", True

    return text, True


def listen_for_stop(stop_event, timeout_sec=90):
    import time as _t

    start = _t.time()
    CHUNK_STOP = int(0.25 * SAMPLE_RATE)

    try:
        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                                dtype="int16", blocksize=CHUNK_STOP,
                                device=MIC_DEVICE)
        stream.start()
    except Exception as e:
        print("[stop] stream fail: " + str(e)[:60])
        return

    check_counter = 0
    try:
        while not stop_event.is_set():
            if _t.time() - start > timeout_sec:
                break
            try:
                data, _ = stream.read(CHUNK_STOP)
            except Exception:
                break

            flat = data.flatten()
            rms = float(np.abs(flat).mean())
            peak = float(np.abs(flat).max())

            if rms < 300 and peak < 1500:
                continue

            check_counter += 1
            if check_counter % 2 != 0:
                continue

            gain = min(22000.0 / max(peak, 1), 15.0)
            boosted = np.clip(flat.astype(np.float32) * gain, -32768, 32767).astype(np.int16)

            try:
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                    write_wav(tmp.name, SAMPLE_RATE, boosted)
                    tmp_path = tmp.name
                # Same Urdu-script retry as normal listening: a spoken "ruko"
                # must not come back as Arabic script and be missed.
                result = _transcribe(tmp_path, "stop ruko chup", beam_size=1, best_of=1)
                text = result["text"].strip().lower()
            except Exception:
                continue
            finally:
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

            if not text:
                continue

            check_str = text
            try:
                check_str += " " + _fix_transcription(text).lower()
            except Exception:
                pass

            w = stt_utils.stop_word_in(check_str, STOP_WORDS)
            if w:
                print("[stop] DETECTED: " + w)
                stop_event.set()
                return
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass