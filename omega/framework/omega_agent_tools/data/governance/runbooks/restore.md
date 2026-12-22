# 機械の復元

## 見分け方
機械が壊れた、または新しい機械へ移る。`zeyin env verify` が必須の不足を出す、`zeyin doctor` が行き先の無い起動子や止まった常駐を出す。

## 最初の1手
1. 新しい機械に `install.sh` で ZEYIN を入れる（版を固定し、SHA256SUMS で照合する）。
2. `zeyin stop --all` で、受付を閉じたまま始める。
3. Restic の写しを**別のフォルダ**へ戻す：`zeyin backup restore --to <新しいフォルダ> --execute`。`backup.yaml` がまだ無い機械では `--repo` と `--password-file` を付ける。戻した台帳は整合と監査の鎖を確かめてから使う。
4. `ZEYIN_HOME=<新しいフォルダ> zeyin env rebuild` で各段の予行を見る。合ったら `--execute`。台帳→目録→計画→入れる→照合→常駐→点検 の順に流し、最初に落ちた段で止まる。
5. 古い承認・予約・搭乗証は使わない（席は適合試験から）。合ったら `ZEYIN_HOME` をそのフォルダに向ける。

## 戻し方
復元先は別のフォルダなので、捨てれば元のまま。`env rebuild` が入れる途中で止まったら、出た番号で `zeyin env rollback <番号> --execute`。

## 残す記録
使った写しの番号と時刻、失われた期間、`env rebuild` の表（どの段で止まったか）、台帳の `machine.changed`。
