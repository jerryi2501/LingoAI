"""PoC step 4 (plan B): full transcription -> Flash translation with a glossary.

1. Transcribe the whole recording with Gemini Transcribe (speaker labels)
2. Measure the character error rate (CER) against the ground-truth script,
   and compare with the input transcription produced by Live Translate (PoC 03)
3. Translate JA -> VI with Flash twice: without and with a glossary,
   then check the tricky points automatically

Usage:  python poc/04_transcribe_translate.py
Output: results/transcribe_translate_vi.txt
"""
import re

from google.genai import types

from gemini_util import POC_DIR, TEXT_MODELS, generate, get_client

SAMPLE = POC_DIR / "samples" / "meeting_ja_01.wav"
TRUTH = POC_DIR / "samples" / "meeting_ja_01.txt"
LIVE_RESULT = POC_DIR / "results" / "live_translate_vi.txt"

# In the real app this comes from the user's glossary table
GLOSSARY = {
    "スマート受付システム": "Hệ thống Lễ tân Thông minh",
    "要件定義": "định nghĩa yêu cầu",
    "見積書": "báo giá",
    "権限": "phân quyền",
    "グエン": "chị Nguyễn (nữ)",
}

# Points that Live Translate got wrong: (description, regex that a correct translation matches)
CHECKS = [
    ("金額 320万円 = 3,2 triệu yên", r"3[.,]2\s*triệu|3[.,]200[.,]000|320\s*vạn"),
    ("製品名を統一", r"Lễ tân Thông minh"),
    ("グエンさん = chị", r"[Cc]hị Nguyễn"),
    ("水曜日までに = trước thứ Tư", r"trước thứ Tư"),
    ("午後3時 = 3 giờ chiều", r"3 giờ chiều|15 giờ|15:00"),
]


def normalize(text: str) -> str:
    """Drop speaker labels, punctuation and spaces so only spoken characters are compared."""
    text = re.sub(r"^\s*[^:：\n]{1,10}[:：]", "", text, flags=re.M)
    return re.sub(r"[\s、。,.!?！？「」・]", "", text)


def cer(ref: str, hyp: str) -> float:
    """Character error rate = Levenshtein distance / reference length."""
    ref, hyp = normalize(ref), normalize(hyp)
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1] / len(ref)


def translate(client, transcript: str, glossary: dict | None) -> tuple[str, str, float]:
    prompt = (
        "あなたは日本語とベトナム語の会議通訳者です。次の日本語の会議の文字起こしを、"
        "自然で正確なベトナム語に翻訳してください。\n"
        "- 話者ラベルは残し、1行ずつ対応させる\n"
        "- 数字・金額・日時は特に正確に（例: 万 = 10,000）\n"
        "- 訳文だけを出力する\n"
    )
    if glossary:
        terms = "\n".join(f"- {ja} → {vi}" for ja, vi in glossary.items())
        prompt += f"\n次の用語集の訳語を必ず使うこと:\n{terms}\n"
    return generate(client, TEXT_MODELS, prompt + "\n" + transcript)


def main() -> None:
    client = get_client()
    truth = TRUTH.read_text(encoding="utf-8")
    report: list[str] = []

    audio = types.Part.from_bytes(data=SAMPLE.read_bytes(), mime_type="audio/wav")
    lines = []

    # 1a. Dedicated Transcribe model (audio only; returns plain text, no speaker labels)
    print("== 1a. 文字起こし (Transcribe 専用モデル) ==")
    transcript, model, sec = generate(client, ["gemini-3.5-transcribe"], [audio])
    print(f"  ○ {model} ({sec:.1f} 秒)\n{transcript}\n")
    report += [f"== 1a. 文字起こし ({model}, {sec:.1f}s) ==", transcript, ""]
    lines.append(f"  {'Transcribe 専用モデル':28s} CER {cer(truth, transcript):.1%}  ({sec:.1f}s, 話者ラベルなし)")

    # 1b. Flash with an instruction (can label speakers)
    print("== 1b. 文字起こし (Flash + 話者分離) ==")
    labeled, model, sec = generate(
        client, TEXT_MODELS,
        [audio, "この会議音声を、話者ごとに「話者名: 発言」の形式で正確に文字起こししてください。"
                "話者名が分からない場合は 話者1, 話者2 とすること。文字起こしだけを出力。"],
    )
    print(f"  ○ {model} ({sec:.1f} 秒)\n{labeled}\n")
    report += [f"== 1b. 文字起こし Flash ({model}, {sec:.1f}s) ==", labeled, ""]
    lines.append(f"  {'Flash + 話者分離':28s} CER {cer(truth, labeled):.1%}  ({sec:.1f}s, {model})")

    if LIVE_RESULT.exists():
        live = LIVE_RESULT.read_text(encoding="utf-8").split("== 原文 (全文) ==\n")[1].split("\n")[0]
        lines.append(f"  {'Live Translate の原文字幕':28s} CER {cer(truth, live):.1%}  (リアルタイム)")

    # Translate the speaker-labelled version so the minutes can say who said what
    transcript = labeled
    print("== 2. 文字起こし精度 (正解スクリプトとの文字誤り率、低いほど良い) ==")
    print("\n".join(lines) + "\n")
    report += ["== 2. 文字起こし精度 (CER) ==", *lines, ""]

    for title, glossary in [("用語集なし", None), ("用語集あり", GLOSSARY)]:
        print(f"== 3. 翻訳 ({title}) ==")
        vi, model, sec = translate(client, transcript, glossary)
        print(f"  ○ {model} ({sec:.1f} 秒)\n{vi}\n")
        results = [f"  {'○' if re.search(rx, vi) else '×'} {desc}" for desc, rx in CHECKS]
        print("\n".join(results) + "\n")
        report += [f"== 3. 翻訳 {title} ({model}, {sec:.1f}s) ==", vi, "", *results, ""]

    out = POC_DIR / "results" / "transcribe_translate_vi.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(report), encoding="utf-8")
    print(f"保存: results/{out.name}")


if __name__ == "__main__":
    main()
