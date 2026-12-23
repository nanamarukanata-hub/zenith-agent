# 搭乗者の入口

どの AI でも、最初にこの1枚を読む。規律の本文は `omega_agent_tools/data/harness/PILOT.md`。

## ここで守ること
- `omega_agent_tools/data/` の `contracts/`・`governance/`・`catalog/`・`seats/` は、合否を決める場所。頼まれていない限り変えない。変えたら `docs/DECISIONS.md` に理由を書く。
- テスト・検査器・基準を弱めて通さない。
- push・公開・起動子の切替・設定の変更は、本人の指示がある時だけ。
- 秘密の値を、ファイル・ログ・画面に出さない。

## 資産を引く
- 目録が正本。手元の機械は `ZEYIN_HOME/catalog.yaml`、このリポジトリの見本は `omega_agent_tools/data/catalog/catalog.yaml`。
- 資産は `id` で引く。`destination` が置き場、`verdict` が扱い。`exclude` の資産は読まず、`protect` の資産は触らない。
- 目録に無い物は「無い」と言う。似た名前から推測しない。

## 確かめ方
```sh
python3 -m unittest discover -s tests          # 全部（席も通信も使わない）
python3 -m omega_agent_tools.ui.cli selfcheck
```

## 地図
| 場所 | 中身 |
|---|---|
| `engine/` | 10工程・台帳・停止・隔離・ゲート |
| `cockpit/` | 席・搭乗証・パケット・RP |
| `govern/` | 方針・承認・監査・伏せ字・保護対象 |
| `brain/` | 記憶の入口（領域は必ず指定） |
| `supply/` | 環境の構築・版・配布・公開前の検査・退避 |
| `ui/` | 命令・行の対話・全画面 |
| それ以外の直下のファイル | 0.17 までの部品。`zeyin legacy` から使う |

子プロセスを起こしてよい場所は `supply/selfcheck.py` の `SPAWN_OK` だけ。増やす時は理由を書く。
