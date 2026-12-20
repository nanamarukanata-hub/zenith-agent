# ZENITH 7 v1.1 ｜ 2026-12-20

## ZENITH Agent 0.12.0 から使用

リポジトリのルートで以下を実行。出力先は既存ファイルと重複させない。

    python -m pip install "./omega/framework[harness]"
    zenith harness init --out my-task.json
    zenith harness pack my-task.json --model wonder --budget 1800 --out prompt.txt

init の後、サンプルの内容を自分の依頼に書き換える。下記の python z7.py は zenith harness または zenith z7 に読み替え可能。省略ID一覧と重複対応は標準エラー上のJSONに残す。プロンプトには省略件数と先頭ID、固定または依頼文中で明示された別名だけを載せる。全資料のIDが重要な場合は pin を指定。標準出力やログを他サービスに渡す前に確認する。テストは omega/framework で python -m unittest discover -s tests -p test_harness.py を実行。

## まず使う
Wonder の新しい会話に ZENITH-Wonder.md を添付し「添付の運用規則を適用。今回の依頼は……」と送る。添付非対応なら中身を貼る。汎用 Muse は Muse.md、Claude は CLAUDE.md、GPT は GPT.md のいずれか一つを使う。既存のプロジェクト指示は上書きせず両立する規則のみ統合。端末が使える場合は下の軽量版を選び、同じ指示書を重ねない。

Wonder向けの狙いは、長い作業で状態を取り戻すこと、個人情報が別サービスに混ざるのを防ぐこと、実行後に対象を読み戻すこと。モデルの内部設定を変更するものではない。実モデルへの接続、永続登録、他アプリへの送信は行っていない。

## 軽量版（Python 3.10以上、展開先で実行）

    python -m pip install tiktoken==0.14.0
    python bench.py
    python z7.py pack task.json --model wonder --budget 1800 --out prompt.txt

初回の辞書取得にはネット接続が必要。完全オフラインでは --bytes --budget 6000 を付けてUTF-8バイトで制限。prompt.txt の内容だけを対象モデルに渡す。ZENITH Agent 0.11 の場合、zenith api --file prompt.txt で送信前確認。実行は設定済みの接続先に --execute、課金の可能性がある場合は --allow-billable が必要。--model wonder は文章の最適化設定で、接続先の変更はしない。提供先の規約・機密範囲を確認してから使う。

task.json は創作例。自分の作業ごとに複製して goal（依頼）、must（必須制約）、accept（合格条件の配列）、state（確定済みの短い記録）を置換する。critical を true にすると精査を指定。model は wonder / muse / claude / gpt。plugin は fiction / research / code / audio / design / general。plugins の JSON は steps と tools で追加できる。信頼できる内容だけ配置。

sources は id・text の配列。原典の時点、重要な例外、判断に必要な証拠には pin を true で指定。任意資料は priority の大きい順。ツール出力は段落ごとに異なるIDに分割し、原本はローカルに保管。同一本文はID対応表に置換するため、別出典による独立検証とみなさない。omitted のIDが必要なら元データの該当項目を固定し再生成。予算を超える必須データは無断で切らない。新しいセッションでは state の確認済み部分だけ更新する。

## 検査と復元
生成結果を answer.txt として保存。以下は毎回新しい出力先を使う。

    python z7.py checkpoint task.json --out before.json
    python z7.py review task.json --artifact answer.txt --budget 4096 --out review.txt
    python z7.py record task.json --artifact answer.txt --out checks.json
    python z7.py verify task.json --artifact answer.txt --record checks.json --out receipt.json
    python z7.py restore before.json --out restored.json

review.txt は独立した検査用の会話に渡す。入力資料と成果物を含むので機密の外部送信は禁止。record の後、検査者が checks.json の各 evidence に根拠位置を書き、通った条件だけ pass を true にしてから verify を行う。必要なら task.json に required / forbidden 文字列配列を設定して機械判定。本文と課題のハッシュ、条件の順序、根拠の有無を照合。署名や内容の真偽判定は行わない。修正後は再発行。復元対象は入力と状態のみで、編集した外部ファイルは別途バージョン管理する。

## 7層の境界
①簡潔・通常・精査の配分 ②固定条件と状態スナップショット ③用途別手順 ④要求と許可リストの積集合 ⑤独立検査用入力 ⑥新規ファイル限定書き込み・ネットワーク操作やシェル実行をハーネスに持たせない ⑦条件記録の照合と復元。外部エージェントが持つ権限はホスト側で制限する。tool名は能力の申告でMCP接続や強制フックではない。検査役の自動起動はない。DeepSeekの設計を参考にした独自実装で、dshの直接互換プラグインではない。

## 測定
python bench.py で再現。BENCH.txt の順序はシナリオ、比較元、軽量版、削減率、省いた資料数。o200k_base で入力本文のみ計測。比較元は同じモデルの全6手順と全資料を含む合成例。single は短い例、repeat は同一ログ8件、long はさらに旧資料25件を追加して上限1100を適用。long は資料省略を含み、品質同等の保証はない。実サービスの請求、キャッシュ命中、回答品質、モデル間の優劣は測定していない。

## 参照
- https://x.com/lucky_note_lab/status/2105774013868114249 （記事ID 2102928283444871168。投稿者独自の7層。本文は公開ミラーから確認）
- https://github.com/deepseek-ai/deepseek-harness （プラグイン構成）
- https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/README.md （長い結果の整理）
- https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/subagent/subagent-fork-in-process/README.md （検査の分離に着想）
- https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents （進捗・検査）
- https://developers.openai.com/api/docs/guides/prompt-caching/ （固定部分を先に配置）
- https://about.fb.com/ja/news/2026/10/introducing-muse-wonder-models/ （Wonderの用途）
