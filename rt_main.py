"""
NOVA Real-Time Voice Companion (Full-Duplex Human-Like Conversation).
Features:
- Continuous ambient listening with Silero VAD
- Voice Barge-In: bolte hi NOVA interrupt hokar chup ho jata hai
- Ultra low-latency streaming pipeline
- Natural Hinglish persona & long-term memory
"""
import re
import sys
import time
import threading

import agent_state
import rt_listen
import rt_stt
import rt_brain
import rt_speak
from voice_auth import is_authorized_speaker, startup_notice

try:
    import identity
except Exception:
    identity = None

try:
    import memory
except Exception:
    memory = None


def get_name():
    try:
        if identity:
            return identity.get_name()
    except Exception:
        pass
    return "Boss"


def _voice_notice():
    try:
        return startup_notice()
    except Exception as e:
        return "Voice verification check fail (" + type(e).__name__ + "); voice commands ignore honge."


def speak(text):
    """Speak text blocking (for greetings and direct notices)."""
    rt_speak.speak(text, block=True)


def realtime_loop():
    """Main full-duplex real-time conversation loop."""
    name = get_name()

    print("=" * 60)
    print("  🎙️ NOVA Real-Time Voice Companion (Full-Duplex)")
    print(f"  Namaste {name}! Main live sun raha hoon.")
    print("  • Seedha bolo — bolna band karte hi jawab milega")
    print("  • Voice Barge-In: Beech mein bologe toh turant chup ho jaunga")
    print("  • 'so jao' -> standby | 'bye' -> exit")
    print("=" * 60)

    # Initial Greeting
    speak(f"Namaste {name}, main sun raha hoon. Kaho, kya haal chal?")

    # Voice auth fail-closed hai: setup adhoora ho toh user ko saaf batao,
    # warna NOVA bina wajah "behra" lagega. (Isse kuch authorize nahi hota.)
    notice = _voice_notice()
    if notice:
        print("[voice_auth] " + notice)
        speak(notice)

    # Background Reminders
    try:
        import reminders
        def _on_reminder(text):
            speak(f"Boss, ek reminder hai: {text}")
        reminders.start_watcher(_on_reminder)
    except Exception as e:
        print("[rt_main] Reminders note: " + str(e)[:60])

    # Proactive alerts (battery low / full)
    try:
        import system_watch
        system_watch.start(lambda msg: speak(msg))
    except Exception as e:
        print("[rt_main] system_watch note: " + str(e)[:60])

    history = []
    standby = False
    pending_audio = None

    while True:
        # Check if we already have audio captured from a barge-in interruption
        if pending_audio is not None:
            audio = pending_audio
            duration = len(audio) / rt_listen.SAMPLE_RATE
            pending_audio = None
        else:
            if not standby:
                print("\n🎤 [Sun raha hoon...]")
            audio, duration = rt_listen.listen_vad(timeout_sec=60, debug=False)

        if audio is None:
            continue

        # Authenticate every microphone buffer, including captured barge-in audio,
        # before sending it to STT or allowing it to reach the command brain.
        if not is_authorized_speaker(audio):
            print("[rt_main] Speaker verification failed; ignoring audio.")
            continue

        # Transcribe
        t_stt_start = time.time()
        text = rt_stt.transcribe(audio)
        stt_duration = time.time() - t_stt_start

        if not text or not text.strip():
            continue

        print(f"\n👤 {name}: {text}")

        low = text.lower().strip()

        # ---- Standby Handling ----
        sleep_kw = ["so jao", "soja", "soo jao", "su jao", "sujao",
                    "standby", "sleep", "band ho ja", "good night"]
        is_sleep = any(w in low for w in sleep_kw)
        try:
            import fast_router
            is_sleep = fast_router.wants_standby(low)   # "PC sleep karo" is for the PC
        except Exception:
            pass
        if is_sleep:
            print("💤 [Standby Mode]")
            speak("Theek hai Boss, standby pe hoon. Jab bhi bulaoge aa jaunga.")
            standby = True
            continue

        if standby:
            wake_kw = ["uth jao", "jago", "nova", "jarvis", "suno", "hey", "hello"]
            if any(re.search(r"\b" + re.escape(w) + r"\b", low) for w in wake_kw):
                print("⚡ [Active Mode]")
                standby = False
                try:
                    import fast_router
                    wake_only = fast_router.is_wake_only(low)
                except Exception:
                    wake_only = True
                if wake_only:
                    speak("Haan Boss, main wapas aa gaya. Bolo kya karna hai?")
                    continue
                # "nova, temp files saaf karo" on standby: wake up AND do it
            else:
                continue

        # ---- Exit Command ---- ("PC shutdown karo" / "maybe" are not goodbyes)
        try:
            import fast_router
            is_bye = fast_router.is_bye(low)
            is_stop = fast_router.is_stop_command(low)
        except Exception:
            is_bye = low in ("bye", "goodbye", "alvida", "exit karo")
            is_stop = low in ("stop", "ruko", "chup", "bas", "shant")
        if is_bye:
            speak(f"Alvida {name}! Apna khayal rakhna.")
            break

        # ---- Stop / Mute Command ----
        if is_stop:
            rt_speak.stop_speaking()
            continue

        # ---- Streaming Brain + Live Speech with Voice Barge-In ----
        print("🤖 NOVA: ", end="", flush=True)

        token_stream = rt_brain.stream_reply(text, history)
        full_reply = rt_speak.speak_streaming(token_stream)
        print(f"{full_reply}\n")

        # Check if user interrupted while speaking and captured barge-in audio
        interrupted_audio = rt_listen.stop_barge_in_monitor()
        if interrupted_audio is not None and len(interrupted_audio) > 0:
            pending_audio = interrupted_audio

        # Update Conversation History
        if full_reply:
            history.append({"role": "user", "content": text})
            history.append({"role": "assistant", "content": full_reply})
            if len(history) > 20:
                history = history[-20:]

    print("\n[rt_main] Voice session ended.")
    rt_speak.stop_speaking()


if __name__ == "__main__":
    try:
        realtime_loop()
    except KeyboardInterrupt:
        print("\n[rt_main] Interrupted by user.")
        rt_speak.stop_speaking()
