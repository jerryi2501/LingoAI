"""Shared helpers for the PoC scripts."""
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

POC_DIR = Path(__file__).parent

# Free-tier models are often overloaded (503) or have no quota (429), so try in order
TEXT_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-flash-latest",
]


def get_client() -> genai.Client:
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv(POC_DIR / ".env")
    if not os.getenv("GEMINI_API_KEY"):
        sys.exit("GEMINI_API_KEY が .env に設定されていません")
    return genai.Client()


def response_text(resp) -> str:
    """Text of a response. Transcribe models return `audio_transcription` parts instead of text."""
    parts = resp.candidates[0].content.parts or []
    texts = [p.text for p in parts if p.text]
    texts += [p.audio_transcription.text for p in parts
              if getattr(p, "audio_transcription", None) and p.audio_transcription.text]
    return "".join(texts).strip()


def generate(client: genai.Client, models: list[str], contents, **config) -> tuple[str, str, float]:
    """Try each model once; return (text, model, seconds). Exit if none is available."""
    cfg = types.GenerateContentConfig(
        http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
        **config,
    )
    for model in models:
        start = time.perf_counter()
        try:
            resp = client.models.generate_content(model=model, contents=contents, config=cfg)
        except errors.APIError as e:
            print(f"  × {model}: {e.code} {e.status}")
            continue
        return response_text(resp), model, time.perf_counter() - start
    print("すべてのモデルが利用できませんでした。しばらくしてから再実行してください。")
    sys.exit(1)
