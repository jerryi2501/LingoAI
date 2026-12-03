/*
LingoAI データベース構築　DDL文
ファイル名：create_lingoai.sql
制作者：nguyen dinh thai
作成日：2026/11/18
更新日：2026/12/01（会議表に「概要」、目次表・要点表を追加：話題ごとの要点まとめのため）
内容：テーブル定義書（データ設計）の Must のテーブルを作る
実行方法：mysql に root でログインして、次の2行を実行する
          USE lingoai;
          source C:/Sites/LingoAI/backend/sql/create_lingoai.sql
*/

/*---------------テーブル作成----------------------*/
-- ユーザー表
CREATE TABLE users(
    id            INT AUTO_INCREMENT,
    name          VARCHAR(50) NOT NULL,
    email         VARCHAR(255),
    password_hash VARCHAR(255),
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(id),
    UNIQUE(email)
);

-- 会議表
CREATE TABLE meetings(
    id          INT AUTO_INCREMENT,
    user_id     INT NOT NULL,
    title       VARCHAR(100) NOT NULL,
    target_lang VARCHAR(5) NOT NULL DEFAULT 'vi',
    my_name     VARCHAR(50),
    status      VARCHAR(20) NOT NULL DEFAULT 'live',
    started_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ended_at    DATETIME,
    audio_path  VARCHAR(255),
    transcript  MEDIUMTEXT,
    decisions   TEXT,
    overview    TEXT,
    PRIMARY KEY(id),
    FOREIGN KEY(user_id) REFERENCES users(id),
    INDEX MEE_START_IDX(started_at)
);

-- 字幕表
CREATE TABLE subtitles(
    id              INT AUTO_INCREMENT,
    meeting_id      INT NOT NULL,
    row_no          INT NOT NULL,
    speaker         VARCHAR(10) NOT NULL,
    speaker_no      TINYINT,
    elapsed_sec     INT NOT NULL DEFAULT 0,
    original_text   TEXT NOT NULL,
    translated_text TEXT,
    is_important    TINYINT(1) NOT NULL DEFAULT 0,
    is_unclear      TINYINT(1) NOT NULL DEFAULT 0,
    PRIMARY KEY(id),
    UNIQUE(meeting_id, row_no),
    FOREIGN KEY(meeting_id) REFERENCES meetings(id)
);

-- TODO表
CREATE TABLE todos(
    id          INT AUTO_INCREMENT,
    meeting_id  INT NOT NULL,
    content     VARCHAR(255) NOT NULL,
    assignee    VARCHAR(50),
    due         VARCHAR(50),
    is_mine     TINYINT(1) NOT NULL DEFAULT 0,
    elapsed_sec INT,
    PRIMARY KEY(id),
    FOREIGN KEY(meeting_id) REFERENCES meetings(id)
);

-- 解説表（2026/11/23 追加：×を付けた字幕の解説。字幕を削除すると一緒に削除）
CREATE TABLE explanations(
    id          INT AUTO_INCREMENT,
    subtitle_id INT NOT NULL,
    expression  VARCHAR(255) NOT NULL,
    meaning     TEXT NOT NULL,
    PRIMARY KEY(id),
    FOREIGN KEY(subtitle_id) REFERENCES subtitles(id) ON DELETE CASCADE
);

-- 目次表（2026/12/01 追加：まとめの話題。題名は「日本語 ／ ベトナム語」）
CREATE TABLE topics(
    id          INT AUTO_INCREMENT,
    meeting_id  INT NOT NULL,
    title       VARCHAR(255) NOT NULL,
    start_sec   INT NOT NULL,
    end_sec     INT NOT NULL,
    PRIMARY KEY(id),
    FOREIGN KEY(meeting_id) REFERENCES meetings(id)
);

-- 要点表（2026/12/01 追加：話題の中の要点と、それが話された時刻。話題を削除すると一緒に削除）
CREATE TABLE key_points(
    id          INT AUTO_INCREMENT,
    topic_id    INT NOT NULL,
    elapsed_sec INT NOT NULL,
    content     TEXT NOT NULL,
    is_main     TINYINT(1) NOT NULL DEFAULT 0,
    PRIMARY KEY(id),
    FOREIGN KEY(topic_id) REFERENCES topics(id) ON DELETE CASCADE
);


/*---------------------データ挿入---------------------------*/
-- ログイン機能（Could）ができるまでは、このユーザー1人で使う（ユーザーID＝1）
INSERT INTO users (name) VALUES ('nguyen dinh thai');

-- データ確定
COMMIT;