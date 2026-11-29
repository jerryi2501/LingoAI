/*
    ファイル名: audio-converter.js
    作成日:     2026/10/26
    作成者:     nguyen dinh thai
    内容:       マイクの音を、Gemini が受け取れる形（16bit PCM）に変換する「音声処理係」
                ※ ページとは別の場所（音声専用の処理）で動く
*/

// ▼▼ 設定値 ▼▼ -----------------------------------------
const CHUNK_SIZE = 1600;     // 100ミリ秒分のサンプル数（16000Hz × 0.1秒）
const MAX_PLUS = 32767;      // 16bit整数のいちばん大きい数
const MAX_MINUS = 32768;     // 16bit整数のいちばん小さい数（マイナス側）
// ▲▲ 設定値 ▲▲ -----------------------------------------

class AudioConverter extends AudioWorkletProcessor {

    // 最初に1回だけ呼ばれる（準備）
    constructor() {
        super();
        // 音をためておく箱
        this.buffer = [];
    }

    // ブラウザが自動で何度も呼び出す（1回に128サンプルずつ音が届く）
    process(inputs) {
        // 【処理1】マイクの音を取り出す
        const micSound = inputs[0][0];

        // 音がまだ届いていなければ何もしない
        if (micSound === undefined) {
            return true;
        }

        // 【処理2】届いた音を箱にためる
        for (let i = 0; i < micSound.length; i++) {
            this.buffer.push(micSound[i]);
        }

        // 【処理3】100ミリ秒分たまったら、変換してページに送る
        if (this.buffer.length >= CHUNK_SIZE) {
            // 箱から100ミリ秒分を取り出す
            const chunk = this.buffer.splice(0, CHUNK_SIZE);
            // 変換結果を入れる配列（16bit整数）
            const pcm = new Int16Array(CHUNK_SIZE);
            // 音量計算用の合計
            let total = 0;

            for (let i = 0; i < CHUNK_SIZE; i++) {
                let value = chunk[i];

                // -1.0〜1.0 の範囲からはみ出さないようにする
                if (value > 1) {
                    value = 1;
                }
                if (value < -1) {
                    value = -1;
                }

                // 小数（-1.0〜1.0）を 16bit整数（-32768〜32767）に変換する
                if (value < 0) {
                    pcm[i] = value * MAX_MINUS;
                } else {
                    pcm[i] = value * MAX_PLUS;
                }

                // 音量計算のために、2乗して足していく
                total = total + value * value;
            }

            // 【処理4】音量（0〜1）を計算する
            const volume = Math.sqrt(total / CHUNK_SIZE);

            // 【処理5】ページ（meeting.js）に送る
            this.port.postMessage({ pcm: pcm.buffer, volume: volume });
        }

        // true を返すと、次の音も処理し続ける
        return true;
    }
}

// この処理係に "audio-converter" という名前をつけて登録する（meeting.js はこの名前で呼び出す）
registerProcessor("audio-converter", AudioConverter);