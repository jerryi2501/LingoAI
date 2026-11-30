/*
    ファイル名: minutes.js
    作成日:     2026/11/30
    作成者:     nguyen dinh thai
    内容:       会議のまとめ画面（minutes.html）の動き
                ① 画面を開いたとき：URL に id があればまとめ、なければ会議の一覧を表示する
                ② サーバーとのやりとり（会議の一覧・まとめを読む、まとめを作り直してもらう）
                ③ 会議の一覧を表示する
                ④ まとめを表示する（決定事項・TODO・★の発言・×の解説・文字起こし）
                   AI がまとめを作っている間は、10秒ごとに読み直す（できたら自動で表示される）
                ⑤「もう一度まとめる」ボタン
    注意:       サーバーから来た文字は、すべて textContent で表示する（innerHTML は使わない）
                → 字幕に「<script>」のような文字が入っていても、プログラムとして動かないようにするため
*/

// ▼▼ 画面の部品を取得 ▼▼ -------------------------------
const doc = document;
const messageBox = doc.querySelector("#message");
const listSection = doc.querySelector("#listSection");
const meetingList = doc.querySelector("#meetingList");
const detailSection = doc.querySelector("#detailSection");
const meetingTitleText = doc.querySelector("#meetingTitle");
const meetingInfoText = doc.querySelector("#meetingInfo");
const statusBadge = doc.querySelector("#statusBadge");
const waitingBox = doc.querySelector("#waitingBox");
const doneBox = doc.querySelector("#doneBox");
const errorBox = doc.querySelector("#errorBox");
const noSummaryBox = doc.querySelector("#noSummaryBox");
const liveBox = doc.querySelector("#liveBox");
const decisionList = doc.querySelector("#decisionList");
const todoList = doc.querySelector("#todoList");
const starCountText = doc.querySelector("#starCount");
const starList = doc.querySelector("#starList");
const unclearCountText = doc.querySelector("#unclearCount");
const unclearList = doc.querySelector("#unclearList");
const transcriptText = doc.querySelector("#transcriptText");
const remakeButton = doc.querySelector("#remakeBtn");
// ▲▲ 画面の部品を取得 ▲▲ -------------------------------

// ▼▼ 設定値 ▼▼ -----------------------------------------
const POLL_INTERVAL_MS = 10000;  // AI がまとめを作っている間、読み直す間隔（ミリ秒）＝10秒
const BILINGUAL_MARK = "／";     // 決定事項・TODO の「日本語 ／ ベトナム語」の区切り
// ▲▲ 設定値 ▲▲ -----------------------------------------

// ▼▼ 変数 ▼▼ -------------------------------------------
let meetingId = null;     // 表示している会議ID（URL の ?id= から読む）
let pollTimer = null;     // 10秒後に読み直すタイマー
let lastStatus = null;    // 前に読んだときの状態（「まとめ中 → 完成」に変わったことを知るため）
// ▲▲ 変数 ▲▲ -------------------------------------------


// ==================================================
// ① 画面を開いたとき
// ==================================================

// 【処理1】URL の「?id=13」から会議ID を読む（なければ null）
const params = new URLSearchParams(location.search);
meetingId = params.get("id");

// 【処理2】id があればまとめを、なければ会議の一覧を表示する
if (meetingId === null) {
    showMeetingList();
} else {
    loadMeeting();
}


// ==================================================
// 共通の小さな関数
// ==================================================

// 秒を「分:秒」の文字にする（例：125 → "02:05"）
function formatTime(totalSeconds) {
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = totalSeconds % 60;
    return String(minutes).padStart(2, "0") + ":" + String(seconds).padStart(2, "0");
}

// サーバーの日時（"2026-11-29T00:01:49"）を「2026/11/29 00:01」の形にする
function formatDateTime(text) {
    if (text === null) {
        return "";
    }
    const date = text.substring(0, 10).replaceAll("-", "/");   // 2026/11/29
    const time = text.substring(11, 16);                       // 00:01
    return date + " " + time;
}

// 会議の状態（status）を日本語にする
function statusLabel(status) {
    if (status === "live") {
        return "会議中";
    } else if (status === "summarizing") {
        return "まとめ作成中";
    } else if (status === "done") {
        return "完了";
    } else {
        return "エラー";
    }
}

// 会議の状態に合わせた、バッジの色（Bootstrap の class）
function statusColor(status) {
    if (status === "live") {
        return "bg-warning text-dark";
    } else if (status === "summarizing") {
        return "bg-info text-dark";
    } else if (status === "done") {
        return "bg-success";
    } else {
        return "bg-danger";
    }
}

// 「日本語 ／ ベトナム語」を、日本語とベトナム語に分ける（区切りがなければ全部を日本語として扱う）
function splitBilingual(text) {
    const index = text.indexOf(BILINGUAL_MARK);
    if (index === -1) {
        return { ja: text.trim(), vi: "" };
    }
    return {
        ja: text.substring(0, index).trim(),
        vi: text.substring(index + BILINGUAL_MARK.length).trim(),
    };
}

// 画面の部品を1つ作る（タグ名・class・中の文字）
//   文字は textContent で入れる（HTML として動かないので安全）
function makeElement(tag, className, text) {
    const element = doc.createElement(tag);
    if (className !== "") {
        element.className = className;
    }
    if (text !== null && text !== "") {
        element.textContent = text;
    }
    return element;
}

// 空のときのメッセージ（灰色の小さい文字）を作る
function makeEmptyText(tag, text) {
    return makeElement(tag, "text-muted small p-2", text);
}

// エラーなどのメッセージを表示する／消す
function showMessage(text) {
    messageBox.textContent = text;
    messageBox.classList.remove("d-none");
}
function hideMessage() {
    messageBox.classList.add("d-none");
}


// ==================================================
// ② サーバーとのやりとり（fetch）
// ==================================================

// 会議の一覧を読む（GET /api/meetings）
async function getMeetingList() {
    const response = await fetch("/api/meetings");
    if (response.ok === false) {
        throw new Error("（" + response.status + "）");
    }
    return await response.json();
}

// 会議のまとめを読む（GET /api/meetings/{id}）
async function getMeetingSummary(id) {
    const response = await fetch("/api/meetings/" + id);
    if (response.status === 404) {
        throw new Error("：この会議は見つかりません（ID：" + id + "）");
    }
    if (response.ok === false) {
        throw new Error("（" + response.status + "）");
    }
    return await response.json();
}

// まとめを作り直してもらう（POST /api/meetings/{id}/summary）
async function requestRemake(id) {
    const response = await fetch("/api/meetings/" + id + "/summary", { method: "POST" });
    if (response.ok === false) {
        throw new Error("（" + response.status + "）");
    }
    return await response.json();
}


// ==================================================
// ③ 会議の一覧を表示する
// ==================================================
async function showMeetingList() {
    listSection.classList.remove("d-none");
    try {
        // 【処理1】サーバーから会議の一覧を読む
        const meetings = await getMeetingList();
        meetingList.innerHTML = "";

        // 【処理2】会議がなければ、メッセージだけ出す
        if (meetings.length === 0) {
            const tr = makeElement("tr", "", null);
            const td = makeEmptyText("td", "会議がまだありません。会議画面で会議を開始してください。");
            td.colSpan = 5;
            tr.appendChild(td);
            meetingList.appendChild(tr);
            return;
        }

        // 【処理3】1件ずつ、表の行を作る
        for (let i = 0; i < meetings.length; i++) {
            const meeting = meetings[i];
            const tr = makeElement("tr", "", null);
            tr.appendChild(makeElement("td", "", String(meeting.id)));
            tr.appendChild(makeElement("td", "", meeting.title));
            tr.appendChild(makeElement("td", "", formatDateTime(meeting.started_at)));

            // 状態のバッジ
            const statusTd = makeElement("td", "", null);
            statusTd.appendChild(makeElement("span", "badge " + statusColor(meeting.status), statusLabel(meeting.status)));
            tr.appendChild(statusTd);

            // まとめを見るボタン（リンク）
            const linkTd = makeElement("td", "", null);
            const link = makeElement("a", "btn btn-sm btn-outline-success", "まとめを見る");
            link.href = "/static/minutes.html?id=" + meeting.id;
            linkTd.appendChild(link);
            tr.appendChild(linkTd);

            meetingList.appendChild(tr);
        }
    } catch (error) {
        showMessage("会議の一覧を読めませんでした" + error.message);
    }
}


// ==================================================
// ④ まとめを表示する
// ==================================================

// サーバーからまとめを読んで、画面に表示する（まとめ作成中なら、10秒後にもう一度呼ばれる）
async function loadMeeting() {
    // 【処理1】前に予約した読み直しがあれば、取り消す（二重に動かないように）
    if (pollTimer !== null) {
        clearTimeout(pollTimer);
        pollTimer = null;
    }

    try {
        // 【処理2】サーバーからまとめを読む
        const data = await getMeetingSummary(meetingId);
        hideMessage();
        detailSection.classList.remove("d-none");

        // 【処理3】まとめがあるか（文字起こしがあれば、AI のまとめができている）
        const hasSummary = data.transcript !== null;

        // 【処理4】それぞれの部分を表示する
        showMeetingInfo(data.meeting);
        showStatus(data.meeting.status, hasSummary);
        showDecisions(data.decisions, hasSummary);
        showTodos(data.todos, hasSummary);
        showStarred(data.starred);
        showUnclear(data.unclear, hasSummary);
        showTranscript(data.transcript);

        // 【処理5】AI がまとめを作っている間は、10秒後にもう一度読む
        if (data.meeting.status === "summarizing") {
            pollTimer = setTimeout(loadMeeting, POLL_INTERVAL_MS);
        }
    } catch (error) {
        showMessage("まとめを読めませんでした" + error.message);
    }
}

// 会議の情報（会議名・日時・長さ・録音の有無・状態）
function showMeetingInfo(meeting) {
    meetingTitleText.textContent = meeting.title;
    doc.title = "LingoAI - " + meeting.title;

    // 例：「2026/11/29 00:01 ／ 01:45 ／ 録音あり」
    let info = formatDateTime(meeting.started_at);
    if (meeting.duration_sec !== null) {
        info = info + " ／ " + formatTime(meeting.duration_sec);
    }
    if (meeting.has_audio === true) {
        info = info + " ／ 録音あり";
    } else {
        info = info + " ／ 録音なし（字幕から作成）";
    }
    meetingInfoText.textContent = info;

    statusBadge.className = "badge ms-2 " + statusColor(meeting.status);
    statusBadge.textContent = statusLabel(meeting.status);
}

// まとめの状態のお知らせ（まとめ中・完成・エラー・まだない・会議中）と、ボタンの状態
function showStatus(status, hasSummary) {
    // 【処理1】お知らせを全部かくしてから、今の状態のものだけ出す
    waitingBox.classList.add("d-none");
    doneBox.classList.add("d-none");
    errorBox.classList.add("d-none");
    noSummaryBox.classList.add("d-none");
    liveBox.classList.add("d-none");

    if (status === "summarizing") {
        waitingBox.classList.remove("d-none");
    } else if (status === "error") {
        errorBox.classList.remove("d-none");
    } else if (status === "live") {
        liveBox.classList.remove("d-none");
    } else if (hasSummary === false) {
        noSummaryBox.classList.remove("d-none");
    } else if (lastStatus === "summarizing") {
        // この画面を開いている間に、まとめ中 → 完成 になったとき
        doneBox.classList.remove("d-none");
    }
    lastStatus = status;

    // 【処理2】まとめ中・会議中は「もう一度まとめる」を押せないようにする
    if (status === "summarizing" || status === "live") {
        remakeButton.disabled = true;
    } else {
        remakeButton.disabled = false;
    }
}

// 決定事項（★で始まるものは、左に黄色の線）
function showDecisions(decisions, hasSummary) {
    decisionList.innerHTML = "";

    // 【処理1】なければメッセージだけ
    if (decisions.length === 0) {
        let message = "AI のまとめができると表示されます";
        if (hasSummary === true) {
            message = "決定事項はありません";
        }
        decisionList.appendChild(makeElement("li", "list-group-item text-muted small", message));
        return;
    }

    // 【処理2】1件ずつ「日本語（太字）＋ベトナム語（灰色）」で表示する
    for (let i = 0; i < decisions.length; i++) {
        const text = splitBilingual(decisions[i]);
        const li = makeElement("li", "list-group-item", null);
        if (text.ja.startsWith("★") === true) {
            li.classList.add("row-important");
        }
        li.appendChild(makeElement("div", "fw-bold", text.ja));
        li.appendChild(makeElement("div", "text-muted", text.vi));
        decisionList.appendChild(li);
    }
}

// TODO の表（自分の TODO は黄色にして「自分」のバッジを付ける）
function showTodos(todos, hasSummary) {
    todoList.innerHTML = "";

    // 【処理1】なければメッセージだけ
    if (todos.length === 0) {
        const tr = makeElement("tr", "", null);
        let td = null;
        if (hasSummary === true) {
            td = makeEmptyText("td", "TODO はありません");
        } else {
            td = makeEmptyText("td", "AI のまとめができると表示されます");
        }
        td.colSpan = 3;
        tr.appendChild(td);
        todoList.appendChild(tr);
        return;
    }

    // 【処理2】1件ずつ表の行を作る
    for (let i = 0; i < todos.length; i++) {
        const todo = todos[i];
        const text = splitBilingual(todo.content);
        const tr = makeElement("tr", "", null);
        if (todo.is_mine === true) {
            tr.className = "table-warning";
        }

        // やること（日本語＋ベトナム語）
        const contentTd = makeElement("td", "", null);
        contentTd.appendChild(makeElement("div", "fw-bold", text.ja));
        contentTd.appendChild(makeElement("div", "text-muted small", text.vi));
        tr.appendChild(contentTd);

        // 担当（自分なら「自分」のバッジ）。わからなければ「—」
        const assigneeTd = makeElement("td", "", null);
        if (todo.is_mine === true) {
            assigneeTd.appendChild(makeElement("span", "badge bg-primary me-1", "自分"));
        }
        let assignee = todo.assignee;
        if (assignee === null || assignee === "") {
            assignee = "—";
        }
        assigneeTd.appendChild(makeElement("span", "", assignee));
        tr.appendChild(assigneeTd);

        // 期限（話された言い方のまま）。なければ「—」
        let due = todo.due;
        if (due === null || due === "") {
            due = "—";
        }
        tr.appendChild(makeElement("td", "", due));

        todoList.appendChild(tr);
    }
}

// ★を付けた発言（時刻・自分／相手・原文・訳文）
function showStarred(starred) {
    starList.innerHTML = "";
    starCountText.textContent = starred.length + " 件";

    if (starred.length === 0) {
        starList.appendChild(makeEmptyText("div", "★を付けた発言はありません"));
        return;
    }

    for (let i = 0; i < starred.length; i++) {
        const row = starred[i];
        const item = makeElement("div", "list-group-item row-important", null);
        item.appendChild(makeSpeakerLine(row.elapsed_sec, row.speaker));
        item.appendChild(makeElement("div", "text-muted", row.original_text));
        item.appendChild(makeElement("div", "fw-bold", row.translated_text));
        starList.appendChild(item);
    }
}

// ×を付けた発言と、AI の解説
function showUnclear(unclear, hasSummary) {
    unclearList.innerHTML = "";
    unclearCountText.textContent = unclear.length + " 件";

    if (unclear.length === 0) {
        unclearList.appendChild(makeEmptyText("div", "×を付けた発言はありません"));
        return;
    }

    for (let i = 0; i < unclear.length; i++) {
        const row = unclear[i];

        // 【処理1】カードの外側と、字幕（時刻・原文・訳文）
        const card = makeElement("div", "card border-danger mb-2", null);
        const body = makeElement("div", "card-body", null);
        body.appendChild(makeSpeakerLine(row.elapsed_sec, "other"));
        body.appendChild(makeElement("div", "text-muted", row.original_text));
        body.appendChild(makeElement("div", "fw-bold", row.translated_text));

        // 【処理2】AI の解説（まだなければ、そのことを書く）
        if (row.expression !== null) {
            // 「やさしい日本語」の説明は、読みやすいように次の行にする
            const meaning = row.meaning.replace(" やさしい日本語", "\nやさしい日本語");
            const box = makeElement("div", "bg-danger-subtle rounded p-2 mt-2", null);
            box.appendChild(makeElement("div", "fw-bold", "「" + row.expression + "」"));
            box.appendChild(makeElement("div", "keep-lines", meaning));
            body.appendChild(box);
        } else if (hasSummary === true) {
            body.appendChild(makeElement("div", "text-muted small mt-2", "この発言の解説はありません"));
        } else {
            body.appendChild(makeElement("div", "text-muted small mt-2", "解説は、AI のまとめができると表示されます"));
        }

        card.appendChild(body);
        unclearList.appendChild(card);
    }
}

// 「00:12  相手」の行（時刻と、自分／相手のバッジ）
function makeSpeakerLine(elapsedSec, speaker) {
    const line = makeElement("div", "small text-muted mb-1", null);
    line.appendChild(makeElement("span", "me-2", formatTime(elapsedSec)));
    if (speaker === "self") {
        line.appendChild(makeElement("span", "badge bg-primary", "自分"));
    } else {
        line.appendChild(makeElement("span", "badge bg-secondary", "相手"));
    }
    return line;
}

// 文字起こし
function showTranscript(transcript) {
    if (transcript === null) {
        transcriptText.textContent = "AI のまとめができると表示されます";
    } else {
        transcriptText.textContent = transcript;
    }
}


// ==================================================
// ⑤「もう一度まとめる」ボタン
// ==================================================
remakeButton.onclick = async function () {
    // 【処理1】今のまとめが置きかわるので、確認する
    const ok = confirm("AI にまとめを作り直してもらいますか？\n（今のまとめは、新しいまとめに置きかわります）");
    if (ok === false) {
        return;
    }

    // 【処理2】サーバーに作り直しを頼み、読み直す（まとめ中になるので、10秒ごとの読み直しが始まる）
    remakeButton.disabled = true;
    try {
        await requestRemake(meetingId);
        await loadMeeting();
    } catch (error) {
        showMessage("作り直しを始められませんでした" + error.message);
        remakeButton.disabled = false;
    }
};
