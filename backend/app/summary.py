"""
    ファイル名: summary.py
    作成日:     2026/11/23
    更新日:     2026/11/30  長い会議に対応（録音を10分ずつに分けて文字起こし → 文字起こしからまとめ）
                2026/12/01  話題ごとの要点を追加（10分ずつ要点を出す → 全体を話題に分ける）
                2026/12/22  会議中の×の解説を追加（×を押したら、その発言をすぐに解説する）
                            発言サポートを追加（今聞かれていることと、日本語の言い方を3つ出す）
                            言いたいこと（ベトナム語）を、会議で言える日本語にする機能を追加
    作成者:     nguyen dinh thai
    内容:       会議の録音から、AI（Gemini）で「会議のまとめ」を作る（会議が終わったあと、裏で動く）
                手順1. 録音を10分ずつに分けて（ffmpeg）、1つずつ AI で文字起こしする（話者つき）
                       録音が使えないときは、会議中の字幕を文字起こしの代わりにする
                手順2. 文字起こしの10分ごとに、AI で要点を書き出す（1つ1つに、話された時刻を付ける）
                手順3. 全体から、AI で次のものを作る
                       ・概要、要点を話題ごとに分けた目次、特に大事な要点
                       ・決定事項と TODO（日本語 ／ ベトナム語）。★を付けた発言が当たるときは先頭に★
                       ・×を付けた発言の解説（ベトナム語の説明＋やさしい日本語）
                ※ 2時間の会議の録音を1回で送ったら、AI が文字起こしを途中でやめてしまった（2026/11/30 の説明会）。
                  10分ずつなら1回の量が少ないので、最後まで正確に書ける。要点も10分ずつ出すので、話の落ちが少ない
                ※ 要点には必ず「話された時刻」を付ける → 画面で、元の発言（前後の会話）をすぐ確かめられる
                会議中の×の解説（explain_unclear）：×が押された発言だけを、軽いモデルですぐに解説する
                ※ 会議中は字幕しかないので速さを優先し、会議のあとに録音から作り直した解説に置きかえる
"""

# ▼▼ ライブラリの読み込み ▼▼ ---------------------------
# Python に最初から入っているもの
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

# あとからインストールしたもの
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

# ふりがな用の辞書（janome）。入っていなくても、ふりがなが出ないだけで、ほかの機能は動く
try:
    from janome.tokenizer import Tokenizer
    tokenizer = Tokenizer()
except ImportError:
    tokenizer = None
    print("ふりがな：janome が入っていないので、ふりがなは出ません（pip install janome で入ります）")

# 自分で作ったもの
from app.database import (
    get_explanations, get_meeting, get_subtitles, save_explanation, save_summary, set_meeting_status,
)
# ▲▲ ライブラリの読み込み ▲▲ ---------------------------


# ▼▼ 設定値 ▼▼ -----------------------------------------
# 使うモデル（上から順に試す。混んでいる（503）・回数制限（429）・時間切れのときは次のモデルへ）
#   2026/11 の実測（無料枠）で一番安定していた 3.6 を先頭にした
#   （3.8・3.7 は 503 がよく出て、返事がないまま5分待たされることもあった）
SUMMARY_MODELS = [
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",    # 予備：flash-lite-latest だけが一瞬混んでいるとき、すぐこちらで作れる
]
# 録音を分ける長さ（秒）＝10分
#   2時間の説明会の録音で実測：10分ずつなら12個とも最後まで文字起こしでき、1個 19〜50 秒だった
PART_SEC = 600
# 分けた録音の音質（1チャンネル・24kbps：声には十分で、10分で約1.8MB と小さい）
PART_BITRATE = "24k"
# 1つのモデルを待つ時間（ミリ秒）＝ 45秒 ＋ 録音1秒につき0.2秒（ただし、下の上限まで）
#   例：1分半の会議 → 約1分、10分の録音 → 2分45秒
#   前はいつも3分待っていたので、1分半の会議でも、返事のないモデル1つのために3分かかった（12/22 の実測：190秒のうち180秒）
#   実測：10分の録音の文字起こしは 19〜50 秒（遅いときで 138 秒）、1分半の録音は 14〜51 秒
WAIT_BASE_MS = 45000
WAIT_PER_SEC_MS = 200
TRANSCRIBE_TIMEOUT_MS = 180000  # 上限：文字起こし
SUMMARY_TIMEOUT_MS = 180000     # 上限：全体のまとめ
POINTS_TIMEOUT_MS = 120000      # 上限：10分ごとの要点（文字だけなので短い）
# 10分ぶんの文字がこれ以上あるのに要点が0個なら、AI にもう一度聞く（話の落ちを防ぐ）
MIN_PART_CHARS = 300
# どのモデルも使えない（混雑 503 など）とき、待ってから全部のモデルを試し直す回数と、待つ秒数（5秒 → 10秒 → 15秒）
#   12/3 の夜中：flash-lite まで全部 503 の瞬間があり、すぐ聞き直しても同じだった（少し待つと使えた）
#   12/22：軽いモデルの混雑は数秒で直ることが多かったので、待つ時間を短くした（前は 15秒 → 30秒）
GEMINI_ROUNDS = 4
RETRY_WAIT_SEC = 5
# 10分の文字起こし・要点の結果がおかしいとき（短すぎる・要点が0個）に、聞き直す回数
#   （エラーのときは ask_gemini が待って試し直しているので、ここでは聞き直さない）
TRANSCRIBE_TRIES = 2
POINTS_TRIES = 2
# 文字起こしが、同じ10分の会議中の字幕の文字数のこの割合より短ければ「途中で切れた」とみなす
#   （ふつうは文字起こしのほうが字幕より長い。11/30 の説明会では 1.1〜1.4 倍）
SHORT_RATIO = 0.5
# 会議中の×の解説・発言サポートで使うモデル（上から順に試す）
#   会議中はすぐに答えがほしいので、軽くて速い flash-lite を使う（12/22 の実測：1〜3秒。大きいモデルは混雑か10秒以上）
#   混雑（503）は一瞬のことが多く、1秒後に聞き直すと使えることが多いので、2つの flash-lite を交互に試す
#   大きいモデル（3.6 など）は、無料枠だと1日20回まで（12/22 に確認）なので、まとめのために残しておく
EXPLAIN_MODELS = [
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
]
EXPLAIN_RETRY_SEC = 1           # 失敗したとき、次のモデルを試すまで待つ秒数
EXPLAIN_TIMEOUT_MS = 10000      # 1つのモデルを待つ時間（ミリ秒）。Gemini で決められるいちばん短い時間＝10秒
EXPLAIN_BEFORE_ROWS = 3         # まとめのときに×の解説を作り足す場合、前の字幕を何行渡すか（会議中の画面と同じ）
EXPLAIN_LIMIT_SEC = 20          # この秒数をすぎたら、次のモデルは試さない（会議中に長く待たせない）
# 次の10分を文字起こしするとき、前の10分の最後の何行を参考に渡すか（話者の呼び方をそろえるため）
CONTEXT_LINES = 5
BACKEND_DIR = Path(__file__).parent.parent      # backend フォルダ（録音ファイルの場所の基準）

# 言語コード → 言語名（プロンプトに書く）
LANGUAGE_NAMES = {"vi": "ベトナム語", "ja": "日本語"}
# どの話題にも入らなかった要点を入れる話題の名前（言語コードごと）
OTHER_TOPIC_TITLES = {"vi": "その他の要点 ／ Các ý khác"}
# ▲▲ 設定値 ▲▲ -----------------------------------------


# backend/.env を読み込む（GEMINI_API_KEY・FFMPEG_PATH が使えるようになる）
load_dotenv()

# Gemini と通信する係を作る
client = genai.Client()

# 最後にうまくいったモデル（文字起こしでは、次の10分をこのモデルから試す）
#   AI が混んでいるとき、10分ごとに同じ「使えないモデル」を待たないため。会議ごとに None に戻す
last_good_model = None

# この会議で、返事がないまま時間切れになったモデル（あとまわしにして、同じモデルを何回も待たない）。会議ごとに空にする
slow_models = []


# ▼▼ AI が返す JSON の形 ▼▼ ------------------------------
# （この形を Gemini に渡すと、必ずこの形の JSON で答えてくれる）
class TodoItem(BaseModel):
    content: str        # やること（「日本語 ／ ベトナム語」）
    assignee: str       # 担当者（わからなければ空の文字）
    due: str            # 期限（話された言い方のまま。なければ空の文字）
    is_mine: bool       # 担当者が利用者本人か


class UnclearItem(BaseModel):
    expression: str     # わからなかったと思われる表現（原文から短く）
    meaning: str        # 意味の説明（ベトナム語）
    easy_japanese: str  # やさしい日本語での言い換え（別の項目にして、表示を毎回同じ形にする）
    sentence_meaning: str   # その発言全体で言いたいこと（ベトナム語。字幕の訳がまちがっていてもわかるように）


# 発言サポート・「言いたいこと → 日本語」で AI が返す答え（ふりがなは、あとで辞書を使って付ける）
class SupportReply(BaseModel):
    ja: str             # そのまま声に出せる日本語
    translated: str     # 意味（ベトナム語）


class SupportAnswer(BaseModel):
    is_asked: bool              # 利用者が何か聞かれているか
    question_ja: str            # 聞かれている文（字幕から抜き出す）
    question_translated: str    # 何を聞かれているか（ベトナム語）
    answer: SupportReply        # 答える
    ask_back: SupportReply      # 聞き返す
    later: SupportReply         # 確認してから答える


# 「言いたいこと → 日本語」で AI が返す答え
class SayAnswer(BaseModel):
    polite: SupportReply    # ていねいな言い方
    short: SupportReply     # 短くて言いやすい言い方


# 手順2で AI が返す答え（10分ぶんの要点）
class PointItem(BaseModel):
    time: str           # 話された時刻（mm:ss）
    ja: str             # 要点（日本語）
    translated: str     # 要点の訳（ベトナム語）


class PartPoints(BaseModel):
    points: list[PointItem]


# 手順3で AI が返す答え（文字起こしと要点は手順1・2で作るので、番号で指すだけ → AI が書く量が少なく、速い）
class TopicItem(BaseModel):
    title_ja: str           # 話題の名前（日本語）
    title_translated: str   # 話題の名前（ベトナム語）
    point_nos: list[int]    # この話題に入る要点の番号


class SummaryAnswer(BaseModel):
    overview_ja: str            # 概要（日本語、2〜3文）
    overview_translated: str    # 概要（ベトナム語）
    topics: list[TopicItem]     # 話題ごとの目次
    main_point_nos: list[int]   # 特に大事な要点の番号
    decisions: list[str]        # 決定事項（「日本語 ／ ベトナム語」を1件ずつ）
    todos: list[TodoItem]       # TODO
    unclear: list[UnclearItem]  # ×を付けた発言の解説
# ▲▲ AI が返す JSON の形 ▲▲ ------------------------------


# ▼▼ DB に保存するまとめの形 ▼▼ ---------------------------
class PointResult(BaseModel):
    elapsed_sec: int    # 話された時刻（会議の始めからの秒）
    content: str        # 「日本語 ／ ベトナム語」
    is_main: bool       # 特に大事な要点か


class TopicResult(BaseModel):
    title: str          # 「日本語 ／ ベトナム語」
    start_sec: int      # 話題の最初の要点の時刻
    end_sec: int        # 話題の最後の要点の時刻
    points: list[PointResult]


class SummaryResult(BaseModel):
    transcript: list[str]       # 話者つきの文字起こし（「[分:秒] 話者A: 発言」を1行ずつ）
    overview: str               # 概要（「日本語 ／ ベトナム語」）
    topics: list[TopicResult]   # 話題ごとの要点
    decisions: list[str]
    todos: list[TodoItem]
    unclear: list[UnclearItem]
# ▲▲ DB に保存するまとめの形 ▲▲ ---------------------------


# ==================================================
# 秒を「分:秒」の文字にする（例：125 → "02:05"、7121 → "118:41"）
# ==================================================
def format_time(total_seconds):
    minutes = total_seconds // 60
    seconds = total_seconds % 60
    return str(minutes).zfill(2) + ":" + str(seconds).zfill(2)


# ==================================================
# 行の先頭の「[分:秒]」を秒にする（例："[02:05] 話者A: …" → 125）
#   「[時:分:秒]」の形にも対応する
#   戻り値: 秒（[分:秒] で始まっていなければ None）
# ==================================================
def read_time(line):
    # 【処理1】先頭が「[」で、「]」があるか調べる
    end = line.find("]")
    if line.startswith("[") is False or end == -1:
        return None

    # 【処理2】「:」で分けて、秒にする（数字でなければ None）
    parts = line[1:end].split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    except ValueError:
        return None
    return None


# ==================================================
# 文字起こしの最後の発言の時刻（秒）を返す（＝会議のだいたいの長さ。時刻がなければ 0）
# ==================================================
def last_time(lines):
    for i in range(len(lines) - 1, -1, -1):
        sec = read_time(lines[i])
        if sec is not None:
            return sec
    return 0


# ==================================================
# 「話者A: [00:17] 発言」のように時刻が行の途中にあるとき、先頭に移す（"[00:17] 話者A: 発言"）
#   AI がたまにこの形で書くことがあり、そのままだと時刻を読めないため
# ==================================================
def move_time_to_front(line):
    start = line.find("[")
    # 先頭から12文字以内に「[」がなければ、そのまま返す
    if start <= 0 or start > 12:
        return line
    # 「[」の前が「話者A:」のような話者名（「:」で終わる）でなければ、そのまま返す（文の途中の [ ] は動かさない）
    speaker = line[:start].strip()
    if speaker.endswith(":") is False and speaker.endswith("：") is False:
        return line
    sec = read_time(line[start:])
    if sec is None:
        return line
    end = line.find("]", start)
    return line[start:end + 1] + " " + speaker + " " + line[end + 1:].strip()


# ==================================================
# 日本語の文字と文字の間の空白を消す（例："思っ て いただけれ ば" → "思っていただければ"）
#   軽いモデルは、単語ごとに空白を入れて書くことがあるため（英語の単語の間の空白は残す）
# ==================================================
def remove_spaces(text):
    result = ""
    for i in range(len(text)):
        char = text[i]
        # 前と後ろが両方とも英数字・記号（ASCII）以外の文字なら、この空白は使わない
        if char == " " and i > 0 and i < len(text) - 1:
            if ord(text[i - 1]) > 127 and ord(text[i + 1]) > 127:
                continue
        result = result + char
    return result


# ==================================================
# 会議中の字幕を、文字起こしと同じ形の行にする
#   （録音が使えないとき、または文字起こしに失敗した10分の代わりに使う）
#   引数:   subtitles  字幕の行のリスト
#           start_sec  この秒から（含む）
#           end_sec    この秒まで（含まない。None なら最後まで）
#   戻り値: 「[分:秒] 相手: 発言」の行のリスト
# ==================================================
def subtitles_to_lines(subtitles, start_sec, end_sec):
    lines = []
    for i in range(len(subtitles)):
        row = subtitles[i]
        # 【処理1】時間の範囲の外の行は使わない
        if row["elapsed_sec"] < start_sec:
            continue
        if end_sec is not None and row["elapsed_sec"] >= end_sec:
            continue
        # 【処理2】話者を「自分」「相手」にして、1行にする
        speaker = "相手"
        if row["speaker"] == "self":
            speaker = "自分"
        lines.append("[" + format_time(row["elapsed_sec"]) + "] " + speaker + ": " + row["original_text"])
    return lines


# ==================================================
# ffmpeg（録音を分けるソフト）の場所を探す
#   .env の FFMPEG_PATH に書いてあればそれを使い、なければ PATH から探す
#   戻り値: ffmpeg の場所（見つからなければ None）
# ==================================================
def find_ffmpeg():
    path = os.getenv("FFMPEG_PATH")
    if path is not None and path != "":
        found = shutil.which(path)
        if found is not None:
            return found
    return shutil.which("ffmpeg")


# ==================================================
# 録音を10分ずつのファイルに分ける（ffmpeg を使う）
#   引数:   ffmpeg      ffmpeg の場所
#           audio_file  録音ファイル（webm）
#           work_dir    分けたファイルを置くフォルダ
#   戻り値: 分けたファイルのリスト（時間の順）
# ==================================================
def split_audio(ffmpeg, audio_file, work_dir):
    # 【処理1】ffmpeg に渡すコマンドを作る
    #   -ac 1 -c:a libopus -b:a 24k ：1チャンネルの小さい音声にする
    #   -f segment -segment_time 600：600 秒（10分）ごとに別のファイルにする
    #   -reset_timestamps 1         ：どのファイルも 0 秒から始める
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-i", str(audio_file),
        "-ac", "1", "-c:a", "libopus", "-b:a", PART_BITRATE,
        "-f", "segment", "-segment_time", str(PART_SEC), "-reset_timestamps", "1",
        str(work_dir / "part_%03d.ogg"),
    ]

    # 【処理2】実行する（失敗したらエラーになる）
    subprocess.run(command, check=True, capture_output=True)

    # 【処理3】できたファイルを名前の順（＝時間の順）に並べて返す
    return sorted(work_dir.glob("part_*.ogg"))


# ==================================================
# Gemini に聞くときの設定を作る
#   automatic_function_calling：ツール（関数呼び出し）は使わない（余計な注意メッセージが出なくなる）
#   http_options：待つ時間は timeout_ms まで、失敗しても同じモデルでやり直さない（すぐ次のモデルへ）
#   schema：答えの JSON の形（文字のまま受け取るときは None）
# ==================================================
def make_config(timeout_ms, schema):
    config = types.GenerateContentConfig(
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        http_options=types.HttpOptions(timeout=timeout_ms, retry_options=types.HttpRetryOptions(attempts=1)),
    )
    # JSON で答えてほしいときは、答えの形も渡す
    if schema is not None:
        config.response_mime_type = "application/json"
        config.response_schema = schema
    return config


# ==================================================
# 1つのモデルを待つ時間（ミリ秒）を決める
#   引数:   content_sec  AI に読んでもらう会議の長さ（秒）
#           max_ms       上限（ミリ秒）
# ==================================================
def decide_timeout(content_sec, max_ms):
    if content_sec < 0:
        content_sec = 0
    timeout_ms = WAIT_BASE_MS + int(content_sec * WAIT_PER_SEC_MS)
    if timeout_ms > max_ms:
        timeout_ms = max_ms
    return timeout_ms


# ==================================================
# Gemini に聞く（モデルを上から順に試す）
#   引数:   contents    AI に送るもの（録音・プロンプト）
#           timeout_ms  1つのモデルを待つ時間（ミリ秒）
#           schema      答えの JSON の形（文字のまま受け取るときは None）
#           first_model 最初に試すモデル（None なら SUMMARY_MODELS の順）
#   戻り値: schema の形の答え（schema が None なら文字）
# ==================================================
def ask_gemini(contents, timeout_ms, schema, first_model):
    # 関数の外の変数 last_good_model を書きかえるための宣言
    global last_good_model

    # 【処理1】設定を作る
    config = make_config(timeout_ms, schema)

    # 【処理2】試す順番を決める（first_model があれば先頭にして、残りは SUMMARY_MODELS の順）
    #         この会議で時間切れになったモデルは、いちばん後ろにする
    models = []
    if first_model is not None:
        models.append(first_model)
    for i in range(len(SUMMARY_MODELS)):
        if SUMMARY_MODELS[i] != first_model and SUMMARY_MODELS[i] not in slow_models:
            models.append(SUMMARY_MODELS[i])
    for i in range(len(slow_models)):
        if slow_models[i] != first_model:
            models.append(slow_models[i])

    # 【処理3】モデルを1つずつ試す（失敗したら次のモデル）
    #         全部だめなら少し待って、もう一度全部を試す（混雑は少し待つと直ることが多い）
    last_error = None
    for round_no in range(GEMINI_ROUNDS):
        for i in range(len(models)):
            model = models[i]
            # 2回目からは、時間切れになったモデルは試さない（また長く待つだけになるため）
            if round_no > 0 and model in slow_models:
                continue
            start = time.perf_counter()
            try:
                response = client.models.generate_content(model=model, contents=contents, config=config)
                seconds = time.perf_counter() - start
                # 返事が空なら失敗とみなして、次のモデルへ
                if response.text is None or response.text.strip() == "":
                    raise ValueError("返事が空でした")
                print("まとめ：" + model + " で作成（" + str(round(seconds, 1)) + " 秒）")
                last_good_model = model
                if model in slow_models:
                    slow_models.remove(model)
                if schema is None:
                    return response.text
                # 答えの JSON を schema の形に変換して返す
                return schema.model_validate_json(response.text)
            except Exception as error:
                seconds = time.perf_counter() - start
                print("まとめ：" + model + " は使えません（" + str(round(seconds)) + " 秒、" + str(error)[:80] + "）")
                last_error = error
                # 待つ時間をほとんど使い切っていたら「時間切れ」とみなして、覚えておく
                if seconds >= timeout_ms / 1000 * 0.9 and model not in slow_models:
                    slow_models.append(model)
        # 全部のモデルが時間切れなら、これ以上は待たない（あとで「もう一度まとめる」を押せる）
        if len(slow_models) >= len(models):
            break
        # 最後の回でなければ、待ってからもう一度（5秒 → 10秒 → 15秒）
        if round_no < GEMINI_ROUNDS - 1:
            wait_sec = RETRY_WAIT_SEC * (round_no + 1)
            print("まとめ：どのモデルも使えないので、" + str(wait_sec) + " 秒待ってもう一度試します")
            time.sleep(wait_sec)

    # 【処理4】何回試しても全部のモデルがだめなら、エラーにする
    raise last_error


# ==================================================
# 10分の録音1つを文字起こしする
#   引数:   part_file       分けた録音ファイル
#           offset_sec      この録音が、会議の始めから何秒目か
#           previous_lines  前の10分の最後の数行（話者の呼び方をそろえるため。最初は空のリスト）
#   戻り値: 「[分:秒] 話者: 発言」の行のリスト（時刻は会議の始めからに直したもの）
#   ※ 利用者の名前はプロンプトに書かない（書いたら、軽いモデルが説明会の発表者まで利用者の名前にしてしまった）
# ==================================================
def transcribe_part(part_file, offset_sec, previous_lines):
    # 【処理1】プロンプトを作る
    prompt = ""
    prompt += "添付の音声は、日本語の会議の録音の一部（約10分）です。発言をそのまま正確に文字起こししてください。\n"
    prompt += "・要約しない。「えー」「あの」などの言いよどみは書かなくてよい。単語の間に空白を入れない。\n"
    prompt += "・金額・人数・日付などの数字は、聞こえた通りに算用数字で書く（例：84億7700万円、3万人、2026年）。\n"
    prompt += "・1〜2文ごとに改行し、1行を「[分:秒] 話者A: 発言」の形にする。[分:秒] はこの音声の始めからの時刻。\n"
    prompt += "・話者は 話者A・話者B… とする（音声の中で名前を名乗った人は、その名前でもよい）。\n"
    prompt += "・話している人がいなければ「（発言なし）」とだけ書く。\n"
    if len(previous_lines) > 0:
        prompt += "\n参考：前の部分の最後の発言（話者の呼び方を同じにするため。ここは書き直さない）\n"
        for i in range(len(previous_lines)):
            prompt += previous_lines[i] + "\n"

    # 【処理2】録音とプロンプトを送って、文字起こししてもらう（10分で約1.8MB なので、そのまま送れる）
    #         前の10分でうまくいったモデルから試す
    #         待つ時間は録音の長さで決める（音質は 24kbps なので、ファイルの大きさ × 8 ÷ 24000 ＝ 秒数）
    data = part_file.read_bytes()
    audio = types.Part.from_bytes(data=data, mime_type="audio/ogg")
    timeout_ms = decide_timeout(len(data) * 8 / 24000, TRANSCRIBE_TIMEOUT_MS)
    text = ask_gemini([audio, prompt], timeout_ms, None, last_good_model)

    # 【処理3】1行ずつ見て、時刻を「会議の始めから」に直す
    #   例：2つ目の10分（offset_sec = 600）の "[01:05]" → 会議の "[11:05]"
    lines = []
    raw_lines = text.split("\n")
    for i in range(len(raw_lines)):
        line = move_time_to_front(remove_spaces(raw_lines[i].strip()))
        # 空の行・「（発言なし）」・``` は使わない
        if line == "" or line == "（発言なし）" or line.startswith("```"):
            continue
        sec = read_time(line)
        if sec is not None:
            line = "[" + format_time(offset_sec + sec) + "]" + line[line.find("]") + 1:]
        lines.append(line)
    return lines


# ==================================================
# 手順1：会議の文字起こしを作る
#   録音があれば、10分ずつに分けて AI で文字起こしする
#   録音が使えない（録音なし・ファイルがない・ffmpeg がない・分けられない）ときは、会議中の字幕を使う
#   戻り値: （文字起こしの行のリスト, 録音から作ったか）
# ==================================================
def make_transcript(audio_path, subtitles):
    # 【処理1】録音が使えるか調べる（使えなければ字幕を使う）
    if audio_path is None:
        print("まとめ：録音がないので、会議中の字幕から作ります")
        return subtitles_to_lines(subtitles, 0, None), False
    audio_file = BACKEND_DIR / audio_path
    if audio_file.exists() is False:
        print("まとめ：録音ファイルが見つからないので、会議中の字幕から作ります（" + audio_path + "）")
        return subtitles_to_lines(subtitles, 0, None), False
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        print("まとめ：ffmpeg が見つからないので、会議中の字幕から作ります（.env の FFMPEG_PATH を確認してください）")
        return subtitles_to_lines(subtitles, 0, None), False

    # 【処理2】録音を10分ずつに分ける（一時フォルダに置いて、最後にフォルダごと消す）
    work_dir = Path(tempfile.mkdtemp(prefix="lingoai_"))
    try:
        try:
            parts = split_audio(ffmpeg, audio_file, work_dir)
        except Exception as error:
            print("まとめ：録音を分けられなかったので、会議中の字幕から作ります（" + str(error)[:80] + "）")
            return subtitles_to_lines(subtitles, 0, None), False
        print("まとめ：録音を " + str(len(parts)) + " 個に分けました（10分ずつ）")

        # 【処理3】1つずつ順番に文字起こしする（同時に送ると、無料枠の回数制限（429）にかかりやすい）
        lines = []
        for i in range(len(parts)):
            offset_sec = i * PART_SEC
            print("まとめ：文字起こし " + str(i + 1) + "/" + str(len(parts)) + "（" + format_time(offset_sec) + "〜）")

            # 前の10分の最後の数行を、時刻を外して参考にする
            previous_lines = []
            first = len(lines) - CONTEXT_LINES
            if first < 0:
                first = 0
            for j in range(first, len(lines)):
                previous_line = lines[j]
                if read_time(previous_line) is not None:
                    previous_line = previous_line[previous_line.find("]") + 1:].strip()
                previous_lines.append(previous_line)

            # この10分の会議中の字幕（文字起こしの長さの確認と、うまくいかなかったときの代わりに使う）
            subtitle_lines = subtitles_to_lines(subtitles, offset_sec, offset_sec + PART_SEC)
            min_chars = count_chars(subtitle_lines) * SHORT_RATIO

            # 文字起こしする（字幕と比べて短すぎるときは、もう一度だけ聞く）
            #   ※ AI が混んでいると、エラーを出さずに途中で書くのをやめることがある（11/30 の説明会で 10分ぶんが 505文字）
            part_lines = None
            for attempt in range(TRANSCRIBE_TRIES):
                try:
                    result_lines = transcribe_part(parts[i], offset_sec, previous_lines)
                except Exception as error:
                    # ask_gemini が待って試し直してもだめだったので、これ以上は聞かない
                    print("まとめ：文字起こしに失敗しました（" + str(error)[:80] + "）")
                    break
                # 前の結果より長ければ、こちらを使う
                if part_lines is None or count_chars(result_lines) > count_chars(part_lines):
                    part_lines = result_lines
                if count_chars(part_lines) >= min_chars:
                    break
                print("まとめ：文字起こしが字幕より短すぎます（" + str(count_chars(part_lines)) + " 文字／字幕 "
                      + str(count_chars(subtitle_lines)) + " 文字）")

            # どうしてもうまくいかなかった10分は、その時間の字幕で代わりにする（全部を失敗にしない）
            if part_lines is None or count_chars(part_lines) < min_chars:
                print("まとめ：この10分は会議中の字幕で代わりにします")
                part_lines = ["[" + format_time(offset_sec) + "] ※この10分は文字起こしがうまくできなかったため、会議中の字幕です"]
                part_lines.extend(subtitle_lines)
            lines.extend(part_lines)
        return lines, True

    finally:
        # 【処理4】分けたファイルを、フォルダごと消す
        shutil.rmtree(work_dir, ignore_errors=True)


# ==================================================
# 行のリストの文字数を数える
# ==================================================
def count_chars(lines):
    total = 0
    for i in range(len(lines)):
        total = total + len(lines[i])
    return total


# ==================================================
# 文字起こしの行を、時刻で10分ずつのかたまりに分ける
#   （[分:秒] がない行は、前の行と同じかたまりに入れる）
#   戻り値: かたまりのリスト（1つは {"start_sec": 600, "lines": [...]}）
# ==================================================
def group_lines(transcript_lines):
    groups = []
    current = None
    for i in range(len(transcript_lines)):
        line = transcript_lines[i]
        # 【処理1】この行が入るかたまりの始まり（秒）を決める（例：11:05 → 600）
        sec = read_time(line)
        if sec is not None:
            start_sec = (sec // PART_SEC) * PART_SEC
        elif current is not None:
            start_sec = current["start_sec"]
        else:
            start_sec = 0
        # 【処理2】今のかたまりと違えば、新しいかたまりを作る
        if current is None or current["start_sec"] != start_sec:
            current = {"start_sec": start_sec, "lines": []}
            groups.append(current)
        current["lines"].append(line)
    return groups


# ==================================================
# 手順2：10分ぶんの文字起こしから、要点を書き出す
#   引数:   start_sec   このかたまりの始まり（秒）
#           part_lines  このかたまりの文字起こしの行
#           subtitles   字幕の行のリスト（この10分に★を付けた発言を探すため）
#           language    訳す言語の名前（例: "ベトナム語"）
#   戻り値: 要点のリスト（1つは {"sec": 739, "ja": "…", "translated": "…"}）
# ==================================================
def make_part_points(start_sec, part_lines, subtitles, language):
    end_sec = start_sec + PART_SEC

    # 【処理1】この10分の間に★を付けた発言を集める（必ず要点に入れてもらう）
    star_lines = ""
    for i in range(len(subtitles)):
        row = subtitles[i]
        if row["is_important"] == 1 and row["elapsed_sec"] >= start_sec and row["elapsed_sec"] < end_sec:
            star_lines += "- " + format_time(row["elapsed_sec"]) + "ごろ：「" + row["original_text"] + "」\n"

    # 【処理2】プロンプトを作る
    text = "\n".join(part_lines)
    prompt = ""
    prompt += "下は日本語の会議の文字起こしの一部（" + format_time(start_sec) + "〜" + format_time(end_sec) + "）です。\n"
    prompt += "[分:秒] は会議の始めからの時刻です。利用者は" + language + "を話す人です。\n"
    prompt += "利用者があとで確認したい情報を、要点として書き出してください。\n"
    prompt += "・具体的に書く：数字・金額・日付・期間・人数・名前・条件・手順・理由は、文字起こしの通りに残す。\n"
    prompt += "・1つの要点は1つの事柄（日本語で1〜2文）。あいさつ・言いよどみ・同じ話のくり返しは入れない。\n"
    prompt += "・話し言葉をそのまま写さず、短くわかりやすい書き言葉にする（例：「〜とかね」「えっと」は消す。文の終わりは「〜です。」「〜ます。」にそろえる）。\n"
    prompt += "・中身のある話は、短くても落とさない。会議の始めの「今日の内容・流れ」や自己紹介の中の事実も要点にする。\n"
    prompt += "・time はその内容が話された行の [分:秒]（mm:ss の形）、ja は日本語、translated は" + language + "訳。\n"
    if star_lines != "":
        prompt += "・利用者が★（重要）を付けた次の発言は、必ず要点に入れる。\n"
        prompt += star_lines
    prompt += "・文字起こしにないことは書かない。中身のある話がなければ、空のリストにする。\n"
    prompt += "\n文字起こし：\n" + text + "\n"

    # 【処理3】AI に聞く（前の10分でうまくいったモデルから試す。待つ時間は、この部分の長さで決める）
    #         失敗したとき・文字が十分あるのに要点が0個のときは、もう一度だけ聞く
    timeout_ms = decide_timeout(last_time(part_lines) - start_sec, POINTS_TIMEOUT_MS)
    answer = None
    last_error = None
    for attempt in range(POINTS_TRIES):
        try:
            result = ask_gemini([prompt], timeout_ms, PartPoints, last_good_model)
        except Exception as error:
            # ask_gemini が待って試し直してもだめだったので、これ以上は聞かない
            print("まとめ：要点を作れませんでした（" + str(error)[:80] + "）")
            last_error = error
            break
        if answer is None or len(result.points) > len(answer.points):
            answer = result
        if len(answer.points) > 0 or len(text) < MIN_PART_CHARS:
            break
        print("まとめ：要点が0個だったので、もう一度聞きます")
    if answer is None:
        raise last_error

    # 【処理4】時刻を秒にする（おかしな時刻は、10分の始まりにしておく）
    points = []
    for i in range(len(answer.points)):
        item = answer.points[i]
        time_text = item.time.replace("[", "").replace("]", "").strip()
        sec = read_time("[" + time_text + "]")
        if sec is None or sec < start_sec - 30 or sec > end_sec + 30:
            sec = start_sec
        points.append({"sec": sec, "ja": item.ja.strip(), "translated": item.translated.strip()})
    return points


# ==================================================
# 手順2：文字起こし全体を10分ずつに分けて、要点を書き出す
#   戻り値: 要点のリスト（時間の順。あとで 1, 2, 3… の番号で指す）
# ==================================================
def make_all_points(transcript_lines, subtitles, language):
    groups = group_lines(transcript_lines)
    all_points = []
    for i in range(len(groups)):
        group = groups[i]
        print("まとめ：要点 " + str(i + 1) + "/" + str(len(groups)) + "（" + format_time(group["start_sec"]) + "〜）")
        try:
            points = make_part_points(group["start_sec"], group["lines"], subtitles, language)
        except Exception as error:
            # どのモデルでも失敗した10分は、要点なしで先へ進む（全部を失敗にしない。文字起こしには残っている）
            print("まとめ：この10分の要点は作れませんでした（" + str(error)[:80] + "）")
            points = []
        all_points.extend(points)
    return all_points


# ==================================================
# 並べかえ用：話題・要点の時刻を返す
# ==================================================
def topic_start(topic):
    return topic.start_sec


def point_sec(point):
    return point.elapsed_sec


# ==================================================
# 話題を1つ作る（要点を時間の順に並べ、始まりと終わりの時刻を決める）
# ==================================================
def make_topic(title, points):
    points.sort(key=point_sec)
    return TopicResult(title=title, start_sec=points[0].elapsed_sec, end_sec=points[-1].elapsed_sec, points=points)


# ==================================================
# 手順3の AI の答え（話題に入る要点の番号）から、話題ごとの要点を組み立てる
#   ・どの話題にも入らなかった要点は「その他の要点」に入れる（要点を1つも落とさない）
#   引数:   answer       手順3の AI の答え
#           all_points   手順2の要点のリスト
#           target_lang  訳す言語コード（例: "vi"）
#   戻り値: 話題のリスト（時間の順）
# ==================================================
def build_topics(answer, all_points, target_lang):
    # 【処理1】要点ごとに「もう話題に入ったか」「特に大事か」を記録するリストを作る
    used = []
    is_main = []
    for i in range(len(all_points)):
        used.append(False)
        is_main.append(False)
    for i in range(len(answer.main_point_nos)):
        no = answer.main_point_nos[i]
        if no >= 1 and no <= len(all_points):
            is_main[no - 1] = True

    # 【処理2】話題ごとに、番号で指された要点を入れる（ない番号・2回目の番号は使わない）
    topics = []
    for i in range(len(answer.topics)):
        topic = answer.topics[i]
        points = []
        for j in range(len(topic.point_nos)):
            no = topic.point_nos[j]
            if no < 1 or no > len(all_points) or used[no - 1] is True:
                continue
            used[no - 1] = True
            points.append(make_point_result(all_points[no - 1], is_main[no - 1]))
        if len(points) > 0:
            topics.append(make_topic(join_bilingual(topic.title_ja, topic.title_translated), points))

    # 【処理3】どの話題にも入らなかった要点を「その他の要点」にまとめる
    others = []
    for i in range(len(all_points)):
        if used[i] is False:
            others.append(make_point_result(all_points[i], is_main[i]))
    if len(others) > 0:
        print("まとめ：話題に入らなかった要点が " + str(len(others)) + " 個あったので「その他」に入れます")
        topics.append(make_topic(OTHER_TOPIC_TITLES.get(target_lang, "その他の要点"), others))

    # 【処理4】話題を、始まりの時刻の順に並べる
    topics.sort(key=topic_start)
    return topics


# 要点1つを、DB に保存する形にする
def make_point_result(point, main):
    return PointResult(elapsed_sec=point["sec"], content=join_bilingual(point["ja"], point["translated"]), is_main=main)


# 「日本語 ／ 訳」の形にする（訳が空なら日本語だけ）
def join_bilingual(ja, translated):
    if translated.strip() == "":
        return ja.strip()
    return ja.strip() + " ／ " + translated.strip()


# ==================================================
# 手順3の AI へのお願い（プロンプト）を作る
#   引数:   my_name           利用者の名前（なければ None）
#           target_lang       訳す言語コード（例: "vi"）
#           subtitles         字幕の行のリスト（★・× の行を探すため）
#           transcript_lines  手順1の文字起こし
#           from_audio        文字起こしが録音から作ったものか（False なら会議中の字幕）
#           all_points        手順2の要点のリスト（1, 2, 3… の番号を付けて渡す）
# ==================================================
def make_prompt(my_name, target_lang, subtitles, transcript_lines, from_audio, all_points):
    # 【処理1】言語名と利用者の名前を決める
    language = LANGUAGE_NAMES.get(target_lang, target_lang)
    if my_name is None:
        my_name = "（未入力）"

    # 【処理2】★・× を付けた行を、「時刻・原文」の一覧にする（×には 1, 2, 3… と番号を付ける）
    star_lines = ""
    unclear_lines = ""
    unclear_count = 0
    for i in range(len(subtitles)):
        row = subtitles[i]
        line = format_time(row["elapsed_sec"]) + "ごろ：「" + row["original_text"] + "」\n"
        if row["is_important"] == 1:
            star_lines = star_lines + "- " + line
        if row["is_unclear"] == 1:
            unclear_count = unclear_count + 1
            unclear_lines = unclear_lines + str(unclear_count) + ". " + line
    if star_lines == "":
        star_lines = "（なし）\n"
    if unclear_lines == "":
        unclear_lines = "（なし）\n"

    # 【処理3】プロンプトを組み立てる
    prompt = ""
    if from_audio is True:
        prompt += "下の「文字起こし」は、日本語の会議の録音を AI が文字起こししたものです。\n"
    else:
        prompt += "下の「文字起こし」は、日本語の会議中の自動字幕です（聞き間違いがあることがある）。\n"
    prompt += "下の「要点の一覧」は、その文字起こしを10分ずつ要約したものです（番号つき）。\n"
    prompt += "利用者は「" + my_name + "」さんで、" + language + "を話す人です。次の内容を JSON で作ってください。\n"
    prompt += "\n"
    prompt += "1. overview_ja / overview_translated：何の会議で、何がわかったか・何が決まったかを2〜3文で（" + language + "訳も）。\n"
    prompt += "2. topics：要点の一覧を、会議の流れにそって話題ごとに分ける（目安 5〜10個）。\n"
    prompt += "   1つの話題は長くても20分くらい・要点15個くらいまで（長い話は、中身ごとに小さな話題に分ける）。\n"
    prompt += "   title_ja / title_translated は話題の短い名前（例：会社概要、見積もりの金額、次回までの作業）、\n"
    prompt += "   point_nos はその話題に入る要点の番号。すべての番号を、どれか1つの話題に入れる。\n"
    prompt += "3. main_point_nos：特に大事な要点の番号を5〜12個（会議に出ていない人が、これだけ読めば内容がわかるように）。\n"
    prompt += "4. decisions：会議で決まったこと。1件ずつ「日本語 ／ " + language + "訳」の形で書く。\n"
    prompt += "5. todos：やること。content は「日本語 ／ " + language + "訳」、assignee は担当者（わからなければ空の文字）、\n"
    prompt += "   due は期限を話された言い方のまま（なければ空の文字）、is_mine は担当者が利用者本人なら true。\n"
    prompt += "6. 利用者が会議中に★（重要）を付けた発言（下の一覧）のうち、決まったこと・やることに当たるものは、\n"
    prompt += "   必ず decisions か todos に入れ、その項目の先頭に「★」を付ける。\n"
    prompt += "   説明や感想など、決まったこと・やることではない発言は、無理に入れない（★の一覧は、まとめ画面に別に表示される）。\n"
    prompt += star_lines
    prompt += "7. unclear：利用者が会議中に×（わからない）を付けた発言の解説。下の一覧と同じ順番・同じ件数で作る。\n"
    prompt += "   expression はわからなかったと思われる表現を原文から短く抜き出す、\n"
    prompt += "   meaning は" + language + "での意味の説明だけ、easy_japanese はやさしい日本語での言い換えだけ、\n"
    prompt += "   sentence_meaning はその発言全体で言いたいことを、必ず" + language + "で1〜2文で書く"
    prompt += "（meaning と sentence_meaning は" + language + "、easy_japanese だけ日本語）。\n"
    prompt += unclear_lines
    prompt += "\n"
    prompt += "注意：★・× の原文は会議中の自動字幕なので、誤りがあることがある。文字起こしの同じ時刻の発言を正しいものとする。\n"
    prompt += "文字起こしにない内容は書かない。決定事項や TODO がなければ空のリストにする。\n"

    # 【処理4】要点の一覧（番号つき）と、文字起こしを全部つける
    prompt += "\n要点の一覧：\n"
    if len(all_points) == 0:
        prompt += "（なし）\n"
    for i in range(len(all_points)):
        point = all_points[i]
        prompt += str(i + 1) + ". [" + format_time(point["sec"]) + "] " + point["ja"] + "\n"
    prompt += "\n文字起こし：\n"
    for i in range(len(transcript_lines)):
        prompt += transcript_lines[i] + "\n"
    return prompt


# ==================================================
# まとめの AI が作った×の解説から、使ってよいものだけを選ぶ
#   ・数が×の数と違うときは、どの×の解説かわからないので、1つも使わない
#   ・解説した言葉が、その×の発言の中にないときは使わない（ほかの発言の解説かもしれない）
#   （12/22 の実測：軽いモデルは0件で返したり、×ではない発言の言葉を解説したりすることがあった）
#   戻り値: 使う解説のリスト と その行番号のリスト（同じ順番）
# ==================================================
def pick_explanations(answers, subtitles):
    # 【処理1】×を付けた行を、順番に集める
    unclear_rows = []
    for i in range(len(subtitles)):
        if subtitles[i]["is_unclear"] == 1:
            unclear_rows.append(subtitles[i])
    if len(answers) != len(unclear_rows):
        return [], []

    # 【処理2】i 番目の解説の言葉が、i 番目の×の発言にあるか調べる（空白の違いは気にしない）
    picked = []
    row_nos = []
    for i in range(len(answers)):
        expression = answers[i].expression.replace(" ", "").replace("　", "").strip("「」")
        text = unclear_rows[i]["original_text"].replace(" ", "").replace("　", "")
        if expression != "" and expression in text:
            picked.append(answers[i])
            row_nos.append(unclear_rows[i]["row_no"])
    return picked, row_nos


# ==================================================
# まだ解説がない×の発言を、1件ずつ AI に解説してもらって保存する
#   （まとめの AI の解説が使えなかったとき。会議中に作った解説がある×は、そのまま使う）
#   引数:   used_row_nos  まとめの AI の解説を使う行番号（この行は作らない）
# ==================================================
def fill_explanations(meeting_id, target_lang, subtitles, used_row_nos):
    # 【処理1】もう解説がある×の行番号を集める
    explained = list(used_row_nos)
    for item in get_explanations(meeting_id):
        explained.append(item["row_no"])

    # 【処理2】解説がない×だけを、1件ずつ作る
    for i in range(len(subtitles)):
        row = subtitles[i]
        if row["is_unclear"] == 0 or row["row_no"] in explained:
            continue
        # 前の字幕を数行つなげる（意味を考える参考）
        before_lines = subtitles_to_lines(subtitles[max(0, i - EXPLAIN_BEFORE_ROWS):i], 0, None)
        before_text = "\n".join(before_lines)
        try:
            item = explain_unclear(target_lang, row["original_text"], before_text)
            save_explanation(meeting_id, row["row_no"], item)
        except Exception as error:
            # 1件失敗しても、ほかの×とまとめは続ける
            print("まとめ：×の解説を作れませんでした（" + str(error)[:80] + "）")


# ==================================================
# 会議のまとめを作って、DB に保存する（会議の終わりに、裏で動く）
#   引数:   meeting_id  会議ID
# ==================================================
def make_summary(meeting_id):
    # 関数の外の変数を書きかえるための宣言
    global last_good_model, slow_models

    try:
        # 【処理1】会議と字幕を DB から読む（モデルの記憶は、会議ごとに消す）
        last_good_model = None
        slow_models = []
        meeting = get_meeting(meeting_id)
        subtitles = get_subtitles(meeting_id)
        start = time.perf_counter()
        print("まとめ：会議ID " + str(meeting_id) + " を作ります")

        # 【処理2】×を付けた行の行番号を、順番に集める（AI の解説と、この順番で組み合わせる）
        unclear_row_nos = []
        for i in range(len(subtitles)):
            if subtitles[i]["is_unclear"] == 1:
                unclear_row_nos.append(subtitles[i]["row_no"])

        # 【処理3】手順1：文字起こしを作る
        transcript_lines, from_audio = make_transcript(meeting["audio_path"], subtitles)
        print("まとめ：文字起こしができました（" + str(len(transcript_lines)) + " 行）")

        # 【処理4】手順2：10分ずつ、要点を書き出す
        language = LANGUAGE_NAMES.get(meeting["target_lang"], meeting["target_lang"])
        all_points = make_all_points(transcript_lines, subtitles, language)
        print("まとめ：要点ができました（" + str(len(all_points)) + " 個）")

        # 【処理5】手順3：全体から、概要・話題・大事な要点・決定事項・TODO・×の解説を作る
        #         （まとめは考える量が多いので、いつもの順番（3.6 から）で試す）
        prompt = make_prompt(meeting["my_name"], meeting["target_lang"], subtitles, transcript_lines, from_audio, all_points)
        timeout_ms = decide_timeout(last_time(transcript_lines), SUMMARY_TIMEOUT_MS)
        answer = ask_gemini([prompt], timeout_ms, SummaryAnswer, None)

        # 【処理5-2】×の解説は、正しい×の発言と合っているものだけ使う。足りない×は1件ずつ作る
        unclear, used_row_nos = pick_explanations(answer.unclear, subtitles)
        if len(used_row_nos) < len(unclear_row_nos):
            print("まとめ：×の解説は " + str(len(unclear_row_nos)) + " 件のうち " + str(len(used_row_nos)) + " 件だけ使います")
            fill_explanations(meeting_id, meeting["target_lang"], subtitles, used_row_nos)

        # 【処理6】文字起こし・要点・AI の答えを1つにして、DB に保存する（状態は done になる）
        result = SummaryResult(
            transcript=transcript_lines,
            overview=join_bilingual(answer.overview_ja, answer.overview_translated),
            topics=build_topics(answer, all_points, meeting["target_lang"]),
            decisions=answer.decisions,
            todos=answer.todos,
            unclear=unclear,
        )
        save_summary(meeting_id, result, used_row_nos)
        seconds = time.perf_counter() - start
        print("まとめ：会議ID " + str(meeting_id) + " のまとめを保存しました（話題 " + str(len(result.topics))
              + " 個、全部で " + str(round(seconds)) + " 秒）")

    except Exception as error:
        # 【処理7】失敗したら、状態を error にする（あとで、もう一度作れる）
        print("まとめ：会議ID " + str(meeting_id) + " のまとめに失敗しました：" + str(error))
        set_meeting_status(meeting_id, "error")


# ==================================================
# 会議中の×の解説：AI に送るプロンプトを作る
#   引数:   target_lang    訳す言語コード（例: "vi"）
#           original_text  ×が付いた発言（字幕の原文）
#           before_text    その前の発言（意味を考えるための参考。なければ空の文字）
# ==================================================
def make_explain_prompt(target_lang, original_text, before_text):
    language = LANGUAGE_NAMES.get(target_lang, target_lang)
    if before_text == "":
        before_text = "（なし）"

    prompt = ""
    prompt += "下は、日本語の会議の自動字幕です。" + language + "を話す参加者が「対象の発言」に「わからない」の印を付けました。\n"
    prompt += "会議中にすぐ読めるように、次の内容を短く JSON で書いてください。\n"
    prompt += "- expression：対象の発言の中で、外国人にいちばん難しい言葉か言い回しを1つ、短く抜き出す\n"
    prompt += "- meaning：その言葉の、この場面での意味を" + language + "で1文\n"
    prompt += "- easy_japanese：その言葉の、やさしい日本語での言い換え（短く）\n"
    prompt += "- sentence_meaning：対象の発言全体で言いたいことを" + language + "で1〜2文（数字と単位は正確に）\n"
    prompt += "注意：自動字幕なので、聞き間違いがあることがある。前の発言も見て、正しい意味を考える。\n"
    prompt += "数字が空白で分かれていることがある。続けて言った1つの数字として読む（例：「500 60万円」は 560万円、「3 65日」は 365日）。\n"
    prompt += "\n前の発言：\n" + before_text + "\n"
    prompt += "\n対象の発言：\n" + original_text + "\n"
    return prompt


# ==================================================
# 会議中に、軽いモデルですぐに聞く（×の解説・発言サポートで使う）
#   ・モデルを1つずつ試す（失敗したら次のモデル。決めた時間をすぎたらやめる）
#   引数:   prompt  AI に送る文章
#           schema  答えの JSON の形
#           label   ログに出す名前（例: "×の解説"）
#   戻り値: schema の形の答え。どのモデルも使えなければエラーになる
# ==================================================
def ask_quick(prompt, schema, label):
    config = make_config(EXPLAIN_TIMEOUT_MS, schema)
    start = time.perf_counter()
    last_error = None

    # 【処理1】モデルを1つずつ試す
    for i in range(len(EXPLAIN_MODELS)):
        model = EXPLAIN_MODELS[i]
        if time.perf_counter() - start > EXPLAIN_LIMIT_SEC:
            break
        try:
            response = client.models.generate_content(model=model, contents=[prompt], config=config)
            if response.text is None or response.text.strip() == "":
                raise ValueError("返事が空でした")
            answer = schema.model_validate_json(response.text)
            seconds = time.perf_counter() - start
            print(label + "：" + model + " で作成（" + str(round(seconds, 1)) + " 秒）")
            return answer
        except Exception as error:
            print(label + "：" + model + " は使えません（" + str(error)[:80] + "）")
            last_error = error
            time.sleep(EXPLAIN_RETRY_SEC)

    # 【処理2】全部だめなら、エラーにする（画面で「もう一度」を押せる）
    raise last_error


# ==================================================
# 会議中の×の解説を作る（×が押されたときに呼ばれる）
#   戻り値: 解説（UnclearItem）。どのモデルも使えなければエラーになる
# ==================================================
def explain_unclear(target_lang, original_text, before_text):
    prompt = make_explain_prompt(target_lang, original_text, before_text)
    item = ask_quick(prompt, UnclearItem, "×の解説")
    if target_lang == "vi":
        item.sentence_meaning = fix_numbers(original_text, item.sentence_meaning)
    return item


# ==================================================
# ふりがな：日本語の文を「文字と読み方」の部分に分ける
#   例: "確認します" → [{"text": "確認", "reading": "かくにん"}, {"text": "します", "reading": ""}]
#   ・読み方は AI ではなく、日本語の辞書（janome）で調べる
#     （12/22 の実測：軽いモデルに書かせると「すこだたかい」「水曜日＝すようび」のような間違いがあった。
#       声に出して読むものなので、正確な辞書を使うことにした）
# ==================================================

# 辞書の読み方では正しくならない言葉（2つ以上に分かれてしまう言葉など）
READING_FIXES = {
    "今日中": "きょうじゅう", "明日中": "あしたじゅう", "今週中": "こんしゅうちゅう", "来週中": "らいしゅうちゅう",
    "一人": "ひとり", "二人": "ふたり",
    "2日": "ふつか", "3日": "みっか", "4日": "よっか", "5日": "いつか", "6日": "むいか", "7日": "なのか",
    "8日": "ようか", "9日": "ここのか", "10日": "とおか", "14日": "じゅうよっか", "20日": "はつか", "24日": "にじゅうよっか",
}


# カタカナをひらがなにする（例："カクニン" → "かくにん"）
def to_hiragana(text):
    result = ""
    for char in text:
        if "ァ" <= char <= "ヶ":
            char = chr(ord(char) - 96)      # 文字コードで、カタカナはひらがなの 96 個うしろにある
        result = result + char
    return result


# 漢字が入っているか
def has_kanji(text):
    for char in text:
        if "一" <= char <= "龥" or char == "々":
            return True
    return False


# 1つの言葉に読み方を付ける。送りがなの部分は分ける（例："進み"・"すすみ" → 進（すす）＋ み）
def split_okurigana(word, reading):
    # 【処理1】後ろから、同じひらがなの部分（送りがな）を数える
    end = 0
    while end < len(word) - 1 and end < len(reading) - 1 and to_hiragana(word[-1 - end]) == reading[-1 - end]:
        end = end + 1
    # 【処理2】前から、同じひらがなの部分（「お願い」の「お」など）を数える
    start = 0
    while start < len(word) - end - 1 and start < len(reading) - end - 1 and to_hiragana(word[start]) == reading[start]:
        start = start + 1
    # 【処理3】「前のひらがな」「漢字（読み方つき）」「送りがな」に分ける（空の部分は入れない）
    parts = []
    if start > 0:
        parts.append({"text": word[:start], "reading": ""})
    parts.append({"text": word[start:len(word) - end], "reading": reading[start:len(reading) - end]})
    if end > 0:
        parts.append({"text": word[len(word) - end:], "reading": ""})
    return parts


# 辞書を使って、文を部分に分ける
def make_furigana(text):
    # 【処理1】辞書がなければ、読み方なしで返す
    if tokenizer is None:
        return [{"text": text, "reading": ""}]

    # 【処理2】文を言葉に分ける（例："来週確認します" → 来週／確認／し／ます）
    words = []
    for token in tokenizer.tokenize(text):
        words.append({"text": token.surface, "reading": to_hiragana(token.reading)})

    # 【処理3】1つずつ見て、漢字の言葉に読み方を付ける
    parts = []
    i = 0
    while i < len(words):
        word = words[i]["text"]
        # 次の言葉とつなげると READING_FIXES にある言葉なら、そちらの読み方を使う（例："今日"＋"中"）
        if i + 1 < len(words) and word + words[i + 1]["text"] in READING_FIXES:
            word = word + words[i + 1]["text"]
            parts.append({"text": word, "reading": READING_FIXES[word]})
            i = i + 2
            continue
        # 数字のあとの「月」は「がつ」（例：9月）
        if word == "月" and i > 0 and words[i - 1]["text"][-1].isdigit():
            parts.append({"text": word, "reading": "がつ"})
        elif has_kanji(word) is True and words[i]["reading"] != "*":
            parts.extend(split_okurigana(word, words[i]["reading"]))
        else:
            parts.append({"text": word, "reading": ""})
        i = i + 1
    return parts


# ==================================================
# 数の直し：訳の「万・億」のまちがいを、計算で直す（ベトナム語だけ）
#   例: 日本語「320万円」なのに、訳が「320 triệu yên」（＝3億2000万円）→「3,2 triệu yên」に直す
#   ・AI に「320万＝3,2 triệu」と教えても、軽いモデルはまちがえることがあった（12/22 の実測）
#     → 答えが1つに決まる計算なので、AI ではなくプログラムで直す
# ==================================================

# 数をベトナム語の言い方にする（例：3200000 → "3,2 triệu"、8477000000 → "8,477 tỷ"）
def format_vietnamese(number):
    if number >= 1000000000:
        value = number / 1000000000
        unit = " tỷ"
    elif number >= 1000000:
        value = number / 1000000
        unit = " triệu"
    else:
        value = number / 1000
        unit = " nghìn"
    # 小数点は「,」にして、いらない 0 を消す（例：3.200 → 3,2）
    text = "{:.3f}".format(value).rstrip("0").rstrip(".")
    return text.replace(".", ",") + unit


def fix_numbers(ja, translated):
    # 【処理1】日本語から「84億7700万」「320万」「3億」のような数を探す
    for match in re.finditer(r"(?:(\d+)億)?(?:(\d+)万)?", ja):
        oku = match.group(1)
        man = match.group(2)
        if oku is None and man is None:
            continue

        # 【処理2】正しい数を計算する
        number = 0
        if oku is not None:
            number = number + int(oku) * 100000000
        if man is not None:
            number = number + int(man) * 10000

        # 【処理3】よくあるまちがい（億 → tỷ、万 → triệu と、そのまま置きかえた形）を作る
        wrong = ""
        if oku is not None:
            wrong = oku + " tỷ"
        if man is not None:
            wrong = (wrong + " " + man + " triệu").strip()

        # 【処理4】正しい言い方がもうあるなら、直さない（「1億円と100万円」の訳の「100 triệu」は1億のことなので）
        correct = format_vietnamese(number)
        if re.search(r"(?<![\d.,])" + re.escape(correct), translated) is not None:
            continue

        # 【処理5】訳の中にまちがいがあれば、正しい言い方に直す（前に数字が続くときは、別の数なので直さない）
        translated = re.sub(r"(?<![\d.,])" + re.escape(wrong), correct, translated)
    return translated


# ==================================================
# AI の答えの中の日本語（ja）全部に、ふりがな（parts）を付け、訳の数を直して、dict で返す
# ==================================================
def finish_replies(answer, target_lang):
    data = answer.model_dump()
    for key in data:
        if isinstance(data[key], dict) and "ja" in data[key]:
            reply = data[key]
            reply["parts"] = make_furigana(reply["ja"])
            if target_lang == "vi":
                reply["translated"] = fix_numbers(reply["ja"], reply["translated"])
    return data


# ==================================================
# 会議中の AI に共通の決まり：数の言い方
#   （日本語の「万・億」とベトナム語の「nghìn・triệu・tỷ」は区切りが違い、軽いモデルがよくまちがえるため）
# ==================================================
def make_number_rule(target_lang):
    if target_lang != "vi":
        return ""
    rule = "・数の言い方（日本語 → ベトナム語）：1万＝10 nghìn、10万＝100 nghìn、100万＝1 triệu、280万＝2,8 triệu、320万＝3,2 triệu、"
    rule += "1000万＝10 triệu、1億＝100 triệu、10億＝1 tỷ。\n"
    return rule


# ==================================================
# 発言サポート：AI に送るプロンプトを作る
#   引数:   target_lang  訳す言語コード（例: "vi"）
#           my_name      利用者の名前（なければ None）
#           talk_text    最近の会話（「相手：…」「自分：…」を古い順に。最後の行が今）
# ==================================================
def make_support_prompt(target_lang, my_name, talk_text):
    language = LANGUAGE_NAMES.get(target_lang, target_lang)
    if my_name is None or my_name.strip() == "":
        my_name = "（未入力）"

    prompt = ""
    prompt += "下は、今行われている日本語の会議の自動字幕です（古い順。最後の行が今）。\n"
    prompt += "「自分」は利用者の発言、「相手」はほかの参加者の発言です。利用者の名前：" + my_name + "（" + language + "を話す人）。\n"
    prompt += "利用者は今、発言を求められて、何と言えばいいか困っています。すぐ読めるように短く、次の内容を JSON で書いてください。\n"
    prompt += "- is_asked：最後のほうの会話で、利用者（または参加者全員）が質問・依頼・意見を求められていれば true。\n"
    prompt += "  ほかの人の名前を呼んで聞いているだけなら false。\n"
    prompt += "- question_ja：聞かれている文を、字幕からそのまま短く抜き出す（false のときは、今の話題を日本語で1文）\n"
    prompt += "- question_translated：何を聞かれているか・何を求められているかを" + language + "で1〜2文（false のときは、今の話題）。\n"
    prompt += "  「それ」「そのへん」などは、前の会話から何のことかを入れて書く。遠回しな言い方は、本当に言いたいことを書く\n"
    prompt += "- answer：自分の考えや状況を言って、質問に答えるときの言い方（「確認します」だけにしない）。\n"
    prompt += "  意見を聞かれたときは、賛成か反対かを決めずに「私は〇〇だと思います。理由は〇〇です。」のように空ける\n"
    prompt += "- ask_back：意味がわからない・自信がないときに、聞き返す言い方。難しい言葉や遠回しな言い方があれば、\n"
    prompt += "  「すみません、〜というのは、〜ということでしょうか？」のように、自分の理解が合っているかを確かめる形にする\n"
    prompt += "- later：すぐに答えられないときに、確認してから返事をすると伝える言い方（いつ返事するかは「〇〇までに」と空ける）\n"
    prompt += "answer・ask_back・later の中身：\n"
    prompt += "  ja は会議でそのまま声に出せる、短くてていねいな話し言葉（です・ます。1〜2文）、\n"
    prompt += "  translated は" + language + "訳。\n"
    prompt += "大事な決まり：利用者しか知らないこと（進み具合・日付・数字・理由・賛成か反対か）は作らず、「〇〇」と書いて利用者が入れられるようにする。\n"
    prompt += make_number_rule(target_lang)
    prompt += "注意：自動字幕なので聞き間違いがあることがある。前後の会話から正しい意味を考える。\n"
    prompt += "\n会話：\n" + talk_text + "\n"
    return prompt


# ==================================================
# 発言サポートを作る（会議中に「発言サポート」が押されたときに呼ばれる）
#   戻り値: SupportAnswer の dict（日本語にふりがな付き）。どのモデルも使えなければエラーになる
# ==================================================
def make_support(target_lang, my_name, talk_text):
    prompt = make_support_prompt(target_lang, my_name, talk_text)
    answer = ask_quick(prompt, SupportAnswer, "発言サポート")
    if target_lang == "vi":
        answer.question_translated = fix_numbers(answer.question_ja, answer.question_translated)
    return finish_replies(answer, target_lang)


# ==================================================
# 言いたいこと → 日本語：AI に送るプロンプトを作る
#   引数:   target_lang  利用者の言語コード（例: "vi"）
#           talk_text    最近の会話（言葉をそろえるための参考。会議の前などで、なければ空の文字）
#           say_text     利用者が言いたいこと（利用者の言語）
# ==================================================
def make_say_prompt(target_lang, talk_text, say_text):
    language = LANGUAGE_NAMES.get(target_lang, target_lang)
    if talk_text.strip() == "":
        talk_text = "（なし）"

    prompt = ""
    prompt += "日本語の会議に参加している" + language + "話者が、言いたいことを" + language + "で書きました。\n"
    prompt += "会議でそのまま声に出せる日本語にして、次の内容を JSON で書いてください。\n"
    prompt += "- polite：ていねいで自然な言い方（です・ます。むずかしすぎる敬語は使わない。1〜3文）\n"
    prompt += "- short：同じ内容を、短くて言いやすくした言い方（です・ます。1〜2文）\n"
    prompt += "polite・short の中身：ja は日本語、\n"
    prompt += "  translated は ja だけを見て、必ず" + language + "に訳し直したもの。言いたいことの文を写さない\n"
    prompt += "  （日本語にしたときに意味が変わっていないか、本人が確かめるため。ja にない言葉は書かない）。\n"
    prompt += "大事な決まり：\n"
    prompt += "・書かれていないことを足さない。書かれていることを落とさない。\n"
    prompt += "・数字・金額の単位・日付・曜日・人の名前・「まだ」「できない」などの否定をまちがえない。\n"
    prompt += "・確かさを変えない：「たぶん・おそらく・〜と思う」（chắc, có lẽ など）は、short でも必ず残す（約束したように聞こえるため）。\n"
    prompt += "・khách hàng は「お客様」、自分の会社は「弊社」とする。\n"
    prompt += "・くだけた書き方や強い言い方は、意味を変えずに、会議に合うていねいな言い方にする。\n"
    prompt += "・" + language + "は、声調の記号なしや、まちがった綴りで書かれていることがある。会話の流れから正しい意味を考える。\n"
    prompt += "・会話に出てきた製品名・仕事の言葉があれば、同じ言葉を使う。\n"
    if target_lang == "vi":
        prompt += "・ベトナム語の曜日：thứ 2＝月曜日、thứ 3＝火曜日、thứ 4＝水曜日、thứ 5＝木曜日、thứ 6＝金曜日、thứ 7＝土曜日。\n"
    prompt += make_number_rule(target_lang)
    prompt += "\n会議の最近の会話（参考）：\n" + talk_text + "\n"
    prompt += "\n言いたいこと：\n" + say_text + "\n"
    return prompt


# ==================================================
# 言いたいこと（ベトナム語など）を、会議で言える日本語にする
#   戻り値: SayAnswer の dict（日本語にふりがな付き）。どのモデルも使えなければエラーになる
# ==================================================
def make_say(target_lang, talk_text, say_text):
    prompt = make_say_prompt(target_lang, talk_text, say_text)
    answer = ask_quick(prompt, SayAnswer, "言いたいこと")
    return finish_replies(answer, target_lang)
