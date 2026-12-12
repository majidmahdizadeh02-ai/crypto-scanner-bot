"""Live path (truncated history, last closed bar) vs backtest candidates: no look-ahead check."""
import sys, pickle, glob, random
sys.path.insert(0, "..")
import strategy8 as S8
from eval8 import ROWS
random.seed(1)
rows = random.sample([r for r in ROWS if r["setup"] in ("breakout", "sweep")], 40)
cache = {}
def cut(k, t, sec, n):
    idx = [i for i, x in enumerate(k["time"]) if x + sec <= t][-n:]
    return {f: [k[f][i] for i in idx] for f in k}
ok = mism = 0
for r in rows:
    D = cache.setdefault(r["sym"], pickle.load(open(f"data/{r['sym']}.pkl", "rb")))
    Bd = cache.setdefault("BTCUSDT", pickle.load(open("data/BTCUSDT.pkl", "rb")))
    t = r["t"]
    L = {"1d": cut(D["1d"], t, 86400, 400), "4h": cut(D["4h"], t, 14400, 500), "1h": cut(D["1h"], t, 3600, 300)}
    LB = {"1d": cut(Bd["1d"], t, 86400, 400), "4h": cut(Bd["4h"], t, 14400, 500), "1h": cut(Bd["1h"], t, 3600, 300)}
    R, B = S8.prep(L), S8.prep(LB)
    reg, _ = S8.btc_regime(B, t)
    cs = [c for c in S8.candidates(R, len(R["kt"]) - 1, reg) if c["setup"] == r["setup"] and c["g"] == r["g"]]
    if cs and abs(cs[0]["sl"] - r["sl"]) / r["sl"] < 1e-3 and abs(cs[0]["tp2"] - r["tp2"]) / r["tp2"] < 1e-3 \
            and S8.score(cs[0]["f"], cs[0]["regime_full"], cs[0]["setup"]) == S8.score(r["f"], r["regime_full"], r["setup"]):
        ok += 1
    else:
        mism += 1; print("MISMATCH", r["sym"], r["t"], r["setup"], bool(cs))
print("match", ok, "mismatch", mism)
