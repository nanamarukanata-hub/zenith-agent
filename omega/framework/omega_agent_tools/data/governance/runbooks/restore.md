# 機械の復元

## 見分け方
機械が壊れた、または新しい機械へ移る。

## 最初の1手
1. 新しい機械に ZEYIN を入れ、`zeyin env plan` → `zeyin env apply` で道具をそろえる。
2. `zeyin stop --all` で、受付を閉じたまま始める。
3. Restic の写しを**別のフォルダ**へ復元し、`ledger.db` を `zeyin audit verify` に通す。
4. 合ったら `ZEYIN_HOME` に置く。古い承認・予約・搭乗証は使わない（席は適合試験から）。
5. `zeyin selfcheck` と `zeyin env verify`。

## 戻し方
復元先は別のフォルダなので、捨てれば元のまま。

## 残す記録
使った写しの番号と時刻、失われた期間、照合の結果。
