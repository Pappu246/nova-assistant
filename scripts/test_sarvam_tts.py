"""Manual live smoke test for Sarvam AI TTS.

Run after setting SARVAM_API_KEY:
    python scripts/test_sarvam_tts.py
Optional:
    python scripts/test_sarvam_tts.py --text "नमस्ते! This is a mixed Hindi-English test."
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hindi_tts import SarvamTTS, SarvamTTSConfigurationError


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a real Sarvam TTS WAV file.")
    parser.add_argument(
        "--text",
        default="नमस्ते! This is NOVA's Hindi-English voice-over test. API और AI ready हैं।",
        help="Hindi-English text to synthesize",
    )
    parser.add_argument("--output", help="Optional destination .wav path")
    args = parser.parse_args()

    if not os.getenv("SARVAM_API_KEY"):
        print("Missing SARVAM_API_KEY. Configure the key in your environment.", file=sys.stderr)
        return 2

    try:
        service = SarvamTTS()
        saved = service.synthesize_to_file(args.text, output_path=args.output)
    except (SarvamTTSConfigurationError, RuntimeError, ValueError) as exc:
        print(f"Sarvam TTS smoke test failed: {exc}", file=sys.stderr)
        return 1

    print(f"PASS: audio saved to {saved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
