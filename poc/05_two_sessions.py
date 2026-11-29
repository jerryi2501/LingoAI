"""PoC step 5: can the free tier run several Live Translate sessions AT THE SAME TIME?

LingoAI needs one session for the microphone (自分) and one for the meeting-tab audio (相手).
A third one would be needed briefly if we reconnect a long meeting by opening the new
session before closing the old one.

Each session gets its own ephemeral token (exactly like the browser will) and the sample
meeting audio is streamed to all of them in parallel, in 100 ms chunks at real-time speed.

Usage:  python poc/05_two_sessions.py [number_of_sessions]   (default 2)
Output: results/two_sessions_<n>.txt
"""
import asyncio
import audioop  # deprecated but available in Python 3.12; fine for a PoC
import datetime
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
SESSIONS = int(sys.argv[1]) if len(sys.argv) > 1 else 2
WAV = POC_DIR / "samples/meeting_ja_01.wav"
TARGET = "vi"
RATE = 16000                 # Live API input: 16 kHz, 16-bit, mono PCM
CHUNK = RATE * 2 // 10       # 100 ms
CONNECT_TIMEOUT = 15.0       # give up waiting for the other sessions to connect
TAIL_WAIT = 8.0              # keep listening this long after the audio ends

# same locked config as backend/app/live_token.py
LIVE_CONFIG = {
    "response_modalities": ["AUDIO"],
    "input_audio_transcription": {},
    "output_audio_transcription": {},
    "translation_config": {"target_language_code": TARGET},
}


def load_pcm16k(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wf:
        assert wf.getsampwidth() == 2, "16-bit WAV only"
        pcm = wf.readframes(wf.getnframes())
        if wf.getnchannels() == 2:
            pcm = audioop.tomono(pcm, 2, 0.5, 0.5)
        if wf.getframerate() != RATE:
            pcm, _ = audioop.ratecv(pcm, 2, 1, wf.getframerate(), RATE, None)
    return pcm


def make_token(admin: genai.Client) -> str:
    """One-use ephemeral token, same settings as the backend."""
    now = datetime.datetime.now(tz=datetime.timezone.utc)
    token = admin.auth_tokens.create(config={
        "uses": 1,
        "expire_time": now + datetime.timedelta(minutes=30),
        "new_session_expire_time": now + datetime.timedelta(minutes=1),
        "live_connect_constraints": {"model": MODEL, "config": LIVE_CONFIG},
    })
    return token.name


async def run_session(no: int, token: str, pcm: bytes, connected: list, start: asyncio.Event,
                      clock: dict, result: dict) -> None:
    result.update(connect=None, events=[], error=None)
    client = genai.Client(api_key=token, http_options={"api_version": "v1alpha"})
    t_connect = time.perf_counter()
    try:
        async with client.aio.live.connect(
            model=MODEL, config=types.LiveConnectConfig(response_modalities=["AUDIO"])
        ) as session:
            result["connect"] = time.perf_counter() - t_connect
            connected.append(no)
            await asyncio.wait_for(start.wait(), CONNECT_TIMEOUT)

            async def send() -> None:
                t0 = clock["t0"]
                for i in range(0, len(pcm), CHUNK):
                    await session.send_realtime_input(
                        audio=types.Blob(data=pcm[i:i + CHUNK], mime_type=f"audio/pcm;rate={RATE}")
                    )
                    await asyncio.sleep(max(0.0, t0 + (i // CHUNK + 1) * 0.1 - time.perf_counter()))
                await session.send_realtime_input(audio_stream_end=True)

            async def receive() -> None:
                while True:
                    async for msg in session.receive():
                        sc = msg.server_content
                        if not sc:
                            continue
                        now = time.perf_counter() - clock["t0"]
                        if sc.input_transcription and sc.input_transcription.text:
                            result["events"].append((now, "IN ", sc.input_transcription.text))
                        if sc.output_transcription and sc.output_transcription.text:
                            result["events"].append((now, "OUT", sc.output_transcription.text))
                            print(f"  [S{no} {now:6.2f}s] {sc.output_transcription.text}", flush=True)

            receiver = asyncio.create_task(receive())
            await send()
            await asyncio.sleep(TAIL_WAIT)
            if receiver.done() and receiver.exception():
                result["error"] = repr(receiver.exception())
            receiver.cancel()
    except Exception as e:  # quota / connection errors are exactly what we want to see
        result["error"] = repr(e)
        print(f"  [S{no}] エラー: {e!r}", flush=True)


async def main() -> None:
    pcm = load_pcm16k(WAV)
    audio_sec = len(pcm) / (RATE * 2)
    print(f"同時セッション数: {SESSIONS} / 音声: {WAV.name} ({audio_sec:.1f} 秒) / {MODEL}\n")

    admin = genai.Client(http_options={"api_version": "v1alpha"})
    tokens = [make_token(admin) for _ in range(SESSIONS)]
    print(f"一時トークン {len(tokens)} 個 発行OK\n")

    connected: list[int] = []
    start = asyncio.Event()
    clock = {"t0": 0.0}
    results = [dict() for _ in range(SESSIONS)]
    tasks = [
        asyncio.create_task(run_session(n + 1, tokens[n], pcm, connected, start, clock, results[n]))
        for n in range(SESSIONS)
    ]

    # start streaming when every session is connected (or failed / timed out)
    deadline = time.perf_counter() + CONNECT_TIMEOUT
    while (len(connected) < SESSIONS and time.perf_counter() < deadline
           and not all(t.done() for t in tasks)):
        await asyncio.sleep(0.1)
    print(f"接続できたセッション: {sorted(connected)} → 音声送信開始\n")
    clock["t0"] = time.perf_counter()
    start.set()
    await asyncio.gather(*tasks)

    # ---- summary ----
    lines = [f"model={MODEL} sessions={SESSIONS} audio={WAV.name} ({audio_sec:.1f}s)", ""]
    for n, r in enumerate(results, start=1):
        ins = [e for e in r["events"] if e[1] == "IN "]
        outs = [e for e in r["events"] if e[1] == "OUT"]
        lines += [
            f"== セッション {n} ==",
            f"接続: {r['connect']:.2f} 秒" if r["connect"] is not None else "接続: 失敗",
            f"最初の原文: {ins[0][0]:.2f} 秒 / 最初の訳文: {outs[0][0]:.2f} 秒" if ins and outs else "字幕なし",
            f"音声終了 → 最後の訳文: {outs[-1][0] - audio_sec:.2f} 秒" if outs else "",
            f"原文 {len(ins)} 件 / 訳文 {len(outs)} 件",
            f"エラー: {r['error']}" if r["error"] else "エラー: なし",
            "原文: " + "".join(e[2] for e in ins),
            "訳文: " + "".join(e[2] for e in outs),
            "",
        ]
    report = "\n".join(lines)
    print("\n" + report)

    results_dir = POC_DIR / "results"
    results_dir.mkdir(exist_ok=True)
    (results_dir / f"two_sessions_{SESSIONS}.txt").write_text(report, encoding="utf-8")
    print(f"保存: results/two_sessions_{SESSIONS}.txt")


if __name__ == "__main__":
    asyncio.run(main())
