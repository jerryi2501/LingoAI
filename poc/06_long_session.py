"""PoC step 6: long meetings (~3 h) with Live Translate.

Questions:
  1. How long does ONE connection last? (GoAway message / close code and reason)
  2. Can we continue with a NEW ephemeral token that carries the session-resumption
     handle, and how long is the gap without subtitles while switching?

A "microphone" task puts the sample meeting audio (looped) into a queue every 100 ms.
The connection sends from that queue, so audio that arrives while reconnecting is not
lost - it is sent right after the new connection opens.
A switch happens when the server sends GoAway, when the connection closes, or once at
FORCED_SWITCH_SEC (to test resumption even if no GoAway ever comes).

Usage:  python poc/06_long_session.py [minutes]   (default 20)
Output: results/long_session.txt
"""
import asyncio
import audioop  # deprecated but available in Python 3.12; fine for a PoC
import collections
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
MINUTES = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0
WAV = POC_DIR / "samples/meeting_ja_01.wav"
TARGET = "vi"
RATE = 16000                 # Live API input: 16 kHz, 16-bit, mono PCM
CHUNK = RATE * 2 // 10       # 100 ms
PAUSE_CHUNKS = 15            # 1.5 s of silence between loops of the sample (like a pause in a meeting)
FORCED_SWITCH_SEC = 120      # switch connections once here, even without GoAway
FLUSH_SEC = 1.5              # after stopping a connection, wait this long for its last subtitles

LIVE_CONFIG = {
    "response_modalities": ["AUDIO"],
    "input_audio_transcription": {},
    "output_audio_transcription": {},
    "translation_config": {"target_language_code": TARGET},
}

T0 = time.perf_counter()
log_lines: list[str] = []
state = {
    "handle": None,             # latest session-resumption handle
    "handles": 0,               # how many handles we received
    "forced_done": False,
    "switch_started": None,     # when the old connection stopped sending
    "subs_per_min": collections.Counter(),
    "connections": [],          # (no, start_s, end_s, why, resumed, first_sub_gap, backlog_s)
}


def log(msg: str) -> None:
    t = time.perf_counter() - T0
    line = f"[{t / 60:5.1f}分 {t:7.1f}s] {msg}"
    print(line, flush=True)
    log_lines.append(line)


def load_pcm16k(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wf:
        assert wf.getsampwidth() == 2, "16-bit WAV only"
        pcm = wf.readframes(wf.getnframes())
        if wf.getnchannels() == 2:
            pcm = audioop.tomono(pcm, 2, 0.5, 0.5)
        if wf.getframerate() != RATE:
            pcm, _ = audioop.ratecv(pcm, 2, 1, wf.getframerate(), RATE, None)
    return pcm


def make_token(admin: genai.Client, use_resumption: bool) -> str:
    """One-use ephemeral token. The resumption handle is locked into the token by the server side."""
    config = dict(LIVE_CONFIG)
    if use_resumption:
        config["session_resumption"] = {"handle": state["handle"]} if state["handle"] else {}
    now = datetime.datetime.now(tz=datetime.timezone.utc)
    token = admin.auth_tokens.create(config={
        "uses": 1,
        "expire_time": now + datetime.timedelta(minutes=30),
        "new_session_expire_time": now + datetime.timedelta(minutes=1),
        "live_connect_constraints": {"model": MODEL, "config": config},
    })
    return token.name


async def microphone(queue: asyncio.Queue, pcm: bytes, end_time: float) -> None:
    chunks = [pcm[i:i + CHUNK] for i in range(0, len(pcm), CHUNK)] + [bytes(CHUNK)] * PAUSE_CHUNKS
    n = 0
    start = time.perf_counter()
    while time.perf_counter() < end_time:
        queue.put_nowait(chunks[n % len(chunks)])
        n += 1
        await asyncio.sleep(max(0.0, start + n * 0.1 - time.perf_counter()))
    queue.put_nowait(None)  # end of meeting


async def run_connection(no: int, admin: genai.Client, queue: asyncio.Queue, use_resumption: bool) -> str:
    """Returns why the connection ended: goaway / closed / forced / end."""
    resumed = state["handle"] is not None and use_resumption
    token = make_token(admin, use_resumption)
    client = genai.Client(api_key=token, http_options={"api_version": "v1alpha"})
    t_connect = time.perf_counter()
    async with client.aio.live.connect(
        model=MODEL, config=types.LiveConnectConfig(response_modalities=["AUDIO"])
    ) as session:
        start_s = time.perf_counter() - T0
        backlog_s = queue.qsize() / 10
        log(f"接続{no} OK ({time.perf_counter() - t_connect:.2f}秒) resumed={resumed} "
            f"たまっていた音声={backlog_s:.1f}秒")
        stop = asyncio.Event()
        why = {"value": None}
        first_sub = {"gap": None}

        def finish(reason: str) -> None:
            if why["value"] is None:
                why["value"] = reason
            stop.set()

        async def send() -> None:
            while not stop.is_set():
                try:
                    chunk = await asyncio.wait_for(queue.get(), 0.5)
                except asyncio.TimeoutError:
                    continue
                if chunk is None:
                    finish("end")
                    return
                await session.send_realtime_input(audio=types.Blob(data=chunk, mime_type=f"audio/pcm;rate={RATE}"))
                if (not state["forced_done"] and use_resumption
                        and time.perf_counter() - T0 > FORCED_SWITCH_SEC):
                    state["forced_done"] = True
                    finish("forced")

        async def receive() -> None:
            try:
                while True:
                    async for msg in session.receive():
                        update = msg.session_resumption_update
                        if update and update.new_handle:
                            if state["handles"] == 0:
                                log(f"接続{no} 最初の再開ハンドルを受信 (resumable={update.resumable})")
                            state["handle"] = update.new_handle
                            state["handles"] += 1
                        if msg.go_away:
                            log(f"接続{no} GoAway 受信: time_left={msg.go_away.time_left}")
                            finish("goaway")
                        sc = msg.server_content
                        if sc and sc.output_transcription and sc.output_transcription.text:
                            now = time.perf_counter() - T0
                            state["subs_per_min"][int(now // 60)] += 1
                            if first_sub["gap"] is None:
                                first_sub["gap"] = now - (state["switch_started"] or start_s)
                                log(f"接続{no} 最初の訳文: {sc.output_transcription.text.strip()!r} "
                                    f"(切替開始から {first_sub['gap']:.1f}秒)")
            except Exception as e:  # the close code / reason is what we want to learn
                log(f"接続{no} 切断: {e!r}")
                finish("closed")

        sender = asyncio.create_task(send())
        receiver = asyncio.create_task(receive())
        await stop.wait()
        state["switch_started"] = time.perf_counter() - T0
        sender.cancel()
        if why["value"] != "closed":
            try:
                await session.send_realtime_input(audio_stream_end=True)
            except Exception:
                pass
            await asyncio.sleep(FLUSH_SEC)   # let the last subtitles of this connection arrive
        receiver.cancel()
    end_s = time.perf_counter() - T0
    state["connections"].append((no, start_s, end_s, why["value"], resumed, first_sub["gap"], backlog_s))
    log(f"接続{no} 終了 理由={why['value']} 長さ={(end_s - start_s) / 60:.1f}分")
    return why["value"]


async def main() -> None:
    pcm = load_pcm16k(WAV)
    log(f"開始: {MINUTES:.0f}分 / {WAV.name} をくり返し送信 / {MODEL}")
    admin = genai.Client(http_options={"api_version": "v1alpha"})
    queue: asyncio.Queue = asyncio.Queue()
    end_time = T0 + MINUTES * 60
    mic = asyncio.create_task(microphone(queue, pcm, end_time))

    use_resumption = True
    no = 0
    failures = 0
    while failures < 5:
        no += 1
        try:
            why = await run_connection(no, admin, queue, use_resumption)
            failures = 0
        except Exception as e:
            failures += 1
            log(f"接続{no} 失敗: {e!r}")
            if use_resumption and state["handles"] == 0:
                use_resumption = False
                log("→ session_resumption なしで再試行")
            elif state["handle"]:
                state["handle"] = None
                log("→ ハンドルを捨てて、新しいセッションで再試行")
            await asyncio.sleep(1)
            continue
        if why == "end":
            break
    mic.cancel()

    # ---- summary ----
    per_min = [state["subs_per_min"].get(m, 0) for m in range(int(MINUTES))]
    summary = [
        "",
        f"== まとめ: {MINUTES:.0f}分 / model={MODEL} ==",
        f"再開ハンドル受信: {state['handles']} 回",
        "接続一覧 (番号 / 開始 / 長さ / 終了理由 / resumed / 切替→最初の訳文 / たまっていた音声):",
        *[f"  #{c[0]}  {c[1] / 60:5.1f}分  {(c[2] - c[1]) / 60:5.1f}分  {c[3]:<7}  {c[4]!s:<5}  "
          f"{'-' if c[5] is None else f'{c[5]:.1f}秒':>6}  {c[6]:.1f}秒" for c in state["connections"]],
        f"1分ごとの訳文イベント数: {per_min}",
        f"訳文が0件の分: {[m for m, n in enumerate(per_min) if n == 0]}",
    ]
    for line in summary:
        log(line)

    results = POC_DIR / "results"
    results.mkdir(exist_ok=True)
    (results / "long_session.txt").write_text("\n".join(log_lines), encoding="utf-8")
    print("保存: results/long_session.txt")


if __name__ == "__main__":
    asyncio.run(main())
