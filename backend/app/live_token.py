"""
    ファイル名: live_token.py
    作成日:     2026/10/02
    作成者:     nguyen dinh thai
    内容:       Gemini Live API に接続するための「一時トークン」を作る
                ・APIキーはサーバーの中だけで使い、ブラウザには渡さない
                ・ブラウザには「1回だけ・30分だけ使える一時トークン」を渡す
                ・会議が長いときは「再開ハンドル」を入れて、前の接続の続きから始められるトークンを作る
"""

# ▼▼ ライブラリの読み込み ▼▼ ---------------------------
# Python に最初から入っているもの
import datetime

# あとからインストールしたもの
from dotenv import load_dotenv
from google import genai
# ▲▲ ライブラリの読み込み ▲▲ ---------------------------


# ▼▼ 設定値 ▼▼ -----------------------------------------
LIVE_MODEL = "gemini-3.5-live-translate-preview"  # リアルタイム翻訳のモデル（PoC で確認済み）
TOKEN_MINUTES = 30    # トークンが使える時間（分）＝ 会議の最長時間
CONNECT_MINUTES = 1   # この時間（分）以内に接続を始めないと、トークンが無効になる
TOKEN_USES = 1        # トークンを使える回数
# ▲▲ 設定値 ▲▲ -----------------------------------------


# backend/.env を読み込む（GEMINI_API_KEY が使えるようになる）
load_dotenv()

# Gemini と通信する係を作る
# ※ 一時トークンは「v1alpha」という API バージョンでしか作れない
client = genai.Client(http_options={"api_version": "v1alpha"})


# ==================================================
# ブラウザに渡す一時トークンを作って返す
#   引数:   target_language  訳す先の言語コード（例: "vi"）
#           handle           再開ハンドル（最初の接続は None。2回目からは前の接続でもらったもの）
#   戻り値: トークン・モデル名・期限 が入った dict
# ==================================================
def create_live_token(target_language: str, handle: str | None = None) -> dict:
    # 【処理1】今の時刻と、期限の時刻を計算する（世界標準時 UTC で計算する）
    now = datetime.datetime.now(tz=datetime.timezone.utc)
    expire_time = now + datetime.timedelta(minutes=TOKEN_MINUTES)
    connect_limit = now + datetime.timedelta(minutes=CONNECT_MINUTES)

    # 【処理2】翻訳の設定を作る
    live_config = {
        "response_modalities": ["AUDIO"],     # 翻訳した音声を返してもらう
        "input_audio_transcription": {},      # 原文の字幕を出す
        "output_audio_transcription": {},     # 訳文の字幕を出す
        "translation_config": {
            "target_language_code": target_language,  # 訳す先の言語
        },
    }
    # 【処理2-2】長い会議のために「再開ハンドル」を使えるようにする
    #   ・最初の接続（handle が None）→ 空の設定 {} を入れる
    #       → Gemini が約1.5秒ごとに再開ハンドルを送ってくれるようになる
    #   ・2回目からの接続（handle がある）→ そのハンドルを入れる
    #       → 前の接続の続きから翻訳を始められる
    if handle is None:
        live_config["session_resumption"] = {}
    else:
        live_config["session_resumption"] = {"handle": handle}

    # 【処理3】このトークンで使えるモデルと設定を固定する
    #         → ブラウザ側で勝手に別のモデルや設定に変えられない
    constraints = {
        "model": LIVE_MODEL,
        "config": live_config,
    }

    # 【処理4】Google に一時トークンの発行をお願いする
    token = client.auth_tokens.create(
        config={
            "uses": TOKEN_USES,                       # 使える回数
            "expire_time": expire_time,               # 使える期限
            "new_session_expire_time": connect_limit, # 接続を始める期限
            "live_connect_constraints": constraints,  # 固定する設定
        }
    )

    # 【処理5】ブラウザに返すデータを作る
    result = {
        "token": token.name,                    # 一時トークン（APIキーではない）
        "model": LIVE_MODEL,                    # 接続するモデル名
        "expires_at": expire_time.isoformat(),  # 期限（例: 2026-10-05T01:13:18+00:00）
    }
    return result
