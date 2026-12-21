/*
    ファイル名: minutes.js
    作成日:     2026/11/30
    作成者:     nguyen dinh thai
    内容:       会議のまとめ画面（minutes.html）の動き
                ① 画面を開いたとき：URL に id があればまとめ、なければ会議の一覧を表示する
                ② サーバーとのやりとり（会議の一覧・まとめを読む、まとめを作り直してもらう）
                ③ 会議の一覧を表示する（いらない会議を選んで削除できる）
                ④ まとめを読む（AI がまとめを作っている間は、10秒ごとに読み直す）
                ⑤ まとめマップを作る：中心（会議）→ 枝 → 項目 → くわしい説明 → 前後の会話
                   「わからないを、そのままにしない」ために、押したところだけ開く（一度に全部見せない）
                   2026/12/01 追加：概要、枝「大事な要点」「話題ごとの要点」
                   （要点には話された時刻が付いているので、「前後の会話」で元の発言をすぐ確かめられる）
                ⑥ 操作（すべて開く・すべて閉じる・訳の表示・もう一度まとめる）
    注意:       サーバーから来た文字は、すべて textContent で表示する（innerHTML は使わない）
                → 字幕に「<script>」のような文字が入っていても、プログラムとして動かないようにするため
*/

// ▼▼ 画面の部品を取得 ▼▼ -------------------------------
const doc = document;
const messageBox = doc.querySelector("#message");
const listSection = doc.querySelector("#listSection");
const meetingList = doc.querySelector("#meetingList");
const deleteButton = doc.querySelector("#deleteBtn");
const deleteStatusText = doc.querySelector("#deleteStatus");
const detailSection = doc.querySelector("#detailSection");
const waitingBox = doc.querySelector("#waitingBox");
const doneBox = doc.querySelector("#doneBox");
const errorBox = doc.querySelector("#errorBox");
const noSummaryBox = doc.querySelector("#noSummaryBox");
const liveBox = doc.querySelector("#liveBox");
const openAllButton = doc.querySelector("#openAllBtn");
const closeAllButton = doc.querySelector("#closeAllBtn");
const viSwitch = doc.querySelector("#viSwitch");
const remakeButton = doc.querySelector("#remakeBtn");
const mapArea = doc.querySelector("#mapArea");
// ▲▲ 画面の部品を取得 ▲▲ -------------------------------

// ▼▼ 設定値 ▼▼ -----------------------------------------
const POLL_INTERVAL_MS = 10000;  // AI がまとめを作っている間、読み直す間隔（ミリ秒）＝10秒
const BILINGUAL_MARK = "／";     // 決定事項・TODO の「日本語 ／ ベトナム語」の区切り
const LABEL_CHARS = 24;          // 項目のノードに出す文字数（長い文は「…」で切る）
const FIRST_ITEMS = 5;           // 1つの枝で最初に見せる項目の数（残りは「あと N 件」で開く）
const FIRST_TOPICS = 12;         // 「話題ごとの要点」は目次なので、多めに見せる
const CONTEXT_SEC = 30;          // 「前後の会話」：その発言の前後、何秒分の文字起こしを見せるか
// ▲▲ 設定値 ▲▲ -----------------------------------------

// ▼▼ 変数 ▼▼ -------------------------------------------
let meetingId = null;        // 表示している会議ID（URL の ?id= から読む）
let pollTimer = null;        // 10秒後に読み直すタイマー
let lastStatus = null;       // 前に読んだときの状態（「まとめ中 → 完成」に変わったことを知るため）
const openKeys = new Set();  // 開いている部分の名前の一覧（読み直して地図を作り直しても、開いたままにするため）
let toggles = [];            // 開く・閉じるができる部分の一覧（「すべて開く」「すべて閉じる」で使う）
let selectedMeetings = [];   // 一覧で、削除するために選んだ会議
let transcriptLines = [];    // 文字起こしを1行ずつに分けたもの（例：{ sec: 12, text: "[00:12] 話者A: …" }）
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

// 長い文を、決めた文字数で切って「…」を付ける
function shorten(text, maxChars) {
    if (text.length <= maxChars) {
        return text;
    }
    return text.substring(0, maxChars) + "…";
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
//   サーバーにつながらないとき（サーバーを止めたときなど）は null を返す
async function getMeetingSummary(id) {
    let response = null;
    try {
        response = await fetch("/api/meetings/" + id);
    } catch (error) {
        return null;
    }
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


// 会議を削除してもらう（DELETE /api/meetings/{id}）
async function requestDelete(id) {
    const response = await fetch("/api/meetings/" + id, { method: "DELETE" });
    if (response.ok === false) {
        // サーバーが書いた理由（detail）があれば見せる（なければエラー番号だけ）
        let reason = "（" + response.status + "）";
        try {
            const result = await response.json();
            reason = result.detail;
        } catch (error) {
            // 理由が書かれていない（JSON ではない）ときは、番号のまま
        }
        throw new Error(reason);
    }
}


// ==================================================
// ③ 会議の一覧を表示する
// ==================================================
async function showMeetingList() {
    listSection.classList.remove("d-none");
    selectedMeetings = [];
    updateDeleteButton();
    try {
        // 【処理1】サーバーから会議の一覧を読む
        const meetings = await getMeetingList();
        meetingList.innerHTML = "";

        // 【処理2】会議がなければ、メッセージだけ出す
        if (meetings.length === 0) {
            const tr = makeElement("tr", "", null);
            const td = makeElement("td", "text-muted small p-2", "会議がまだありません。会議画面で会議を開始してください。");
            td.colSpan = 6;
            tr.appendChild(td);
            meetingList.appendChild(tr);
            return;
        }

        // 【処理3】1件ずつ、表の行を作る
        for (let i = 0; i < meetings.length; i++) {
            const meeting = meetings[i];
            const tr = makeElement("tr", "", null);
            tr.appendChild(createSelectCell(meeting));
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

// 一覧の左のチェックボックスを作る（まとめを作っている途中の会議は選べない）
function createSelectCell(meeting) {
    const td = makeElement("td", "", null);
    const checkbox = makeElement("input", "form-check-input", null);
    checkbox.type = "checkbox";
    checkbox.ariaLabel = meeting.title + " を選ぶ";
    if (meeting.status === "summarizing") {
        checkbox.disabled = true;
        checkbox.title = "まとめを作っている途中なので、削除できません";
    }
    checkbox.onchange = function () {
        if (checkbox.checked === true) {
            selectedMeetings.push(meeting);
        } else {
            selectedMeetings.splice(selectedMeetings.indexOf(meeting), 1);
        }
        updateDeleteButton();
    };
    td.appendChild(checkbox);
    return td;
}

// 「選んだ会議を削除」ボタンの件数と、押せるかどうかを新しくする
function updateDeleteButton() {
    deleteButton.textContent = "選んだ会議を削除（" + selectedMeetings.length + "件）";
    deleteButton.disabled = selectedMeetings.length === 0;
}

// 「選んだ会議を削除」
deleteButton.onclick = async function () {
    // 【処理1】何が消えるかを見せて、確認する（元に戻せないため）
    let text = "次の " + selectedMeetings.length + " 件の会議を削除しますか？\n\n";
    for (let i = 0; i < selectedMeetings.length; i++) {
        const meeting = selectedMeetings[i];
        text = text + "・" + meeting.id + "　" + meeting.title + "（" + formatDateTime(meeting.started_at) + "）";
        if (meeting.status === "live") {
            text = text + " ※まだ終わっていない会議です";
        }
        text = text + "\n";
    }
    text = text + "\n字幕・録音・まとめがすべて消えます。元には戻せません。";
    if (confirm(text) === false) {
        return;
    }

    // 【処理2】1件ずつ削除する（途中で失敗しても、残りは続ける）
    hideMessage();
    deleteButton.disabled = true;
    const targets = selectedMeetings;
    let deletedCount = 0;
    let errorText = "";
    for (let i = 0; i < targets.length; i++) {
        try {
            await requestDelete(targets[i].id);
            deletedCount = deletedCount + 1;
        } catch (error) {
            errorText = errorText + "「" + targets[i].title + "」を削除できませんでした：" + error.message + "　";
        }
    }

    // 【処理3】一覧を読み直して、結果を表示する
    await showMeetingList();
    deleteStatusText.textContent = deletedCount + " 件を削除しました";
    if (errorText !== "") {
        showMessage(errorText);
    }
};


// ==================================================
// ④ まとめを読む
// ==================================================

// サーバーからまとめを読んで、まとめマップを作る（まとめ作成中なら、10秒後にもう一度呼ばれる）
async function loadMeeting() {
    // 【処理1】前に予約した読み直しがあれば、取り消す（二重に動かないように）
    if (pollTimer !== null) {
        clearTimeout(pollTimer);
        pollTimer = null;
    }

    try {
        // 【処理2】サーバーからまとめを読む
        const data = await getMeetingSummary(meetingId);

        // 【処理2-2】サーバーにつながらなければ、お知らせを出して10秒後にもう一度読む
        //           （サーバーを起動し直したら、この画面も自動で元に戻る）
        if (data === null) {
            waitingBox.classList.add("d-none");
            showMessage("サーバーにつながりません。サーバーを起動すると、自動で読み直します。");
            pollTimer = setTimeout(loadMeeting, POLL_INTERVAL_MS);
            return;
        }
        hideMessage();
        detailSection.classList.remove("d-none");
        doc.title = "LingoAI - " + data.meeting.title;

        // 【処理3】まとめがあるか（文字起こしがあれば、AI のまとめができている）
        const hasSummary = data.transcript !== null;

        // 【処理4】お知らせとボタンの状態、まとめマップを表示する
        showStatus(data.meeting.status, hasSummary);
        showMap(data, hasSummary);

        // 【処理5】AI がまとめを作っている間は、10秒後にもう一度読む
        if (data.meeting.status === "summarizing") {
            pollTimer = setTimeout(loadMeeting, POLL_INTERVAL_MS);
        }
    } catch (error) {
        showMessage("まとめを読めませんでした" + error.message);
    }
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


// ==================================================
// ⑤ まとめマップを作る
// ==================================================

// まとめマップ全体を作り直す（上に概要、その下に中心の会議と、7本の枝）
function showMap(data, hasSummary) {
    // 【処理1】前の地図を消す（開いていた場所は openKeys に覚えてあるので、作り直しても開いたまま）
    mapArea.innerHTML = "";
    toggles = [];
    transcriptLines = parseTranscript(data.transcript);

    // 【処理2】まだ AI のまとめがない枝に出す言葉
    let waitText = "なし";
    if (hasSummary === false) {
        waitText = "AI のまとめ待ち";
    }
    // 要点の機能（2026/12/01）より前に作ったまとめには、概要・要点がない
    let pointWaitText = waitText;
    if (data.meeting.status === "summarizing") {
        pointWaitText = "AI のまとめ待ち";
    } else if (hasSummary === true && data.overview === null) {
        pointWaitText = "「もう一度まとめる」で作れます";
    }

    // 【処理3】概要（あれば、地図の上に出す）
    if (data.overview !== null) {
        mapArea.appendChild(makeOverview(data.overview));
    }

    // 【処理4】中心（会議）と、枝を入れるリストを作る
    const map = makeElement("div", "map", null);
    map.appendChild(makeRoot(data.meeting));
    const branchList = makeElement("ul", "map-list", null);
    map.appendChild(branchList);

    // 【処理5】枝：大事な要点（すべての話題から、特に大事な要点だけを時刻の順に）
    const mainPoints = [];
    for (let i = 0; i < data.topics.length; i++) {
        const topic = data.topics[i];
        for (let j = 0; j < topic.points.length; j++) {
            if (topic.points[j].is_main === true) {
                mainPoints.push({ point: topic.points[j], topicTitle: splitBilingual(topic.title).ja });
            }
        }
    }
    mainPoints.sort(function (a, b) {
        return a.point.elapsed_sec - b.point.elapsed_sec;
    });
    const mainBranch = makeBranch(branchList, "main", "大事な要点", "branch-main", mainPoints.length, pointWaitText);
    for (let i = 0; i < mainPoints.length; i++) {
        const point = mainPoints[i].point;
        const text = splitBilingual(point.content);
        const leaf = makeLeaf(mainBranch, "main", i, "branch-main");
        leaf.button.appendChild(makeElement("span", "map-time", formatTime(point.elapsed_sec)));
        leaf.button.appendChild(makeElement("span", "", shorten(text.ja, LABEL_CHARS)));
        leaf.detail.appendChild(makeElement("div", "small text-muted mb-1", formatTime(point.elapsed_sec) + "　話題：" + mainPoints[i].topicTitle));
        leaf.detail.appendChild(makeElement("div", "fw-bold", text.ja));
        leaf.detail.appendChild(makeElement("div", "vi text-muted mt-1", text.vi));
        addContext(leaf.detail, point.elapsed_sec, "main:" + i);
    }
    addMoreButton(mainBranch, "main");

    // 【処理6】枝：話題ごとの要点（目次。話題を押すと、その話題の要点が全部出る）
    const topicBranch = makeBranch(branchList, "topic", "話題ごとの要点", "branch-topic", data.topics.length, pointWaitText);
    for (let i = 0; i < data.topics.length; i++) {
        const topic = data.topics[i];
        const title = splitBilingual(topic.title);
        const leaf = makeLeaf(topicBranch, "topic", i, "branch-topic");
        leaf.button.appendChild(makeElement("span", "map-time", formatTime(topic.start_sec) + "〜"));
        leaf.button.appendChild(makeElement("span", "", shorten(title.ja, LABEL_CHARS) + " "));
        leaf.button.appendChild(makeElement("span", "badge bg-light text-muted border", String(topic.points.length)));
        fillTopicDetail(leaf.detail, topic, i);
    }
    addMoreButton(topicBranch, "topic");

    // 【処理7】枝：決定事項
    const decisionBranch = makeBranch(branchList, "decision", "決定事項", "branch-decision", data.decisions.length, waitText);
    for (let i = 0; i < data.decisions.length; i++) {
        const text = splitBilingual(data.decisions[i]);
        const leaf = makeLeaf(decisionBranch, "decision", i, "branch-decision");
        leaf.button.appendChild(makeElement("span", "", shorten(text.ja, LABEL_CHARS)));
        leaf.detail.appendChild(makeElement("div", "fw-bold", text.ja));
        leaf.detail.appendChild(makeElement("div", "vi text-muted mt-1", text.vi));
    }
    addMoreButton(decisionBranch, "decision");

    // 【処理8】枝：TODO（自分の TODO を先に、黄色で）
    let mineCount = 0;
    for (let i = 0; i < data.todos.length; i++) {
        if (data.todos[i].is_mine === true) {
            mineCount = mineCount + 1;
        }
    }
    let todoTitle = "TODO";
    if (mineCount > 0) {
        todoTitle = "TODO（自分 " + mineCount + "）";
    }
    const todoBranch = makeBranch(branchList, "todo", todoTitle, "branch-todo", data.todos.length, waitText);
    addTodoLeaves(todoBranch, data.todos, true);     // 自分の TODO
    addTodoLeaves(todoBranch, data.todos, false);    // ほかの人の TODO
    addMoreButton(todoBranch, "todo");

    // 【処理9】枝：★を付けた発言（字幕から。AI のまとめを待たずに見られる）
    const starBranch = makeBranch(branchList, "star", "★ 重要な発言", "branch-star", data.starred.length, "なし");
    for (let i = 0; i < data.starred.length; i++) {
        const row = data.starred[i];
        const leaf = makeLeaf(starBranch, "star", i, "branch-star");
        leaf.button.appendChild(makeElement("span", "map-time", formatTime(row.elapsed_sec)));
        leaf.button.appendChild(makeElement("span", "", shorten(row.original_text, LABEL_CHARS)));
        leaf.detail.appendChild(makeSpeakerLine(row.elapsed_sec, row.speaker));
        leaf.detail.appendChild(makeElement("div", "", row.original_text));
        leaf.detail.appendChild(makeElement("div", "vi fw-bold mt-1", row.translated_text));
        addContext(leaf.detail, row.elapsed_sec, "star:" + i);
    }
    addMoreButton(starBranch, "star");

    // 【処理10】枝：×を付けた発言（単語カード：むずかしい言葉・意味・やさしい日本語）
    const unclearBranch = makeBranch(branchList, "unclear", "× わからなかった所", "branch-unclear", data.unclear.length, "なし");
    for (let i = 0; i < data.unclear.length; i++) {
        const row = data.unclear[i];
        const leaf = makeLeaf(unclearBranch, "unclear", i, "branch-unclear");
        leaf.button.appendChild(makeElement("span", "map-time", formatTime(row.elapsed_sec)));
        if (row.expression !== null) {
            leaf.button.appendChild(makeElement("span", "", "「" + row.expression + "」"));
        } else {
            leaf.button.appendChild(makeElement("span", "", shorten(row.original_text, LABEL_CHARS)));
        }
        fillUnclearDetail(leaf.detail, row, hasSummary);
        addContext(leaf.detail, row.elapsed_sec, "unclear:" + i);
    }
    addMoreButton(unclearBranch, "unclear");

    // 【処理11】枝：文字起こし（全文。長いので、押したときだけ）
    let lineCount = 0;
    if (data.transcript !== null) {
        lineCount = transcriptLines.length;
    }
    const textBranch = makeBranch(branchList, "text", "文字起こし", "branch-text", lineCount, waitText);
    if (lineCount > 0) {
        const leaf = makeLeaf(textBranch, "text", 0, "branch-text");
        leaf.button.appendChild(makeElement("span", "", "全文を読む（" + lineCount + " 行）"));
        leaf.detail.appendChild(makeElement("div", "keep-lines transcript-box small", data.transcript));
    }

    mapArea.appendChild(map);
}

// 概要のカード（地図の上に出す。日本語と、訳（ベトナム語））
function makeOverview(overview) {
    const text = splitBilingual(overview);
    const box = makeElement("div", "overview-box", null);
    box.appendChild(makeElement("div", "small text-muted mb-1", "概要（AI のまとめ）"));
    box.appendChild(makeElement("div", "fw-bold", text.ja));
    box.appendChild(makeElement("div", "vi text-muted mt-1", text.vi));
    return box;
}

// 話題の、くわしい説明（話題名・時間・その話題の要点の一覧。要点ごとに「前後の会話」）
function fillTopicDetail(detail, topic, topicIndex) {
    // 【処理1】話題名（日本語・ベトナム語）と、話されていた時間
    const title = splitBilingual(topic.title);
    detail.appendChild(makeElement("div", "small text-muted mb-1",
        formatTime(topic.start_sec) + "〜" + formatTime(topic.end_sec) + "　要点 " + topic.points.length + " 個"));
    detail.appendChild(makeElement("div", "fw-bold", title.ja));
    detail.appendChild(makeElement("div", "vi text-muted", title.vi));

    // 【処理2】要点を1つずつ（特に大事な要点には「大事」のしるし）
    for (let j = 0; j < topic.points.length; j++) {
        const point = topic.points[j];
        const text = splitBilingual(point.content);
        let className = "point-row";
        if (point.is_main === true) {
            className = "point-row main";
        }
        const row = makeElement("div", className, null);
        const head = makeElement("div", "", null);
        head.appendChild(makeElement("span", "map-time", formatTime(point.elapsed_sec)));
        if (point.is_main === true) {
            head.appendChild(makeElement("span", "badge bg-warning text-dark me-1", "大事"));
        }
        head.appendChild(makeElement("span", "", text.ja));
        row.appendChild(head);
        row.appendChild(makeElement("div", "vi text-muted small", text.vi));
        addContext(row, point.elapsed_sec, "topic:" + topicIndex + ":" + j);
        detail.appendChild(row);
    }
}

// 中心のノード（会議名・日時・長さ・録音・状態）
function makeRoot(meeting) {
    const root = makeElement("div", "map-root", null);
    root.appendChild(makeElement("div", "fw-bold", meeting.title));
    root.appendChild(makeElement("div", "small", formatDateTime(meeting.started_at)));

    let info = "";
    if (meeting.duration_sec !== null) {
        info = formatTime(meeting.duration_sec) + " ／ ";
    }
    if (meeting.has_audio === true) {
        info = info + "録音あり";
    } else {
        info = info + "録音なし";
    }
    root.appendChild(makeElement("div", "small", info));
    root.appendChild(makeElement("span", "badge mt-1 " + statusColor(meeting.status), statusLabel(meeting.status)));
    return root;
}

// 枝を1本作る（枝のノード＋項目を入れるリスト）
//   戻り値: 項目を入れるリスト（ul）。項目がないときは null
function makeBranch(branchList, key, title, colorClass, count, emptyText) {
    // 【処理1】枝の li とノード（ボタン）
    const li = makeElement("li", "", null);
    const button = makeElement("button", "map-node map-branch " + colorClass, title + " ");
    button.type = "button";
    li.appendChild(button);
    branchList.appendChild(li);

    // 【処理2】項目がなければ、押せないノードにして終わり
    if (count === 0) {
        button.appendChild(makeElement("span", "badge bg-light text-muted border", emptyText));
        button.disabled = true;
        return null;
    }

    // 【処理3】件数のバッジと、項目を入れるリスト（押すと開く）
    button.appendChild(makeElement("span", "badge bg-secondary", String(count)));
    const itemList = makeElement("ul", "map-list", null);
    li.appendChild(itemList);
    setupToggle(button, itemList, "branch:" + key, "branch");
    return itemList;
}

// 項目を1つ作る（短い文字のノード＋押すと出る、くわしい説明）
//   戻り値: { button: ノード, detail: くわしい説明の入れ物 }
function makeLeaf(itemList, key, index, colorClass) {
    // 【処理1】項目の li（最初の FIRST_ITEMS 件だけ見せ、残りは「あと N 件」まで、かくしておく）
    //         何番目に並ぶかは、リストにもう入っている項目の数で決める（TODO は自分の分を先に並べるため）
    const position = itemList.children.length;
    let firstCount = FIRST_ITEMS;
    if (key === "topic") {
        firstCount = FIRST_TOPICS;
    }
    const li = makeElement("li", "", null);
    if (position >= firstCount && openKeys.has("more:" + key) === false) {
        li.classList.add("d-none", "map-more-hidden");
    }

    // 【処理2】ノード（ボタン）と、くわしい説明（はじめは閉じている）
    const leaf = makeElement("div", "map-leaf", null);
    const button = makeElement("button", "map-node map-item " + colorClass, null);
    button.type = "button";
    const detail = makeElement("div", "map-detail", null);
    leaf.appendChild(button);
    leaf.appendChild(detail);
    li.appendChild(leaf);
    itemList.appendChild(li);

    // 【処理3】押すと、くわしい説明が開く・閉じる
    setupToggle(button, detail, "item:" + key + ":" + index, "item");
    return { button: button, detail: detail };
}

// TODO の項目を作る（mine = true なら自分の TODO だけ、false ならほかの人の TODO だけ）
function addTodoLeaves(itemList, todos, mine) {
    if (itemList === null) {
        return;
    }
    for (let i = 0; i < todos.length; i++) {
        const todo = todos[i];
        if (todo.is_mine !== mine) {
            continue;
        }
        const text = splitBilingual(todo.content);
        const leaf = makeLeaf(itemList, "todo", i, "branch-todo");

        // ノード：自分なら「自分」のバッジと黄色
        if (mine === true) {
            leaf.button.classList.add("mine");
            leaf.button.appendChild(makeElement("span", "badge bg-primary me-1", "自分"));
        }
        leaf.button.appendChild(makeElement("span", "", shorten(text.ja, LABEL_CHARS)));

        // くわしい説明：やること（日本語・ベトナム語）、担当、期限
        leaf.detail.appendChild(makeElement("div", "fw-bold", text.ja));
        leaf.detail.appendChild(makeElement("div", "vi text-muted mt-1", text.vi));
        leaf.detail.appendChild(makeElement("div", "small mt-2", "担当：" + valueOrDash(todo.assignee) + "　期限：" + valueOrDash(todo.due)));
    }
}

// 空・null なら「—」にする
function valueOrDash(value) {
    if (value === null || value === "") {
        return "—";
    }
    return value;
}

// 項目が FIRST_ITEMS 件より多い枝に「＋ あと N 件」のノードを付ける
function addMoreButton(itemList, key) {
    if (itemList === null) {
        return;
    }
    // 【処理1】かくしている項目を数える
    const hiddenItems = itemList.querySelectorAll(".map-more-hidden");
    if (hiddenItems.length === 0) {
        return;
    }

    // 【処理2】押すと、かくしていた項目を全部見せて、このノードは消す
    const li = makeElement("li", "", null);
    const button = makeElement("button", "map-node text-primary", "＋ あと " + hiddenItems.length + " 件");
    button.type = "button";
    button.onclick = function () {
        for (let i = 0; i < hiddenItems.length; i++) {
            hiddenItems[i].classList.remove("d-none", "map-more-hidden");
        }
        openKeys.add("more:" + key);
        li.remove();
    };
    li.appendChild(button);
    itemList.appendChild(li);
}

// ×の項目の、くわしい説明（字幕＋単語カード）
function fillUnclearDetail(detail, row, hasSummary) {
    // 【処理1】字幕（むずかしい言葉に色を付ける）と訳
    detail.appendChild(makeSpeakerLine(row.elapsed_sec, "other"));
    detail.appendChild(makeHighlightedText(row.original_text, row.expression));
    detail.appendChild(makeElement("div", "vi fw-bold mt-1", row.translated_text));

    // 【処理2】単語カード（まだ解説がなければ、そのことを書く）
    if (row.expression !== null) {
        const card = makeElement("div", "word-card", null);
        card.appendChild(makeElement("div", "word", row.expression));
        card.appendChild(makeElement("div", "keep-lines", row.meaning));
        detail.appendChild(card);
    } else if (hasSummary === true) {
        detail.appendChild(makeElement("div", "text-muted small mt-2", "この発言の解説はありません"));
    } else {
        detail.appendChild(makeElement("div", "text-muted small mt-2", "解説は、AI のまとめができると表示されます"));
    }
}

// 文の中の、ある言葉に色を付ける（<mark>）。言葉が見つからなければ、そのまま表示する
function makeHighlightedText(text, word) {
    const div = makeElement("div", "", null);
    if (word === null || word === "" || text.indexOf(word) === -1) {
        div.textContent = text;
        return div;
    }
    const index = text.indexOf(word);
    div.appendChild(doc.createTextNode(text.substring(0, index)));
    div.appendChild(makeElement("mark", "", word));
    div.appendChild(doc.createTextNode(text.substring(index + word.length)));
    return div;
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

// 「前後の会話を見る」ボタンと、その中身（文字起こしの、前後 CONTEXT_SEC 秒）
function addContext(detail, elapsedSec, key) {
    // 【処理1】ボタンと、はじめは閉じている入れ物
    const button = makeElement("button", "btn btn-link btn-sm p-0 mt-2", "▸ 前後の会話を見る（文字起こし）");
    button.type = "button";
    const box = makeElement("div", "context-box", null);
    detail.appendChild(button);
    detail.appendChild(box);

    // 【処理2】文字起こしがなければ、そのことを書く
    if (transcriptLines.length === 0) {
        box.appendChild(makeElement("div", "text-muted", "文字起こしは、AI のまとめができると表示されます"));
        setupToggle(button, box, "context:" + key, "context");
        return;
    }

    // 【処理3】いちばん時刻が近い行をさがす（その行は黄色にする）
    let nearIndex = 0;
    for (let i = 0; i < transcriptLines.length; i++) {
        if (Math.abs(transcriptLines[i].sec - elapsedSec) < Math.abs(transcriptLines[nearIndex].sec - elapsedSec)) {
            nearIndex = i;
        }
    }

    // 【処理4】前後 CONTEXT_SEC 秒の行を並べる
    for (let i = 0; i < transcriptLines.length; i++) {
        if (Math.abs(transcriptLines[i].sec - elapsedSec) <= CONTEXT_SEC) {
            let className = "";
            if (i === nearIndex) {
                className = "near";
            }
            box.appendChild(makeElement("div", className, transcriptLines[i].text));
        }
    }
    box.appendChild(makeElement("div", "text-muted small mt-1", "※時刻は目安です（字幕と録音で数秒ずれることがあります）"));
    setupToggle(button, box, "context:" + key, "context");
}

// 文字起こしを1行ずつに分け、行の先頭の [分:秒] を秒にする
//   例："[01:05] 話者A: こんにちは" → { sec: 65, text: "[01:05] 話者A: こんにちは" }
function parseTranscript(transcript) {
    const lines = [];
    if (transcript === null) {
        return lines;
    }
    const rawLines = transcript.split("\n");
    let sec = 0;
    for (let i = 0; i < rawLines.length; i++) {
        const text = rawLines[i].trim();
        if (text === "") {
            continue;
        }
        // 先頭が [分:秒] なら秒にする（なければ、前の行と同じ時刻とみなす）
        const end = text.indexOf("]");
        if (text.startsWith("[") === true && end !== -1) {
            const parts = text.substring(1, end).split(":");
            if (parts.length === 2) {
                sec = Number(parts[0]) * 60 + Number(parts[1]);
            }
        }
        lines.push({ sec: sec, text: text });
    }
    return lines;
}

// 押すと開く・閉じる、を設定する（開いている場所は openKeys に覚えておく）
//   kind: "branch"（枝）・"item"（項目）・"context"（前後の会話）
function setupToggle(button, target, key, kind) {
    const toggle = { button: button, target: target, key: key, kind: kind };
    toggles.push(toggle);

    // 【処理1】前に開いていた場所なら開いたまま、そうでなければ閉じておく
    if (openKeys.has(key) === true) {
        openToggle(toggle);
    } else {
        closeToggle(toggle);
    }

    // 【処理2】押すたびに、開く・閉じるを切り替える
    button.onclick = function () {
        if (target.classList.contains("d-none") === true) {
            openToggle(toggle);
        } else {
            closeToggle(toggle);
        }
    };
}

// 開く
function openToggle(toggle) {
    toggle.target.classList.remove("d-none");
    toggle.button.classList.add("is-open");
    toggle.button.setAttribute("aria-expanded", "true");
    openKeys.add(toggle.key);
}

// 閉じる
function closeToggle(toggle) {
    toggle.target.classList.add("d-none");
    toggle.button.classList.remove("is-open");
    toggle.button.setAttribute("aria-expanded", "false");
    openKeys.delete(toggle.key);
}


// ==================================================
// ⑥ 操作
// ==================================================

// 「すべて開く」：枝と項目を全部開く（前後の会話は長くなるので、開かない）
openAllButton.onclick = function () {
    for (let i = 0; i < toggles.length; i++) {
        if (toggles[i].kind !== "context") {
            openToggle(toggles[i]);
        }
    }
};

// 「すべて閉じる」
closeAllButton.onclick = function () {
    for (let i = 0; i < toggles.length; i++) {
        closeToggle(toggles[i]);
    }
};

// 「訳（ベトナム語）を表示」のオン・オフ（オフのときは、class "vi" の部分をかくす）
viSwitch.onchange = function () {
    if (viSwitch.checked === true) {
        mapArea.classList.remove("hide-vi");
    } else {
        mapArea.classList.add("hide-vi");
    }
};

// 「もう一度まとめる」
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
