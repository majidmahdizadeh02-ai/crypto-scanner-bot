"""
v8: Binance spot data, 4h setups with a 1h trigger, BTC daily regime, 0-100 score.
Same code is used by the live bot (bot8.py) and the backtest (backtest8.py).

Data: closed candles only (1d / 4h / 1h). Every value at 4h bar i uses bars <= i
(daily: last day closed by the 4h close; 1h: last hour closed by the 4h close;
pivots only after PIV bars on the right have closed), so nothing looks ahead.

Hard filters (all must pass):
  - BTC daily regime: close > EMA50 and > EMA200 -> longs only; below both ->
    shorts only (futures); in between -> both sides, but score must be >= SCORE_MID.
  - Coin daily trend agrees: long = close > EMA50(1d) and EMA20(1d) rising.
  - ADX14(4h) < 18 -> no trend setups (pullback / breakout and trend-type candidates).
  - 1h trigger: last closed 1h candle closes in the trade direction, in the outer
    half of its range.
  - Trade plan: stop behind the last 4h swing, at least 1.2 x ATR(4h), at most 4 ATR;
    TP1 = 1.5R or the next 4h pivot resistance if nearer (skip if that is < 1R away);
    TP2 = 2.5R or the Fib 1.272 extension of the last wave if nearer; skip if TP2 < 2R.
Setups (4h): pullback to EMA20/50 in trend, resistance breakout with volume >= 1.5x,
liquidity sweep (wick through the last swing, close back inside).
TradingView-derived candidates (tv_*) are generated for testing; only those in
ENABLED are published. After the backtest (weights8.json): ENABLED = breakout + sweep;
pullback and every tv_* candidate failed the test-portion rule (REPORT_V8.md).
Score: regime 25 + daily trend 20 + tuned weights for the other conditions
(+8 for a sweep, fixed). Publish >= SCORE_MIN (60).
"""
import bisect
import strategy as S
import pa as P
import tvind as T

PIV = 3
SCORE_MIN, SCORE_MID = 60, 75
W_REGIME, W_DAILY, W_SWEEP = 25, 20, 8
ZONE_ATR = 0.25          # entry zone width (x ATR4h) on the pullback side of the close
EXPIRY_4H, MAX_HOLD_4H = 6, 30
MIN_SL_ATR, MAX_SL_ATR = 1.2, 4.0
TP1_R, TP2_R, MIN_RR = 1.5, 2.5, 2.0
FEE, SLIP = 0.001, 0.0005

CORE = ["pullback", "breakout", "sweep"]
TV = ["tv_squeeze", "tv_wavetrend", "tv_vixfix", "tv_bbrsi", "tv_fvg", "tv_rsidiv", "tv_emamacd"]
TREND_SETUPS = {"pullback", "breakout", "tv_squeeze", "tv_fvg", "tv_emamacd"}
FEATURES = ["ema_stack", "macd", "rsi4", "st", "ichi", "vol", "fib_gz", "rsi1h_reb", "adx25", "utbot"]

# Tuned on the first 70% of the backtest (see REPORT_V8.md); overwritten by weights8.json if present.
WEIGHTS = {k: 0 for k in FEATURES}
ENABLED = set(CORE)

NAMES = {"pullback": "پولبک به EMA20/50 در روند", "breakout": "شکست مقاومت با حجم بالا",
         "sweep": "سوییپ نقدینگی و برگشت به رنج",
         "tv_squeeze": "آزاد شدن اسکوییز (LazyBear)", "tv_wavetrend": "کراس WaveTrend از اشباع",
         "tv_vixfix": "اوج ترس Williams VixFix", "tv_bbrsi": "برگشت از باند بولینگر + RSI",
         "tv_fvg": "برگشت به FVG", "tv_rsidiv": "واگرایی RSI", "tv_emamacd": "EMA50/200 + کراس MACD + RSI"}


def _load_weights():
    import json, os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "weights8.json")
    if os.path.exists(p):
        d = json.load(open(p))
        WEIGHTS.update(d.get("weights", {}))
        ENABLED.clear(); ENABLED.update(d.get("enabled", CORE))


_load_weights()


def _ctime(k, sec):
    return [t + sec for t in k["time"]]


def adx(h, l, c, n=14):
    tr, pdm, ndm = [0.0], [0.0], [0.0]
    for i in range(1, len(c)):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm.append(up if up > dn and up > 0 else 0.0)
        ndm.append(dn if dn > up and dn > 0 else 0.0)
        tr.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
    def rma(x):
        out = [0.0] * len(x)
        if len(x) <= n:
            return out
        v = sum(x[1:n + 1]) / n
        for i in range(n, len(x)):
            v = v if i == n else (v * (n - 1) + x[i]) / n
            out[i] = v
        return out
    at, p, m = rma(tr), rma(pdm), rma(ndm)
    dx = [0.0] * len(c)
    for i in range(len(c)):
        if at[i] > 0:
            pi, mi = 100 * p[i] / at[i], 100 * m[i] / at[i]
            dx[i] = 100 * abs(pi - mi) / (pi + mi) if pi + mi else 0
    return rma(dx)


def macd(c):
    f, s = S.ema(c, 12), S.ema(c, 26)
    line = [a - b for a, b in zip(f, s)]
    sig = S.ema(line, 9)
    return line, sig, [a - b for a, b in zip(line, sig)]


def vixfix(h, l, c, pd=22, bbl=20, mult=2.0, lb=50, ph=0.85, inverse=False):
    """ChrisMoody CM_Williams_Vix_Fix; inverse=True mirrors it for tops."""
    n = len(c)
    w = [0.0] * n
    for i in range(n):
        if inverse:
            lc = min(c[max(0, i - pd + 1):i + 1]); w[i] = (h[i] - lc) / lc * 100
        else:
            hc = max(c[max(0, i - pd + 1):i + 1]); w[i] = (hc - l[i]) / hc * 100
    spike = [False] * n
    for i in range(max(bbl, lb), n):
        seg = w[i - bbl + 1:i + 1]; m = sum(seg) / bbl
        sd = (sum((x - m) ** 2 for x in seg) / bbl) ** 0.5
        spike[i] = w[i] >= m + mult * sd or w[i] >= max(w[i - lb + 1:i + 1]) * ph
    return spike


def prep(D):
    """D: {'1d','4h','1h'} candle dicts (closed candles). Precompute everything."""
    d, k, h = D["1d"], D["4h"], D["1h"]
    o, hi, lo, c, v = k["open"], k["high"], k["low"], k["close"], k["vol"]
    R = {"d": d, "k": k, "h": h,
         "dt": _ctime(d, 86400), "kt": _ctime(k, 14400), "ht": _ctime(h, 3600),
         "d_e20": S.ema(d["close"], 20), "d_e50": S.ema(d["close"], 50), "d_e200": S.ema(d["close"], 200),
         "e20": S.ema(c, 20), "e50": S.ema(c, 50), "e200": S.ema(c, 200),
         "rsi": S.rsi(c), "atr": S.atr(hi, lo, c), "adx": adx(hi, lo, c),
         "vavg": [0.0] + S.sma(v, 20)[:-1],
         "h_rsi": S.rsi(h["close"])}
    R["mline"], R["msig"], R["hist"] = macd(c)
    R["st"] = T.supertrend(hi, lo, c)[0]
    R["ut"] = T.ut_bot(hi, lo, c)[0]
    R["ichi"] = P.ichimoku(hi, lo, c)
    R["pa"] = P.PA(k)
    R["sq_on"], _, R["sq_val"] = T.squeeze(hi, lo, c)
    R["wt1"], R["wt2"] = T.wavetrend(hi, lo, c)
    R["vf_lo"], R["vf_hi"] = vixfix(hi, lo, c), vixfix(hi, lo, c, inverse=True)
    R["bb_mid"], R["bb_up"], R["bb_lo"], _ = P.bollinger(c)
    return R


def btc_regime(B, tclose):
    """+1 BTC daily close above EMA50 and EMA200, -1 below both, 0 between."""
    j = bisect.bisect_right(B["dt"], tclose) - 1
    if j < 1:
        return 0, None
    c, e50, e200 = B["d"]["close"][j], B["d_e50"][j], B["d_e200"][j]
    if c > e50 and c > e200:
        return 1, (c, e50, e200)
    if c < e50 and c < e200:
        return -1, (c, e50, e200)
    return 0, (c, e50, e200)


def _daily_ok(R, tclose, g):
    j = bisect.bisect_right(R["dt"], tclose) - 1
    if j < 2:
        return False
    c = R["d"]["close"][j]
    return g * (c - R["d_e50"][j]) > 0 and g * (R["d_e20"][j] - R["d_e20"][j - 1]) > 0


def _setups(R, i, g):
    k = R["k"]; o, hi, lo, c, v = k["open"], k["high"], k["low"], k["close"], k["vol"]
    a, pa = R["atr"][i], R["pa"]
    out = []
    e20, e50 = R["e20"][i], R["e50"][i]
    vol_x = v[i] / (R["vavg"][i] or 1e-12)
    # pullback to EMA20/50 in trend
    if g * (e20 - e50) > 0 and g * (c[i] - e50) > 0 and g * (c[i] - e20) > -0.2 * a:
        touch = any((lo[j] <= R["e20"][j] * 1.001) if g == 1 else (hi[j] >= R["e20"][j] * 0.999) for j in range(i - 2, i + 1))
        if touch:
            out.append("pullback")
    # breakout of the nearest 4h pivot resistance with volume
    if vol_x >= 1.5:
        if g == 1:
            lv = [x for p, x in pa.highs_upto(i - 1) if p >= i - 120 and x > c[i - 1]]
            if lv and c[i] > min(lv):
                out.append("breakout")
        else:
            lv = [x for p, x in pa.lows_upto(i - 1) if p >= i - 120 and x < c[i - 1]]
            if lv and c[i] < max(lv):
                out.append("breakout")
    # liquidity sweep: wick through the last swing low/high, close back inside
    if g == 1:
        ls = [x for p, x in pa.lows_upto(i - 1) if p >= i - 60]
        if ls and lo[i] < ls[-1] < c[i]:
            out.append("sweep")
    else:
        hs = [x for p, x in pa.highs_upto(i - 1) if p >= i - 60]
        if hs and hi[i] > hs[-1] > c[i]:
            out.append("sweep")
    # ---- TradingView-derived candidates ----
    sv = R["sq_val"]
    if R["sq_on"][i - 1] and not R["sq_on"][i] and sv[i] == sv[i] and sv[i - 1] == sv[i - 1] \
            and g * sv[i] > 0 and g * (sv[i] - sv[i - 1]) > 0:
        out.append("tv_squeeze")
    w1, w2 = R["wt1"], R["wt2"]
    if w2[i] == w2[i] and w2[i - 1] == w2[i - 1]:
        if g == 1 and w1[i - 1] <= w2[i - 1] and w1[i] > w2[i] and w1[i] < -53:
            out.append("tv_wavetrend")
        if g == -1 and w1[i - 1] >= w2[i - 1] and w1[i] < w2[i] and w1[i] > 53:
            out.append("tv_wavetrend")
    vf = R["vf_lo"] if g == 1 else R["vf_hi"]
    if vf[i - 1] and not vf[i] and g * (c[i] - o[i]) > 0:
        out.append("tv_vixfix")
    bl, bu = R["bb_lo"], R["bb_up"]
    if g == 1 and c[i - 1] < bl[i - 1] and c[i] > bl[i] and R["rsi"][i - 1] < 35:
        out.append("tv_bbrsi")
    if g == -1 and c[i - 1] > bu[i - 1] and c[i] < bu[i] and R["rsi"][i - 1] > 65:
        out.append("tv_bbrsi")
    # FVG first retest (gap made in the last 20 bars, >= 0.3 ATR)
    for kk in range(i - 1, max(i - 20, 3), -1):
        if g == 1 and lo[kk] > hi[kk - 2] and lo[kk] - hi[kk - 2] >= 0.3 * R["atr"][kk]:
            top, bot = lo[kk], hi[kk - 2]
            if all(lo[j] > top for j in range(kk + 1, i)) and lo[i] <= top and c[i] > bot:
                out.append("tv_fvg")
            break
        if g == -1 and hi[kk] < lo[kk - 2] and lo[kk - 2] - hi[kk] >= 0.3 * R["atr"][kk]:
            bot, top = hi[kk], lo[kk - 2]
            if all(hi[j] < bot for j in range(kk + 1, i)) and hi[i] >= bot and c[i] < top:
                out.append("tv_fvg")
            break
    # regular RSI divergence, confirmed on this bar
    rs = R["rsi"]
    piv = pa.lows_upto(i) if g == 1 else pa.highs_upto(i)
    piv = [x for x in piv if x[0] >= i - 40]
    if len(piv) >= 2 and piv[-1][0] + PIV == i:
        (p1, v1), (p2, v2) = piv[-2], piv[-1]
        if g == 1 and v2 < v1 and rs[p2] > rs[p1] and rs[p2] < 40:
            out.append("tv_rsidiv")
        if g == -1 and v2 > v1 and rs[p2] < rs[p1] and rs[p2] > 60:
            out.append("tv_rsidiv")
    ml, ms = R["mline"], R["msig"]
    if g * (R["e50"][i] - R["e200"][i]) > 0 and g * (ml[i - 1] - ms[i - 1]) <= 0 < g * (ml[i] - ms[i]):
        r = rs[i]
        if (g == 1 and 45 <= r <= 70) or (g == -1 and 30 <= r <= 55):
            out.append("tv_emamacd")
    return out, vol_x


def _plan(R, i, g, setup):
    """Entry zone, stop, targets. Returns dict or (None, reason)."""
    k = R["k"]; hi, lo, c = k["high"], k["low"], k["close"]
    a, pa, e = R["atr"][i], R["pa"], c[i]
    if g == 1:
        sw = lo[i] if setup == "sweep" else None
        if sw is None:
            ls = [x for p, x in pa.lows_upto(i) if p >= i - 30 and x < e]
            sw = ls[-1] if ls else min(lo[i - 5:i + 1])
        sl = min(sw - 0.1 * a, e - MIN_SL_ATR * a)
    else:
        sw = hi[i] if setup == "sweep" else None
        if sw is None:
            hs = [x for p, x in pa.highs_upto(i) if p >= i - 30 and x > e]
            sw = hs[-1] if hs else max(hi[i - 5:i + 1])
        sl = max(sw + 0.1 * a, e + MIN_SL_ATR * a)
    risk = abs(e - sl)
    if risk > MAX_SL_ATR * a:
        return None, "stop_too_far"
    # next resistance (support for shorts) from 4h pivots of the last 120 bars
    if g == 1:
        lv = [x for p, x in pa.highs_upto(i) if p >= i - 120 and x > e]
        res = min(lv) if lv else None
    else:
        lv = [x for p, x in pa.lows_upto(i) if p >= i - 120 and x < e]
        res = max(lv) if lv else None
    if res is not None and abs(res - e) < 1.0 * risk:
        return None, "no_room"
    tp1 = e + g * TP1_R * risk
    if res is not None and abs(res - e) < TP1_R * risk:
        tp1 = res
    # fib 1.272 of the last main wave (last swing extreme and the opposite extreme before it)
    fib = None
    piv = pa.highs_upto(i) if g == 1 else pa.lows_upto(i)
    piv = [x for x in piv if x[0] >= i - 120]
    if piv:
        pe, ve = piv[-1]
        seg = lo[max(0, pe - 60):pe + 1] if g == 1 else hi[max(0, pe - 60):pe + 1]
        vs = min(seg) if g == 1 else max(seg)
        ext = vs + 1.272 * (ve - vs)
        if g * (ext - e) > 0.5 * risk:
            fib = {"from": vs, "to": ve, "ext1272": ext,
                   "gz": (ve - 0.786 * (ve - vs), ve - 0.618 * (ve - vs))}
    tp2 = e + g * TP2_R * risk
    if fib and g * (fib["ext1272"] - tp2) < 0:
        tp2 = fib["ext1272"]
    rr2 = abs(tp2 - e) / risk
    if rr2 < MIN_RR:
        return None, "rr_lt_2"
    zone = (e - ZONE_ATR * a, e) if g == 1 else (e, e + ZONE_ATR * a)
    return {"entry": e, "zone": zone, "sl": sl, "tp1": tp1, "tp2": tp2, "risk": risk,
            "rr1": abs(tp1 - e) / risk, "rr2": rr2, "res": res, "fib": fib}, None


def features(R, i, g, setup, vol_x, plan, j1):
    k = R["k"]; c = k["close"]
    I = R["ichi"]
    top, bot = max(I["ca"][i], I["cb"][i]), min(I["ca"][i], I["cb"][i])
    r = R["rsi"][i]
    hr = R["h_rsi"][max(0, j1 - 11):j1 + 1]
    f = {
        "ema_stack": g * (R["e20"][i] - R["e50"][i]) > 0 and g * (R["e50"][i] - R["e200"][i]) > 0,
        "macd": g * R["hist"][i] > 0 and g * (R["hist"][i] - R["hist"][i - 1]) > 0,
        "rsi4": (40 <= r <= 65) if g == 1 else (35 <= r <= 60),
        "st": R["st"][i] == g,
        "ichi": (c[i] > top and I["ten"][i] > I["kij"][i]) if g == 1 else (c[i] < bot and I["ten"][i] < I["kij"][i]),
        "vol": vol_x >= 1.5,
        "fib_gz": False,
        "rsi1h_reb": (min(hr) <= 35 and hr[-1] > 35) if g == 1 else (max(hr) >= 65 and hr[-1] < 65),
        "adx25": R["adx"][i] >= 25,
        "utbot": R["ut"][i] == g,
    }
    fb = plan.get("fib")
    if fb:
        lo_z, hi_z = sorted(fb["gz"])
        ext = min(k["low"][i - 5:i + 1]) if g == 1 else max(k["high"][i - 5:i + 1])
        f["fib_gz"] = lo_z <= ext <= hi_z
    return f


def score(f, regime_full, setup, weights=None):
    w = WEIGHTS if weights is None else weights
    s = (W_REGIME if regime_full else 0) + W_DAILY + (W_SWEEP if setup == "sweep" else 0)
    s += sum(w.get(k, 0) for k, on in f.items() if on)
    return min(100, round(s))


def _trigger(R, j1, g):
    h = R["h"]; o, hi, lo, c = h["open"][j1], h["high"][j1], h["low"][j1], h["close"][j1]
    rng = hi - lo
    if rng <= 0 or g * (c - o) <= 0:
        return False
    pos = (c - lo) / rng
    return pos >= 0.5 if g == 1 else pos <= 0.5


def candidates(R, i, regime, setups=None):
    """All setups that pass the hard filters at closed 4h bar i. regime from btc_regime()."""
    setups = setups or (CORE + TV)
    tclose = R["kt"][i]
    if i < 220:
        return []
    j1 = bisect.bisect_right(R["ht"], tclose) - 1
    if j1 < 20 or R["ht"][j1] != tclose:       # the 1h candle that closes with this 4h one
        return []
    out = []
    for g in (1, -1):
        if regime not in (g, 0) or not _daily_ok(R, tclose, g):
            continue
        if not _trigger(R, j1, g):
            continue
        names, vol_x = _setups(R, i, g)
        for st in names:
            if st not in setups:
                continue
            if st in TREND_SETUPS and R["adx"][i] < 18:
                continue
            plan, why = _plan(R, i, g, st)
            if not plan:
                continue
            f = features(R, i, g, st, vol_x, plan, j1)
            out.append({"side": "LONG" if g == 1 else "SHORT", "g": g, "setup": st, "i": i, "t": tclose,
                        "j1": j1, "regime_full": regime == g, "f": f, "vol_x": vol_x,
                        "adx": R["adx"][i], "rsi4": R["rsi"][i], "rsi1h": R["h_rsi"][j1],
                        "atr": R["atr"][i], **plan})
    return out


def publishable(c, weights=None, enabled=None):
    en = ENABLED if enabled is None else enabled
    if c["setup"] not in en:
        return None
    s = score(c["f"], c["regime_full"], c["setup"], weights)
    need = SCORE_MIN if c["regime_full"] else SCORE_MID
    return s if s >= need else None


def simulate(sig, h, j0, fee=FEE, slip=SLIP, upto=None):
    """Follow a signal on 1h candles starting at index j0 (first 1h bar after the signal).
    Rules: fill when price trades into the entry zone within EXPIRY_4H*4 bars (fill at the
    bar open if it opens inside/better, else at the zone edge); cancelled if SL or TP1 is
    touched first. After fill: stop first if a bar touches stop and target (loss);
    TP1 closes half and moves the stop to entry; rest to TP2; exit at close after
    MAX_HOLD_4H*4 bars. Returns dict(status, R, events[(idx, name, price)], ...).
    status: OPEN / PENDING (data ran out), EXPIRED, CANCELLED, SL, BE, TP2, TIME."""
    g = sig["g"]; o, hi, lo, c = h["open"], h["high"], h["low"], h["close"]
    n = len(c) if upto is None else min(len(c), upto)
    zlo, zhi = sig["zone"]; edge = zhi if g == 1 else zlo
    sl0, tp1, tp2 = sig["sl"], sig["tp1"], sig["tp2"]
    ev, j, fill = [], j0, None
    while j < n and j < j0 + EXPIRY_4H * 4:
        if (g == 1 and lo[j] <= edge) or (g == -1 and hi[j] >= edge):
            fill = (min(o[j], edge) if g == 1 else max(o[j], edge)); break
        if (g == 1 and (lo[j] <= sl0 or hi[j] >= tp1)) or (g == -1 and (hi[j] >= sl0 or lo[j] <= tp1)):
            ev.append((j, "CANCELLED", c[j])); return {"status": "CANCELLED", "R": 0.0, "events": ev}
        j += 1
    if fill is None:
        if j >= n:
            return {"status": "PENDING", "R": 0.0, "events": ev}
        ev.append((j, "EXPIRED", c[j - 1])); return {"status": "EXPIRED", "R": 0.0, "events": ev}
    ev.append((j, "FILLED", fill))
    risk = abs(fill - sl0)
    efill = fill * (1 + g * slip)
    def leg(px, frac):                          # R of closing `frac` at px, incl. exit costs
        x = px * (1 - g * slip)
        return frac * (g * (x - efill) - fee * x) / risk
    entry_cost = fee * efill / risk
    stop, half, Rr = sl0, False, -entry_cost
    jf = j
    while j < n and j < jf + MAX_HOLD_4H * 4:
        hit_sl = lo[j] <= stop if g == 1 else hi[j] >= stop
        if hit_sl and not (half and j == ev[-1][0]):
            Rr += leg(stop, 0.5 if half else 1.0)
            st = "BE" if half else "SL"
            ev.append((j, st, stop)); return {"status": st, "R": Rr, "events": ev, "fill": fill, "half": half}
        if not half and ((hi[j] >= tp1) if g == 1 else (lo[j] <= tp1)):
            half = True; Rr += leg(tp1, 0.5); ev.append((j, "TP1", tp1)); stop = fill
        if half and ((hi[j] >= tp2) if g == 1 else (lo[j] <= tp2)):
            Rr += leg(tp2, 0.5); ev.append((j, "TP2", tp2))
            return {"status": "TP2", "R": Rr, "events": ev, "fill": fill, "half": True}
        j += 1
    if j >= n and j < jf + MAX_HOLD_4H * 4:
        return {"status": "OPEN", "R": Rr, "events": ev, "fill": fill, "half": half}
    Rr += leg(c[j - 1], 0.5 if half else 1.0); ev.append((j - 1, "TIME", c[j - 1]))
    return {"status": "TIME", "R": Rr, "events": ev, "fill": fill, "half": half}
