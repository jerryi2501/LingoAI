"""PoC step 1: confirm the API key works and find the exact model IDs.

1. Loads GEMINI_API_KEY from poc/.env (the key itself is never printed)
2. Lists the models this key can use that matter for LingoAI
3. Translates one Japanese meeting sentence into Vietnamese and times it
"""
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

sys.stdout.reconfigure(encoding="utf-8")
load_dotenv(Path(__file__).parent / ".env")

if not os.getenv("GEMINI_API_KEY"):
    sys.exit("GEMINI_API_KEY が .env に設定されていません (poc/.env を確認してください)")

client = genai.Client()  # reads GEMINI_API_KEY from the environment

print("== LingoAI に関係するモデル ==")
keywords = ("flash", "live", "translate", "transcribe")
for m in client.models.list():
    name = m.name.removeprefix("models/")
    if any(k in name for k in keywords):
        actions = ", ".join(m.supported_actions or [])
        print(f"  {name:45s} [{actions}]")

# Not every listed model has free-tier quota (e.g. gemini-omni-* is 0), and free-tier
# models are often overloaded (503), so try candidates in order.
candidates = [os.getenv("GEMINI_TEXT_MODEL")] if os.getenv("GEMINI_TEXT_MODEL") else [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-flash-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

sentence = "来週の金曜日までに、見積書をお客様に送ってください。"
prompt = (
    "次の日本語の会議中の発言を、自然なベトナム語に翻訳してください。"
    "訳文だけを出力してください。\n\n" + sentence
)
# One attempt per model; fall through to the next one instead of retrying
no_retry = types.GenerateContentConfig(
    http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
)

print("\n== 翻訳テスト ==")
print(f"  原文: {sentence}")
for model in candidates:
    start = time.perf_counter()
    try:
        resp = client.models.generate_content(model=model, contents=prompt, config=no_retry)
    except errors.APIError as e:
        print(f"  × {model}: {e.code} {e.status}")
        continue
    elapsed = time.perf_counter() - start
    print(f"  ○ {model}")
    print(f"  訳文: {resp.text.strip()}")
    print(f"  応答時間: {elapsed:.2f} 秒")
    break
else:
    print("すべてのモデルが利用できませんでした。しばらくしてから再実行してください。")
    sys.exit(1)
