"""
    ファイル名: database.py
    作成日:     2026/11/18
    作成者:     nguyen dinh thai
    内容:       MySQL（lingoai データベース）とのやりとり
                ・get_connection()    MySQL に接続する
                ・check_connection()  接続できるか確認する（python -m app.database で実行）
                ・create_meeting()    会議を1件登録する
                ・save_subtitles()    字幕の行をまとめて保存する（あれば更新）
                ・end_meeting()       会議を終了にする
                ・save_audio_path()   録音ファイルの場所を記録する
                ・get_meeting()       会議を1件読む
                ・get_subtitles()     会議の字幕を全部読む
                ・set_meeting_status() 会議の状態を変える
                ・save_summary()      会議のまとめ（文字起こし・概要・話題と要点・決定事項・TODO・×の解説）を保存する
                ・save_explanation()  会議中に作った×の解説を1件保存する
                ・get_meetings()      会議の一覧を読む（新しい順）
                ・get_todos()         会議の TODO を読む
                ・get_explanations()  ×を付けた字幕の解説を読む
                ・get_topics()        会議の話題（目次）を読む
                ・get_key_points()    会議の要点を読む
                ・delete_meeting()    会議を1件、字幕・まとめごと削除する
                ・reset_unfinished_summaries()  「まとめ中」のまま止まった会議を「エラー」にする（サーバー起動時）
"""

# ▼▼ ライブラリの読み込み ▼▼ ---------------------------
# Python に最初から入っているもの
import os

# あとからインストールしたもの
import mysql.connector
from dotenv import load_dotenv
from mysql.connector.constants import ClientFlag
# ▲▲ ライブラリの読み込み ▲▲ ---------------------------


# backend/.env を読み込む（DB_HOST などが使えるようになる）
load_dotenv()

# ▼▼ 設定値 ▼▼ -----------------------------------------
# データベース情報（パスワードは .env だけに書く）
DB_HOST = os.getenv("DB_HOST")
DB_NAME = os.getenv("DB_NAME")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")

USER_ID = 1   # ログイン機能（Could）ができるまでは、ユーザーID＝1 の人だけが使う
# ▲▲ 設定値 ▲▲ -----------------------------------------


# ==================================================
# MySQL に接続する
#   戻り値: 接続（オートコミットは無効。最後に commit か rollback をする）
# ==================================================
def get_connection():
    # 【処理1】データベース情報を指定して、MySQL に接続する
    #         （Java の DriverManager.getConnection と同じ役わり）
    conn = mysql.connector.connect(
        host=DB_HOST,
        database=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
        charset="utf8mb4",          # 日本語・ベトナム語を正しく保存する文字コード
        client_flags=[ClientFlag.FOUND_ROWS],   # UPDATE の件数を「WHERE に合った行の数」で数える（Java の JDBC と同じ）
    )

    # 【処理2】オートコミットを無効にする（授業と同じ：最後に自分で commit する）
    conn.autocommit = False
    return conn


# ==================================================
# 接続できるか確認する（SELECT だけなので、データは変わらない）
# ==================================================
def check_connection():
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】MySQL のバージョンを表示する
        sql = "SELECT VERSION()"
        print(sql)
        cursor.execute(sql)
        row = cursor.fetchone()
        print("MySQL のバージョン：" + row[0])

        # 【処理3】テーブルの一覧を表示する
        sql = "SHOW TABLES"
        print(sql)
        cursor.execute(sql)
        rows = cursor.fetchall()
        for i in range(len(rows)):
            print("テーブル：" + rows[i][0])

        # 【処理4】ユーザー表のデータを表示する
        sql = ""
        sql += "SELECT id, name, created_at "
        sql += "FROM users "
        sql += "ORDER BY id"
        print(sql)
        cursor.execute(sql)
        rows = cursor.fetchall()
        for i in range(len(rows)):
            print("ユーザー：" + str(rows[i][0]) + "　" + rows[i][1] + "　" + str(rows[i][2]))

    finally:
        # 【処理5】MySQL との接続を切断する（エラーのときも必ず切断する）
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()

# ==================================================
# 会議を1件登録する（「会議を開始」を押したとき）
#   引数:   title        会議名
#           target_lang  訳す先の言語コード（例: "vi"）
#           my_name      自分の名前（呼ばれたら知らせるため。なしは None）
#   戻り値: 登録した会議のID
# ==================================================
def create_meeting(title, target_lang, my_name):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】INSERT 文を作って実行する（値は %s にして、あとから渡す）
        #         状態（live）と開始日時（現在日時）は、テーブルの初期値が入る
        sql = ""
        sql += "INSERT INTO meetings (user_id, title, target_lang, my_name) "
        sql += "VALUES (%s, %s, %s, %s)"
        print(sql)
        cursor.execute(sql, (USER_ID, title, target_lang, my_name))

        # 【処理3】自動採番された会議IDを受け取る
        meeting_id = cursor.lastrowid

        # 【処理4】正常終了ならコミット
        conn.commit()
        return meeting_id

    except Exception as error:
        # 【処理5】エラーの場合は、ロールバックを行う
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理6】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 字幕の行をまとめて保存する（会議中に30秒ごと・会議の終わりに呼ばれる）
#   ・まだない行は追加し、もうある行（同じ会議ID＋行番号）は内容を更新する
#   引数:   meeting_id  会議ID
#           rows        字幕の行のリスト（行番号・話した人・時刻・原文・訳文・★・×）
#   戻り値: 保存した行の数
# ==================================================
def save_subtitles(meeting_id, rows):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】INSERT 文を作る
        #         「ON DUPLICATE KEY UPDATE」：会議ID＋行番号（UNIQUE）がもうあれば、INSERT ではなく UPDATE する
        #         「AS new」：追加しようとした値に new という名前を付けて、UPDATE で使う
        sql = ""
        sql += "INSERT INTO subtitles "
        sql += "(meeting_id, row_no, speaker, elapsed_sec, original_text, translated_text, is_important, is_unclear) "
        sql += "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) AS new "
        sql += "ON DUPLICATE KEY UPDATE "
        sql += "original_text = new.original_text, "
        sql += "translated_text = new.translated_text, "
        sql += "is_important = new.is_important, "
        sql += "is_unclear = new.is_unclear"
        print(sql + "　（" + str(len(rows)) + " 行）")

        # 【処理3】1行ずつ実行する
        for i in range(len(rows)):
            row = rows[i]
            # 訳文がまだないときは、空の文字ではなく NULL を入れる
            translated_text = row.translated_text
            if translated_text == "":
                translated_text = None
            cursor.execute(sql, (
                meeting_id,
                row.row_no,
                row.speaker,
                row.elapsed_sec,
                row.original_text,
                translated_text,
                row.is_important,
                row.is_unclear,
            ))

        # 【処理4】正常終了ならコミット（全部の行が保存できたときだけ確定する）
        conn.commit()
        return len(rows)

    except Exception as error:
        # 【処理5】エラーの場合は、ロールバックを行う（途中まで保存した行も取り消す）
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理6】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議を終了にする（終了日時を記録する）
#   戻り値: 更新した行の数（0 なら、その会議IDはない）
# ==================================================
def end_meeting(meeting_id):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】UPDATE 文を作って実行する
        #         状態は summarizing（まとめ中）にする。まとめができたら done になる
        sql = ""
        sql += "UPDATE meetings "
        sql += "SET status = 'summarizing', ended_at = NOW() "
        sql += "WHERE id = %s"
        print(sql)
        cursor.execute(sql, (meeting_id,))
        count = cursor.rowcount

        # 【処理3】正常終了ならコミット
        conn.commit()
        return count

    except Exception as error:
        # 【処理4】エラーの場合は、ロールバックを行う
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理5】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()
# ==================================================
# 録音ファイルの場所を記録する
#   引数:   meeting_id  会議ID
#           audio_path  録音ファイルの場所（例: "recordings/meeting_3.webm"）
#   戻り値: 更新した行の数（0 なら、その会議IDはない）
# ==================================================
def save_audio_path(meeting_id, audio_path):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】UPDATE 文を作って実行する
        sql = ""
        sql += "UPDATE meetings "
        sql += "SET audio_path = %s "
        sql += "WHERE id = %s"
        print(sql)
        cursor.execute(sql, (audio_path, meeting_id))
        count = cursor.rowcount

        # 【処理3】正常終了ならコミット
        conn.commit()
        return count

    except Exception as error:
        # 【処理4】エラーの場合は、ロールバックを行う
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理5】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議を1件読む
#   戻り値: 会議の情報（dict。例: meeting["audio_path"]）／ なければ None
# ==================================================
def get_meeting(meeting_id):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        #         dictionary=True：結果を row[0] ではなく row["title"] のように列名で読めるようにする
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # 【処理2】SELECT 文を作って実行する
        sql = ""
        sql += "SELECT id, title, target_lang, my_name, status, started_at, ended_at, "
        sql += "audio_path, transcript, decisions, overview "
        sql += "FROM meetings "
        sql += "WHERE id = %s"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 【処理3】1件だけ受け取って返す
        return cursor.fetchone()

    finally:
        # 【処理4】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議の字幕を全部読む（行番号の順）
#   戻り値: 字幕の行のリスト（1行は dict）
# ==================================================
def get_subtitles(meeting_id):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # 【処理2】SELECT 文を作って実行する
        sql = ""
        sql += "SELECT id, row_no, speaker, elapsed_sec, original_text, translated_text, is_important, is_unclear "
        sql += "FROM subtitles "
        sql += "WHERE meeting_id = %s "
        sql += "ORDER BY row_no"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 【処理3】全部受け取って返す
        return cursor.fetchall()

    finally:
        # 【処理4】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議の状態を変える（例: "summarizing"・"error"）
# ==================================================
def set_meeting_status(meeting_id, status):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】UPDATE 文を作って実行する
        sql = ""
        sql += "UPDATE meetings "
        sql += "SET status = %s "
        sql += "WHERE id = %s"
        print(sql)
        cursor.execute(sql, (status, meeting_id))
        count = cursor.rowcount

        # 【処理3】正常終了ならコミット
        conn.commit()
        return count

    except Exception as error:
        # 【処理4】エラーの場合は、ロールバックを行う
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理5】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# ×の解説を1件入れかえる（古い解説を消してから追加する。commit は呼んだ側でする）
#   引数:   cursor      呼んだ側の cursor（同じトランザクションの中で実行するため）
#           item        AI の解説（summary.py の UnclearItem）
#   戻り値: 追加した行の数（0 なら、その字幕はまだ保存されていない）
# ==================================================
def replace_explanation(cursor, meeting_id, row_no, item):
    # 【処理1】この字幕の古い解説を消す
    sql = ""
    sql += "DELETE FROM explanations "
    sql += "WHERE subtitle_id IN (SELECT id FROM subtitles WHERE meeting_id = %s AND row_no = %s)"
    print(sql)
    cursor.execute(sql, (meeting_id, row_no))

    # 【処理2】解説の「意味」「やさしい日本語」「発言全体の意味」を改行でつないで、1つの列にする
    meaning = item.meaning
    meaning += "\n" + "やさしい日本語：" + item.easy_japanese
    meaning += "\n" + "この発言の意味：" + item.sentence_meaning

    # 【処理3】新しい解説を追加する
    #         字幕ID は「会議ID＋行番号」から SELECT で探して入れる（INSERT … SELECT）
    sql = ""
    sql += "INSERT INTO explanations (subtitle_id, expression, meaning) "
    sql += "SELECT id, %s, %s FROM subtitles WHERE meeting_id = %s AND row_no = %s"
    print(sql)
    cursor.execute(sql, (item.expression[:255], meaning, meeting_id, row_no))
    return cursor.rowcount


# ==================================================
# 会議中に作った×の解説を1件保存する
#   戻り値: 保存した行の数（0 なら、その字幕はまだ保存されていない）
# ==================================================
def save_explanation(meeting_id, row_no, item):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】古い解説があれば消して、新しい解説を追加する
        count = replace_explanation(cursor, meeting_id, row_no, item)

        # 【処理3】正常終了ならコミット
        conn.commit()
        return count

    except Exception as error:
        # 【処理4】エラーの場合は、ロールバックを行う
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理5】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議のまとめを保存する（文字起こし・概要・話題と要点・決定事項・TODO・×の解説）
#   ・同じ会議のまとめを作り直すときのために、古い TODO・話題は先に消す（要点は話題と一緒に消える）
#   ・全部保存できたときだけ確定する（途中で失敗したら、全部取り消す）
#   引数:   meeting_id       会議ID
#           result           AI が作ったまとめ（summary.py の SummaryResult）
#           unclear_row_nos  ×を付けた行の行番号（×の解説と同じ順番）
# ==================================================
def save_summary(meeting_id, result, unclear_row_nos):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】古い TODO を消す（作り直しのとき）
        sql = "DELETE FROM todos WHERE meeting_id = %s"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 古い話題を消す（要点は ON DELETE CASCADE で一緒に消える）
        sql = "DELETE FROM topics WHERE meeting_id = %s"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 【処理2-2】話題を1件ずつ追加し、その話題の要点も追加する
        #           話題ID は、INSERT したあとの cursor.lastrowid（自動採番された ID）で受け取る
        topic_sql = ""
        topic_sql += "INSERT INTO topics (meeting_id, title, start_sec, end_sec) "
        topic_sql += "VALUES (%s, %s, %s, %s)"
        point_sql = ""
        point_sql += "INSERT INTO key_points (topic_id, elapsed_sec, content, is_main) "
        point_sql += "VALUES (%s, %s, %s, %s)"
        print(topic_sql + "　（" + str(len(result.topics)) + " 件）")
        print(point_sql)
        for i in range(len(result.topics)):
            topic = result.topics[i]
            cursor.execute(topic_sql, (meeting_id, topic.title[:255], topic.start_sec, topic.end_sec))
            topic_id = cursor.lastrowid
            for j in range(len(topic.points)):
                point = topic.points[j]
                cursor.execute(point_sql, (topic_id, point.elapsed_sec, point.content, point.is_main))

        # 【処理3】TODO を1件ずつ追加する（テーブルの桁数に合わせて切る）
        sql = ""
        sql += "INSERT INTO todos (meeting_id, content, assignee, due, is_mine) "
        sql += "VALUES (%s, %s, %s, %s, %s)"
        print(sql + "　（" + str(len(result.todos)) + " 件）")
        for i in range(len(result.todos)):
            todo = result.todos[i]
            cursor.execute(sql, (meeting_id, todo.content[:255], todo.assignee[:50], todo.due[:50], todo.is_mine))

        # 【処理4】×の解説を1件ずつ入れかえる（i 番目の解説 → i 番目の×の行）
        #         会議中に作った解説より、録音から作り直した解説のほうが正確なので置きかえる
        #         （AI の解説が足りない行は、会議中の解説をそのまま残す）
        for i in range(len(result.unclear)):
            # AI の解説が×の数より多いときは、余りは使わない
            if i >= len(unclear_row_nos):
                break
            replace_explanation(cursor, meeting_id, unclear_row_nos[i], result.unclear[i])

        # 【処理5】文字起こし・決定事項（リストを改行でつないで、1つの文字にする）・概要を保存して、状態を done にする
        transcript = "\n".join(result.transcript)
        decisions = "\n".join(result.decisions)
        sql = ""
        sql += "UPDATE meetings "
        sql += "SET transcript = %s, decisions = %s, overview = %s, status = 'done' "
        sql += "WHERE id = %s"
        print(sql)
        cursor.execute(sql, (transcript, decisions, result.overview, meeting_id))

        # 【処理6】正常終了ならコミット
        conn.commit()

    except Exception as error:
        # 【処理7】エラーの場合は、ロールバックを行う
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理8】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議を1件削除する（字幕・×の解説・TODO・話題・要点も全部消える。元には戻せない）
#   ・会議表の行は、ほかの表から参照されている（外部キー）ので、参照している側から順番に消す
#     （×の解説は字幕と一緒に、要点は話題と一緒に消える：ON DELETE CASCADE）
#   ・全部消せたときだけ確定する（途中で失敗したら、全部取り消す）
#   戻り値: 削除した会議の数（0 なら、その会議IDはない）
# ==================================================
def delete_meeting(meeting_id):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】話題（＋要点）・TODO・字幕（＋×の解説）を消す
        sql = "DELETE FROM topics WHERE meeting_id = %s"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        sql = "DELETE FROM todos WHERE meeting_id = %s"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        sql = "DELETE FROM subtitles WHERE meeting_id = %s"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 【処理3】最後に、会議を消す
        sql = "DELETE FROM meetings WHERE id = %s"
        print(sql)
        cursor.execute(sql, (meeting_id,))
        count = cursor.rowcount

        # 【処理4】正常終了ならコミット
        conn.commit()
        return count

    except Exception as error:
        # 【処理5】エラーの場合は、ロールバックを行う
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理6】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議の一覧を読む（新しい会議が上）
#   戻り値: 会議のリスト（1件は dict。例: meeting["title"]）
# ==================================================
def get_meetings():
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # 【処理2】SELECT 文を作って実行する（ログインができるまでは、ユーザーID＝1 の会議だけ）
        sql = ""
        sql += "SELECT id, title, status, started_at, ended_at "
        sql += "FROM meetings "
        sql += "WHERE user_id = %s "
        sql += "ORDER BY id DESC"
        print(sql)
        cursor.execute(sql, (USER_ID,))

        # 【処理3】全部受け取って返す
        return cursor.fetchall()

    finally:
        # 【処理4】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議の TODO を読む（AI が作った順）
#   戻り値: TODO のリスト（1件は dict。例: todo["content"]）
# ==================================================
def get_todos(meeting_id):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # 【処理2】SELECT 文を作って実行する
        sql = ""
        sql += "SELECT id, content, assignee, due, is_mine "
        sql += "FROM todos "
        sql += "WHERE meeting_id = %s "
        sql += "ORDER BY id"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 【処理3】全部受け取って返す
        return cursor.fetchall()

    finally:
        # 【処理4】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# ×を付けた字幕の解説を読む（字幕の行番号の順）
#   ・解説表には字幕ID しかないので、字幕表と結合（JOIN）して、行番号も一緒に読む
#   戻り値: 解説のリスト（1件は dict。例: item["row_no"], item["expression"]）
# ==================================================
def get_explanations(meeting_id):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # 【処理2】SELECT 文を作って実行する（解説表 e と 字幕表 s を、字幕ID で結合する）
        sql = ""
        sql += "SELECT s.row_no, e.expression, e.meaning "
        sql += "FROM explanations e "
        sql += "INNER JOIN subtitles s ON e.subtitle_id = s.id "
        sql += "WHERE s.meeting_id = %s "
        sql += "ORDER BY s.row_no"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 【処理3】全部受け取って返す
        return cursor.fetchall()

    finally:
        # 【処理4】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議の話題（目次）を読む（始まりの時刻の順）
#   戻り値: 話題のリスト（1件は dict。例: topic["id"], topic["title"], topic["start_sec"]）
# ==================================================
def get_topics(meeting_id):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # 【処理2】SELECT 文を作って実行する
        sql = ""
        sql += "SELECT id, title, start_sec, end_sec "
        sql += "FROM topics "
        sql += "WHERE meeting_id = %s "
        sql += "ORDER BY start_sec, id"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 【処理3】全部受け取って返す
        return cursor.fetchall()

    finally:
        # 【処理4】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 会議の要点を全部読む（時刻の順）
#   ・要点表には話題ID しかないので、目次表と結合（JOIN）して、この会議の要点だけを読む
#   戻り値: 要点のリスト（1件は dict。例: point["topic_id"], point["elapsed_sec"], point["content"]）
# ==================================================
def get_key_points(meeting_id):
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)

        # 【処理2】SELECT 文を作って実行する（要点表 k と 目次表 t を、話題ID で結合する）
        sql = ""
        sql += "SELECT k.topic_id, k.elapsed_sec, k.content, k.is_main "
        sql += "FROM key_points k "
        sql += "INNER JOIN topics t ON k.topic_id = t.id "
        sql += "WHERE t.meeting_id = %s "
        sql += "ORDER BY k.elapsed_sec, k.id"
        print(sql)
        cursor.execute(sql, (meeting_id,))

        # 【処理3】全部受け取って返す
        return cursor.fetchall()

    finally:
        # 【処理4】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# ==================================================
# 「まとめ中」のまま止まった会議を「エラー」にする（サーバーを起動したときに1回だけ呼ぶ）
#   ・まとめは裏の仕事なので、サーバーを止める（再起動する）と途中で消えてしまう
#   ・そのままだと「まとめ中」から変わらず、まとめ画面の「もう一度まとめる」も押せないため、
#     「エラー」にして、作り直せるようにする
#   戻り値: 変えた会議の数
# ==================================================
def reset_unfinished_summaries():
    # データベース接続に必要な変数
    conn = None
    cursor = None

    try:
        # 【処理1】データベースに接続する
        conn = get_connection()
        cursor = conn.cursor()

        # 【処理2】UPDATE 文を作って実行する
        sql = ""
        sql += "UPDATE meetings "
        sql += "SET status = 'error' "
        sql += "WHERE status = 'summarizing'"
        print(sql)
        cursor.execute(sql)
        count = cursor.rowcount

        # 【処理3】正常終了ならコミット
        conn.commit()
        return count

    except Exception as error:
        # 【処理4】エラーの場合は、ロールバックを行う
        if conn is not None:
            conn.rollback()
        raise error

    finally:
        # 【処理5】MySQL との接続を切断する
        if cursor is not None:
            cursor.close()
        if conn is not None:
            conn.close()


# このファイルを直接実行したときだけ、接続テストをする
#   （backend フォルダで：python -m app.database）
if __name__ == "__main__":
    check_connection()