"""
    ファイル名: main.py
    作成日:     2026/10/02
    作成者:     nguyen dinh thai
    内容:       LingoAI バックエンドの入口（ここからサーバーが始まる）
                ・GET  /api/health      サーバーが動いているか確認する
                ・GET  /api/languages   対応している言語の一覧を返す
                ・POST /api/live-token  ブラウザ用の一時トークンを発行する（再開ハンドルにも対応）
                ・POST /api/meetings                 会議を開始する（会議IDを返す）
                ・POST /api/meetings/{id}/subtitles  字幕をまとめて保存する
                ・POST /api/explain                  ×を付けた発言を、AI がすぐに解説する（会議中）
                ・POST /api/support                  今聞かれていることと、日本語の言い方を返す（会議中の発言サポート）
                ・POST /api/say                      言いたいこと（ベトナム語）を、会議で言える日本語にする
                ・POST /api/meetings/{id}/end        会議を終了して、まとめ作りを始める（裏で動く）
                ・POST /api/meetings/{id}/summary    まとめを作り直す（失敗したときなど）
                ・POST /api/meetings/{id}/audio      会議の録音ファイルを受け取って保存する
                ・GET  /api/meetings                 会議の一覧を返す
                ・GET  /api/meetings/{id}            会議のまとめ（概要・話題ごとの要点・決定事項・TODO・★・×の解説・文字起こし）を返す
                ・DELETE /api/meetings/{id}          会議を削除する（字幕・録音・まとめが全部消える）
                ・/static/〜            テスト画面（HTML・JS）を表示する
                ・起動したとき：まとめの途中で止まった会議を「エラー」にする（作り直せるように）
"""

# ▼▼ ライブラリの読み込み ▼▼ ---------------------------
# Python に最初から入っているもの
import threading
from contextlib import asynccontextmanager
from pathlib import Path

# あとからインストールしたもの
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# 自分で作ったもの
from app.database import (
    create_meeting, delete_meeting, end_meeting, get_explanations, get_key_points, get_meeting, get_meetings, get_subtitles,
    get_todos, get_topics, reset_unfinished_summaries, save_audio_path, save_explanation, save_subtitles,
    set_meeting_status,
)
from app.live_token import create_live_token
from app.summary import explain_unclear, make_say, make_summary, make_support
# ▲▲ ライブラリの読み込み ▲▲ ---------------------------


# ▼▼ 設定値 ▼▼ -----------------------------------------
# 対応している言語の一覧（言語を増やすときは、ここに足すだけ）
LANGUAGES = [
    {"code": "ja", "name": "日本語"},
    {"code": "vi", "name": "Tiếng Việt"},
]

# テスト画面（HTML・JS）が入っているフォルダ（backend/static）
STATIC_DIR = Path(__file__).parent.parent / "static"

# 会議の録音ファイルを置くフォルダ（backend/recordings。Git には入れない）
RECORDINGS_DIR = Path(__file__).parent.parent / "recordings"

# 今動いている「まとめ作り」のスレッド（サーバーを止めるとき、途中のものがあるか調べるため）
summary_threads = []
# ▲▲ 設定値 ▲▲ -----------------------------------------


# ==================================================
# サーバーを起動するとき・止めるときに動かす処理（lifespan）
#   yield の前：起動するときに1回だけ ／ yield の後：止めるとき
# ==================================================
@asynccontextmanager
async def lifespan(app):
    # 【処理1】前回サーバーを止めたときに「まとめ中」だった会議を「エラー」にする（作り直せるように）
    try:
        count = reset_unfinished_summaries()
        if count > 0:
            print("起動：まとめの途中で止まった会議を " + str(count) + " 件「エラー」にしました（まとめ画面で作り直せます）")
    except Exception as error:
        print("起動：DB を確認できませんでした（" + str(error) + "）")

    # 【処理2】ここでサーバーが動き始める
    yield

    # 【処理3】止めるとき：まとめの途中なら、作り直し方を知らせる
    count = 0
    for i in range(len(summary_threads)):
        if summary_threads[i].is_alive() is True:
            count = count + 1
    if count > 0:
        print("終了：まとめの途中の会議が " + str(count) + " 件あります。次に起動したら、まとめ画面の「もう一度まとめる」を押してください")


# アプリ本体を作る（uvicorn はこの「app」という名前の変数を探して起動する）
app = FastAPI(title="LingoAI API", lifespan=lifespan)


# ==================================================
# 共通：対応している言語コードか調べる
#   戻り値: True＝対応している ／ False＝対応していない
# ==================================================
def is_supported_language(code):
    for language in LANGUAGES:
        if language["code"] == code:
            return True
    return False


# ==================================================
# 共通：まとめ作りを、裏の仕事として始める
#   ・別のスレッドで動かすので、返事はすぐ返せる（まとめは1分〜10分以上かかる）
#   ・daemon=True：サーバーを止めたとき（Ctrl+C）、まとめの終わりを待たずにすぐ止まる
#     （前は FastAPI の BackgroundTasks を使っていたが、まとめの途中で止めると長いエラーが出て、
#       まとめが終わるまでサーバーが止まらなかった）
#   ・途中で止まったまとめは、次に起動したときに「エラー」にして、作り直せるようにする（lifespan の【処理1】）
# ==================================================
def start_summary(meeting_id):
    thread = threading.Thread(target=make_summary, args=(meeting_id,), daemon=True)
    summary_threads.append(thread)
    thread.start()


# ==================================================
# GET /api/health
# サーバーが動いているか確認するためのURL
# ==================================================
@app.get("/api/health")
def health():
    # dict（辞書）を return すると、FastAPI が自動で JSON に変えて返してくれる
    return {"status": "ok"}


# ==================================================
# GET /api/languages
# 対応している言語の一覧を返す
# ==================================================
@app.get("/api/languages")
def get_languages():
    return LANGUAGES


# ==================================================
# POST /api/live-token
# ブラウザ用の一時トークンを発行する
# ==================================================

# POST で受け取る JSON の形を決める（例: {"target_language": "vi"}）
# この形と違うデータが来たら、FastAPI が自動で 422 エラーを返してくれる
class LiveTokenRequest(BaseModel):
    target_language: str  # 訳す先の言語コード
    handle: str | None = None  # 再開ハンドル（送らなくてもよい。送らないときは None になる）


@app.post("/api/live-token")
def live_token(body: LiveTokenRequest):
    # 【処理1】対応していない言語なら 400 エラーを返す
    if is_supported_language(body.target_language) is False:
        raise HTTPException(status_code=400, detail="対応していない言語です")

    # 【処理2】一時トークンを作って返す（再開ハンドルがあれば一緒に渡す）
    token_data = create_live_token(body.target_language, body.handle)
    return token_data


# ==================================================
# POST /api/meetings
# 会議を開始する（会議表に1件登録して、会議IDを返す）
# ==================================================

# POST で受け取る JSON の形（例: {"title": "週次定例", "target_language": "vi", "my_name": "グエン"}）
class MeetingStartRequest(BaseModel):
    title: str                  # 会議名（空のときは「無題の会議」にする）
    target_language: str        # 訳す先の言語コード
    my_name: str | None = None  # 自分の名前（送らなくてもよい）


@app.post("/api/meetings")
def start_meeting(body: MeetingStartRequest):
    # 【処理1】対応していない言語なら 400 エラーを返す
    if is_supported_language(body.target_language) is False:
        raise HTTPException(status_code=400, detail="対応していない言語です")

    # 【処理2】会議名が空なら「無題の会議」にする（テーブルの桁数 100 文字までにそろえる）
    title = body.title.strip()
    if title == "":
        title = "無題の会議"
    title = title[:100]

    # 【処理3】自分の名前：空なら None（NULL）にし、テーブルの桁数 50 文字までにそろえる
    my_name = body.my_name
    if my_name is not None:
        my_name = my_name.strip()
        if my_name == "":
            my_name = None
        else:
            my_name = my_name[:50]

    # 【処理4】会議表に登録して、会議IDを返す
    meeting_id = create_meeting(title, body.target_language, my_name)
    return {"meeting_id": meeting_id}


# ==================================================
# POST /api/meetings/{meeting_id}/subtitles
# 字幕の行をまとめて保存する（会議中に30秒ごと・会議の終わりに呼ばれる）
# ==================================================

# 字幕1行分の形
class SubtitleRow(BaseModel):
    row_no: int             # 会議の中で何番目の行か
    speaker: str            # self＝自分 ／ other＝相手
    elapsed_sec: int        # 会議開始からの秒数
    original_text: str      # 原文
    translated_text: str    # 訳文（まだないときは空の文字）
    is_important: bool      # ★（重要）
    is_unclear: bool        # ×（わからない）


# POST で受け取る JSON の形（例: {"rows": [ {字幕1行分}, {字幕1行分} ]}）
class SubtitlesRequest(BaseModel):
    rows: list[SubtitleRow]


@app.post("/api/meetings/{meeting_id}/subtitles")
def save_meeting_subtitles(meeting_id: int, body: SubtitlesRequest):
    # 【処理1】字幕の行を保存して、保存した行の数を返す
    count = save_subtitles(meeting_id, body.rows)
    return {"saved": count}


# ==================================================
# POST /api/explain
# ×を付けた発言を、AI がすぐに解説する（会議中に×を押したとき呼ばれる）
#   ・会議が登録されていないとき（meeting_id が None）でも、解説は返す（保存だけしない）
# ==================================================

# POST で受け取る JSON の形
class ExplainRequest(BaseModel):
    meeting_id: int | None = None   # 会議ID（登録できなかったときは None）
    row_no: int                     # 会議の中で何番目の行か
    target_language: str            # 解説の言語コード
    original_text: str              # ×を付けた発言（原文）
    before_text: str = ""           # その前の発言（意味を考えるための参考）


@app.post("/api/explain")
def explain(body: ExplainRequest):
    # 【処理1】対応していない言語・空の発言なら 400 エラーを返す
    if is_supported_language(body.target_language) is False:
        raise HTTPException(status_code=400, detail="対応していない言語です")
    if body.original_text.strip() == "":
        raise HTTPException(status_code=400, detail="発言がまだありません")

    # 【処理2】AI に解説してもらう（どのモデルも使えないときは 503 エラーを返す）
    try:
        item = explain_unclear(body.target_language, body.original_text, body.before_text)
    except Exception:
        raise HTTPException(status_code=503, detail="AI が混んでいます。少し待ってから、もう一度押してください")

    # 【処理3】DB に保存する（保存に失敗しても、解説は画面に返す）
    if body.meeting_id is not None:
        try:
            count = save_explanation(body.meeting_id, body.row_no, item)
            if count == 0:
                print("×の解説：字幕がまだ保存されていないため、解説を保存できませんでした")
        except Exception as error:
            print("×の解説：保存できませんでした（" + str(error) + "）")
    return item


# ==================================================
# POST /api/support
# 発言サポート：今聞かれていることと、日本語の言い方（答える・聞き返す・後で答える）を返す
#   ・その場で使うものなので、DB には保存しない
# ==================================================

# POST で受け取る JSON の形
class SupportRequest(BaseModel):
    target_language: str            # 訳す言語コード
    my_name: str | None = None      # 利用者の名前（聞かれているのが利用者かを調べるため）
    talk_text: str                  # 最近の会話（「相手：…」「自分：…」。古い順）


@app.post("/api/support")
def support(body: SupportRequest):
    # 【処理1】対応していない言語・会話が空なら 400 エラーを返す
    if is_supported_language(body.target_language) is False:
        raise HTTPException(status_code=400, detail="対応していない言語です")
    if body.talk_text.strip() == "":
        raise HTTPException(status_code=400, detail="会話がまだありません")

    # 【処理2】AI に考えてもらって返す（どのモデルも使えないときは 503 エラーを返す）
    try:
        return make_support(body.target_language, body.my_name, body.talk_text)
    except Exception:
        raise HTTPException(status_code=503, detail="AI が混んでいます。少し待ってから、もう一度押してください")


# ==================================================
# POST /api/say
# 言いたいこと（ベトナム語）を、会議でそのまま言える日本語にする
#   ・その場で使うものなので、DB には保存しない
# ==================================================

# 言いたいことの長さの上限（画面の入力欄の maxlength と同じ）
SAY_MAX_CHARS = 300


# POST で受け取る JSON の形
class SayRequest(BaseModel):
    target_language: str    # 利用者の言語コード（訳す言語と同じ）
    talk_text: str = ""     # 最近の会話（参考。会議の前なら空でよい）
    say_text: str           # 言いたいこと


@app.post("/api/say")
def say(body: SayRequest):
    # 【処理1】対応していない言語・空・長すぎるときは 400 エラーを返す
    if is_supported_language(body.target_language) is False:
        raise HTTPException(status_code=400, detail="対応していない言語です")
    say_text = body.say_text.strip()
    if say_text == "":
        raise HTTPException(status_code=400, detail="言いたいことを入力してください")
    if len(say_text) > SAY_MAX_CHARS:
        raise HTTPException(status_code=400, detail=str(SAY_MAX_CHARS) + " 文字までで入力してください")

    # 【処理2】AI に日本語にしてもらって返す（どのモデルも使えないときは 503 エラーを返す）
    try:
        return make_say(body.target_language, body.talk_text, say_text)
    except Exception:
        raise HTTPException(status_code=503, detail="AI が混んでいます。少し待ってから、もう一度押してください")


# ==================================================
# POST /api/meetings/{meeting_id}/end
# 会議を終了して、まとめ作りを始める
#   ・まとめは1分〜10分以上かかるので「裏の仕事」にする（start_summary）
#     → 返事はすぐ返し、まとめは裏で作る（状態：summarizing → done ／ error）
# ==================================================
@app.post("/api/meetings/{meeting_id}/end")
def finish_meeting(meeting_id: int):
    # 【処理1】会議を終了にする（状態は summarizing＝まとめ中）
    count = end_meeting(meeting_id)

    # 【処理2】その会議IDがなければ 404 エラーを返す
    if count == 0:
        raise HTTPException(status_code=404, detail="会議が見つかりません")

    # 【処理3】まとめ作りを、裏の仕事として始める
    start_summary(meeting_id)
    return {"status": "summarizing"}


# ==================================================
# POST /api/meetings/{meeting_id}/summary
# まとめを作り直す（AI が混んでいて失敗したとき・作り直したいとき）
# ==================================================
@app.post("/api/meetings/{meeting_id}/summary")
def remake_summary(meeting_id: int):
    # 【処理1】状態を summarizing（まとめ中）にする
    count = set_meeting_status(meeting_id, "summarizing")

    # 【処理2】その会議IDがなければ 404 エラーを返す
    if count == 0:
        raise HTTPException(status_code=404, detail="会議が見つかりません")

    # 【処理3】まとめ作りを、裏の仕事として始める
    start_summary(meeting_id)
    return {"status": "summarizing"}


# ==================================================
# POST /api/meetings/{meeting_id}/audio
# 会議の録音ファイル（WebM）を受け取って、recordings フォルダに保存する
#   ・ファイルはそのまま（フォームではなく）送られてくる
#   ・async：届いたデータを少しずつ書くため（大きなファイルでもメモリを使いすぎない）
# ==================================================
@app.post("/api/meetings/{meeting_id}/audio")
async def upload_audio(meeting_id: int, request: Request):
    # 【処理1】保存するフォルダがなければ作る
    RECORDINGS_DIR.mkdir(exist_ok=True)

    # 【処理2】ファイル名を決める（例: meeting_3.webm）
    file_name = "meeting_" + str(meeting_id) + ".webm"
    file_path = RECORDINGS_DIR / file_name

    # 【処理3】届いたデータを、少しずつファイルに書く
    size = 0
    with open(file_path, "wb") as file:
        async for chunk in request.stream():
            file.write(chunk)
            size = size + len(chunk)

    # 【処理4】DB に録音ファイルの場所を記録する
    audio_path = "recordings/" + file_name
    count = save_audio_path(meeting_id, audio_path)

    # 【処理5】その会議IDがなければ、ファイルを消して 404 エラーを返す
    if count == 0:
        file_path.unlink()
        raise HTTPException(status_code=404, detail="会議が見つかりません")
    return {"audio_path": audio_path, "size": size}


# ==================================================
# 共通：改行で区切られた文字を、1行ずつのリストにする（空の行は入れない）
#   例: "決定1\n決定2" → ["決定1", "決定2"] ／ None → []
# ==================================================
def split_lines(text):
    lines = []
    if text is None:
        return lines
    for line in text.split("\n"):
        line = line.strip()
        if line != "":
            lines.append(line)
    return lines


# ==================================================
# GET /api/meetings
# 会議の一覧を返す（まとめ画面で、見る会議を選ぶために使う）
# ==================================================
@app.get("/api/meetings")
def list_meetings():
    return get_meetings()


# ==================================================
# GET /api/meetings/{meeting_id}
# 会議のまとめを返す（まとめ画面で使う）
#   ・会議の情報・概要・話題ごとの要点・決定事項・TODO・★の発言・×の発言と解説・文字起こしを、1回でまとめて返す
#   ・まとめ作成中（summarizing）でも、★・× の発言は字幕から先に返す
# ==================================================
@app.get("/api/meetings/{meeting_id}")
def get_meeting_summary(meeting_id: int):
    # 【処理1】会議を読む。なければ 404 エラーを返す
    meeting = get_meeting(meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="会議が見つかりません")

    # 【処理2】会議の長さ（秒）を計算する（まだ終わっていなければ None）
    duration_sec = None
    if meeting["ended_at"] is not None:
        duration_sec = int((meeting["ended_at"] - meeting["started_at"]).total_seconds())

    # 【処理3】TODO を読む（is_mine は 0／1 で保存してあるので、True／False に変える）
    todos = []
    for todo in get_todos(meeting_id):
        todos.append({
            "content": todo["content"],
            "assignee": todo["assignee"],
            "due": todo["due"],
            "is_mine": todo["is_mine"] == 1,
        })

    # 【処理4】×の解説を「行番号 → 解説」の辞書にする（あとで×の行と組み合わせるため）
    explanation_map = {}
    for item in get_explanations(meeting_id):
        explanation_map[item["row_no"]] = item

    # 【処理5】字幕から、★を付けた行と×を付けた行を集める
    starred = []
    unclear = []
    for row in get_subtitles(meeting_id):
        # ★を付けた行
        if row["is_important"] == 1:
            starred.append({
                "row_no": row["row_no"],
                "speaker": row["speaker"],
                "elapsed_sec": row["elapsed_sec"],
                "original_text": row["original_text"],
                "translated_text": row["translated_text"],
            })
        # ×を付けた行（解説があれば一緒に入れる。まだなければ None）
        if row["is_unclear"] == 1:
            expression = None
            meaning = None
            if row["row_no"] in explanation_map:
                expression = explanation_map[row["row_no"]]["expression"]
                meaning = explanation_map[row["row_no"]]["meaning"]
            unclear.append({
                "row_no": row["row_no"],
                "elapsed_sec": row["elapsed_sec"],
                "original_text": row["original_text"],
                "translated_text": row["translated_text"],
                "expression": expression,
                "meaning": meaning,
            })

    # 【処理6】話題を読み、それぞれの話題に要点を入れる（話題ID → 話題 の辞書で探す）
    topics = []
    topic_map = {}
    for row in get_topics(meeting_id):
        topic = {
            "title": row["title"],
            "start_sec": row["start_sec"],
            "end_sec": row["end_sec"],
            "points": [],
        }
        topics.append(topic)
        topic_map[row["id"]] = topic
    for row in get_key_points(meeting_id):
        if row["topic_id"] in topic_map:
            topic_map[row["topic_id"]]["points"].append({
                "elapsed_sec": row["elapsed_sec"],
                "content": row["content"],
                "is_main": row["is_main"] == 1,
            })

    # 【処理7】まとめて返す（日時は FastAPI が自動で "2026-11-29T00:01:49" の形の文字にしてくれる）
    return {
        "meeting": {
            "id": meeting["id"],
            "title": meeting["title"],
            "target_lang": meeting["target_lang"],
            "my_name": meeting["my_name"],
            "status": meeting["status"],
            "started_at": meeting["started_at"],
            "ended_at": meeting["ended_at"],
            "duration_sec": duration_sec,
            "has_audio": meeting["audio_path"] is not None,
        },
        "overview": meeting["overview"],
        "topics": topics,
        "decisions": split_lines(meeting["decisions"]),
        "todos": todos,
        "starred": starred,
        "unclear": unclear,
        "transcript": meeting["transcript"],
    }


# ==================================================
# DELETE /api/meetings/{meeting_id}
# 会議を削除する（字幕・録音ファイル・まとめが全部消える。元には戻せない）
# ==================================================
@app.delete("/api/meetings/{meeting_id}")
def remove_meeting(meeting_id: int):
    # 【処理1】会議を読む。なければ 404 エラーを返す
    meeting = get_meeting(meeting_id)
    if meeting is None:
        raise HTTPException(status_code=404, detail="会議が見つかりません")

    # 【処理2】まとめを作っている途中なら、消さない（409＝今の状態ではできない）
    if meeting["status"] == "summarizing":
        raise HTTPException(status_code=409, detail="まとめを作っている途中なので、削除できません")

    # 【処理3】先に録音ファイルを消す（人の声が入っているので、必ず消えたことを確かめる）
    #         消せないときは、DB は消さずに 500 エラーを返す（あとでもう一度削除できる）
    #         missing_ok=True：録音がない会議でもエラーにしない
    file_path = RECORDINGS_DIR / ("meeting_" + str(meeting_id) + ".webm")
    try:
        file_path.unlink(missing_ok=True)
    except OSError as error:
        print("削除：録音ファイルを消せませんでした（" + str(error) + "）")
        raise HTTPException(status_code=500, detail="録音ファイルを消せませんでした")

    # 【処理4】DB から、会議・字幕・まとめを消す
    delete_meeting(meeting_id)
    return {"deleted": meeting_id}


# ==================================================
# /static/〜
# backend/static フォルダの中のファイルを
# 「http://localhost:8000/static/ファイル名」で見られるようにする
# ==================================================
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
