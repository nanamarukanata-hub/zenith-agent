# RustXNG と日本語の再ランキング

## 導入

ZENITH のリポジトリ直下で `python -m pip install ./omega/framework`。別途 [RustXNG 1.0.1](https://github.com/RustXNG/RustXNG/releases/tag/v1.0.1) の対象OS用ファイルを取得し、配布元のSHA-256と照合する。Windowsなら実行ファイルを rustxng.exe として保存し、同じフォルダのPowerShellで起動する。

```powershell
.\rustxng.exe --bind 127.0.0.1 --port 29483 --profile standard
```

別端末で次を試す。検索単体にはLLM・Tavilyキーとも不要。--execute を省くと計画のみ表示する。

```powershell
zenith /search "ボーカルの歯擦音" --track "ディエッサー 使い方" --execute --z7-out voice.json
zenith z7 pack voice.json --bytes --budget 6000 --out voice.txt
zenith search "Rust async" --engines github,crates.io --language en --execute
zenith /deepresearch "音声処理の研究動向" --backend rustxng --share-sources --execute
```

- --z7-out は新規ファイル限定。ローカルの機密資料や検索履歴はリポジトリに追加しない。
- /deepresearch は設定した生成モデルに質問と抜粋を送る。3件の調査語作成、統合、検査にモデルを使用。契約に応じ --allow-billable が必要。search 単体では --share-sources は使わない。
- research の既定は従来どおり Tavily。明示的な --backend rustxng は検索を有効化する。環境変数 ZENITH_SEARCH_BACKEND=rustxng は検索が有効な場合だけ適用。接続先を変える場合は ZENITH_RUSTXNG_URL=http://127.0.0.1:29483 のように設定。失敗時の別サービスへの自動転送なし。
- --search-mode hybrid / local_first / external_only / local_only を選択可能。standard は外部へ検索語を送る。閉じた資料だけを検索する場合は事前に[索引を作成](https://github.com/RustXNG/RustXNG/blob/v1.0.1/docs/LOCAL-INDEX.md)し、サーバーは clean、検索単体は --search-mode local_only を使う。このモードは生成モデルへの送信を制限しない。ログ・GET検索語の扱いにも注意。採用する結果URLは公開HTTPS形式に限定。
- --extract は RustXNG の include_raw_content=1 で各検索の上位5件を対象にする。取得できなければスニペットと表示。外部ページへのアクセスが増える。local_only では不可。本文全体の検証や正しさを保証しない。

## 日本語モデルは任意

```powershell
python -m pip install "./omega/framework[rerank]"
python -c "from huggingface_hub import snapshot_download; snapshot_download('hotchpotch/japanese-reranker-small-v2', revision='e8091d132c23b372e059505edbb9255f346100d3', allow_patterns=['*.json','tokenizer.model','model.safetensors'], local_dir='C:/ZenithModels/ja')"
zenith search "歌のサ行の刺さりを抑えるには" --reranker C:/ZenithModels/ja --execute
```

[モデルカード](https://huggingface.co/hotchpotch/japanese-reranker-small-v2)を確認して導入。モデルはリポジトリ外に保存。推論時はローカル読込に限定し、リモートコードは実行しない。重み約281 MBに加えてPyTorch等が必要。動作確認はPython 3.12、CPU版Torch 2.9.1、Transformers 4.57.6。通常の検索は追加パッケージ不要。

## 接続と選定理由

1. zenith.py が引数と送信許可を確認。rustxng.py が同じ検索語をまとめ、最大5語を同時3件までで /search に渡す。サーバー側がさらに複数エンジンに問い合わせる。APIは [v1.0.1 OpenAPI](https://github.com/RustXNG/RustXNG/blob/v1.0.1/docs/openapi.yaml) を参照。別プロセスで利用し、上流のソースや重みは同梱しない。
2. 通常は1語12件まで。追跡パラメータとフラグメントを除いてURLを統合し、各検索の順位 r から 1/(60+r) の和を計算。本文先頭64000文字から日本語2文字組と英数字の一致が多い最大480文字を採用。完全一致の抜粋は一度だけ残す。
3. 任意で rerank_ja.py が上位24件を4件ずつ処理。検索順位＋意味順位×2 の小さい順に採用。同点では意味順位を優先。係数は初期値で、精度の最適値は未確定。ホスト別に2件まで、既定8件。research.py が根拠IDと引用チェックを担当。IDの存在と記述の正しさは別に評価する。

## 次に導入する順序（未実装）

1. [promptfoo](https://github.com/promptfoo/promptfoo) を omega/framework/evals/ に分離。公開可能な音楽・創作・開発の固定問題を各20件作り、正答URLのRecall@5、MRR、根拠が支える主張の割合、p95待ち時間、入力トークン数を測る。検索結果を凍結し、意味順位の重み0・1・2を比較する。外部モデルを呼ぶ評価は手動に限定。
2. [sqlite-vec](https://github.com/asg017/sqlite-vec) と [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) をローカル専用の retrieval/local.py に置く。SQLite全文検索と意味検索を統合し、外部検索と別の出典IDを付ける。作品ID・SAVE時点・公開範囲で事前に絞り込む。ローカル資料の語句をWeb検索へ自動送信しない。
3. [Defuddle](https://github.com/kepano/defuddle) を extraction/ に隔離。RustXNGで本文が欠落した場合のみ、取得済みで利用許可のあるHTMLを処理。元URLと段落位置を保存し、同じテキストを二重に渡さない。自動巡回の追加は評価後に判断。

戻す場合は --reranker を外し、research に --backend tavily を明示して環境変数を解除する。完全に戻すには 1fe10c9490c6cfc0a0e3c4e437167474bcc3ca12 を再インストール。
