"""PoC step 2: generate a Japanese meeting audio sample with Gemini TTS.

Output (poc/samples/):
  meeting_ja_01.wav  - 2 speakers, 24 kHz / 16-bit / mono PCM
  meeting_ja_01.txt  - the script (ground truth for checking transcription/translation later)

The script deliberately contains things that are hard for translation:
deadlines, numbers, a person's name, a product name and business terms.
"""
import os
import sys
import time
import wave
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

sys.stdout.reconfigure(encoding="utf-8")
POC_DIR = Path(__file__).parent
load_dotenv(POC_DIR / ".env")
if not os.getenv("GEMINI_API_KEY"):
    sys.exit("GEMINI_API_KEY が .env に設定されていません")

OUT_DIR = POC_DIR / "samples"
NAME = "meeting_ja_01"

# Speaker labels must match the names used in the script below
SPEAKERS = {"田中": "Charon", "グエン": "Kore"}
SCRIPT = """\
田中: お疲れさまです。では、スマート受付システムの進捗確認を始めます。グエンさん、要件定義はどこまで進みましたか。
グエン: はい。画面一覧は完成しました。ただ、管理者画面の権限について、お客様にもう一度確認する必要があります。
田中: わかりました。では、来週の水曜日までに確認して、結果をチャットで共有してください。
グエン: 承知しました。それから、見積書の金額は三百二十万円で問題ないでしょうか。
田中: 大丈夫です。金曜日の午後三時に、私からお客様に送ります。
"""

PROMPT = "以下は日本の会社の打ち合わせです。ビジネスらしく、自然な速さで読み上げてください。\n\n" + SCRIPT

CANDIDATES = [
    os.getenv("GEMINI_TTS_MODEL"),
    "gemini-3.8-flash-tts",
    "gemini-3.1-flash-tts-preview",
    "gemini-3.8-flash-lite-tts",
    "gemini-2.5-flash-preview-tts",
]

config = types.GenerateContentConfig(
    response_modalities=["AUDIO"],
    speech_config=types.SpeechConfig(
        multi_speaker_voice_config=types.MultiSpeakerVoiceConfig(
            speaker_voice_configs=[
                types.SpeakerVoiceConfig(
                    speaker=speaker,
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
                    ),
                )
                for speaker, voice in SPEAKERS.items()
            ]
        )
    ),
    http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
)

client = genai.Client()
pcm = None
for model in filter(None, CANDIDATES):
    start = time.perf_counter()
    try:
        resp = client.models.generate_content(model=model, contents=PROMPT, config=config)
        pcm = resp.candidates[0].content.parts[0].inline_data.data
    except errors.APIError as e:
        print(f"× {model}: {e.code} {e.status}")
        continue
    except (AttributeError, IndexError, TypeError):
        print(f"× {model}: 音声データが返ってきませんでした")
        continue
    print(f"○ {model} ({time.perf_counter() - start:.1f} 秒で生成)")
    break

if not pcm:
    print("すべての TTS モデルが利用できませんでした。しばらくしてから再実行してください。")
    sys.exit(1)

OUT_DIR.mkdir(exist_ok=True)
wav_path = OUT_DIR / f"{NAME}.wav"
with wave.open(str(wav_path), "wb") as wf:
    wf.setnchannels(1)
    wf.setsampwidth(2)       # 16-bit
    wf.setframerate(24000)   # Gemini TTS outputs 24 kHz PCM
    wf.writeframes(pcm)
(OUT_DIR / f"{NAME}.txt").write_text(SCRIPT, encoding="utf-8")

seconds = len(pcm) / (24000 * 2)
print(f"保存: {wav_path.relative_to(POC_DIR)} ({seconds:.1f} 秒)")
print(f"保存: samples/{NAME}.txt (正解スクリプト)")
