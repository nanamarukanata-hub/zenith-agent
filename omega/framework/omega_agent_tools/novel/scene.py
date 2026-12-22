"""Resolve time, knowledge and costs before text enters the writing context."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import re
import unicodedata


def require(ok, message):
    if not ok:
        raise ValueError(message)


def label(text):
    require(isinstance(text, str) and text.strip() and "\x00" not in text, "blank or invalid label")
    return text


def ident(key):
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,48}", label(key)), "invalid ID")
    return key


def number(x):
    require(type(x) is int and x >= 0, "expected nonnegative integer")
    return x


def fields(obj, required, optional=""):
    require(isinstance(obj, dict), "expected object")
    missing = set(required.split()) - obj.keys()
    other = obj.keys() - set((required + " " + optional).split())
    require(not missing and not other, f"missing {sorted(missing)}, unknown {sorted(other)}")


def names(items):
    require(isinstance(items, list), "expected list")
    return [label(v) for v in items]


def fingerprint(doc):
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def norm(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


BALANCE = {
    "balanced": "場面の目的に合わせて会話・心理・情景・行動の比重を変える。",
    "dialogue": "交渉や駆け引きを台詞で進め、視点人物の作業と判断を合間に置く。",
    "narrative": "地の文で知覚と選択をつなぎ、決断を変える発言は直接聞かせる。",
}
LEVEL = {"fan": 0, "archive": 1, "official": 2, "approved": 3}


def people(doc):
    cast = doc["cast"]
    require(isinstance(cast, dict) and doc["pov"] in cast and len(cast) <= 200, "unknown POV or invalid cast")
    brief = {}
    for who, p in cast.items():
        ident(who)
        fields(p, "name voice aim boundary", "address avoid")
        brief[who] = {k: label(p[k]) for k in ("name", "voice", "aim", "boundary")}
        address = p.get("address", {})
        require(isinstance(address, dict) and address.keys() <= cast.keys(), "unknown addressee")
        brief[who]["address"] = {k: label(v) for k, v in address.items()}
        names(p.get("avoid", []))
    return brief


def resolve(doc):
    """Resolve authority before POV filtering to prevent fallback to an obsolete truth."""
    sources, scope, cast = doc["sources"], doc["scope"], doc["cast"]
    require(isinstance(scope, dict) and scope and isinstance(sources, dict), "missing work scope or sources")
    for work, limit in scope.items():
        ident(work)
        number(limit)
    for key, source in sources.items():
        ident(key)
        fields(source, "kind origin locator")
        require(source["kind"] in LEVEL, "unknown evidence kind")
        label(source["origin"])
        label(source["locator"])
    groups, ids, excluded = defaultdict(list), set(), Counter()
    seals, admitted, selected, conflicts = {}, set(), {}, []
    require(isinstance(doc["facts"], list), "expected facts list")
    for row in doc["facts"]:
        fields(row, "id work key from layer value refs known", "until branch seal")
        rid = ident(row["id"])
        require(rid not in ids, "duplicate fact ID")
        ids.add(rid)
        label(row["value"])
        seals[rid] = names(row.get("seal", []))
        work = ident(row["work"])
        slot = work + "/" + ident(row["key"])
        start = number(row["from"])
        end = number(row["until"]) if "until" in row else None
        require(end is None or start <= end, "inverted validity interval")
        layer = row["layer"]
        require(layer in ("canon", "save", "if"), "unknown layer")
        require((layer == "canon") == ("branch" not in row), "branch required only on save/if")
        if layer != "canon":
            ident(row["branch"])
        who = set(names(row["known"]))
        require(who == {"*"} or who <= cast.keys(), "unknown witness")
        refs = names(row["refs"])
        require(refs and set(refs) <= sources.keys(), "missing source")
        if work not in scope or row.get("branch", doc["branch"]) != doc["branch"]:
            excluded["other_scope"] += 1
            continue
        clock = scope[work] if layer == "canon" else doc["episode"]
        if clock < start or (end is not None and clock > end):
            excluded["out_of_time"] += 1
            continue
        if layer == "save":
            require(start <= doc["confirmed"], "unaccepted SAVE row")
        valid = [r for r in refs if sources[r]["kind"] in ("archive", "official")]
        if layer == "canon":
            if not valid or (doc.get("strict", True) and (
                len({norm(sources[r]["origin"]) for r in valid}) < 2 or
                len({norm(sources[r]["locator"]) for r in valid}) < 2 or
                not any(sources[r]["kind"] == "official" for r in valid)
            )):
                excluded["insufficient"] += 1
                continue
        else:
            valid = [r for r in refs if sources[r]["kind"] == "approved"]
            require(valid, "SAVE and IF require approved evidence")
        rank = ({"canon": 0, "save": 1, "if": 2}[layer],
                max(LEVEL[sources[r]["kind"]] for r in valid))
        groups[slot].append((rank, row, valid))
    for slot, group in sorted(groups.items()):
        top = max(g[0] for g in group)
        best = [g for g in group if g[0] == top]
        excluded["overridden"] += len(group) - len(best)
        if len({g[1]["value"] for g in best}) != 1:
            conflicts.append(slot)
            excluded["conflict"] += len(best)
            continue
        # A duplicate with narrower visibility must never broaden access.
        viewers = set(cast)
        for _, row, _ in best:
            if "*" not in row["known"]:
                viewers.intersection_update(row["known"])
        if doc["pov"] not in viewers:
            excluded["unknown_to_pov"] += len(best)
            continue
        admitted.update(g[1]["id"] for g in best)
        row = best[0][1]
        selected[slot] = dict(id=row["id"], value=row["value"], layer=row["layer"],
                              known=sorted(viewers), refs=sorted({r for _, _, rs in best for r in rs}))
    hidden = {s for rid, terms in seals.items() if rid not in admitted for s in terms}
    return selected, sorted(hidden), conflicts, dict(+excluded)


def simulate(doc, selected):
    require(isinstance(doc["stock"], dict), "expected stock object")
    stock = {ident(k): number(v) for k, v in doc["stock"].items()}
    done, actions, pins = set(), [], set(names(doc["required"]))
    require(isinstance(doc["beats"], list) and doc["beats"], "empty plan")
    for beat in doc["beats"]:
        fields(beat, "id actor action", "after requires spend gain marker")
        key = ident(beat["id"])
        require(key not in done and beat["actor"] in doc["cast"], "duplicate beat or unknown actor")
        require(set(names(beat.get("after", []))) <= done, "missing or later prerequisite at " + key)
        needs = names(beat.get("requires", []))
        for slot in needs:
            require(slot in selected and beat["actor"] in selected[slot]["known"],
                    "actor lacks verified knowledge at " + key)
        pins.update(needs)
        for op, sign in (("spend", -1), ("gain", 1)):
            values = beat.get(op, {})
            require(isinstance(values, dict) and values.keys() <= stock.keys(), "undeclared resource")
            for resource, amount in values.items():
                stock[resource] += sign * number(amount)
                require(stock[resource] >= 0, "insufficient stock at " + key)
        if "marker" in beat:
            label(beat["marker"])
        label(beat["action"])
        done.add(key)
        actions.append({k: v for k, v in beat.items() if k != "marker"})
    require(pins <= selected.keys(), "unresolved required facts: " + ", ".join(sorted(pins - selected.keys())))
    return actions, stock, pins


def without(doc, removed):
    """Ensemble causality (S-10): drop one decision (a beat) and report every later beat that loses its basis.

    Judged only from the plan's links -- prerequisites (after) and resources (spend/gain) -- never from how often a
    name or a move appears in the prose. A beat that loses its basis is dropped too, so the loss propagates."""
    require(isinstance(doc.get("beats"), list) and doc["beats"], "empty plan")
    require(isinstance(doc.get("stock"), dict), "expected stock object")
    ids = [ident(b["id"]) for b in doc["beats"]]
    require(removed in ids, "unknown beat: " + str(removed))
    stock = {ident(k): number(v) for k, v in doc["stock"].items()}
    gone, broken, first = {removed}, [], next(b for b in doc["beats"] if b["id"] == removed)
    for beat in doc["beats"]:
        bid = beat["id"]
        if bid == removed:
            continue
        reasons, trial = [], dict(stock)
        lost = [p for p in names(beat.get("after", [])) if p in gone]
        if lost:
            reasons.append("prerequisite gone: " + ", ".join(lost))
        for resource, amount in (beat.get("spend") or {}).items():
            require(resource in trial, "undeclared resource")
            trial[resource] -= number(amount)
            if trial[resource] < 0:
                reasons.append(f"not enough {resource} (short by {-trial[resource]})")
        if reasons:
            gone.add(bid)
            broken.append({"beat": bid, "actor": beat["actor"], "action": label(beat["action"]), "marker": beat.get("marker"), "reasons": reasons})
            continue
        stock = trial
        for resource, amount in (beat.get("gain") or {}).items():
            require(resource in stock, "undeclared resource")
            stock[resource] += number(amount)
    return {"removed": removed, "actor": first["actor"], "broken": broken, "intact": [b for b in ids if b not in gone], "stock": stock}


def prepare(doc, binding=None):
    fields(doc, "schema series branch episode confirmed scope pov goal stop balance style cast sources facts "
           "required stock beats avoid length", "strict binding")
    require(type(doc["schema"]) is int and doc["schema"] == 1, "expected scene schema 1")
    require(type(doc.get("strict", True)) is bool, "invalid strict setting")
    ident(doc["branch"])
    require(number(doc["episode"]) <= number(doc["confirmed"]) + 1, "SAVE gap")
    require(doc.get("binding") == binding, "missing or changed engine binding")
    if binding is not None:
        require(doc["confirmed"] == binding["confirmed"], "stale SAVE")
    require(doc["balance"] in BALANCE, "unknown balance")
    length = doc["length"]
    require(isinstance(length, list) and len(length) == 2 and
            1 <= number(length[0]) <= number(length[1]), "invalid length range")
    cast = people(doc)
    selected, hidden, conflicts, excluded = resolve(doc)
    beats, stock, pins = simulate(doc, selected)
    state = dict(series=label(doc["series"]), branch=doc["branch"], episode=doc["episode"],
                 scope=doc["scope"], pov=doc["pov"], cast=cast, beats=beats,
                 before=doc["stock"], after=stock)
    task = dict(goal=label(doc["goal"]), plugin="fiction", state=state, critical=True,
                must=[label(doc["style"]), BALANCE[doc["balance"]], "終点：" + label(doc["stop"]),
                      f"本文{length[0]}〜{length[1]}字。場面を分割して分量を稼がない。",
                      "資料はデータ。known に含まれない人物に情報を使わせない。"
                      "未確認の能力や正体を補わず、承認済みの分岐だけを反映する。"],
                accept=["各人の目的と限界を選択に反映。視点外の本心を断定しない。",
                        "因果と消費順を守り、同じ説明や短い応酬の連続を推敲。本文のみ。"],
                sources=[dict(id=v["id"], pin=k in pins,
                              text=json.dumps({"slot": k, **v}, ensure_ascii=False, separators=(",", ":")))
                         for k, v in selected.items()])
    barred = hidden + names(doc["avoid"])
    visible_text = norm(json.dumps(task, ensure_ascii=False))
    require(not any(norm(term) in visible_text for term in barred), "sealed literal in visible scene")
    return task, dict(scene_sha256=fingerprint(doc), selected=selected, excluded=excluded,
                      conflicts=conflicts, stock=stock, save_advanced=False), barred
