import glob, pickle, json, calendar, sys
sys.path.insert(0, ".")
from eval8 import stats, SPLIT, END, START
def sim(c, H, L, C, T, cost):
    i, g, e, a = c["i"], c["g"], c["price"], c["atr"]
    risk = 2.0 * a; stop = e - g * risk; t1, t2 = e + g * risk, e + g * 2 * risk
    fr = cost * e / risk; half = False
    for n in range(i + 1, min(len(H), i + 97)):
        h, l = H[n], L[n]
        if (l <= stop) if g == 1 else (h >= stop):
            return ((0.5 if half else 0) + (0.5 if half else 1) * (stop - e) * g / risk - fr, "BE" if half else "SL", T[n] + 900)
        if not half and ((h >= t1) if g == 1 else (l <= t1)):
            half = True; stop = e
            if (h >= t2) if g == 1 else (l <= t2): return (1.5 - fr, "TP2", T[n] + 900)
            continue
        if half and ((h >= t2) if g == 1 else (l <= t2)): return (1.5 - fr, "TP2", T[n] + 900)
    n = min(len(H), i + 97) - 1
    if n < i + 96: return (None, "OPEN", None)
    mv = (C[n] - e) * g / risk
    return ((0.5 + 0.5 * mv if half else mv) - fr, "TIME", T[n] + 900)
out = {}
for cost, lab in ((0.003, "cost0.30"), (0.0012, "cost0.12")):
    tr = {"train": [], "test": []}
    for f in sorted(glob.glob("v4c/*.pkl")):
        sym = f.split("/")[-1][:-4]
        D = pickle.load(open("data/" + sym + ".pkl", "rb"))["15m"]
        last = -1e18
        for c in pickle.load(open(f, "rb")):
            if not (START <= c["t"] < END) or c["t"] - last < 7200: continue
            last = c["t"]
            R, st, te = sim(c, D["high"], D["low"], D["close"], D["time"], cost)
            if R is None: continue
            x = {"R": R, "status": "TIME" if st == "TIME" else st, "t": c["t"], "t_end": te, "side": "LONG" if c["g"] == 1 else "SHORT", "setup": c["setup"]}
            tr["train" if c["t"] < SPLIT else "test"].append(x)
    out[lab] = {p: {"all": stats(v), "LONG": stats([x for x in v if x["side"] == "LONG"]), "SHORT": stats([x for x in v if x["side"] == "SHORT"]),
                    "sweep": stats([x for x in v if x["setup"] == "sweep"]), "bb_break": stats([x for x in v if x["setup"] == "bb_break"])} for p, v in tr.items()}
json.dump(out, open("v4eval.json", "w"), indent=1); print(json.dumps(out, indent=0))
