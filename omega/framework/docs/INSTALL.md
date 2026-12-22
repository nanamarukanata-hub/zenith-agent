# 入れ方

Linux（x86_64）、Python 3.10 以上、Git 2.30 以上。停止を最後まで確かめるには、cgroup v2 に書ける権限が要る（無くても動くが、停止は「未確認」と出る）。

1. リリースのページから、配布物（`.whl`）と `SHA256SUMS` を同じフォルダに取る。
2. `sha256sum -c SHA256SUMS` が OK になることを確かめる。違っていたら、入れない。
3. 専用の仮想環境を作り、確かめたファイルを入れる。
4. 起動子を `~/.local/bin` に置き、`zeyin selfcheck` が通ることを見る。

## 作業環境ごと作る

```sh
zeyin env plan                                   # 差を見る。何も変えない
zeyin env apply --execute --expect-plan <番号>    # 足りない物だけを、ハッシュを確かめて入れる
zeyin env verify
```

道具は `~/.zeyin-agent/tools/<名前>/<版>/` に入り、`~/.local/bin` の起動子だけが替わる。`zeyin env rollback <記録> --execute` で、替える前に戻る。
自分の機械だけの道具は `~/.zeyin-agent/environment.yaml` に足す。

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
zeyin seat probe codex --execute      # 使い捨てのフォルダで1回だけ試し、搭乗証を出す
zeyin seat probe claude --execute --write
```

版・実行ファイル・モデル・人格のどれかが変わると、搭乗証は無効になる。取り直すまで、その席は使われない。

## 外す

`~/.local/bin/zeyin` と、作った仮想環境を消す。記録は `~/.zeyin-agent` にだけある。
