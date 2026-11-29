"""PoC step 3: stream a Japanese meeting recording to Gemini Live Translate (JA -> VI)
and measure how fast subtitles come back.

The WAV is sent in 100 ms chunks at real-time speed, exactly like a microphone would.
Every transcription event is timestamped relative to the moment audio starts.

Usage:  python poc/03_live_translate.py [samples/xxx.wav] [target_lang]
Output: results/live_translate_<lang>.txt  (timeline + full transcripts)
        results/live_translate_<lang>.wav  (translated speech, 24 kHz)
"""
import asyncio
import audioop  # deprecated but available in Python 3.12; fine for a PoC
import os
import sys
import time
import wave
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

sys.stdout.reconfigure(encoding="utf-8")
POC_DIR = Path(__file__).parent
load_dotenv(POC_DIR / ".env")
if not os.getenv("GEMINI_API_KEY"):
    sys.exit("GEMINI_API_KEY が .env に設定されていません")

MODEL = os.getenv("GEMINI_LIVE_TRANSLATE_MODEL", "gemini-3.5-live-translate-preview")
WAV = POC_DIR / (sys.argv[1] if len(sys.argv) > 1 else "samples/meeting_ja_01.wav")
TARGET = sys.argv[2] if len(sys.argv) > 2 else "vi"
RATE = 16000                 # Live API input: 16 kHz, 16-bit, mono PCM
CHUNK = RATE * 2 // 10       # 100 ms
IDLE_TIMEOUT = 8.0           # stop when nothing arrives for this long after audio ends
MAX_WAIT_AFTER_AUDIO = 45.0  # hard stop so the script can never hang
DEBUG = os.getenv("LIVE_DEBUG") == "1"


def load_pcm16k(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wf:
        assert wf.getsampwidth() == 2, "16-bit WAV only"
        pcm = wf.readframes(wf.getnframes())
        if wf.getnchannels() == 2:
            pcm = audioop.tomono(pcm, 2, 0.5, 0.5)
        if wf.getframerate() != RATE:
            pcm, _ = audioop.ratecv(pcm, 2, 1, wf.getframerate(), RATE, None)
    return pcm


async def main() -> None:
    pcm = load_pcm16k(WAV)
    audio_sec = len(pcm) / (RATE * 2)
    print(f"音声: {WAV.name} ({audio_sec:.1f} 秒) → {TARGET} / {MODEL}\n")

    config = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        translation_config=types.TranslationConfig(target_language_code=TARGET),
    )

    events: list[tuple[float, str, str]] = []   # (seconds since audio start, kind, text)
    out_audio = bytearray()
    t0 = 0.0
    last_event = time.perf_counter()
    audio_done = asyncio.Event()

    client = genai.Client()
    t_connect = time.perf_counter()
    async with client.aio.live.connect(model=MODEL, config=config) as session:
        print(f"接続: {time.perf_counter() - t_connect:.2f} 秒\n")

        async def send() -> None:
            nonlocal t0
            t0 = time.perf_counter()
            for i in range(0, len(pcm), CHUNK):
                await session.send_realtime_input(
                    audio=types.Blob(data=pcm[i:i + CHUNK], mime_type=f"audio/pcm;rate={RATE}")
                )
                # pace to real time: chunk n is sent at n * 100 ms
                await asyncio.sleep(max(0.0, t0 + (i // CHUNK + 1) * 0.1 - time.perf_counter()))
            await session.send_realtime_input(audio_stream_end=True)
            audio_done.set()

        async def receive() -> None:
            nonlocal last_event
            while True:
                async for msg in session.receive():
                    sc = msg.server_content
                    if DEBUG:
                        kinds = [k for k, v in msg.model_dump(exclude_none=True).items()]
                        print(f"  (debug) {time.perf_counter() - t0:6.2f}s {kinds}", flush=True)
                    if not sc:
                        continue
                    now = time.perf_counter() - t0
                    if sc.input_transcription and sc.input_transcription.text:
                        events.append((now, "IN ", sc.input_transcription.text))
                        print(f"[{now:6.2f}s] 原文  {sc.input_transcription.text}")
                    if sc.output_transcription and sc.output_transcription.text:
                        events.append((now, "OUT", sc.output_transcription.text))
                        print(f"[{now:6.2f}s] 訳文  {sc.output_transcription.text}")
                    got_audio = False
                    if sc.model_turn:
                        for part in sc.model_turn.parts or []:
                            if part.inline_data and part.inline_data.data:
                                out_audio.extend(part.inline_data.data)
                                got_audio = True
                    if got_audio or sc.input_transcription or sc.output_transcription:
                        last_event = time.perf_counter()

        sender = asyncio.create_task(send())
        receiver = asyncio.create_task(receive())
        await sender
        deadline = time.perf_counter() + MAX_WAIT_AFTER_AUDIO
        while (time.perf_counter() - last_event < IDLE_TIMEOUT
               and time.perf_counter() < deadline and not receiver.done()):
            await asyncio.sleep(0.5)
        if receiver.done() and receiver.exception():
            print(f"受信エラー: {receiver.exception()!r}")
        receiver.cancel()

    # ---- summary ----
    ins = [e for e in events if e[1] == "IN "]
    outs = [e for e in events if e[1] == "OUT"]
    full_in = "".join(e[2] for e in ins)
    full_out = "".join(e[2] for e in outs)
    lines = [
        f"model={MODEL} target={TARGET} audio={WAV.name} ({audio_sec:.1f}s)",
        f"最初の原文字幕まで: {ins[0][0]:.2f} 秒" if ins else "原文字幕なし",
        f"最初の訳文字幕まで: {outs[0][0]:.2f} 秒" if outs else "訳文字幕なし",
        f"音声終了 → 最後の訳文まで: {outs[-1][0] - audio_sec:.2f} 秒" if outs else "",
        f"訳文イベント数: {len(outs)} / 翻訳音声: {len(out_audio) / 48000:.1f} 秒",
        "",
        "== 原文 (全文) ==", full_in,
        "",
        "== 訳文 (全文) ==", full_out,
        "",
        "== タイムライン ==",
        *[f"[{t:6.2f}s] {k} {txt}" for t, k, txt in events],
    ]
    report = "\n".join(lines)
    print("\n" + "\n".join(lines[:5]))

    results = POC_DIR / "results"
    results.mkdir(exist_ok=True)
    (results / f"live_translate_{TARGET}.txt").write_text(report, encoding="utf-8")
    if out_audio:
        with wave.open(str(results / f"live_translate_{TARGET}.wav"), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(bytes(out_audio))
    print(f"\n保存: results/live_translate_{TARGET}.txt / .wav")


if __name__ == "__main__":
    asyncio.run(main())
