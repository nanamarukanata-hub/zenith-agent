# 枠切れ

## 見分け方
分類が `QUOTA_EXHAUSTED`（終了コード 12）。

## 最初の1手
1. 再送しない。`zeyin run show RUN` で、どの段まで終わったかを見る。
2. 別の系統の席に余裕があれば `zeyin run swap`、無ければ枠が戻るのを待つ。
3. 戻ったら `zeyin run resume RUN --execute`。終わった段はやり直さない。

## 戻し方
`zeyin run resume` は、終わった段の結果をそのまま使う。戻す物は無い。

## 残す記録
席、枠の単位、戻る見込みの時刻（分からなければ「未確認」）。
