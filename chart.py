"""Signal chart (PNG bytes) for Telegram sendPhoto.

Plain matplotlib (no pandas / mplfinance) so the Render free instance stays
light. Text on the chart is English on purpose (no RTL font issues); the
Persian explanation goes in the Telegram caption.

Panels: 15m candles (1h for the Hull Suite setup) (last ~100 bars) with EMA20/50/200 and Bollinger(20,2),
entry / stop / TP1 / TP2 lines and the signal candle marked; volume with its
20-bar average; RSI(14) with 30/50/70 guides.
"""
import io
from datetime import datetime, timezone, timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

import strategy as S
import pa as P

BG, FG, GRID = "#0f1720", "#d7dee8", "#1f2a36"
UP, DN = "#26a69a", "#ef5350"
TEHRAN = timezone(timedelta(hours=3, minutes=30))


def _fmt(x):
    if x >= 1000:
        return f"{x:,.1f}"
    if x >= 100:
        return f"{x:.2f}"
    if x >= 1:
        return f"{x:.4f}".rstrip("0").rstrip(".")
    return f"{x:.8f}".rstrip("0").rstrip(".")


FIB_COL = "#ffd54f"


def _draw_fib(ax, fib, a, n_shown, right, same_tf):
    """Fib retracement / extension lines, the 0.5-0.618 zone and the impulse leg."""
    lv = fib["levels"]
    z1, z2 = sorted(fib["zone"])
    ax.axhspan(z1, z2, color=FIB_COL, alpha=0.10)
    x0 = max(0, fib["swing_idx"] - a) if same_tf else 0
    for key in ("0.382", "0.5", "0.618", "0.786", "1", "1.272", "1.618", "2"):
        y = lv[key]
        ax.hlines(y, x0, right, color=FIB_COL, lw=0.8, ls=":", alpha=0.85)
        ax.text(n_shown + 0.5, y, f"Fib {key}", color=FIB_COL, fontsize=6.5, va="bottom", ha="left", alpha=0.95)
    if same_tf and fib["swing_idx"] >= a:
        ax.plot([fib["swing_idx"] - a, fib["ext_idx"] - a], [fib["swing"], fib["ext"]],
                color=FIB_COL, lw=1.2, ls="--", alpha=0.9)
    ax.plot([], [], color=FIB_COL, ls=":", label="Fibonacci")


def render(m15, sig, title_setup, bars=100, tf="15m", extra=None, fib=None, fib_tf="15m"):
    """m15: dict of closed candles of timeframe tf (needs >= 200 for EMA200); sig: signal dict.
    extra: TradingView-indicator overlays, list of dicts {label, y (full-length series),
    color, or colors (per-bar list) for a line that changes colour with the trend}."""
    bar_sec = 3600 if tf == "1h" else 900
    c_all = m15["close"]
    ema20, ema50, ema200 = S.ema(c_all, 20), S.ema(c_all, 50), S.ema(c_all, 200)
    mid, up, lo, _ = P.bollinger(c_all)
    rsi = S.rsi(c_all)
    vavg = S.sma(m15["vol"], 20)
    n = len(c_all)
    a = max(0, n - bars)
    xs = list(range(n - a))
    sl_ = slice(a, n)
    o, h, l, c, v = (m15[k][sl_] for k in ("open", "high", "low", "close", "vol"))

    fig = plt.figure(figsize=(10, 7.2), dpi=110, facecolor=BG)
    gs = fig.add_gridspec(3, 1, height_ratios=[5, 1.3, 1.6], hspace=0.05)
    ax, axv, axr = fig.add_subplot(gs[0]), fig.add_subplot(gs[1]), fig.add_subplot(gs[2])
    for x_ in (ax, axv, axr):
        x_.set_facecolor(BG)
        x_.tick_params(colors=FG, labelsize=8)
        for s in x_.spines.values():
            s.set_color(GRID)
        x_.grid(color=GRID, linewidth=0.6)
        x_.yaxis.tick_right()
        x_.set_xlim(-1, len(xs) + 24)

    # candles
    for x, oo, hh, ll, cc in zip(xs, o, h, l, c):
        col = UP if cc >= oo else DN
        ax.vlines(x, ll, hh, color=col, linewidth=0.8)
        ax.add_patch(Rectangle((x - 0.35, min(oo, cc)), 0.7, max(abs(cc - oo), (hh - ll) * 0.02 or 1e-12),
                               facecolor=col, edgecolor=col, linewidth=0.5))
    ax.plot(xs, ema20[sl_], color="#ffca28", lw=1.1, label="EMA20")
    ax.plot(xs, ema50[sl_], color="#42a5f5", lw=1.1, label="EMA50")
    ax.plot(xs, ema200[sl_], color="#ab47bc", lw=1.3, label="EMA200")
    ax.plot(xs, up[sl_], color="#90a4ae", lw=0.8, ls="--", label="BB(20,2)")
    ax.plot(xs, lo[sl_], color="#90a4ae", lw=0.8, ls="--")
    ax.fill_between(xs, lo[sl_], up[sl_], color="#90a4ae", alpha=0.06)
    for ov in extra or []:
        y = ov["y"][sl_]
        if ov.get("colors"):
            cs = ov["colors"][sl_]
            for k in range(1, len(y)):
                if y[k] == y[k] and y[k - 1] == y[k - 1]:
                    ax.plot([k - 1, k], [y[k - 1], y[k]], color=cs[k], lw=2.2, solid_capstyle="round")
            ax.plot([], [], color=cs[-1], lw=2.2, label=ov["label"])
            if len(y) > 1 and y[-1] == y[-1]:     # mark the flip on the signal bar
                ax.scatter([len(y) - 1], [y[-1]], s=90, color=cs[-1], edgecolor="white", zorder=6)
                ax.annotate(ov.get("flip_text", "flip"), xy=(len(y) - 1, y[-1]), xytext=(-120, -34 if cs[-1] == "#00e676" else 30),
                            textcoords="offset points", color=cs[-1], fontsize=8, fontweight="bold",
                            bbox=dict(boxstyle="round,pad=0.2", facecolor=BG, edgecolor=cs[-1], alpha=0.85),
                            arrowprops=dict(arrowstyle="->", color=cs[-1], lw=1))
        else:
            ax.step(xs, y, where="mid", color=ov["color"], lw=1.8, label=ov["label"])

    if fib:
        _draw_fib(ax, fib, a, len(xs), len(xs) + 24, same_tf=(fib_tf == tf))

    # trade levels
    last = xs[-1]
    levels = [("TP2", sig["tp2"], "#00e676"), ("TP1", sig["tp1"], "#66bb6a"),
              ("ENTRY", sig["price"], "#e0e0e0"), ("STOP", sig["sl"], "#ff5252")]
    for name, y, col in levels:
        ax.hlines(y, last - 6, len(xs) + 24, color=col, lw=1.3, ls="-" if name == "ENTRY" else "--")
        ax.text(len(xs) + 23, y, f"{name} {_fmt(y)}", color=col, fontsize=8, va="center",
                ha="right", fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.2", facecolor=BG, edgecolor=col, linewidth=0.8))
    g = 1 if sig["side"] == "LONG" else -1
    ax.axhspan(min(sig["price"], sig["sl"]), max(sig["price"], sig["sl"]), xmin=0, xmax=1,
               color="#ff5252", alpha=0.05)
    ax.axhspan(min(sig["price"], sig["tp2"]), max(sig["price"], sig["tp2"]),
               color="#00e676", alpha=0.04)
    y_mark = l[-1] - (h[-1] - l[-1]) * 0.6 if g == 1 else h[-1] + (h[-1] - l[-1]) * 0.6
    ax.annotate("", xy=(last, l[-1] if g == 1 else h[-1]), xytext=(last, y_mark),
                arrowprops=dict(arrowstyle="->", color=UP if g == 1 else DN, lw=2))
    ov_vals = [v for ov in extra or [] for v in ov["y"][sl_][-60:] if v == v]
    fib_vals = [fib["levels"][k] for k in ("1", "1.618")] if fib else []
    lo_y = min([min(l), sig["sl"], sig["tp2"]] + ov_vals + fib_vals)
    hi_y = max([max(h), sig["sl"], sig["tp2"]] + ov_vals + fib_vals)
    pad = (hi_y - lo_y) * 0.04
    ax.set_ylim(lo_y - pad, hi_y + pad)
    ax.legend(loc="upper left", fontsize=7, facecolor=BG, edgecolor=GRID, labelcolor=FG, ncol=5)
    side = "LONG" if g == 1 else "SHORT"
    pair = sig["symbol"].replace("_", "/")
    ax.set_title(f"{pair}  {tf}   {side}  |  {title_setup}", color=UP if g == 1 else DN,
                 fontsize=12, fontweight="bold", loc="left", pad=18)
    info = (f"RSI {sig['rsi']:.0f}   Vol x{sig['vol_x']:.1f}   ADX(1h) {sig.get('adx1h', 0):.0f}   "
            f"ATR {sig['atr_pct']:.2f}%   Stop {sig['stop_pct']:.2f}%")
    ax.text(0.0, 1.008, info, transform=ax.transAxes, color="#b0bec5", fontsize=8, ha="left", va="bottom")

    # volume
    cols = [UP if cc >= oo else DN for oo, cc in zip(o, c)]
    axv.bar(xs, v, color=cols, width=0.7, alpha=0.8)
    axv.plot(xs, vavg[sl_], color="#ffca28", lw=0.9)
    axv.set_ylabel("Vol", color=FG, fontsize=8)
    axv.yaxis.set_major_formatter(plt.FuncFormatter(
        lambda x, _: f"{x/1e6:.1f}M" if x >= 1e6 else (f"{x/1e3:.0f}K" if x >= 1e3 else f"{x:.0f}")))

    # RSI
    axr.plot(xs, rsi[sl_], color="#29b6f6", lw=1.1)
    for y, ls in ((70, "--"), (50, ":"), (30, "--")):
        axr.axhline(y, color="#78909c", lw=0.7, ls=ls)
    axr.set_ylim(0, 100)
    axr.set_ylabel("RSI 14", color=FG, fontsize=8)

    # time axis (Tehran)
    t = m15["time"][sl_]
    ticks = list(range(0, len(xs), 16 if tf == "15m" else 12))
    for x_ in (ax, axv):
        x_.set_xticks(ticks)
        x_.set_xticklabels([])
    axr.set_xticks(ticks)
    axr.set_xticklabels([datetime.fromtimestamp(t[k] + bar_sec, TEHRAN).strftime("%d %b %H:%M") for k in ticks],
                        color=FG, fontsize=7)
    axr.set_xlabel("Tehran time  |  signals only, not financial advice", color="#78909c", fontsize=7)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()
