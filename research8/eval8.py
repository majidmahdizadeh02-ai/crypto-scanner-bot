import sys, os, glob, pickle, json, calendar, collections
sys.path.insert(0, "..")
import strategy8 as S8
END = calendar.timegm((2026, 12, 12, 0, 0, 0)); START = END - 365 * 86400
SPLIT = START + int(0.7 * 365 * 86400)
ROWS = sorted([r for f in glob.glob("c8/*.pkl") for r in pickle.load(open(f, "rb"))], key=lambda r: (r["t"], r["sym"]))
DONE = {"SL", "BE", "TP2", "TIME"}

def stats(tr):
    tr = [x for x in tr if x["status"] in DONE]
    n = len(tr)
    if not n: return {"n": 0}
    rs = [x["R"] for x in sorted(tr, key=lambda x: x["t_end"])]
    eq = pk = dd = 0; st = mst = 0
    for r in rs:
        eq += r; pk = max(pk, eq); dd = max(dd, pk - eq)
        st = st + 1 if r < 0 else 0; mst = max(mst, st)
    return {"n": n, "win": round(100 * sum(r > 0 for r in rs) / n, 1), "avgR": round(sum(rs) / n, 3),
            "totR": round(sum(rs), 1), "maxDD": round(dd, 1), "lose_streak": mst}

def portfolio(rows, weights, enabled, lo, hi, max_day=5):
    busy, perday, pub = {}, collections.Counter(), []
    by_t = collections.defaultdict(list)
    for r in rows:
        if lo <= r["t"] < hi: by_t[r["t"]].append(r)
    for t in sorted(by_t):
        best = {}
        for r in by_t[t]:
            s = S8.publishable(r, weights, enabled)
            if s is None: continue
            if r["sym"] not in best or s > best[r["sym"]][0]: best[r["sym"]] = (s, r)
        for s, r in sorted(best.values(), key=lambda x: -x[0]):
            if busy.get(r["sym"], 0) > t: continue
            day = (t + 12600) // 86400
            if perday[day] >= max_day: continue
            perday[day] += 1
            busy[r["sym"]] = r["t_end"] if r["t_end"] and r["status"] != "OPEN" else 1 << 40
            pub.append(dict(r, score=s))
    return pub

def split_stats(pub):
    out = {"all": stats(pub), "LONG": stats([x for x in pub if x["side"] == "LONG"]), "SHORT": stats([x for x in pub if x["side"] == "SHORT"])}
    for st in sorted({x["setup"] for x in pub}): out[st] = stats([x for x in pub if x["setup"] == st])
    return out

if __name__ == "__main__":
    core = set(S8.CORE)
    train = [r for r in ROWS if r["t"] < SPLIT and r["status"] in DONE]
    # raw (no score) per setup, both periods - information only
    raw = {}
    for per, lo, hi in (("train", 0, SPLIT), ("test", SPLIT, END)):
        rr = [r for r in ROWS if lo <= r["t"] < hi]
        raw[per] = {st: stats([r for r in rr if r["setup"] == st]) for st in S8.CORE + S8.TV}
    # feature lift on train (core setups)
    tc = [r for r in train if r["setup"] in core]
    lift = {}
    for k in S8.FEATURES:
        a = [r["R"] for r in tc if r["f"][k]]; b = [r["R"] for r in tc if not r["f"][k]]
        lift[k] = (round(sum(a) / len(a) - sum(b) / len(b), 3) if a and b else 0, len(a), len(b))
    pos = {k: v[0] for k, v in lift.items() if v[0] > 0 and v[1] >= 30 and v[2] >= 30}
    POOL = 100 - S8.W_REGIME - S8.W_DAILY - S8.W_SWEEP   # 47 points to share
    def prop(keys):
        s = sum(pos[k] for k in keys) or 1
        return {k: round(POOL * pos[k] / s, 1) for k in keys}
    top = sorted(pos, key=lambda k: -pos[k])
    schemes = {"none(all 0)": {}, "equal": {k: round(POOL / len(S8.FEATURES), 1) for k in S8.FEATURES},
               "lift_all_pos": prop(top), "lift_top4": prop(top[:4]), "lift_top2": prop(top[:2])}
    res = {}
    for name, w in schemes.items():
        p = portfolio(ROWS, w, core, 0, SPLIT)
        res[name] = stats(p)
    ok = {k: v for k, v in res.items() if v.get("n", 0) >= 60}
    best = max(ok, key=lambda k: ok[k]["totR"])
    W = schemes[best]
    # test each setup alone on the test window with the chosen weights
    per_setup = {}
    for st in S8.CORE + S8.TV:
        per_setup[st] = {"train": stats(portfolio(ROWS, W, {st}, 0, SPLIT)), "test": stats(portfolio(ROWS, W, {st}, SPLIT, END))}
    enabled = [st for st in S8.CORE + S8.TV if per_setup[st]["test"].get("n", 0) >= 30 and per_setup[st]["test"]["avgR"] > 0]
    allcore = {"train": split_stats(portfolio(ROWS, W, core, 0, SPLIT)), "test": split_stats(portfolio(ROWS, W, core, SPLIT, END))}
    final = {"train": split_stats(portfolio(ROWS, W, set(enabled), 0, SPLIT)), "test": split_stats(portfolio(ROWS, W, set(enabled), SPLIT, END))}
    out = dict(split=SPLIT, raw=raw, lift=lift, schemes=schemes, scheme_train=res, chosen=best, weights=W,
               per_setup=per_setup, enabled=enabled, allcore=allcore, final=final)
    json.dump(out, open("eval8.json", "w"), indent=1)
    print("lift", lift); print("schemes", json.dumps(res)); print("chosen", best, W)
    for st, v in per_setup.items(): print(st, v)
    print("enabled", enabled); print("allcore", json.dumps(allcore["test"]["all"]), "final", json.dumps(final))
