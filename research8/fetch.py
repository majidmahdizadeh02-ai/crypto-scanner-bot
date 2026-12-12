"""Fetch closed Binance spot klines (data-api.binance.vision; api.binance.com is 451 here)."""
import sys, os, pickle, time, requests, calendar
from concurrent.futures import ThreadPoolExecutor
BASE = "https://data-api.binance.vision/api/v3/klines"
END = calendar.timegm((2026, 12, 12, 0, 0, 0))
START = END - 365 * 86400
MS = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
WARM = {"15m": 3 * 86400, "1h": 15 * 86400, "4h": 60 * 86400, "1d": 260 * 86400}
S = requests.Session()
def kl(sym, iv):
    t0, out = (START - WARM[iv]) * 1000, []
    while t0 < END * 1000:
        for a in range(4):
            try:
                r = S.get(BASE, params={"symbol": sym, "interval": iv, "startTime": t0, "endTime": END * 1000 - 1, "limit": 1000}, timeout=20)
                r.raise_for_status(); d = r.json(); break
            except Exception as e:
                time.sleep(1 + a)
        else:
            raise RuntimeError(sym + iv)
        if not d: break
        out += d; t0 = d[-1][0] + MS[iv] * 1000
        if len(d) < 1000: break
    # keep only candles closed by END
    out = [x for x in out if x[0] // 1000 + MS[iv] <= END]
    return {"time": [x[0] // 1000 for x in out], "open": [float(x[1]) for x in out], "high": [float(x[2]) for x in out],
            "low": [float(x[3]) for x in out], "close": [float(x[4]) for x in out], "vol": [float(x[7]) for x in out]}
def one(args):
    sym, ivs = args
    p = f"data/{sym}.pkl"
    D = pickle.load(open(p, "rb")) if os.path.exists(p) else {}
    for iv in ivs:
        if iv not in D: D[iv] = kl(sym, iv)
    pickle.dump(D, open(p, "wb"))
    return sym, {k: len(v["time"]) for k, v in D.items()}, time.strftime("%Y-%m-%d", time.gmtime(D[ivs[0]]["time"][0])) if D[ivs[0]]["time"] else None
if __name__ == "__main__":
    syms = sys.argv[1].split(","); ivs = sys.argv[2].split(",")
    with ThreadPoolExecutor(int(sys.argv[3]) if len(sys.argv) > 3 else 6) as ex:
        for r in ex.map(one, [(s, ivs) for s in syms]): print(r, flush=True)
