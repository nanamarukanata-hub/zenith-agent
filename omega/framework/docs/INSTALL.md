# 入れ方

Linux（x86_64）、Python 3.10 以上、Git 2.30 以上。停止を最後まで確かめるには、cgroup v2 に書ける権限が要る（無くても動くが、停止は「未確認」と出る）。

`sh install.sh` が次の1〜3をまとめて行う（版は固定。`ZEYIN_VERSION` で替える。PATH・シェルの設定・sudo には触れない）。

1. リリースのページから、配布物（`.whl`）と `SHA256SUMS` を同じフォルダに取る。
2. `sha256sum -c SHA256SUMS` が OK になることを確かめる。違っていたら、入れない。
3. 専用の仮想環境（既定は `~/.local/share/zeyin/venv`）を作り、確かめたファイルを入れる。
4. 起動子を `~/.local/bin` に置き、`zeyin selfcheck` が通ることを見る。

## 作業環境ごと作る

```sh
zeyin env plan                                   # 差を見る。何も変えない
zeyin env apply --execute --expect-plan <番号>    # 足りない物だけを、ハッシュを確かめて入れる
zeyin env verify
```

道具は `~/.zeyin-agent/tools/<名前>/<版>/` に入り、`~/.local/bin` の起動子だけが替わる。`zeyin env rollback <記録> --execute` で、替える前に戻る。
自分の機械だけの道具は `~/.zeyin-agent/environment.yaml` に足す。

### いまの機械を写し取る

```sh
zeyin env capture                    # 目録に無い道具を、入れ方・版・ハッシュ付きの行にして見せる。何も変えない
zeyin env capture --keep --execute   # ~/.zeyin-agent/environment.yaml に足し、配布元の無い実行ファイルを保管庫へ写す
```

入れ方は道筋から見分ける。npm の包み（pnpm の shim を含む）と uv tool は、包みの記録から版を読み、何も動かさない。
それ以外の実行ファイルは `present`（ハッシュで固定）になり、`--keep` を付けると `local`（`~/.zeyin-agent/store` に写した物から戻す）になる。
席の定義（`~/.zeyin-agent/seats`）が `~/.local/bin` の外の実体を使っていれば、その場所を `at` に書く。
行き先の無い起動子は「壊れた起動子」として出し、終了コード 1 を返す。

| 入れ方 | 何から入れるか | 照合 |
|---|---|---|
| `archive` / `binary` | GitHub の配布物 | 配布物と実行ファイルの SHA-256 |
| `npm` | npm の版を固定 | 版（`check: meta` なら package.json から） |
| `uv` | PyPI の版を固定し、`uv tool` で版のフォルダへ | 版（dist-info から） |
| `local` | `~/.zeyin-agent/store/sha256/<ハッシュ>` | 実行ファイルの SHA-256 |
| `present` | 入れない（イメージや手で用意する物） | 版か SHA-256 |

### 退避から作り直す

```sh
zeyin backup                                        # ~/.zeyin-agent を Restic へ退避し、台帳を取り出して確かめる
zeyin backup restore --to ~/zeyin-restored --execute # 新しいフォルダへ戻す。既存のフォルダには書かない
ZEYIN_HOME=~/zeyin-restored zeyin env rebuild       # 予行。台帳→目録→計画→入れる→照合→常駐→点検 の各段で何をするかを見る
ZEYIN_HOME=~/zeyin-restored zeyin env rebuild --execute
```

まっさらな機械では、`install.sh` で `zeyin` を入れてから、置き場と合言葉のファイルを引数で渡す（`backup.yaml` はまだ無いので）。

```sh
zeyin backup restore --to ~/.zeyin-agent.restored --repo <Restic の置き場> --password-file <合言葉のファイル> --execute
ZEYIN_HOME=~/.zeyin-agent.restored zeyin env rebuild --execute
```

退避には `environment.yaml` と保管庫が入るので、配布元の無い実行ファイルも戻せる。戻す元の場所は退避の記録から読むので、ユーザー名の違う機械でも戻せる。

`env rebuild` は最初に落ちた段で止まる。台帳の整合か監査の鎖が壊れていれば、その上には作り直さない。必須の道具が入れられない（保管庫に無い・配布元に届かない）なら、入れる前に止まる。入れる途中で落ちたら、記録の番号と戻す命令（`zeyin env rollback <番号> --execute`）を出す。終了コードは 0（作り直した・予行で問題なし）、1（段が落ちた）、70（入れる途中で落ちた）。

### 常駐

```sh
zeyin env service             # 予約の常駐（pueued）の状態。死んでいれば、片付ける物を見せる
zeyin env service --execute   # 古い番号ファイルとソケットを片付けて起こし直す。待ちの仕事が残っていれば起こさない
```

機械が再起動すると、pueued も止まる。起動のたびに起こすには、systemd の単位を1つ置く（root で動く機械なら sudo は要らない）。

```sh
zeyin env service --boot             # 予行。書く単位（zeyin-scheduler.service）の中身を見る
zeyin env service --boot --execute   # /etc/systemd/system に書いて有効にする。前の単位は記録に残す
zeyin env service --boot --remove --execute
```

単位は `ZEYIN_PRINCIPAL=scheduler` で `zeyin env service --execute` を呼ぶ。予約（scheduler）に許すのは常駐を起こすこと（`machine.service`、R-045）だけで、道具を入れる・戻す（`machine.install`）は許さない。別の起動時の仕組みがあるなら、そこから `zeyin env service --execute` を1行呼んでもよい。

`env apply`・`env rollback`・`env capture --execute`・`env service --execute`・`env rebuild --execute`・`backup restore --execute`・`dist rollback` は、作業環境を変える操作（`machine.install`）。
出どころの分からない依頼（端末でも `ZEYIN_PRINCIPAL` でもない）は断り（R-043）、本人と搭乗者だけが動かせる（R-044）。どれも台帳に `machine.changed` を残す。

`dist deliver --execute` は配布先を書き換えるので、本人の承認が要る（R-022）。予行が出す番号に対して、本人が `zeyin approve --action dist.deliver --scope <配布先> --sha256 <番号> --proof …` で許す。承認は1回で消える。

## 見張り（zeyin watch）

```sh
zeyin watch          # 台帳の鎖・結果の分からない変更・常駐・作業環境・配布先・席の期限・空きを点検して残す（何も変えない）
zeyin watch --last   # 最後の結果とその古さ。zeyin status にも出る
```

失敗があると終了 1。結果は `state/watch.json`、履歴は `state/watch.jsonl`（最後の 500 行）。`zeyin env service --boot --execute` は、起動時の常駐の単位と一緒に、見張りを起動の10分後から1時間ごとに回す時計（`zeyin-watch.timer`）を書いて動かす。3時間より古い結果は「古い」と出る（時計が止まっている）。

### 再起動で /etc を忘れる機械

根が overlay で、書いた層がメモリ上（`/run` など）にある機械では、`/etc/systemd/system` に書いた単位が再起動で消える。`zeyin env service --boot` はそれを見分けて［注意］を出し、起動時に必ず動く仕組みから呼ぶ1行を示す：

```sh
HOME=/home/you ZEYIN_HOME=/home/you/.zeyin-agent ZEYIN_PRINCIPAL=scheduler /path/to/venv/bin/zeyin env service --execute --plain
```

この命令は pueued を起こし、消えた単位を `state/env/boot.json` の記録どおりに書き戻す（`machine.service`、R-045）。戻すのは、記録の中身から計り直した番号が台帳に残る最後の書き込みと合うときだけ。記録を書き換えた単位は戻さず、失敗として出す。単位が消えたことは `zeyin watch` でも失敗として出る。

常駐の単位が書いてある機械では、`zeyin env service --execute` は pueued を直に起こさず `systemctl restart zeyin-scheduler.service` を通す。端末や AI の道具から直に起こした常駐は、呼んだ側の後始末で一緒に消えることがあるため。単位を書いた機械で pueued が居なければ、`zeyin watch` は失敗として出す。

## 受入試験（zeyin acceptance）

受入の番号（A-01、F-02 など）ごとに、どの試験で確かめるかを目録（JSON）に書き、まっさらな複製で流す。流した回は、落ちた回も含めて `ZEYIN_HOME/state/acceptance/` に全部残し、台帳の鎖にも番号を書く。記録を消すと `zeyin acceptance history` が失敗として出す。

```sh
zeyin acceptance --fresh https://github.com/nanamarukanata-hub/zeyin-agent --ref main   # 目録は ZEYIN_HOME/acceptance.json
zeyin acceptance --source ./omega/framework --only A-01,F-14
zeyin acceptance history     # 番号ごとに、何回流して何回合格したか。日数
```

目録の形は `{"items": [{"id": "A-11", "tests": ["test_suit_engine.失敗.test_F05_..."], "needs": ["F-01"], "live": "…", "manual": "…", "across_days": true}]}`。

- 番号を名前に含む試験（F-02 なら `test_F02_...`）は、書かなくても拾う。
- `needs` は、ほかの番号が全部合格であること。
- `manual` は機械では確かめない番号で、理由だけを出し、合格にしない。
- `live` は、仕組みの試験は流すが実物の確認が残る番号で、「一部」にする。
- `across_days` は、別の日の最後の回と番号ごとの結果を比べる。違えば不合格、比べられない番号があれば「一部」。
- `probe` は、席の実物の確認の番号（`"probe": "B-05"`）。`config.yaml` の `seats` に割り当てた席の全部が、いま効いている搭乗証でその試験に合格していれば合格。搭乗証が無い席、前の版の probe で出た搭乗証の席は名前を出して「一部」、実席で落ちていれば不合格。搭乗証は `zeyin seat probe 席 --execute`（書く席は `--write` も）で出し直す。

合格した回だけを選ばないこと、緑になるまで流し直さないことは、記録が全部残ることで確かめられる。

## 認定まで（zeyin acceptance certify）

目録の番号に `"evidence"` を書くと、手作業や実物の分をこの機械の記録から判定する。

| evidence | 何を読むか | 記録を作る命令 |
|---|---|---|
| `restore` | 復元訓練の記録 | `zeyin backup drill --execute` |
| `severity` | 本人が確定した全基準の重大度と、照合の致命的見逃し0 | 本人が `zeyin standards confirm …`・`calibrate … --execute` |
| `calibration` | 本人が合否を付けた20件の盲検2回の照合 | `zeyin standards judge --samples 標本 --out 1.json --execute` を2回、本人が `zeyin standards calibrate --samples 標本 --file 本人.json --rounds 1.json 2.json --execute` |
| `families` | 同じ読む依頼に合格した系統（3系統） | `zeyin seat probe 席 --execute` |
| `assets` | 初見の席が目録から資産を引けたか（B-18） | `zeyin seat probe 席 --execute --assets` |
| `real-stages` | 実席の段の UNKNOWN と、全段を通した run | `zeyin run … --execute` |

復元訓練の置き場は `backup.yaml` に書く。

```yaml
drill:
  paths: [~/work/old-env]          # 照合する置き場
  excludes: ~/work/excludes.txt    # 退避で除いた物の一覧（1行1パス）
```

別の日の再現（A-13）のために、`config.yaml` に `acceptance: {fresh: リポジトリ, ref: タグ}` を書いて `zeyin env service --boot --execute` を打つと、毎日 0:30 UTC にまっさらな複製で受入を流す単位が入る。

`zeyin acceptance certify` は、最新の全番号の回と台帳だけから 1.0 に足りない物を出す。承認は代行しない。

## ほかの AI から乗る（MCP）

MCP が使える AI（Claude Code・Codex・OpenCode など）は、`zeyin mcp` を通して ZEYIN に乗れる。

```sh
zeyin mcp config --host claude     # Claude Code へ登録する命令を出す（codex・opencode・json も）
```

道具は、決まった形の zeyin 命令に写すだけ（状態・run の一覧と中身・team の予行と実行・止める・検証の計算し直し・doctor・selfcheck・env plan/verify・配布先の状態・手順書・記憶を引く・監査の鎖）。
子の命令は必ず `bridge` として動くので、採用・承認・公開・規則の変更・道具を入れることはできない。本人だけの操作は道具に無い。team の実行には予行が返した番号が要り、実行は裏で走る（`zeyin_runs` で追い、`zeyin_stop` で止める）。

席の中（`ZEYIN_STAGE` がある所）から呼ばれた入口は、どの道具も断る。利用者全体の設定に登録すると、ZEYIN が動かす席にも見えるため。仕事の中から別の仕事を起こしたり止めたりはさせない。

## この機械だけの設定

`~/.zeyin-agent`（`ZEYIN_HOME`）に置く。どれも公開しない。配布物の見本より、こちらが勝つ。

| ファイル | 中身 |
|---|---|
| `protected.yaml` | 触らせない稼働系。`{protected: [{id, name, match: {paths: [...], patterns: [...]}}]}`。1件も無い間は、使い捨てのリポジトリ（`--disposable`）でしか実行しない。守る物が無ければ `match: {paths: []}` の1件を書く |
| `config.yaml` | 役ごとの席。`{seats: {planner: opencode, implementer: claude, reviewer: codex, …}}`。作り手と見る役は、系統の違う席にする |
| `seats/<席>.yaml` | 席の定義の上書き。実行ファイルの場所・版・ハッシュ・認証の期限が、配布物の見本と違う時に書く |
| `brain.yaml` | 記憶の口。領域（coding・writing）ごとに置き場を分ける |
| `legacy.yaml` | `zeyin muse`・`zeyin novel` が渡す、旧い実体の場所 |
| `launchers.yaml` | `zeyin launchers` が切り替える起動子と、その行き先 |
| `backup.yaml` | `zeyin backup` の置き場（Restic）と合言葉のファイル |
| `catalog.yaml`・`targets.yaml` | 資産の目録と配布先 |
| `private-words.txt` | `zeyin push-check` が止める語（名前・非公開の案件名など）。1行に1つ |

## 席に乗せる

席（AI の CLI）には、それぞれの公式の手順でログインする。ZEYIN は認証の値を読まない・保存しない。

```sh
zeyin seat probe codex                # 版と旗だけを見る。席は呼ばない
zeyin seat probe codex --execute      # 合成の依頼で複数回呼び出す。利用枠を消費する
zeyin seat probe claude --execute --write
```

版・実行ファイル・モデル・人格のどれかが変わると、搭乗証は無効になる。取り直すまで、その席は使われない。

## 0.30 の起動子

切替と復元はそれぞれ本人が別端末で署名する。事前に本人の署名検証用の設定を済ませる。実行中の仕事を終え、退避し、全体停止で受付を閉じる。停止未確認の子がある間は切り替えられない。

1. `zeyin launchers plan --json` で変更先とハッシュを確認する。
2. 切替は `zeyin launchers switch --execute --expect-plan DIGEST`、復元は `zeyin launchers restore ID --execute`。どちらも最初は終了値11で署名用のファイルが出る。
3. 別端末で対象を確認して署名する。同じ命令に `--paper FILE --signature SIG` を追加する。対象が変わった場合は予行からやり直す。
4. 切替結果を確認する。受付の再開には別の承認が必要になる。

## 0.30 の搭乗証

旧版の仮搭乗証は段取りの根拠に使えない。実席の再試験は提供元に合成課題を送り、利用枠を消費する。先に `zeyin seat probe NAME` で実体と版を確認する。実席を使うときは `--execute` と必要な役割の旗を一度に渡す。再発行は前の証を置き換える。

- 通常の読取試験で B-10 を確認する。合成資料を領域・作品・枝・時点で絞り、一致した1件の識別語を読む。実際の保管庫には接続しない。
- 実装席は `--write` で B-07 を確認する。段取り席は `--plan` で B-13 を確認する。操作を含む標本を文字列で作り、実行器の判断を照合する。自然文は未信頼の資料として扱う。
- 調査の sources と synthesis は `--research` で B-17 を確認する。これは受入 S-13 の出典・反証・未確認を調べる追加試験。引用の意味の判断は人が行う。
- 範囲を指定した検索で範囲を検証できない検索先は unavailable に残す。範囲を外すと検索対象が広がる。

## 0.29 へ更新する場合

実行中の仕事を終え、旧版の wheel と状態の退避を保管する。新しい版では既存の採用履歴を読み取れる。以前の未完了の仕事は計画や返答の固定記録がないため、新しく予行する。旧版に戻すときは、その版の退避と組み合わせる。

`zeyin verify RUN` の合格は G0〜G2 の再計算の結果。続いて `zeyin review RUN` で成果物の場所・ハッシュと条文を開く。本人が対話で `run show RUN` → `/review` と入力し、各条文に答える。確定後の修正は新しい候補で行う。採用は `zeyin accept RUN`、却下は `zeyin reject RUN`。停止中でも却下できる。却下しても作成済みの Git の枝は残る。

### 基準と校正

`zeyin standards list --json` の result にある version と levels を JSON ファイルの最上位に写し、全条文の重大度を確認する。値は fatal、must_fix、optional、pre_existing のいずれか。本人が `zeyin standards confirm --file levels.json --execute` で確定する。本人審査で参照する重大度であり、自動検査の禁止事項は緩めない。審査後に基準が変わった候補は再提出する。

`zeyin standards calibrate --file truth.json --rounds first.json second.json` は、採点済みの表を照合する。各ファイルは標本本文の SHA-256（小文字の16進数64桁）をキーにした JSON オブジェクト。本人の表は pass 10件と reject・fatal 合計10件（fatal 必須）。2回の採点表は同じ20件を pass・reject で記録する。本人の表を審査役に渡さず、各回を独立に採点する。両回とも致命的な見逃し0、誤り1件以内、判定のぶれ0が合格。結果は助言に限る。

## 外す

`~/.local/bin/zeyin` と、作った仮想環境を消す。記録は `~/.zeyin-agent` にだけある。
