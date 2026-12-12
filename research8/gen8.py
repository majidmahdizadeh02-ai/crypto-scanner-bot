import sys, os, glob, pickle, time, calendar
sys.path.insert(0, "..")
import strategy8 as S8
from multiprocessing import Pool
END = calendar.timegm((2026, 12, 12, 0, 0, 0)); START = END - 365 * 86400
B = S8.prep(pickle.load(open("data/BTCUSDT.pkl", "rb")))
def one(path):
    sym = os.path.basename(path)[:-4]
    R = B if sym == "BTCUSDT" else S8.prep(pickle.load(open(path, "rb")))
    out = []
    for i, t in enumerate(R["kt"]):
        if not (START <= t < END): continue
        reg, _ = S8.btc_regime(B, t)
        for c in S8.candidates(R, i, reg):
            sim = S8.simulate(c, R["h"], c["j1"] + 1)
            ev = sim["events"]
            c.update(sym=sym, status=sim["status"], R=sim["R"], t_end=R["ht"][ev[-1][0]] if ev else None, regime=reg)
            out.append(c)
    return sym, out
if __name__ == "__main__":
    os.makedirs("c8", exist_ok=True)
    files = [f for f in sorted(glob.glob("data/*.pkl")) if not os.path.exists("c8/" + os.path.basename(f))]
    t0 = time.time()
    with Pool(2) as pool:
        for sym, out in pool.imap_unordered(one, files[:int(sys.argv[1])]):
            pickle.dump(out, open(f"c8/{sym}.pkl", "wb")); print(sym, len(out), round(time.time() - t0), flush=True)
