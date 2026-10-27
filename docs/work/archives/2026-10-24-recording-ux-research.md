# ロック中の録音方式の再調査（2026-10-24）

状態: **2026-10-24の調査記録**。現行入力は[Just Press Record](../../operations/iphone.md)。以下の候補・価格・未確認事項は調査時点の記録。

## 判断

現在のShortcuts内「オーディオを録音→保存」は、このiPhoneでロック中の録音・保存に失敗している。Shortcuts全般が全iOSで必ず停止するという公式根拠までは得られていないが、この構成を日常運用の完成形とは扱わない。録音を専用アプリに任せ、Mac側で自動取り込みする方式へ変更する。

## 最も仕様の根拠が明確：Just Press Record

- [開発元FAQ](https://openplanet.zendesk.com/hc/en-gb/articles/115004471193-Does-recording-continue-when-the-app-is-in-the-background)：録音開始後の端末ロックに対応。他の音声・動画アプリや通話で中断する場合がある。
- [操作方法](https://openplanet.zendesk.com/hc/en-gb/articles/48116180645521-One-tap-recording-integrations)：ロック画面コントロール、Start/Stop RecordingのShortcutsアクション。開始時は端末のロック解除が必要と明記。Face IDと併用する。
- [同期](https://openplanet.zendesk.com/hc/en-gb/articles/115004471393-How-are-recordings-synced-between-devices)：保存先にiCloud Driveを選ぶと自動同期。
- [日本App Store](https://apps.apple.com/jp/app/just-press-record/id1033342465)：調査時1,100円。[料金FAQ](https://openplanet.zendesk.com/hc/en-gb/articles/115004469613-Will-I-be-charged-additional-or-ongoing-fees-to-use-Just-Press-Record)：現在の製品に購読・アプリ内課金なし。将来のメジャー版は別料金の可能性。
- [プライバシー](https://www.openplanetsoftware.com/privacy.html)：内蔵音声認識は条件によってAppleサーバー処理となりうるため利用しない。[認識権限FAQ](https://openplanet.zendesk.com/hc/en-gb/articles/115004500454-Transcription-is-disabled-How-do-I-turn-it-on)から、Speech Recognitionの許可を与えず録音専用で使う方針。録音が許可なしで正常動作することも実機試験する。

想定UX：開始コントロール＋Face ID→ロックしたまま録音→停止。以後の共有操作なし。保存先はアプリのiCloudフォルダを直接取り込む設計とし、既存minutes-inboxへ毎回共有させない。

未実装の接続部分：アプリ出力には現行のready.jsonがないため、読み取り専用の入力アダプタが必要。同期・録音完了の判定、安定期間、コンテナ検証、ローカルへのコピー前後の一致、ハッシュによる冪等性、初回既存録音の除外を設計する。録音中や同期途中の取り込みを単なる短いmtime待ちだけで安全と断定しない。既存のWhisper/Codex/Notionは再利用。

購入・設定・実機録音は未実施。仕様上の対応を、このiPhoneでのE2E成功と混同しない。追加費用なので本人の承認前に購入しない。

## 無料候補：純正ボイスメモのMac同期を取り込む

[Apple手順](https://support.apple.com/en-bh/guide/iphone/iph4d2a39a3b/ios)はバックグラウンド利用と同一Apple AccountのMacへのiCloud同期を説明している。Filesのminutes-inboxへは自動保存されないため、Mac側の別取り込み経路が必要。

このMacで以下を読み取り専用で調査した。

- ~/Library/Group Containers/group.com.apple.VoiceMemos.shared/Recordings は存在し、一覧取得可能。
- m4a 363件、SQLite DBあり。会話のタイトル・本文・音声は調査のために読み出していない。
- CloudRecordings.dbにはZCLOUDRECORDINGのZDATE/ZDURATION/ZPATH/ZUNIQUEID/ZFLAGS等が存在。ただし各フラグの意味・同期完了の保証は未解明。
- Minutesのaudio-devices.mdに記載のcom~apple~Voicememos/Recordingsという旧パスはこのMacにはない。phone-voice-memo-pipeline.mdの手動共有方式は、今回の2操作要件を満たさない。

無料経路は検証候補として実在する。ただし非公開のアプリ内部形式への依存、Macアプリを閉じていても同期が進むか、録音完了の判定、ロック中の全長、iPhone側の内蔵文字起こしの扱いを実機で確認する必要がある。既存363件を勝手にCodexやNotionへ送らない。取り込みを有効化するなら初回の既存IDを除外し、新規テストから開始する。
