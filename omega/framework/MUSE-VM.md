# ZENITH 0.14 ｜ Muse Wonder VM 導入設計

本書は Linux x86-64、Python 3.12、一般ユーザー、永続ディスクを仮定した構成案。VMの実スペック・書き込み権限・永続性は導入時に確認する。ブリッジの認証情報、タスク本文、実ユーザーのデータはリポジトリに置かない。

## 配置と接続

```mermaid
flowchart TD
  A[Muse Wonder] --> B[VM の実行担当]
  B --> C[許可済み依頼と作品IDを照合]
  C --> D[recall search]
  D --> E[(作品別 SQLite)]
  D --> F[E5 CPU 推論]
  D --> G[ZENITH 7 入力]
  C --> H[明示された公開検索だけ RustXNG]
  H --> I[公開情報専用の入力]
  G --> J[承認範囲で作成・検査]
  I --> J
  J --> K[VM 内の成果物と再開記録]
  L[Promptfoo 固定テスト] --> M[更新可否の判定]
```

| 区画 | 配置候補 | アクセスと寿命 |
|---|---|---|
| 実行環境 | ~/opt/zenith/releases/REV | リリースごとの仮想環境。運用中は読取専用 |
| モデル | ~/opt/zenith/models/e5/REV | 検証済みONNXと辞書だけ。全作品で共有可 |
| 正本 | ~/zenith-data/PROJECT/source | 版管理した分割済みJSON。取込担当だけ書込可 |
| 索引 | ~/zenith-data/PROJECT/recall.sqlite3 | 索引更新は単一担当。検索は mode=ro |
| 作業 | ~/zenith-data/PROJECT/jobs/JOB_ID | task.json、入力、成果、確認記録、再開点。依頼ごとに分離 |
| 評価 | ~/opt/zenith/evals | 合成資料のみ。実データのパスを渡さない |
| バックアップ | VMとは別の暗号化された永続領域 | 世代管理。復元検査後に旧世代を整理 |

PROJECT と JOB_ID は信頼できる台帳から選び、受信した文字列をそのままパスやシェルに展開しない。作品IDは検索条件であり認可機構ではない。利用者ごとにOS権限と保存領域を分離する。仮の初期値は 2 vCPU、4 GiB RAM、空き8 GiB、同時推論1件。メモリが少ない場合は辞書検索のみで開始する。CPU適合性は下の試験で判定する。

## 初回セットアップ

永続領域にあるリポジトリのルートから実行。既存の Muse 環境への上書きを避ける。導入時だけ依存物を取得する。モデル不要なら [recall] を外し、以下の --e5 とモデル取得を省く。

```bash
set -eu
umask 077
REV=$(git rev-parse HEAD)
V="$HOME/opt/zenith/releases/$REV"
python3 -m venv "$V"
. "$V/bin/activate"
python -m pip install './omega/framework[recall]'
zenith --version
M=614241f622f53c4eeff9890bdc4f31cfecc418b3
E="$HOME/opt/zenith/models/e5/$M"
mkdir -p "$E"
for name in model_qint8_avx512_vnni.onnx tokenizer.json; do
  curl -fSL "https://huggingface.co/intfloat/multilingual-e5-small/resolve/$M/onnx/$name" -o "$E/$name"
done
(cd "$E" && sha256sum -c - <<'SUMS'
dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88  model_qint8_avx512_vnni.onnx
0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39  tokenizer.json
SUMS
)
```

## 受入試験と日常操作

```bash
D="$HOME/zenith-data/demo"
mkdir -p "$D/jobs"
J=$(mktemp -d "$D/jobs/run.XXXXXXXX")
zenith recall index omega/framework/evals/passages.json --project demo --db "$D/recall.sqlite3" --e5 "$E"
zenith recall search "封筒の差出人" --project demo --through 3 --kind canon --plugin fiction --db "$D/recall.sqlite3" --e5 "$E" --z7-out "$J/task.json"
zenith z7 pack "$J/task.json" --bytes --budget 6000 --out "$J/input.txt"
zenith z7 checkpoint "$J/task.json" --out "$J/checkpoint.json"
```

第3話で許可される資料は C1 のみ。第5話の司書、別設定の時計職人を出してはならない。再取込時の unchanged は8件。標準出力には抜粋が含まれるので共有ログへ転送しない。Wonderに渡すのは依頼者が共有を許可した入力だけ。検索語は初期の goal にも使われるので、執筆指示・字数・終了地点があれば pack の前に task.json を編集する。

- JSON は [例](evals/passages.json) と同形式。1ファイル最大1000件、本文1件1600文字まで。E5は512トークンまでをベクトル化するため長文は段落単位に分ける。episode はその情報が使える最初の話数。過去の状態を残すには異なる ref を使う。
- 同じ project と ref は更新。入力にない旧行は削除されない。撤回・削除・モデル交換は新規DBに正本を全件取り込んで切り替える。異なるモデルやベクトル未作成行が対象に含まれる場合、意味検索は停止する。
- --through は必須。既定は canon、save、reference。IF を使うときだけ --kind if を追加指定し、必要な他種別も列記する。SAVE の優先関係や人物知識の自動推定はしない。制約は must に明記する。
- 語句検索は日本語の文字・2文字組、英数字を正規化。E5 はCPUで8件ずつ平均プーリングし、正規化した384次元ベクトルを保存。sqlite-vec が対象範囲内のコサイン距離を計算し、語句順位と相互順位和で統合する。範囲内の総当たりなので、大規模化前にレイテンシを測る。意味検索は無関係な候補も返し得る。
- Web調査は [別経路](SEARCH.md)。ローカル資料から自動で検索語を作成しない。検索エラー時も外部サービスに転送しない。

## Muse 側の担当と復旧

常駐ブリッジは既存の認証済み経路を利用する想定。新規の受信ポートは不要。ブリッジ連携部分は運用設計で、CLIに自動ディスパッチ機能はない。外部キューの永続性には依存しない。実行担当が承認済みID、入力ハッシュ、進捗、成果物ハッシュをVM内の台帳に保存し、受信済み → 処理中 → 検査済み → 返却済みの順で更新する。同一ID・同一入力は既存の成果物を再利用し、内容が違えば停止。再接続だけで送信や公開を繰り返さない。

1. 変更前に書込み担当を停止。SQLite の backup API で別ファイルへ複製し、PRAGMA integrity_check が ok であることを確認。正本、進捗、成果とともに暗号化した別領域に退避。アクセストークンと一時ログは含めない。
2. 新環境で合成テスト、DBの復元、時点フィルターを確認してから実行先を切り替える。永続ストレージがない場合は実データを置かない。
3. 障害時は旧環境と対応するDB・モデルを選び直す。zenith z7 restore checkpoint.json --out recovered.json で入力を復元する。外部操作やファイル変更は復元されない。ブリッジ再認証が必要な場合は管理者が別途実施する。

## 評価と更新判定

Python 仮想環境を有効にし、Node.js 24 の検証環境で実行。合成の8資料・6問を使う。評価用モデルはプロセス内で読み込む。初回の npm 実行にはネット接続が必要。

```bash
cd omega/framework/evals
export PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_DISABLE_UPDATE=1
export PROMPTFOO_PYTHON="$(command -v python)"
npx --yes promptfoo@0.128.0 eval -c promptfooconfig.yaml --no-cache --no-write --max-concurrency 1
ZENITH_EVAL_E5="$E" npx --yes promptfoo@0.128.0 eval -c promptfooconfig.yaml --no-cache --no-write --max-concurrency 1
```

6問の先頭IDがすべて正解、時点超過とIFの混入ゼロを受入条件とする。実務投入前にプロジェクト別の非公開問題でも確認する。自己評価だけでモデルや設定を自動昇格しない。

[sqlite-vec](https://alexgarcia.xyz/sqlite-vec/python.html) · [E5](https://huggingface.co/intfloat/multilingual-e5-small) · [Promptfoo](https://www.promptfoo.dev/docs/providers/python/)
