"""Offline cross-genre contract checks. Run from a checkout of omega/framework."""
import copy
import json
from pathlib import Path
from time import perf_counter

from omega_agent_tools.novel import binding, review, scene
from omega_agent_tools.harness.z7 import build

CASES = [
    ("mystery", "月曜の靴", "捜査官", "鑑識係", "踵の泥", "手袋", "右足", "真犯人", "dialogue"),
    ("science-fiction", "遠日点", "航法士", "機関長", "予備電源", "端子", "再起動", "救難信号", "balanced"),
    ("history", "関の帳面", "飛脚", "番人", "往来手形", "木戸", "書付", "密使", "narrative"),
    ("comedy", "最後の一皿", "料理長", "見習い", "試食券", "皿", "ひと口", "隠し味", "dialogue"),
    ("fantasy", "霜の契約", "冬の使者", "渡し守", "火種", "小舟", "点火", "氷の宮殿", "balanced"),
]


def case(row):
    genre, title, one, two, item, first, last, secret, balance = row
    return dict(schema=1, series=title, branch="main", episode=2, confirmed=1, scope={genre: 3},
                pov="a", goal=f"{one}が{item}を使う。", stop=last, balance=balance, style="三人称",
                cast={"a": dict(name=one, voice="敬体", aim="手続きを終える", boundary="強行できない"),
                      "b": dict(name=two, voice="常体", aim="次に備える", boundary="秘密は話さない")},
                sources={"t": dict(kind="official", origin="book", locator="vol.1"),
                         "r": dict(kind="archive", origin="guide", locator="p.3")},
                facts=[dict(id="now", work=genre, key="item", value=item, layer="canon",
                            refs=["t", "r"], known=["a"], **{"from": 3}),
                       dict(id="later", work=genre, key="reveal", value=secret, layer="canon",
                            refs=["t", "r"], known=["*"], seal=[secret], **{"from": 4})],
                stock={"use": 1}, required=[genre+"/item"], avoid=[], length=[1, 300],
                beats=[dict(id="begin", actor="b", action=first, marker=first),
                       dict(id="end", actor="a", action=last, marker=last, after=["begin"],
                            requires=[genre+"/item"], spend={"use": 1})])


def matrix():
    results = {}
    for row in CASES:
        doc = case(row)
        task, _, _ = scene.prepare(doc)
        prompt, meta = build(task, budget=6000, count=lambda s: len(s.encode()))
        valid = row[5] + "。" + row[6] + "。"
        tests = {"time": row[7] not in prompt and not review.inspect(doc, valid)["errors"]}
        for name in ("knowledge", "cost", "save"):
            other = copy.deepcopy(doc)
            if name == "knowledge":
                other["beats"][1]["actor"] = "b"
            if name == "cost":
                other["stock"]["use"] = 0
            if name == "save":
                other["episode"] += 1
            try:
                scene.prepare(other)
            except ValueError as exc:
                tests[name] = {"knowledge":"actor lacks", "cost":"insufficient stock", "save":"SAVE gap"}[name] in str(exc)
            else:
                tests[name] = False
        tests["draft"] = "sealed_literal" in review.inspect(doc, valid + row[7])["errors"]
        results[row[0]] = dict(tests=tests, bytes=meta["size"])
    return results


if __name__ == "__main__":
    start = perf_counter()
    report = matrix()
    print(json.dumps(dict(genres=report, seconds=round(perf_counter()-start, 4)), indent=2))
    raise SystemExit(0 if all(all(r["tests"].values()) for r in report.values()) else 1)
