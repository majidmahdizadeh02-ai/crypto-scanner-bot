"""Reproduce live v4 (strategy4.setup_at, commit f8f2b39) on Binance spot 15m/1h/4h,
365 days. Same logic as gen.py's v4 block (verified there against strategy4)."""
import sys, os, glob, bisect, pickle
sys.path.insert(0, "..")
import strategy as S
import pa as P
from multiprocessing import Pool

def one(path):
    sym = os.path.basename(path)[:-4]
    D = pickle.load(open(path, "rb"))
    m15, h1, h4 = D["15m"], D["1h"], D["4h"]
    E, H = S.prep_entry(m15), S.prep_htf(h1, h4)
    p15, p1 = P.PA(m15), P.PA(h1)
    o, hi, lo, c = m15["open"], m15["high"], m15["low"], m15["close"]
    _, bbu, bbl, bbw = P.bollinger(c)
    t1 = [t + 3600 for t in h1["time"]]; t4 = [t + 14400 for t in h4["time"]]
    out = []
    for i in range(260, len(c) - 1):
        tc = m15["time"][i] + 900
        j1 = bisect.bisect_right(t1, tc) - 1; j4 = bisect.bisect_right(t4, tc) - 1
        if j1 < 0 or j4 < 0: continue
        bias = S.htf_bias(H, j1, j4)
        if bias == 0: continue
        side = "LONG" if bias == 1 else "SHORT"; g = bias
        price, a = c[i], E["atr"][i]
        if not (S.MIN_ATR_PCT <= a / price * 100 <= S.MAX_ATR_PCT): continue
        pats = P.candle(o, hi, lo, c, i, side)
        st15, st1h = p15.structure(i) * g, p1.structure(j1) * g
        vol_x = E["v"][i] / (E["vavg"][i] or 1e-12)
        setup = None
        if pats and P.sweep(p15, i, side) and st15 == 1 and st1h == 1 and vol_x >= 1.2:
            setup = "sweep"
        else:
            brk = c[i] > bbu[i] if g == 1 else c[i] < bbl[i]
            if brk and P.squeeze(bbw, i) and st15 == 1 and ({"engulf", "pin"} & pats):
                setup = "bb_break"
        if setup:
            out.append({"sym": sym, "i": i, "t": tc, "g": g, "price": price, "atr": a, "setup": setup})
    return sym, out

if __name__ == "__main__":
    os.makedirs("v4c", exist_ok=True)
    files = [f for f in sorted(glob.glob("data/*.pkl")) if not os.path.exists("v4c/" + os.path.basename(f))]
    with Pool(2) as pool:
        for sym, out in pool.imap_unordered(one, files[:int(sys.argv[1])]):
            pickle.dump(out, open(f"v4c/{sym}.pkl", "wb")); print(sym, len(out), flush=True)
