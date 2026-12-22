# 止まらない

## 見分け方
`zeyin stop --now RUN` が 70 を返す、または `[停止未確認]` と出る。`zeyin status` の動作中が減らない。

## 最初の1手
1. `zeyin stop --all` で、新しい仕事の受付を閉じる。
2. `zeyin status --json` の `children` を見る。0 なら子は残っていない。
3. 0 でなければ `ls -d /sys/fs/cgroup/zeyin-*` で残った組を見つけ、`cat <組>/cgroup.procs` の番号が、その run の物かを確かめてから `echo 1 > <組>/cgroup.kill`。
4. 組の外のプロセスは止めない。

## 戻し方
`zeyin control reopen`（本人だけ）。先に `zeyin status` で結果不明の反映が無いことを確かめる。

## 残す記録
run の番号、残った数、止めた時刻、使った命令。`zeyin audit show --run RUN`。
