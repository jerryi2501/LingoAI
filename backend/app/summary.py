"""
    ファイル名: summary.py
    作成日:     2026/11/23
    作成者:     nguyen dinh thai
    内容:       会議の録音から、AI（Gemini）で「会議のまとめ」を作る（会議が終わったあと、裏で動く）
                ・話者つきの文字起こし
                ・決定事項と TODO（日本語 ／ ベトナム語）。★を付けた発言は必ず入れる
                ・×を付けた発言の解説（ベトナム語の説明＋やさしい日本語）
"""

# ▼▼ ライブラリの読み込み ▼▼ ---------------------------
# Python に最初から入っているもの
import time
from pathlib import Path

# あとからインストールしたもの
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

# 自分で作ったもの
from app.database import get_meeting, get_subtitles, save_summary, set_meeting_status
# ▲▲ ライブラリの読み込み ▲▲ ---------------------------


# ▼▼ 設定値 ▼▼ -----------------------------------------
# 使うモデル（上から順に試す。混んでいる（503）・時間切れのときは次のモデルへ）
#   2026/11 の実測（無料枠）で一番安定していた 3.6 を先頭にした
#   （3.8・3.7 は 503 がよく出て、返事がないまま5分待たされることもあった）
SUMMARY_MODELS = [
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
]
# 1つのモデルを待つ時間（ミリ秒）＝ 基本の2分 ＋ 会議1分につき4秒
#   例：会議2分 → 約2分8秒、会議1時間 → 6分（長い会議ほど、AI が文字起こしを書く時間も長い）
#   返事がないモデルを長く待たず、早めに次のモデルへ切り替えるため
BASE_TIMEOUT_MS = 120000
TIMEOUT_PER_MINUTE_MS = 4000
BACKEND_DIR = Path(__file__).parent.parent      # backend フォルダ（録音ファイルの場所の基準）

# 言語コード → 言語名（プロンプトに書く）
LANGUAGE_NAMES = {"vi": "ベトナム語", "ja": "日本語"}
# ▲▲ 設定値 ▲▲ -----------------------------------------


# backend/.env を読み込む（GEMINI_API_KEY が使えるようになる）
load_dotenv()

# Gemini と通信する係を作る
client = genai.Client()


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


class SummaryResult(BaseModel):
    transcript: list[str]       # 話者つきの文字起こし（「[分:秒] 話者A: 発言」を1行ずつ）
    decisions: list[str]        # 決定事項（「日本語 ／ ベトナム語」を1件ずつ）
    todos: list[TodoItem]       # TODO
    unclear: list[UnclearItem]  # ×を付けた発言の解説
# ▲▲ AI が返す JSON の形 ▲▲ ------------------------------


# ==================================================
# 秒を「分:秒」の文字にする（例：125 → "02:05"）
# ==================================================
def format_time(total_seconds):
    minutes = total_seconds // 60
    seconds = total_seconds % 60
    return str(minutes).zfill(2) + ":" + str(seconds).zfill(2)


# ==================================================
# AI へのお願い（プロンプト）を作る
#   引数:   my_name      利用者の名前（なければ None）
#           target_lang  訳す言語コード（例: "vi"）
#           subtitles    字幕の行のリスト（★・× の行を探すため）
#           has_audio    録音があるか（ないときは字幕から作る）
# ==================================================
def make_prompt(my_name, target_lang, subtitles, has_audio):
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
    if has_audio is True:
        prompt += "添付の音声は、日本語の会議の録音です。\n"
    else:
        prompt += "録音がないため、下の「会議中の字幕」（自動の文字起こしで、誤りがあることがある）から作ってください。\n"
    prompt += "利用者は「" + my_name + "」さんで、" + language + "を話す人です。次の内容を JSON で作ってください。\n"
    prompt += "\n"
    prompt += "1. transcript：すべての発言を正確に書き起こし、1行ずつリストにする。1行は「[分:秒] 話者A: 発言」の形。\n"
    prompt += "   [分:秒] は録音の始めからの時刻。1行は1〜2文まで（長い発言は文ごとに行を分ける）。\n"
    prompt += "   金額・日付・時刻などの数字は数字で正確に書く。名前がわかる話者は名前を使う。\n"
    prompt += "2. decisions：会議で決まったこと。1件ずつ「日本語 ／ " + language + "訳」の形で書く。\n"
    prompt += "3. todos：やること。content は「日本語 ／ " + language + "訳」、assignee は担当者（わからなければ空の文字）、\n"
    prompt += "   due は期限を話された言い方のまま（なければ空の文字）、is_mine は担当者が利用者本人なら true。\n"
    prompt += "4. 利用者が会議中に★（重要）を付けた発言は、必ず decisions か todos のどちらかに入れ、その項目の先頭に「★」を付ける。\n"
    prompt += star_lines
    prompt += "5. unclear：利用者が会議中に×（わからない）を付けた発言の解説。下の一覧と同じ順番・同じ件数で作る。\n"
    prompt += "   expression はわからなかったと思われる表現を原文から短く抜き出す、\n"
    prompt += "   meaning は" + language + "での意味の説明だけ、easy_japanese はやさしい日本語での言い換えだけを書く。\n"
    prompt += unclear_lines
    prompt += "\n"
    prompt += "注意：★・× の原文は会議中の自動字幕なので、誤りがあることがある。録音の同じ時刻の発言を正しいものとする。\n"
    prompt += "音声（または字幕）にない内容は書かない。決定事項や TODO がなければ空のリストにする。\n"

    # 【処理4】録音がないときは、字幕を全部つける
    if has_audio is False:
        prompt += "\n会議中の字幕：\n"
        for i in range(len(subtitles)):
            row = subtitles[i]
            speaker = "相手"
            if row["speaker"] == "self":
                speaker = "自分"
            prompt += format_time(row["elapsed_sec"]) + " " + speaker + "：" + row["original_text"] + "\n"
    return prompt


# ==================================================
# 1つのモデルを待つ時間（ミリ秒）を、会議の長さから決める
#   引数:   meeting  会議の情報（started_at・ended_at を使う）
# ==================================================
def decide_timeout(meeting):
    # 【処理1】会議の長さ（分）を計算する（終了日時がなければ 0 分として扱う）
    meeting_minutes = 0
    if meeting["started_at"] is not None and meeting["ended_at"] is not None:
        meeting_minutes = (meeting["ended_at"] - meeting["started_at"]).total_seconds() / 60

    # 【処理2】基本の2分 ＋ 会議1分につき4秒
    return BASE_TIMEOUT_MS + int(meeting_minutes * TIMEOUT_PER_MINUTE_MS)


# ==================================================
# Gemini に聞く（モデルを上から順に試す）
#   引数:   contents    AI に送るもの（録音・プロンプト）
#           timeout_ms  1つのモデルを待つ時間（ミリ秒）
#   戻り値: SummaryResult（AI が作ったまとめ）
# ==================================================
def ask_gemini(contents, timeout_ms):
    # 【処理1】答えの形（JSON）と、待つ時間を決める
    #   response_schema：SummaryResult の形で答えてもらう
    #   automatic_function_calling：ツール（関数呼び出し）は使わない（余計な注意メッセージが出なくなる）
    #   http_options：待つ時間は timeout_ms まで、失敗しても同じモデルでやり直さない（すぐ次のモデルへ）
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=SummaryResult,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        http_options=types.HttpOptions(timeout=timeout_ms, retry_options=types.HttpRetryOptions(attempts=1)),
    )

    # 【処理2】モデルを1つずつ試す（失敗したら次のモデル）
    last_error = None
    for i in range(len(SUMMARY_MODELS)):
        model = SUMMARY_MODELS[i]
        try:
            start = time.perf_counter()
            response = client.models.generate_content(model=model, contents=contents, config=config)
            seconds = time.perf_counter() - start
            print("まとめ：" + model + " で作成（" + str(round(seconds, 1)) + " 秒）")
            # 答えの JSON を SummaryResult に変換して返す
            return SummaryResult.model_validate_json(response.text)
        except Exception as error:
            print("まとめ：" + model + " は使えません（" + str(error)[:80] + "）")
            last_error = error

    # 【処理3】全部のモデルがだめなら、エラーにする
    raise last_error


# ==================================================
# 録音（または字幕）から、まとめを作る（DB は使わない部分）
#   引数:   audio_path  録音ファイルの場所（なければ None）
#           timeout_ms  1つのモデルを待つ時間（ミリ秒）
#   戻り値: SummaryResult
# ==================================================
def summarize(audio_path, my_name, target_lang, subtitles, timeout_ms):
    # 【処理1】録音がなければ、字幕から作る
    if audio_path is None:
        prompt = make_prompt(my_name, target_lang, subtitles, False)
        return ask_gemini([prompt], timeout_ms)

    # 【処理2】録音ファイルを Gemini にアップロードする（長い会議でも送れるように Files API を使う）
    uploaded = client.files.upload(file=str(BACKEND_DIR / audio_path), config={"mime_type": "audio/webm"})
    try:
        # 【処理3】Gemini 側の準備ができるまで待つ
        while uploaded.state is not None and uploaded.state.name == "PROCESSING":
            time.sleep(2)
            uploaded = client.files.get(name=uploaded.name)

        # 【処理4】録音とプロンプトを送って、まとめを作ってもらう
        prompt = make_prompt(my_name, target_lang, subtitles, True)
        return ask_gemini([uploaded, prompt], timeout_ms)
    finally:
        # 【処理5】アップロードした録音は、使い終わったら消す
        client.files.delete(name=uploaded.name)


# ==================================================
# 会議のまとめを作って、DB に保存する（会議の終わりに、裏で動く）
#   引数:   meeting_id  会議ID
# ==================================================
def make_summary(meeting_id):
    try:
        # 【処理1】会議と字幕を DB から読む
        meeting = get_meeting(meeting_id)
        subtitles = get_subtitles(meeting_id)

        # 【処理2】×を付けた行の行番号を、順番に集める（AI の解説と、この順番で組み合わせる）
        unclear_row_nos = []
        for i in range(len(subtitles)):
            if subtitles[i]["is_unclear"] == 1:
                unclear_row_nos.append(subtitles[i]["row_no"])

        # 【処理3】1つのモデルを待つ時間を、会議の長さから決める
        timeout_ms = decide_timeout(meeting)
        print("まとめ：会議ID " + str(meeting_id) + " を作ります（1つのモデルを最大 " + str(timeout_ms // 1000) + " 秒待つ）")

        # 【処理4】まとめを作る
        result = summarize(meeting["audio_path"], meeting["my_name"], meeting["target_lang"], subtitles, timeout_ms)

        # 【処理5】DB に保存する（状態は done になる）
        save_summary(meeting_id, result, unclear_row_nos)
        print("まとめ：会議ID " + str(meeting_id) + " のまとめを保存しました")

    except Exception as error:
        # 【処理6】失敗したら、状態を error にする（あとで、もう一度作れる）
        print("まとめ：会議ID " + str(meeting_id) + " のまとめに失敗しました：" + str(error))
        set_meeting_status(meeting_id, "error")
