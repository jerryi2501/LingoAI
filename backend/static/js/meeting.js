/*
    ファイル名: meeting.js
    作成日:     2026/10/05
    作成者:     nguyen dinh thai
    内容:       会議画面（meeting.html）の動き
                ① 一時トークンを取得する
                ② 音声を 100ミリ秒ずつ取り出す（自分＝マイク、相手＝会議のタブ）
                ③ Gemini に接続して、字幕（原文・訳文）を表示する
                （1つの接続は約10分で切れるため、再開ハンドルを使って次の接続に切り替える）
                ④ 画面の操作（「会議を開始」「会議を終了」「自分」ボタン）
                ⑤ ★×（★＝重要、×＝わからない。あとで見直す・会議のまとめに使う）
                   ×を付けた字幕は、AI がすぐに解説する（むずかしい言葉・やさしい日本語・発言の意味）
                   発言サポート（押すと、今聞かれていることと、日本語の言い方を3つ出す）
                   言いたいこと（ベトナム語で書くと、会議で言える日本語にする）
                ⑥ 名前の通知（相手の字幕に自分の名前が出たら、黄色にして音で知らせる）
                ⑦ 保存（会議を登録し、字幕・★× を30秒ごとと会議の終わりにサーバーへ送る）
                   会議の終わりに「まとめを見る」ボタンを出す（まとめ画面 minutes.html を開く）
                ⑧ 録音（相手の声＋「自分」がオンの間の声を1つに混ぜて録音し、会議の終わりにサーバーへ送る）
*/

// ▼▼ ライブラリの読み込み ▼▼ ---------------------------
// Gemini の公式ライブラリ（CDN から読み込む）
import { GoogleGenAI, Modality } from "https://cdn.jsdelivr.net/npm/@google/genai@2.31.0/+esm";
// ▲▲ ライブラリの読み込み ▲▲ ---------------------------

// ▼▼ 画面の部品を取得 ▼▼ -------------------------------
const doc = document;
const langSelect = doc.querySelector("#lang");
const myNameInput = doc.querySelector("#myName");
const meetingTitleInput = doc.querySelector("#meetingTitle");
const saveStatusText = doc.querySelector("#saveStatus");
const logArea = doc.querySelector("#log");
const startButton = doc.querySelector("#startBtn");
const endButton = doc.querySelector("#endBtn");
const selfButton = doc.querySelector("#selfBtn");
const recBadge = doc.querySelector("#recBadge");
const meetingRecBadge = doc.querySelector("#meetingRecBadge");
const minutesLink = doc.querySelector("#minutesLink");
const meterBar = doc.querySelector("#meterBar");
const chunkCountText = doc.querySelector("#chunkCount");
const subtitleArea = doc.querySelector("#subtitleArea");
const importantButton = doc.querySelector("#importantBtn");
const unknownButton = doc.querySelector("#unknownBtn");
const importantCountText = doc.querySelector("#importantCount");
const xCountText = doc.querySelector("#xCount");
const markList = doc.querySelector("#markList");
const explainArea = doc.querySelector("#explainArea");
const supportButton = doc.querySelector("#supportBtn");
const supportArea = doc.querySelector("#supportArea");
const sayForm = doc.querySelector("#sayForm");
const sayInput = doc.querySelector("#sayInput");
const sayButton = doc.querySelector("#sayBtn");
const sayArea = doc.querySelector("#sayArea");
// ▲▲ 画面の部品を取得 ▲▲ -------------------------------

// ▼▼ 設定値 ▼▼ -----------------------------------------
const SAMPLE_RATE = 16000; //Gemini に送る音のサンプリングレート （1秒間に16000回）
const SILENCE_LEVEL = 0.01; // これより小さい音は「無音」とみなす
const AUTO_OFF_CHUNKS = 100; //無音が100個（＝10秒）続いたら,「自分」を自動でオフにする
const HANGOVER_CHUNKS = 10; //音が止まってからも1秒間は送る（言葉の最後が切れないように）
const SENTENCE_END = [".", "。", "?", "？", "!", "！"];//文の終わりの記号（日本語・ベトナム語）
const MIN_ROW_CHARS = 30;     // 1行の原文がこの文字数になるまでは、短い文を同じ行にまとめる
const PAUSE_MS = 1600;        // 原文がこの時間（ミリ秒）届かなければ「話が止まった」とみなす
const RESEND_CHUNKS = 20;      // 接続を切り替えるとき、直前の20個（＝2秒）の音を新しい接続にもう一度送る
const FOLLOW_MARGIN = 40;      // 字幕欄の一番下からこの距離（px）以内なら、新しい字幕に合わせて自動でスクロールする
const JUST_STARTED_MS = 2000;  // 「今の重要」「今のわからない」を押したとき、字幕が出てからこの時間（ミリ秒）以内なら、1つ前の字幕にも印を付ける
const LIST_CHARS = 40;         // ×の一覧に表示する原文の文字数
const EXPLAIN_WAIT_MS = 5000;  // ×を押した字幕がまだ途中のとき、文が終わるまで待つ時間（ミリ秒）の上限
const EXPLAIN_BEFORE_ROWS = 3; // ×の解説のために、前の字幕を何行 AI に渡すか（意味を考える参考）
const EXPLAIN_GUIDE = "字幕の「×」を押すと、AI がその発言をここですぐに解説します。";
const SUPPORT_ROWS = 8;        // 発言サポートで AI に渡す、最近の字幕の行数
const SUPPORT_WAIT_MS = 2000;  // 発言サポートを押したとき、相手の文が終わるまで待つ時間（ミリ秒）の上限（急ぐので短くする）
// AI が考えている間（数秒〜20秒）に、すぐ言える言葉。AI を使わないので、待たずに表示できる
//   parts：文を部分に分けたもの（reading があれば、漢字の上にふりがなを付ける）
//   translated：訳（言語コードごと。言語を増やすときは、ここに足す）
const INSTANT_REPLIES = [
    {
        label: "もう一度聞く",
        parts: [
            { text: "すみません、もう", reading: "" }, { text: "一度", reading: "いちど" },
            { text: "お", reading: "" }, { text: "願", reading: "ねが" }, { text: "いできますか？", reading: "" },
        ],
        translated: { vi: "Xin lỗi, anh/chị có thể nói lại một lần nữa được không ạ?" },
    },
    {
        label: "時間をもらう",
        parts: [
            { text: "少", reading: "すこ" }, { text: "し", reading: "" }, { text: "考", reading: "かんが" },
            { text: "えてから、お", reading: "" }, { text: "答", reading: "こた" }, { text: "えしてもいいですか？", reading: "" },
        ],
        translated: { vi: "Tôi xin phép suy nghĩ một chút rồi trả lời được không ạ?" },
    },
];
const SAVE_INTERVAL_MS = 30000; // 字幕を保存する間隔（ミリ秒）＝30秒。ブラウザが止まっても、なくなるのは最大30秒分
const RECORD_TYPE = "audio/webm;codecs=opus";   // 録音の形式（Chrome が録音できる形式。Gemini も読める）
const RECORD_BITS = 32000;     // 録音の音質（1秒あたり32000ビット＝話し声には十分。1時間で約14MB）
const RECORD_SLICE_MS = 10000; // 録音データを受け取る間隔（ミリ秒）＝10秒ごと
const MIN_NAME_CHARS = 2;      // 名前はこの文字数以上（1文字だと、ほかの言葉にまちがって反応しやすい）
const BEEP_HZ = 880;           // 名前が呼ばれたときの「ピッ」の音の高さ（Hz）
const BEEP_SEC = 0.2;          // 「ピッ」の長さ（秒）
const BEEP_VOLUME = 0.2;       // 「ピッ」の音量（0〜1）
// ▲▲ 設定値 ▲▲ -----------------------------------------

// ==================================================
// チャンネル（音の入り口）を作る
//   自分（マイク）と相手（会議のタブ）で同じ処理を使うため、
//   1つの入り口に必要な情報を、1つの入れ物（オブジェクト）にまとめる
// ==================================================
function createChannel(name, autoOff) {
    const channel = {
        name: name,                 // 字幕に表示する名前（自分／相手）
        autoOff: autoOff,           // 無音が続いたら自動でオフにするか
        stream: null,               // 音の流れ（マイク／会議のタブ）
        audioContext: null,         // 音声処理の作業場
        session: null,              // Geminiとの接続
        chunkCount: 0,              // 取り出した音のかたまりの数
        silentCount: 0,             // 無音が続いている数
        originalLine:null,          // 今の行の「原文」の表示欄
        translatedLine: null,       // 今の行の「訳文」の表示欄
        writingLine: null,          // 訳文を書いている途中の表示欄（文が終わると null に戻す）
        writingRow: null,           // 訳文を書いている途中の行（名前の通知で使う）
        sentenceEnded: true,        // 前の原文が文の終わり（。など）で終わったか
        lastOriginalTime: 0,        // 最後に原文が届いた時刻
        handle: null,               // 再開ハンドル（次の接続で「続きから」始めるための合言葉）
        switching: false,           // 接続を切り替えている途中か
        waitingSound: [],           // 切り替え中に届いた音（新しい接続ができたらまとめて送る）
        recentSound: [],            // 最近送った音（直前2秒分。切り替えのときにもう一度送る）
        row: null,                  // 今の字幕の行（時刻・★× などの情報）
    };
    return channel;
}

// ▼▼ チャンネル ▼▼ ---------------------------------------
const selfChannel = createChannel("自分",true); // 自分：マイク（無音10秒で自動オフ）
const otherChannel = createChannel("相手", false); // 相手：会議のタブ（会議中はずっと聞く）
// ▲▲ チャンネル ▲▲ ---------------------------------------

// ▼▼ 会議の情報 ▼▼ -------------------------------------
let meetingStartTime = 0;   // 会議を開始した時刻（字幕の時刻「分:秒」の計算に使う）
const rows = [];            // 字幕の行の一覧（★× を付けた行を探すために使う）
let meetingId = null;       // サーバーに登録した会議ID（登録できなかったときは null）
let saveTimer = null;       // 30秒ごとの保存のタイマー
let saving = false;         // 保存の途中か（2つの保存が重ならないように）
let recordContext = null;   // 録音用の作業場（相手と自分の声を混ぜる）
let recordDestination = null;   // 混ぜた音の出口（ここから録音する）
let recorder = null;        // 録音係（MediaRecorder）
let recordChunks = [];      // 録音したデータのかたまり（10秒ごとに増える）
let micRecordSource = null; // 録音につないだマイクの音（「自分」がオンの間だけ）
let myNames = [];          // 自分の名前の一覧（例：["グエン", "タイ"]）
let beepContext = null;    // 「ピッ」の音を作る作業場（最初に鳴らすときに作る）
// ▲▲ 会議の情報 ▲▲ -------------------------------------

// ==================================================
// 共通：ログ欄に1行追加する
// ==================================================
function writeLog(message) {
    logArea.textContent = logArea.textContent + message + "\n";
}

// ==================================================
// 共通：秒を「分:秒」の文字にする（例：125 → "02:05"）
// ==================================================
function formatTime(totalSeconds) {
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = totalSeconds % 60;
    return String(minutes).padStart(2, "0") + ":" + String(seconds).padStart(2, "0");
}

// ==================================================
// ① 一時トークンを取得する
//   handle: 再開ハンドル（最初の接続は null）
// ==================================================
async function getToken(targetLanguage, handle) {
    // 【処理1】送るデータを作る
    const sendData = { target_language: targetLanguage, handle: handle};

    // 【処理2】バックエンドに POST リクエストを送り、返事を待つ
    const response = await fetch("/api/live-token", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(sendData),
    });

    // 【処理3】失敗（200番台以外）ならエラーにする
    if (response.ok === false) {
        throw new Error("トークン取得に失敗しました（" + response.status + "）");
    }

    // 【処理4】返ってきた JSON を JavaScript のデータに変換して返す
    const result = await response.json();
    return result;
}

// ==================================================
// ② 音声を取り出す（自分・相手 共通）
// ==================================================

// 音声の取り出しを始める
//   channel: 自分 または 相手 ／ stream: マイク または 会議のタブの音
async function startAudio(channel, stream) {
    // 【処理1】音の流れを覚えて、数を0に戻す
    channel.stream = stream;
    channel.chunkCount = 0;
    channel.silentCount = 0;

    // 【処理2】16000Hz で動く作業場を作る（変換はブラウザが自動でする）
    channel.audioContext = new AudioContext({sampleRate: SAMPLE_RATE});
    // 【処理3】音声処理係（audio-converter.js）を読み込む
    await channel.audioContext.audioWorklet.addModule("/static/js/audio-converter.js");
    const processor = new AudioWorkletNode(channel.audioContext, "audio-converter");
    // 【処理4】100ミリ秒ごとに届くデータを受け取る（どのチャンネルの音かも一緒に渡す）
    processor.port.onmessage = function (event){
        receiveSound(channel, event.data);
    };

     // 【処理5】音の流れ → 音声処理係 → スピーカー（無音） とつなぐ
     const source = channel.audioContext.createMediaStreamSource(stream);
     source.connect(processor);
     processor.connect(channel.audioContext.destination);
}

// 100ミリ秒ごとに呼ばれる（音のかたまりが届いた）
function receiveSound(channel, data){
    // 止めた後に届いたデータは無視する
    if (channel.stream === null){
        return;
    }

    // 【処理1】数を数える
    channel.chunkCount = channel.chunkCount + 1;

    // 【処理2】自分の声のときは、音量バーと数を表示する
    if (channel === selfChannel) {
        let barWidth = data.volume * 400;
        if (barWidth > 100)  {
            barWidth = 100;
        }
        meterBar.style.width = barWidth + "%";
        chunkCountText.textContent = channel.chunkCount;
    }

    // 【処理3】無音かどうかを判定する
    if (data.volume < SILENCE_LEVEL) {
        channel.silentCount = channel.silentCount + 1;
    } else{
        channel.silentCount = 0;
    }

    // 【処理4】自動オフのチャンネル（自分）は、無音が10秒続いたらオフにする
    if (channel.autoOff === true && channel.silentCount >= AUTO_OFF_CHUNKS) {
        turnOffSelf("無音が10秒続いたため、「自分」を自動でオフにしました");
        return;
    }

    // 【処理5】音がある間（＋音が止まってから1秒間）だけ、Gemini に送る
    if (channel.silentCount < HANGOVER_CHUNKS) {
        sendSound(channel, data.pcm);
    }

    // 【処理6】送るのをやめるときに、Gemini に「音声の区切り」を知らせる（最後の言葉もすぐ訳してもらう）
    if (channel.silentCount === HANGOVER_CHUNKS){
        sendStreamEnd(channel);
    }
}

// 音の流れ（マイク・共有）を止める
function stopStream(stream){
    const tracks = stream.getTracks();
    for (let i = 0; i < tracks.length; i++){
        tracks[i].stop();
    }
}
//音声の取り出しを止める
function stopAudio(channel) {
    // 【処理1】音の流れを止める
    if (channel.stream !== null) {
        stopStream(channel.stream);
    }
    // 【処理2】作業場を閉じる
    if (channel.audioContext !== null) {
        channel.audioContext.close();
    }
    channel.stream = null;
    channel.audioContext = null;
}

// ==================================================
// ③ Gemini（リアルタイム翻訳と字幕）
// ==================================================

//Gemini　に接続する
async function connectGemini(channel, tokenData) {
    // 【処理1】一時トークンで Gemini を使う準備をする（APIキーは使わない）
    const ai = new GoogleGenAI({
        apiKey: tokenData.token,
        httpOptions: {apiVersion: "v1alpha"},// 一時トークンは v1alpha で使う
    });

    // 【処理2】WebSocket で接続する。返事が届くたびに onmessage が呼ばれる
    //   session: この接続（あとで「今使っている接続か」を調べるために覚えておく）
    let session = null;
    session = await ai.live.connect({
        model: tokenData.model,
        config: { responseModalities: [Modality.AUDIO]},
        callbacks: {
            onmessage: function (message){
                receiveMessage(channel, session, message);
            },
            onerror: function (error) {
                writeLog(channel.name + "：Gemini エラー：" + error.message);
            },
            onclose: function (){
                writeLog(channel.name + "：Gemini との接続が終了しました");
                // 自分で切っていないのに、今使っている接続が切れた（ネットワークなど）→ 次の接続に切り替える
                if (session !== null && channel.session === session) {
                    switchConnection(channel);
                }
            },

        },
    });
    channel.session = session;
    writeLog(channel.name + "：Gemini に接続しました");
}

// Gemini から届いた返事を処理する
//   session: 返事が届いた接続
function receiveMessage(channel, session, message) {
    // 【処理1】今使っている接続からの返事か（切り替えの途中は、古い接続からも返事が届く）
    const isCurrent = channel.session === session;

    // 【処理2】再開ハンドルが届いたら覚えておく（約1.5秒ごとに新しいものが届く）
    const update = message.sessionResumptionUpdate;
    if (isCurrent === true && update !== undefined && update.newHandle !== undefined) {
        channel.handle = update.newHandle;
    }

    // 【処理3】「まもなく切断します」（GoAway）が届いたら、次の接続に切り替える
    if (isCurrent === true && message.goAway !== undefined) {
        writeLog(channel.name + "：Gemini から「まもなく切断」の連絡（残り " + message.goAway.timeLeft + "）");
        switchConnection(channel);
    }

    // 【処理4】字幕を表示する（古い接続から届いた最後の字幕も表示する）
    showSubtitle(channel, message);
}

// 次の接続に切り替える（長い会議のため。約10分ごと）
async function switchConnection(channel) {
    // 【処理1】すでに切り替え中なら、何もしない
    if (channel.switching === true) {
        return;
    }
    channel.switching = true;
    writeLog(channel.name + "：接続を切り替えます");

    // 【処理2】古い接続にはもう音を送らない（この間の音は waitingSound にためる）
    //         「音声の区切り」を送って、最後の言葉まで訳してもらう
    const oldSession = channel.session;
    channel.session = null;
    // 古い接続では訳しきれなかった最後の言葉のために、直前2秒の音を新しい接続にもう一度送る
    channel.waitingSound = channel.recentSound;
    channel.recentSound = [];
    if (oldSession !== null) {
        try {
            oldSession.sendRealtimeInput({ audioStreamEnd: true });
        } catch (error) {
            // すでに切れている接続には送れないので、何もしない
        }
    }

    try {
        // 【処理3】再開ハンドル付きのトークンで、新しい接続を作る（続きから翻訳する）
        try {
            const tokenData = await getToken(langSelect.value, channel.handle);
            await connectGemini(channel, tokenData);
        } catch (error) {
            // 続きから接続できなかったら、ハンドルなしで新しく接続する
            writeLog(channel.name + "：続きから接続できませんでした。新しく接続します（" + error.message + "）");
            channel.handle = null;
            const tokenData = await getToken(langSelect.value, null);
            await connectGemini(channel, tokenData);
        }
    } catch (error) {
        // 【処理4】それでも接続できなかったら、このチャンネルを止める
        writeLog(channel.name + "：接続を切り替えられませんでした（" + error.message + "）");
        if (oldSession !== null) {
            oldSession.close();
        }
        channel.switching = false;
        channel.waitingSound = [];
        if (channel === otherChannel) {
            endMeeting("接続が切れたため、会議を終了しました");
        } else {
            turnOffSelf("接続が切れたため、「自分」をオフにしました");
        }
        return;
    }

    // 【処理5】古い接続を閉じる
    if (oldSession !== null) {
        oldSession.close();
    }
    channel.writingLine = null;     // 新しい接続の訳文は、いちばん新しい行から書く

    // 【処理6】切り替えの間に、会議が終わっていたら（または「自分」がオフになっていたら）新しい接続も閉じる
    if (channel.stream === null) {
        closeGemini(channel);
        return;
    }

    // 【処理7】切り替え中にためた音を、新しい接続にまとめて送る
    const waiting = channel.waitingSound;
    channel.waitingSound = [];
    channel.switching = false;
    for (let i = 0; i < waiting.length; i++) {
        sendSound(channel, waiting[i]);
    }
    writeLog(channel.name + "：接続を切り替えました（ためていた音 " + (waiting.length / 10) + " 秒を送りました）");
}

// Gemini との接続を切る
function closeGemini(channel) {
    if (channel.session !== null) {
        channel.session.close();
        channel.session = null;
    }
    // 次に話したときは、新しい行から字幕を始める
    channel.originalLine = null;
    channel.translatedLine = null;
    channel.writingLine = null;
    channel.sentenceEnded = true;
    channel.lastOriginalTime = 0;

    // 次は新しい会話として始める（再開ハンドル・切り替えの情報も消す）
    channel.handle = null;
    channel.switching = false;
    channel.waitingSound = [];
    channel.recentSound = [];
}

// 音声（100ミリ秒分）を Gemini に送る
function sendSound(channel, pcm) {
    // 接続の切り替え中は送らずにためておく（新しい接続ができたら送る）
    if (channel.switching === true) {
        channel.waitingSound.push(pcm);
        return;
    }
    if (channel.session === null) {
        return;
    }
    channel.session.sendRealtimeInput({
        audio: { data: toBase64(pcm), mimeType: "audio/pcm;rate=16000"},
    });
    // 送った音を直前2秒分だけ覚えておく（古いものから捨てる）
    channel.recentSound.push(pcm);
    if (channel.recentSound.length > RESEND_CHUNKS) {
        channel.recentSound.shift();
    }
}

// 「音声の区切り（ここで音が止まった）」を Gemini に知らせる
function sendStreamEnd(channel){
    if (channel.session === null) {
        return;
    }
    channel.session.sendRealtimeInput({ audioStreamEnd: true});
}

// 音声データ（バイナリ）を、送れる文字（Base64）に変換する
function toBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let text = "";
    for (let i = 0; i < bytes.length; i++) {
        text = text + String.fromCharCode(bytes[i]);
    }
    return btoa(text);
}
// Gemini から届いた返事を字幕にする
// Gemini から届いた返事を字幕にする
function showSubtitle(channel, message) {
    const content = message.serverContent;
    if (content === undefined){
        return;
    }
    // 字幕を追加する前に、今いちばん下を見ているかを調べておく
    const atBottom = isAtBottom();

    // 【処理1】原文（話した言葉の文字起こし）
    if (content.inputTranscription !== undefined && content.inputTranscription.text !== undefined) {
        addOriginal(channel, content.inputTranscription.text);
    }
    // 【処理2】訳文（翻訳された言葉）
    if (content.outputTranscription !== undefined && content.outputTranscription.text !== undefined) {
        addTranslated(channel, content.outputTranscription.text);
    }
    // 【処理3】いちばん下を見ていたときだけ、新しい字幕までスクロールする（上の字幕を読んでいる間は動かさない）
    if (atBottom === true) {
        scrollToBottom();
    }
}

// 届いた文字を、文の終わり（。. ? など）で区切る
//   例："rồi? Vâng." → ["rồi?", " Vâng."]（2つの文がまとめて届くことがあるため）
function splitSentences(text) {
    const pieces = [];
    let piece = "";
    // 【処理1】1文字ずつ見ていき、文の終わりの記号があったら区切る
    for (let i = 0; i < text.length; i++) {
        const char = text.charAt(i);
        const nextChar = text.charAt(i + 1);
        piece = piece + char;
        // 次が数字のときは区切らない（"320.000" の "." は文の終わりではない）
        const nextIsNumber =nextChar >= "0" && nextChar <= "9";
        if (SENTENCE_END.includes(char) === true && nextIsNumber === false) {
            pieces.push(piece);
            piece = "";
        }
    }
    // 【処理2】最後に残った文字（文の途中）も入れる
    if (piece !== "") {
        pieces.push(piece);
    }
    return pieces;
}

// 文の終わり（。. ? など）で終わっているか
function isSentenceEnd(text) {
    const trimmed = text.trim();
    const lastChar = trimmed.charAt(trimmed.length - 1);
    return SENTENCE_END.includes(lastChar);
}

// 新しい行を作るかどうかを決める
function needNewRow(channel, now) {
    // 【処理1】まだ行がなければ作る
    if (channel.originalLine === null) {
        return true;
    }
    // 【処理2】文の途中なら、今の行に続ける
    if (channel.sentenceEnded === false) {
        return false;
    }
    // 【処理3】今の行が十分長い、または話が止まっていたら、新しい行にする
    const isLong = channel.originalLine.textContent.length >= MIN_ROW_CHARS;
    const isPaused = now - channel.lastOriginalTime >= PAUSE_MS;
    if (isLong === true || isPaused === true) {
        return true;
    }
    // 【処理4】短い文が続いているときは、同じ行にまとめる
    return false;
}

// 原文を字幕に追加する
function addOriginal(channel, text) {
    const now = Date.now();
    const pieces = splitSentences(text);
    for (let i = 0; i < pieces.length; i++) {
        // 【処理1】必要なら新しい行を作る
        if (needNewRow(channel, now) === true) {
            createRow(channel);
        }
        channel.originalLine.textContent = channel.originalLine.textContent + pieces[i];
        channel.row.changed = true;         // 次の保存で送る
        channel.row.lastTextTime = now;     // この行に最後に文字が増えた時刻
        // 【処理2】文の終わりで終わったか、原文が届いた時刻を覚えておく
        channel.sentenceEnded = isSentenceEnd(pieces[i]);
        channel.lastOriginalTime = now;
        
        // 【処理2-2】相手の字幕に自分の名前が出てきたら知らせる
        if (channel === otherChannel) {
            checkMyName(channel.row);
        }
    }
        // 【処理3】★・× の付いた行に文字が増えたら、一覧の文字も新しくする
    if (channel.row !== null && (channel.row.important === true || channel.row.unclear === true)) {
        updateMarkList();
    }
}

// 訳文を字幕に追加する
//   行を数えない：訳の1文が始まるときに「いちばん新しい行」を選ぶだけなので、
//   訳されない文（「うん」など）があっても、ずれが後の行に広がらない
function addTranslated(channel, text) {
    const pieces = splitSentences(text);
    for (let i = 0; i < pieces.length; i++) {

        // 【処理1】新しい文の始まりなら、いちばん新しい行に書き始める
        if (channel.writingLine === null) {
            if (channel.translatedLine === null) {
                createRow(channel);                  // まだ行がなければ作る
            }
            channel.writingLine = channel.translatedLine;
            channel.writingRow = channel.row;
        }
        channel.writingLine.textContent = channel.writingLine.textContent + pieces[i];
        channel.writingRow.changed = true;  // 次の保存で送る
        // 【処理1-2】相手の字幕なら、訳文に自分の名前が出てきたかも調べる（訳文では名前がローマ字になる）
        if (channel === otherChannel) {
            checkMyName(channel.writingRow);
        }

        // 【処理2】文が終わったら、次の文はまた「いちばん新しい行」から書く
        if (isSentenceEnd(pieces[i]) === true) {
            channel.writingLine = null;
        }
    }
}

// 字幕の行（時刻＋話した人＋原文＋訳文＋★×）を1つ作る
function createRow(channel) {
    // 【処理1】行の情報を1つの入れ物にまとめる
    const now = Date.now();
    const row = {
        no: rows.length + 1,            // 会議の中で何番目の行か
        channel: channel,               // 話した人（自分／相手）
        startTime: now,                 // 行ができた時刻
        lastTextTime: now,              // 最後に原文が増えた時刻（まだ話の途中かを調べるため）
        elapsedSec: Math.floor((now - meetingStartTime) / 1000),   // 会議の開始から何秒後か
        important: false,               // ★（重要）が付いているか
        unclear: false,                 // ×（わからない）が付いているか
        starButton: null,               // ★ ボタン
        xButton: null,                  // × ボタン（相手の字幕だけ）
        explainState: "none",           // ×の解説の状態（none＝まだ、loading＝作成中、done＝できた、error＝失敗）
        explanation: null,              // ×の解説（AI の答え）
        called: false,                  // 自分の名前が呼ばれたか
        changed: true,                  // 前の保存のあとに変わったか（true の行だけをサーバーに送る）
        prevRow: channel.row,           // 同じ人の1つ前の行
        element: doc.createElement("div"),
        originalLine: null,
        translatedLine: null,
    };
    // 行全体：左に字幕、右に ★× ボタンを並べる
    row.element.className = "d-flex align-items-center border-bottom py-2 px-2";
    const textBox = doc.createElement("div");
    textBox.className = "flex-grow-1";

    // 【処理2】話した人のラベル（自分：青、相手：灰色）
    const label = doc.createElement("span");
    if (channel === selfChannel) {
        label.className = "badge bg-primary me-2";
    } else {
        label.className = "badge bg-secondary me-2";
    }
    label.textContent = channel.name;

    // 【処理3】1行目：時刻＋ラベル＋原文（灰色）
    const time = doc.createElement("span");
    time.className = "text-muted small me-2";
    time.textContent = formatTime(row.elapsedSec);
    const firstLine = doc.createElement("div");
    channel.originalLine = doc.createElement("span");
    channel.originalLine.className = "text-muted";
    firstLine.appendChild(time);
    firstLine.appendChild(label);
    firstLine.appendChild(channel.originalLine);

    // 【処理4】2行目：訳文（太字）
    channel.translatedLine = doc.createElement("div");
    channel.translatedLine.className = "fw-bold";
    textBox.appendChild(firstLine);
    textBox.appendChild(channel.translatedLine);
    row.element.appendChild(textBox);

    // 【処理5】右側に ★× ボタンを付ける（× は相手の字幕だけ）
    row.element.appendChild(createMarkButtons(row));

    // 【処理6】画面に追加して、行の一覧に覚えておく
    row.originalLine = channel.originalLine;
    row.translatedLine = channel.translatedLine;
    subtitleArea.appendChild(row.element);
    rows.push(row);
    channel.row = row;
    channel.sentenceEnded = false;
}

// 今、字幕欄の一番下（新しい字幕）を見ているか（字幕を追加する「前」に調べる）
function isAtBottom() {
    const distance = subtitleArea.scrollHeight - subtitleArea.scrollTop - subtitleArea.clientHeight;
    return distance <= FOLLOW_MARGIN;
}

// 字幕欄を一番下までスクロールする（新しい字幕が見えるように）
function scrollToBottom() {
    subtitleArea.scrollTop = subtitleArea.scrollHeight;
}
// ==================================================
// ④ 画面の操作
// ==================================================

// ---- 「会議を開始」：相手の声（会議のタブ）を聞き始める ----
startButton.onclick = async function () {
    try {
        // 【処理1】会議のタブを選んでもらう（ブラウザに共有の画面が出る）
        const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });

        // 【処理2】タブの音声が共有されていなければ、やめる
        if (stream.getAudioTracks().length === 0) {
            stopStream(stream);
            writeLog("タブの音声が共有されていません。「タブの音声も共有する」をオンにしてください");
            return;
        }

        // 【処理3】ブラウザの「共有を停止」が押されたら、会議を終了する
        stream.getAudioTracks()[0].onended = function () {
            endMeeting("共有が停止されたため、会議を終了しました");
        };

        // 【処理4】音声の取り出しを始めて、Gemini に接続する
        clearSubtitles();                   // 前の会議の字幕を消す（前の会議はサーバーに保存ずみ）
        meetingStartTime = Date.now();      // 字幕の時刻は、ここから数える
        readMyNames();                      // 自分の名前を読み取っておく
        meetingId = await createMeeting();  // サーバーに会議を登録する（できなければ null）
        if (meetingId !== null) {
            startRecording(stream);         // 保存できるときだけ録音する
        }
        await startAudio(otherChannel, stream);
        const tokenData = await getToken(langSelect.value, null);
        await connectGemini(otherChannel, tokenData);

        // 【処理5】ボタンを切り替える
        startButton.disabled = true;
        endButton.disabled = false;
        selfButton.disabled = false;
        importantButton.disabled = false;
        unknownButton.disabled = false;
        supportButton.disabled = false;
        saveTimer = setInterval(saveSubtitles, SAVE_INTERVAL_MS);   // 30秒ごとに保存する
        writeLog("会議を開始しました（相手の声：共有したタブ）");
    } catch (error) {
        writeLog("会議を開始できません：" + error.message);
        stopAudio(otherChannel);
        closeGemini(otherChannel);
        stopRecording();
    }
};

// ---- 「会議を終了」 ----
endButton.onclick = function () {
    endMeeting("会議を終了しました");
};

// 会議を終了する（自分・相手の両方を止める）
function endMeeting(message) {
    // 【処理1】自分がオンなら、オフにする
    if (selfChannel.stream !== null) {
        turnOffSelf("自分：マイク停止");
    }
    // 【処理2】相手の音声と接続を止める
    stopAudio(otherChannel);
    closeGemini(otherChannel);

    // 【処理3】ボタンを元に戻す
    startButton.disabled = false;
    endButton.disabled = true;
    selfButton.disabled = true;
    importantButton.disabled = true;
    unknownButton.disabled = true;
    supportButton.disabled = true;
    highlightSupport(false);
    writeLog(message);
    
    // 【処理4】30秒ごとの保存を止めて、残りの字幕を保存し、会議を終了にする
    if (saveTimer !== null) {
        clearInterval(saveTimer);
        saveTimer = null;
    }
    finishMeeting();
}


// ---- 「自分」ボタン：押すたびにオン・オフが切り替わる ----
selfButton.onclick = async function() {
    if (selfChannel.stream === null) {
        await turnOnSelf();
    } else {
        turnOffSelf("自分：マイク停止");
    }
};

// 「自分」をオンにする（マイクの音を聞き始める）
async function turnOnSelf() {
    // 接続中に2回押されないように、ボタンを一時的に押せなくする
    selfButton.disabled = true;
    try {
        // 【処理1】マイクの使用許可をもらって、音声の取り出しを始める
        const stream = await navigator.mediaDevices.getUserMedia({
            audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
        });
        await startAudio(selfChannel, stream);
        addMicToRecording(stream);          // 自分の声も録音に入れる

        // 【処理2】一時トークンをもらって、Gemini に接続する
        const tokenData = await getToken(langSelect.value, null);
        await connectGemini(selfChannel, tokenData);

        // 【処理3】「録音中」を表示して、ボタンを「オン」の見た目にする
        recBadge.classList.remove("d-none");
        selfButton.classList.remove("btn-outline-danger");
        selfButton.classList.add("btn-danger");
        writeLog("自分：マイク開始（話してください）");
    } catch (error) {
        writeLog("自分：開始できません：" + error.message);
        stopAudio(selfChannel);
        closeGemini(selfChannel);
    }
    selfButton.disabled = false;
}

// 「自分」をオフにする（マイクを止める）
function turnOffSelf(message) {
    const seconds = selfChannel.chunkCount / 10;
    removeMicFromRecording();               // 自分の声を録音から外す
    stopAudio(selfChannel);
    closeGemini(selfChannel);
    meterBar.style.width = "0%";
    recBadge.classList.add("d-none");                // 「録音中」を隠す
    selfButton.classList.remove("btn-danger");
    selfButton.classList.add("btn-outline-danger");
    writeLog(message + "（約 " + seconds + " 秒）");
}

// ==================================================
// ⑤ ★×（★＝重要、×＝わからない。あとで見直す・会議のまとめに使う）
// ==================================================

// 行の右側に置く ★× ボタンを作る（× は相手の字幕だけ）
function createMarkButtons(row) {
    const box = doc.createElement("div");
    box.className = "ms-2 text-nowrap";

    // 【処理1】★ ボタン（重要）：自分・相手の両方に付ける
    row.starButton = doc.createElement("button");
    row.starButton.type = "button";
    row.starButton.className = "btn btn-sm btn-outline-warning";
    row.starButton.textContent = "★";
    row.starButton.onclick = function () {
        // 押すたびに、付ける／消す
        if (row.important === true) {
            setImportant(row, false);
        } else {
            setImportant(row, true);
        }
    };
    box.appendChild(row.starButton);

    // 【処理2】× ボタン（わからない）：相手の字幕だけに付ける
    if (row.channel === otherChannel) {
        row.xButton = doc.createElement("button");
        row.xButton.type = "button";
        row.xButton.className = "btn btn-sm btn-outline-danger ms-1";
        row.xButton.textContent = "×";
        row.xButton.onclick = function () {
            // 押すたびに、付ける／消す
            if (row.unclear === true) {
                setUnclear(row, false);
            } else {
                setUnclear(row, true);
            }
        };
        box.appendChild(row.xButton);
    }
    return box;
}

// ★（重要）を付ける／消す（value：true＝付ける、false＝消す）
function setImportant(row, value) {
    // 【処理1】覚える
    row.important = value;
    row.changed = true;     // 次の保存で送る

    // 【処理2】見た目を変える（行の左に黄色の線、★ボタンを塗りつぶす）
    if (value === true) {
        row.element.classList.add("row-important");
        row.starButton.classList.replace("btn-outline-warning", "btn-warning");
    } else {
        row.element.classList.remove("row-important");
        row.starButton.classList.replace("btn-warning", "btn-outline-warning");
    }

    // 【処理3】一覧を作り直す
    updateMarkList();
}

// ×（わからない）を付ける／消す（value：true＝付ける、false＝消す）
function setUnclear(row, value) {
    // 【処理1】覚える
    row.unclear = value;
    row.changed = true;     // 次の保存で送る

    // 【処理2】見た目を変える（行の背景を薄い赤、×ボタンを塗りつぶす）
    if (value === true) {
        row.element.classList.add("bg-danger-subtle");
        row.xButton.classList.replace("btn-outline-danger", "btn-danger");
    } else {
        row.element.classList.remove("bg-danger-subtle");
        row.xButton.classList.replace("btn-danger", "btn-outline-danger");
    }

    // 【処理3】一覧を作り直す
    updateMarkList();

    // 【処理4】×を付けたとき、まだ解説がなければ AI に頼む（作成中・作成ずみなら、もう一度は頼まない）
    if (value === true && (row.explainState === "none" || row.explainState === "error")) {
        explainRow(row);
    }
    updateExplainArea();
}

// ★・×を付けた字幕の一覧と件数を、作り直す
function updateMarkList() {
    // 【処理1】一覧を空にする
    markList.innerHTML = "";
    let importantCount = 0;
    let unclearCount = 0;

    // 【処理2】★ か × が付いた行だけを、一覧に追加する（押すと、その字幕の場所へ移動する）
    for (let i = 0; i < rows.length; i++) {
        const row = rows[i];
        if (row.important === true || row.unclear === true) {
            // 印の記号（★・×）を作り、件数を数える
            let icons = "";
            if (row.important === true) {
                icons = icons + "★";
                importantCount = importantCount + 1;
            }
            if (row.unclear === true) {
                icons = icons + "×";
                unclearCount = unclearCount + 1;
            }
            // 原文（長いときは短くする）
            let text = row.originalLine.textContent;
            if (text.length > LIST_CHARS) {
                text = text.substring(0, LIST_CHARS) + "…";
            }
            const item = doc.createElement("button");
            item.type = "button";
            item.className = "list-group-item list-group-item-action";
            item.textContent = icons + "　" + formatTime(row.elapsedSec) + "　" + text;
            item.onclick = function () {
                row.element.scrollIntoView({ block: "center" });
            };
            markList.appendChild(item);
        }
    }

    // 【処理3】件数を表示する
    importantCountText.textContent = importantCount;
    xCountText.textContent = unclearCount;
}

// ×を付けた字幕を、AI に解説してもらう
async function explainRow(row) {
    const id = meetingId;       // 途中で次の会議が始まってもまちがえないように、今の会議IDを覚えておく
    row.explainState = "loading";
    updateExplainArea();

    // 【処理1】字幕がまだ途中なら、文が終わるまで少し待つ（途中の文だけだと、正しく解説できないため）
    const waitStart = Date.now();
    while (isStillWriting(row) === true && Date.now() - waitStart < EXPLAIN_WAIT_MS) {
        await waitMs(200);
    }

    // 【処理2】待っている間に×が消されたら、AI には頼まない（無料枠の回数をむだにしない）
    if (row.unclear === false) {
        row.explainState = "none";
        return;
    }

    try {
        // 【処理3】先に字幕を保存する（解説は、保存した字幕につなげて保存するため）
        while (saving === true) {
            await waitMs(200);
        }
        await saveSubtitles();
        // 待っている間に次の会議が始まっていたら、やめる
        if (id !== meetingId) {
            return;
        }

        // 【処理4】バックエンドに頼む（AI の返事は、ふつう2〜5秒）
        const response = await fetch("/api/explain", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                meeting_id: id,
                row_no: row.no,
                target_language: langSelect.value,
                original_text: row.originalLine.textContent.trim(),
                before_text: getBeforeText(row),
            }),
        });
        if (response.ok === false) {
            throw new Error("×の解説を作れませんでした（" + response.status + "）");
        }

        // 【処理5】答えを覚えておく
        row.explanation = await response.json();
        row.explainState = "done";
    } catch (error) {
        row.explainState = "error";
        writeLog(formatTime(row.elapsedSec) + " " + error.message);
    }
    updateExplainArea();
}

// この行に、まだ文字が増えそうか（いちばん新しい行で、原文が届いたばかりなら true）
function isStillWriting(row) {
    if (row.channel.row !== row) {
        return false;       // もう次の行が始まっている
    }
    return Date.now() - row.lastTextTime < PAUSE_MS;
}

// この行の前の字幕を、「相手：…」の形で数行つなげる（AI が意味を考えるための参考）
function getBeforeText(row) {
    let text = "";
    let start = row.no - 1 - EXPLAIN_BEFORE_ROWS;   // row.no は1から、rows は0から数える
    if (start < 0) {
        start = 0;
    }
    for (let i = start; i < row.no - 1; i++) {
        text = text + rows[i].channel.name + "：" + rows[i].originalLine.textContent.trim() + "\n";
    }
    return text;
}

// 「×の解説」の欄を作り直す（×が付いている字幕だけ。新しいものが上）
//   AI の答えは textContent で入れる（HTML として動かないようにするため）
function updateExplainArea() {
    explainArea.innerHTML = "";
    for (let i = rows.length - 1; i >= 0; i--) {
        if (rows[i].unclear === true) {
            explainArea.appendChild(createExplainCard(rows[i]));
        }
    }
    // ×が1つもないときは、使い方を表示する
    if (explainArea.children.length === 0) {
        addTextLine(explainArea, "text-muted small", EXPLAIN_GUIDE);
    }
}

// ×の解説のカードを1枚作る
function createExplainCard(row) {
    const card = doc.createElement("div");
    card.className = "bg-white border rounded p-2 mb-2";

    // 【処理1】時刻（押すと、その字幕の場所へ移動する）
    const timeButton = doc.createElement("button");
    timeButton.type = "button";
    timeButton.className = "btn btn-sm btn-link p-0";
    timeButton.textContent = formatTime(row.elapsedSec);
    timeButton.onclick = function () {
        row.element.scrollIntoView({ block: "center" });
    };
    card.appendChild(timeButton);

    // 【処理2】作成中
    if (row.explainState === "loading") {
        addTextLine(card, "text-muted small", "AI が調べています…");
    }

    // 【処理3】失敗：「もう一度」ボタンを出す
    if (row.explainState === "error") {
        addTextLine(card, "text-danger small", "AI が混んでいて、解説を作れませんでした。");
        const retryButton = doc.createElement("button");
        retryButton.type = "button";
        retryButton.className = "btn btn-sm btn-outline-secondary mt-1";
        retryButton.textContent = "もう一度";
        retryButton.onclick = function () {
            explainRow(row);
        };
        card.appendChild(retryButton);
    }

    // 【処理4】できた：言葉 → 意味 → やさしい日本語 → 発言全体の意味
    if (row.explainState === "done") {
        addTextLine(card, "fw-bold text-danger", row.explanation.expression);
        addTextLine(card, "", row.explanation.meaning);
        addTextLine(card, "small", "やさしい日本語：" + row.explanation.easy_japanese);
        addTextLine(card, "small border-top mt-1 pt-1", "この発言の意味：" + row.explanation.sentence_meaning);
    }
    return card;
}

// 文字を1行追加する（box：入れる場所、className：見た目）
function addTextLine(box, className, text) {
    const line = doc.createElement("div");
    line.className = className;
    line.textContent = text;
    box.appendChild(line);
}

// ---- 「発言サポート」：何か聞かれて困ったときに押す ----
supportButton.onclick = async function () {
    // 【処理1】字幕がまだなければ、何もしない
    if (rows.length === 0) {
        writeLog("まだ字幕がありません");
        return;
    }

    // 【処理2】「考えています」と、すぐ言える言葉を出す（二重に押されないように、ボタンを押せなくする）
    const id = meetingId;
    supportButton.disabled = true;
    highlightSupport(false);
    showInstantReplies("AI が考えています… 急ぐときは、これを言えます。", "text-muted small");

    // 【処理3】相手がまだ話している途中なら、文が終わるまで少しだけ待つ
    const waitStart = Date.now();
    const lastRow = rows[rows.length - 1];
    while (isStillWriting(lastRow) === true && Date.now() - waitStart < SUPPORT_WAIT_MS) {
        await waitMs(200);
    }

    try {
        // 【処理4】最近の会話をバックエンドに送って、答えをもらう
        const response = await fetch("/api/support", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                target_language: langSelect.value,
                my_name: myNameInput.value,
                talk_text: getRecentTalk(),
            }),
        });
        if (response.ok === false) {
            throw new Error("発言サポートを作れませんでした（" + response.status + "）");
        }
        const result = await response.json();
        // 待っている間に次の会議が始まっていたら、表示しない
        if (id === meetingId) {
            showSupport(result);
        }
    } catch (error) {
        showInstantReplies("AI が混んでいます。もう一度押してください。急ぐときは、これを言えます。", "text-danger small");
        writeLog(error.message);
    }

    // 【処理5】会議中なら、またボタンを押せるようにする
    supportButton.disabled = endButton.disabled;
};

// 最近の字幕を「相手：…」「自分：…」の形でつなげる（古い順）
function getRecentTalk() {
    let text = "";
    let start = rows.length - SUPPORT_ROWS;
    if (start < 0) {
        start = 0;
    }
    for (let i = start; i < rows.length; i++) {
        text = text + rows[i].channel.name + "：" + rows[i].originalLine.textContent.trim() + "\n";
    }
    return text;
}

// 発言サポートの欄に、お知らせと、すぐ言える言葉（INSTANT_REPLIES）を出す
function showInstantReplies(text, className) {
    supportArea.innerHTML = "";
    supportArea.classList.remove("d-none");
    addTextLine(supportArea, className, text);
    for (let i = 0; i < INSTANT_REPLIES.length; i++) {
        const reply = INSTANT_REPLIES[i];
        // 訳がない言語のときは、日本語と読み方だけ出す
        let translated = reply.translated[langSelect.value];
        if (translated === undefined) {
            translated = "";
        }
        addReply(supportArea, reply.label, "bg-secondary", { parts: reply.parts, translated: translated });
    }
}

// 発言サポートの答えを表示する
function showSupport(result) {
    supportArea.innerHTML = "";
    supportArea.classList.remove("d-none");

    // 【処理1】閉じるボタン
    addCloseButton(supportArea);

    // 【処理2】今聞かれていること（聞かれていないときは、今の話題）
    let title = "今聞かれていること";
    if (result.is_asked === false) {
        title = "今は、あなたへの質問ではないようです（今の話題）";
    }
    addTextLine(supportArea, "text-muted small", title);
    addTextLine(supportArea, "fw-bold", result.question_translated);
    addTextLine(supportArea, "text-muted small mb-2", "「" + result.question_ja + "」");

    // 【処理3】日本語の言い方を3つ（どれを言うかは、自分で選ぶ）
    addReply(supportArea, "答える", "bg-primary", result.answer);
    addReply(supportArea, "聞き返す", "bg-danger", result.ask_back);
    addReply(supportArea, "確認してから答える", "bg-secondary", result.later);
    addTextLine(supportArea, "text-muted small", "「〇〇」は、自分で言葉を入れてください。上の「言いたいこと」に書けば、日本語にできます。");
}

// ---- 「日本語にする」：言いたいこと（ベトナム語）を、会議で言える日本語にする ----
//   会議の前でも使える（言うことを、先に準備できるように）
sayForm.onsubmit = async function (event) {
    // 【処理1】ページが読み直されるのを止める（フォームの元の動き）
    event.preventDefault();
    const text = sayInput.value.trim();
    if (text === "") {
        return;
    }

    // 【処理2】「作っています」を出す（二重に押されないように、ボタンを押せなくする）
    sayButton.disabled = true;
    sayArea.innerHTML = "";
    sayArea.classList.remove("d-none");
    addTextLine(sayArea, "text-muted small", "AI が日本語にしています…");

    try {
        // 【処理3】言いたいことと最近の会話をバックエンドに送って、日本語をもらう
        const response = await fetch("/api/say", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                target_language: langSelect.value,
                talk_text: getRecentTalk(),
                say_text: text,
            }),
        });
        if (response.ok === false) {
            throw new Error("日本語にできませんでした（" + response.status + "）");
        }
        showSay(text, await response.json());
    } catch (error) {
        sayArea.innerHTML = "";
        addTextLine(sayArea, "text-danger small", "AI が混んでいます。もう一度「日本語にする」を押してください。");
        writeLog(error.message);
    }
    sayButton.disabled = false;
};

// 入力欄で Enter を押したら「日本語にする」（Shift + Enter は改行）
//   isComposing：日本語・ベトナム語の入力ソフトで文字を変換している途中なら、何もしない
sayInput.onkeydown = function (event) {
    if (event.key === "Enter" && event.shiftKey === false && event.isComposing === false) {
        event.preventDefault();
        if (sayButton.disabled === false) {
            sayForm.requestSubmit();
        }
    }
};

// 「言いたいこと」の日本語を表示する（書いた文は入力欄に残す。直して、もう一度できるように）
function showSay(text, result) {
    sayArea.innerHTML = "";
    addCloseButton(sayArea);
    addTextLine(sayArea, "text-muted small mb-2", "「" + text + "」");
    addReply(sayArea, "ていねいに言う", "bg-primary", result.polite);
    addReply(sayArea, "短く言う", "bg-success", result.short);
    addTextLine(sayArea, "text-muted small", "訳は参考です。数字・日付や「たぶん」などが合っているか、日本語のほうで確かめてください。");
}

// 閉じるボタン（×）を、欄の右上に付ける
function addCloseButton(area) {
    const closeButton = doc.createElement("button");
    closeButton.type = "button";
    closeButton.className = "btn-close float-end";
    closeButton.ariaLabel = "閉じる";
    closeButton.onclick = function () {
        area.classList.add("d-none");
    };
    area.appendChild(closeButton);
}

// 日本語の言い方を1つ表示する（ラベル → ふりがな付きの日本語 → 訳）
//   area：入れる場所、reply.parts：文を部分に分けたもの
function addReply(area, label, color, reply) {
    const box = doc.createElement("div");
    box.className = "border-top py-2";
    const badge = doc.createElement("span");
    badge.className = "badge " + color;
    badge.textContent = label;
    box.appendChild(badge);
    box.appendChild(createFuriganaLine(reply.parts));
    addTextLine(box, "small", reply.translated);
    area.appendChild(box);
}

// ふりがな付きの1行を作る（<ruby>漢字<rt>読み方</rt></ruby> の形）
function createFuriganaLine(parts) {
    const line = doc.createElement("div");
    line.className = "fw-bold fs-6 lh-lg mt-1";
    for (let i = 0; i < parts.length; i++) {
        if (parts[i].reading === "") {
            line.appendChild(doc.createTextNode(parts[i].text));
        } else {
            const ruby = doc.createElement("ruby");
            ruby.textContent = parts[i].text;
            const rt = doc.createElement("rt");
            rt.textContent = parts[i].reading;
            ruby.appendChild(rt);
            line.appendChild(ruby);
        }
    }
    return line;
}

// 名前が呼ばれたとき、発言サポートのボタンを目立たせる（value：true＝目立たせる、false＝元に戻す）
function highlightSupport(value) {
    if (value === true) {
        supportButton.classList.replace("btn-outline-primary", "btn-primary");
    } else {
        supportButton.classList.replace("btn-primary", "btn-outline-primary");
    }
}

// いちばん新しい相手の字幕に印を付ける（type："important"＝★、"unclear"＝×）
function markLatest(type) {
    // 【処理1】相手の字幕がまだなければ、何もしない
    const latest = otherChannel.row;
    if (latest === null) {
        writeLog("まだ相手の字幕がありません");
        return;
    }

    // 【処理2】印を付ける行を決める
    //         字幕が出たばかり（2秒以内）なら、聞いていたのは1つ前の字幕かもしれないので、そちらにも付ける
    const targets = [latest];
    if (Date.now() - latest.startTime < JUST_STARTED_MS && latest.prevRow !== null) {
        targets.push(latest.prevRow);
    }

    // 【処理3】印を付ける
    for (let i = 0; i < targets.length; i++) {
        if (type === "important") {
            setImportant(targets[i], true);
        } else {
            setUnclear(targets[i], true);
        }
    }
}

// ---- 「★ 今の重要」 ----
importantButton.onclick = function () {
    markLatest("important");
};

// ---- 「× 今のわからない」 ----
unknownButton.onclick = function () {
    markLatest("unclear");
};

// ==================================================
// ⑥ 名前の通知（相手の字幕に自分の名前が出たら、黄色にして音で知らせる）
// ==================================================

// 入力された自分の名前を、一覧（配列）にする（例："グエン、タイ" → ["グエン", "タイ"]）
function readMyNames() {
    myNames = [];

    // 【処理1】区切りの記号（、，）を「,」にそろえてから分ける
    let text = myNameInput.value;
    text = text.replaceAll("、", ",");
    text = text.replaceAll("，", ",");
    const pieces = text.split(",");

    // 【処理2】空白を取って、短すぎない名前だけを一覧に入れる
    for (let i = 0; i < pieces.length; i++) {
        let name = pieces[i];
        name = name.replaceAll(" ", "");
        name = name.replaceAll("　", "");
        name = name.normalize("NFC").toLowerCase();    // 大文字・小文字の違いをなくす（Hikaru → hikaru）
        if (name.length >= MIN_NAME_CHARS) {
            myNames.push(name);
        }
    }
}

// 会議の途中で名前を書き直したときも、すぐに使う
myNameInput.oninput = function () {
    readMyNames();
};

// 字幕に自分の名前が出てきたら、その行を黄色にして音で知らせる
function checkMyName(row) {
    // 【処理1】もう知らせた行や、名前が入力されていないときは、何もしない
    if (row.called === true || myNames.length === 0) {
        return;
    }

    // 【処理2】原文と訳文（空白を取って、小文字にしたもの）に、自分の名前のどれかが入っているか調べる
    //         原文は「光」のように漢字になることがあるが、訳文では「Hikaru」のようにローマ字になる
    let text = row.originalLine.textContent + "\n" + row.translatedLine.textContent;
    text = text.replaceAll(" ", "");
    text = text.replaceAll("　", "");
    text = text.normalize("NFC").toLowerCase();
    let found = false;
    for (let i = 0; i < myNames.length; i++) {
        if (text.includes(myNames[i]) === true) {
            found = true;
        }
    }
    if (found === false) {
        return;
    }

    // 【処理3】行を黄色にして、原文の前に「呼ばれた」の印を付ける
    row.called = true;
    highlightSupport(true);     // 何か聞かれるかもしれないので、発言サポートを押しやすくする
    row.element.classList.add("bg-warning-subtle");
    const badge = doc.createElement("span");
    badge.className = "badge bg-warning text-dark me-2";
    badge.textContent = "呼ばれた";
    row.originalLine.before(badge);

    // 【処理4】「ピッ」と鳴らして、ログにも書く
    playBeep();
    writeLog("自分の名前が呼ばれました（" + formatTime(row.elapsedSec) + "）");
}

// 「ピッ」と短い音を鳴らす
function playBeep() {
    // 【処理1】音を作る作業場を、最初の1回だけ作る
    if (beepContext === null) {
        beepContext = new AudioContext();
    }

    // 【処理2】決まった高さの音（オシレーター）→ 音量 → スピーカー とつなぐ
    const oscillator = beepContext.createOscillator();
    oscillator.frequency.value = BEEP_HZ;
    const volume = beepContext.createGain();
    volume.gain.value = BEEP_VOLUME;
    oscillator.connect(volume);
    volume.connect(beepContext.destination);

    // 【処理3】今から BEEP_SEC 秒だけ鳴らす
    oscillator.start();
    oscillator.stop(beepContext.currentTime + BEEP_SEC);
}

// ==================================================
// ⑦ 保存（会議を登録し、字幕・★× を30秒ごとと会議の終わりにサーバーへ送る）
// ==================================================

// 会議をサーバーに登録して、会議IDを返す（登録できなかったら null。字幕の表示はそのまま続ける）
async function createMeeting() {
    try {
        // 【処理1】送るデータを作る
        const sendData = {
            title: meetingTitleInput.value,
            target_language: langSelect.value,
            my_name: myNameInput.value,
        };

        // 【処理2】バックエンドに POST リクエストを送り、返事を待つ
        const response = await fetch("/api/meetings", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(sendData),
        });
        if (response.ok === false) {
            throw new Error("会議を登録できませんでした（" + response.status + "）");
        }

        // 【処理3】返ってきた会議IDを返す
        const result = await response.json();
        writeLog("会議を登録しました（会議ID：" + result.meeting_id + "）");
        return result.meeting_id;
    } catch (error) {
        writeLog(error.message + "。字幕は表示しますが、保存はされません");
        return null;
    }
}

// 前の保存から変わった字幕の行だけを、サーバーに送って保存する
async function saveSubtitles() {
    // 【処理1】会議が登録されていない・保存の途中なら、何もしない
    if (meetingId === null || saving === true) {
        return;
    }

    // 【処理2】変わった行（changed が true）だけを集める
    const sendRows = [];
    const sentRows = [];
    for (let i = 0; i < rows.length; i++) {
        const row = rows[i];
        if (row.changed === true) {
            // 話した人：自分＝self、相手＝other（テーブルの決まりに合わせる）
            let speaker = "other";
            if (row.channel === selfChannel) {
                speaker = "self";
            }
            sendRows.push({
                row_no: row.no,
                speaker: speaker,
                elapsed_sec: row.elapsedSec,
                original_text: row.originalLine.textContent.trim(),        // 前後の空白は取る
                translated_text: row.translatedLine.textContent.trim(),
                is_important: row.important,
                is_unclear: row.unclear,
            });
            sentRows.push(row);
            row.changed = false;        // 送っている間に文字が増えたら、また true になる
        }
    }
    if (sendRows.length === 0) {
        return;
    }

    // 【処理3】サーバーに送る
    saving = true;
    try {
        const response = await fetch("/api/meetings/" + meetingId + "/subtitles", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({ rows: sendRows }),
        });
        if (response.ok === false) {
            throw new Error("保存に失敗しました（" + response.status + "）");
        }
        const result = await response.json();
        saveStatusText.textContent = "保存：" + formatTime(Math.floor((Date.now() - meetingStartTime) / 1000))
            + "（" + result.saved + " 行）";
    } catch (error) {
        // 【処理4】送れなかった行は、次の保存でもう一度送る
        for (let i = 0; i < sentRows.length; i++) {
            sentRows[i].changed = true;
        }
        writeLog("字幕を保存できませんでした：" + error.message);
    }
    saving = false;
}

// 会議の終わり：残りの字幕を保存してから、会議を終了にする
async function finishMeeting() {
    // 【処理1】会議が登録されていなければ、何もしない
    if (meetingId === null) {
        return;
    }
    const id = meetingId;

    // 【処理2】保存の途中なら終わるまで待ってから、残りの行を保存する
    while (saving === true) {
        await waitMs(200);
    }
    await saveSubtitles();
    
    // 【処理2-2】録音を止めて、サーバーに送る
    const audioBlob = await stopRecording();
    if (audioBlob !== null) {
        await uploadAudio(id, audioBlob);
    }

    // 【処理3】会議を終了にする（終了日時を記録する）
    try {
        const response = await fetch("/api/meetings/" + id + "/end", { method: "POST" });
        if (response.ok === false) {
            throw new Error("（" + response.status + "）");
        }
        writeLog("会議を保存しました（会議ID：" + id + "）。AI がまとめを作っています（1〜2分）");

        // 【処理4】この会議のまとめ画面へのボタンを出す（押すと別のタブで開く）
        minutesLink.href = "/static/minutes.html?id=" + id;
        minutesLink.classList.remove("d-none");
    } catch (error) {
        writeLog("会議を終了にできませんでした" + error.message);
    }
}

// 前の会議の字幕を画面から消す（新しい会議を始めるとき）
function clearSubtitles() {
    subtitleArea.innerHTML = "";
    rows.length = 0;                // 行の一覧を空にする
    selfChannel.row = null;
    otherChannel.row = null;
    updateMarkList();               // ★×の一覧と件数も 0 に戻す
    updateExplainArea();            // ×の解説も空にする
    supportArea.classList.add("d-none");    // 前の会議の発言サポートをかくす
    highlightSupport(false);
    saveStatusText.textContent = "";
    minutesLink.classList.add("d-none");    // 前の会議の「まとめを見る」ボタンをかくす
}

// 決めた時間（ミリ秒）だけ待つ
function waitMs(ms) {
    return new Promise(function (resolve) {
        setTimeout(resolve, ms);
    });
}

// ==================================================
// ⑧ 録音（相手の声＋「自分」がオンの間の声を1つに混ぜて録音し、会議の終わりにサーバーへ送る）
// ==================================================

// 録音を始める（会議のタブの音から）
function startRecording(tabStream) {
    // 【処理1】録音用の作業場と、音を混ぜる出口を作る
    recordContext = new AudioContext();
    recordDestination = recordContext.createMediaStreamDestination();

    // 【処理2】相手の声（会議のタブ）を出口につなぐ
    const tabSource = recordContext.createMediaStreamSource(tabStream);
    tabSource.connect(recordDestination);

    // 【処理3】出口の音を MediaRecorder で録音する（10秒ごとにデータを受け取って、ためておく）
    recordChunks = [];
    recorder = new MediaRecorder(recordDestination.stream, {
        mimeType: RECORD_TYPE,
        audioBitsPerSecond: RECORD_BITS,
    });
    recorder.ondataavailable = function (event) {
        if (event.data.size > 0) {
            recordChunks.push(event.data);
        }
    };
    recorder.start(RECORD_SLICE_MS);

    // 【処理4】「会議を録音中」を表示する
    meetingRecBadge.classList.remove("d-none");
    writeLog("録音を始めました");
}

// 自分の声（マイク）を録音に入れる（「自分」をオンにしたとき）
function addMicToRecording(micStream) {
    if (recordContext === null) {
        return;
    }
    micRecordSource = recordContext.createMediaStreamSource(micStream);
    micRecordSource.connect(recordDestination);
}

// 自分の声（マイク）を録音から外す（「自分」をオフにしたとき）
function removeMicFromRecording() {
    if (micRecordSource === null) {
        return;
    }
    micRecordSource.disconnect();
    micRecordSource = null;
}

// 録音を止めて、録音データ（Blob）を返す（録音していなかったら null）
//   MediaRecorder は止まるまで少し時間がかかるので、Promise で「止まったら返す」ようにする
function stopRecording() {
    return new Promise(function (resolve) {
        // 【処理1】録音していなければ、null を返す
        if (recorder === null) {
            resolve(null);
            return;
        }

        // 【処理2】止まったら：ためたデータを1つのファイル（Blob）にまとめて返す
        recorder.onstop = function () {
            const blob = new Blob(recordChunks, { type: RECORD_TYPE });
            recordChunks = [];
            recordContext.close();
            recordContext = null;
            recordDestination = null;
            micRecordSource = null;
            recorder = null;
            meetingRecBadge.classList.add("d-none");
            resolve(blob);
        };

        // 【処理3】録音を止める（止まると onstop が呼ばれる）
        recorder.stop();
    });
}

// 録音データをサーバーに送る
async function uploadAudio(id, blob) {
    try {
        // 【処理1】大きさ（MB）をログに出す
        const mb = Math.round(blob.size / 1024 / 1024 * 10) / 10;
        writeLog("録音を送っています（" + mb + " MB）");

        // 【処理2】ファイルをそのまま POST で送る
        const response = await fetch("/api/meetings/" + id + "/audio", {
            method: "POST",
            headers: {"Content-Type": "audio/webm"},
            body: blob,
        });
        if (response.ok === false) {
            throw new Error("（" + response.status + "）");
        }

        // 【処理3】保存された場所をログに出す
        const result = await response.json();
        writeLog("録音を保存しました（" + result.audio_path + "）");
    } catch (error) {
        writeLog("録音を保存できませんでした" + error.message);
    }
}

// ==================================================
// 画面を開いたとき：「×の解説」の欄に、使い方を表示しておく
// ==================================================
updateExplainArea();
