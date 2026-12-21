# ZEYIN Novel ｜ 作品ごとの設定を守って書く

A local scene compiler and manuscript reviewer for ZEYIN. It checks evidence, character knowledge, inventory and continuity before drafting. The default commands work offline. Only `search --public` sends terms to RustXNG. No model account is needed. See the [design and evaluation plan](NOVEL-DESIGN.md) and [sample scene](omega_agent_tools/novel/starter.json).

## まず1場面を試す

リポジトリのルートで Python 3.10 以上を使う。原稿や採用前の資料は公開リポジトリの外に置く。

```bash
python -m pip install ./omega/framework
mkdir ../my-story
cd ../my-story
zeyin novel init scene.json
zeyin novel plan scene.json
zeyin /novel --scene scene.json --format prompt > prompt.txt
```

付属の『潮待ちの灯』では、港編の第8章と空編の第2章までを参照する。救難用に青い灯を使えるのは採用分岐だけ。翠には積み荷の中身が分からず、艇の所有者が明かされるのは空編の第3章。出力にはその2つの秘密も、ファンの推測も入らない。分岐を `origin` に変えると灯の設定は原作に戻る。行動案に残る青い灯との意味上の矛盾は人が読み直す。

- `zeyin novel`、`zeyin-novel`、`zeyin /novel-engine` は同じ入口。通常の `zeyin /novel "依頼文"` は従来の生成経路。
- `plan` の既定は監査用JSON。採用した根拠、保留した件数、競合したキー、残資源、実際に入ったIDを確認する。作者用の監査結果とモデルに渡す本文用入力を分ける。
- `--format prompt` はZEYIN 7で圧縮した執筆入力。既定上限は8,000 UTF-8バイト。必須の資料が収まらないと停止する。任意の資料は省略IDを記録する。文字数、トークン数、料金は別に測る。
- `--format z7` は圧縮前のタスク。既存の `zeyin harness pack` で再編集できる。`--format studio` はGoogle AI Studioへ貼るシステム指示とユーザー入力を分ける。送信は行わない。
- `--model wonder|muse|claude|gpt` は既存ハーネスの指示文の切り替え。推論の接続先は変わらない。

## 作品を入れ替える

サンプルの設定はすべて作品専用の値に差し替える。JSONのIDには半角英数字と `_ . -` を使い、表示名には日本語を使える。時系列の単位は各作品で統一する。

| 項目 | 設定方法 |
|---|---|
| `series / branch / episode / confirmed` | 作品名、世界線ID、今回の連載話数、採用済み最終話。過去回への差し込みは可。1話より先への飛び越しを止める。 |
| `scope` | 原作ごとの時点上限。版違いも別IDで管理する。 |
| `cast / pov` | IDごとに表示名、口調、目的、行動の限界を記録。呼称は話者から相手への片方向。別名や内心にはその場面で執筆に使える情報だけを置く。 |
| `sources` | ID、種別、原資料の系統 `origin`、確認位置 `locator`。転載・翻訳・ミラーは同じ系統で記録。URLの自動検証はしない。 |
| `facts` | 各行にID、作品、キー、値、出典ID群、レイヤー、開始時点、知っている人物ID群。終了時点 `until` はその時点を含む。永続なら省略。 |
| `known / seal` | 全員が知る場合は `["*"]`、誰も知らない場合は `[]`。未採用時に伏せる固有語を `seal` に列挙。別表記や言い換えは個別に確認する。 |
| `required` | 例は `["harbor/signal"]`。出典不足、競合、視点外などで必要なキーが解決できないときは執筆入力を作らない。 |
| `stock / beats` | 非負整数の資源と演出順。各行に行動者と行動、必要に応じて前提ID・必要知識・消費・獲得を置く。消費が先。資源の上限や位置関係は別途確認する。 |
| `goal / stop / style / balance` | 場面の目的、終点、文体、配分。配分は `balanced`、`dialogue`、`narrative`。どれも分量とは独立。 |
| `length / avoid / marker` | 先頭末尾の空白を除く本文の文字数範囲。全体の禁止語は `avoid`、本文中に順番どおり現れる必要のある語は各行の `marker`。人物別の `avoid` は警告だけ。 |

### どの資料を採るか

1. 原作 `canon` は作品別時点、確定済みの `save` と採用IF `if` は連載の時点で絞る。SAVEとIFには分岐IDと `approved` の根拠を要求する。人物が知る時期に差がある場合は有効期間を区切る。
2. 原作は既定で `official` を1系統以上含む独立2系統・2位置以上。一次資料しか存在しない作品で `strict: false` を明示した場合は公式またはアーカイブ1件でも使える。ファン情報単独では確定しない。
3. 同一作品・同一キーでは指定分岐の採用IF、確定SAVE、原作の順。原作内では公式を含む主張を優先。同順位の異説は保留。重なる期間に異なる値が正しい場合は期間を修正する。
4. その後で視点人物と行動者の知識を照合する。上位の事実が秘密でも旧設定に戻さない。未確定事項は観察や疑問として残す。

## 調査と推敲

```bash
zeyin novel search "公開作品 公式 設定" "公開作品 公式 対談"
zeyin novel search "公開作品 公式 設定" --public
zeyin novel ingest world-info.json --sandbox
zeyin novel lookup local.db "話者" "相手"
zeyin novel inspect scene.json draft.txt --speakers speakers.json
zeyin novel blind draft-a.txt draft-b.txt --out reading
```

検索は[既存のRustXNG設定](SEARCH.md)を再利用する。明示した語だけが検索対象。作品の非公開資料や個人名を検索語に混ぜない。候補の採否は原資料で判断する。

`ingest` は Character Card V2 JSON、SillyTavern World Info JSON、Webnovel Writerの進捗JSONを読む。ファンデータは候補扱いで、コード、拡張、システム指示を起動しない。本文フィールドに残る指示風の文章にも注意。Linuxの `--sandbox` はbubblewrapとシステムPythonが必要。利用できないときは停止する。入力は2 MiBまで。SQLiteの呼称は時点未確認の候補に限定する。

`speakers.json` は外側の引用符の順に並べた人物IDの配列。1つなら `["sui"]`。括弧付きの用語や引用を台詞として数えることがあるため手で確認する。点検結果の終了コードは0が機械的な必須条件を通過、1が本文の違反、2が入力または環境の不備。反復・単調な文末・話者の違和感は推敲候補。自動置換しない。匿名比較では `reading/review` だけを評価者に見せ、採点後に `reading/key.json` と照合する。本文内に残る作者名の除去は別途行う。

## v46と併用する

```bash
zeyin novel bind "$ENGINE"
zeyin novel init bound.json --engine "$ENGINE"
# Fill in the blank fields privately, then obtain a fresh production session.
"$ENGINE_PYTHON" "$ENGINE/scripts/novel_pipeline.py" bootstrap > session.json
zeyin novel plan bound.json --engine "$ENGINE" --session session.json --format request --location 港 > request.json
"$ENGINE_PYTHON" "$ENGINE/scripts/novel_pipeline.py" prepare request.json > prepared.json
"$ENGINE_PYTHON" "$ENGINE/scripts/novel_pipeline.py" draft-context request.json > context.json
```

`ENGINE` は検証済みのエンジン複製、`ENGINE_PYTHON` は制作環境のPython。マニフェストと全資料のハッシュ、SAVEの続き番号を照合する。基準となるマニフェストの真正性は元エンジンのbootstrapが確認する。分岐や時点は作者が明示する。連載は従来のroute、資料照合、原稿検査、意味レビュー、releaseと採用判断を維持する。変換出力は1場面の試作専用。未接続のサンプルはgeneric、接続済みはreplicaで、後者には同じSAVEのbootstrapが必須。特殊装備・開示・目撃者などの作品専用宣言は元の場面カードで補う。SAVEの進行や正式昇格は行わない。

## 連携を配布する

```bash
zeyin novel bundle ./novel-hosts
zeyin novel routes
zeyin novel adapt /path/to/verified-entries ./private-references
```

| 出力 | 用途 |
|---|---|
| `plugin` | Claude CodeとCodex向けマニフェスト共存。ローカルプラグインを読み込む場合に使う。 |
| `claude/.claude/skills`、`codex/.agents/skills`、`gemini/.gemini/skills` | 対象プロジェクトの対応ディレクトリに配置する独自Skill。 |
| `hermes/skills`、`openclaw/skills` | 利用するHermesプロファイルまたはOpenClawワークスペースに配置する。 |
| `studio-system.txt` | AI Studioのシステム指示。場面入力は別途生成する。 |

`routes` で上流のリポジトリ、固定コミット、相対パス、Git blob IDを確認できる。`adapt` は `入力ルート/所有者/リポジトリ/相対パス` に用意した6件を照合して、短い入口、原文、由来、手元のライセンス文書を私用の新規ディレクトリに保存する。実行スクリプトや外部サービスの資格情報は引き継がない。出力の再配布条件は各上流で確認する。

削除は追加したSkillと専用ランタイムを外す。既存の本番コード、SAVE、原稿、正本は変更対象に含めない。Gitで差し戻す場合は統合コミットをrevertし、他の変更が消えないことを確認する。
