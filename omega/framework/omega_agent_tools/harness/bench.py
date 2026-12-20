from z7 import ROOT, load, tokenizer, build

count = tokenizer()
for mode in ["single", "repeat", "long"]:
    t = load(ROOT / "task.json")
    if mode != "single":
        for i in range(8):
            t["sources"].append(
                dict(
                    id="log" + str(i),
                    text="前回の確認記録。" + t["sources"][0]["text"] * 3,
                )
            )
    if mode == "long":
        for i in range(25):
            t["sources"].append(
                dict(
                    id="old" + str(i),
                    text=f"第{i}話の旧資料。" + ("この時点では駅の改修は未定。" * 10),
                )
            )
    s, m = build(t, budget=1100, count=count)
    raw, b = build(t, full=True, count=count)
    for x in t["must"] + t["accept"] + [t["sources"][0]["text"], t["goal"]]:
        assert x in s
    print(
        mode,
        b["size"],
        m["size"],
        round(100 * (1 - m["size"] / b["size"]), 1),
        "% omitted",
        len(m["omitted"]),
    )
