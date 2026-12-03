"""Position sizing and risk caps (v7).

  ACCOUNT_SIZE        account in USDT used for sizing, default 1000 (same as the paper account)
  RISK_PCT            risk per trade in % of ACCOUNT_SIZE, default 1 (RISK_PERCENT is read too)
  MAX_LEVERAGE        leverage cap, default 5
  MAX_OPEN_RISK_PCT   max total open risk, default 3 (= 3 open trades at 1%)

Size: risk_usd = account x risk%. notional = risk_usd / stop distance %.
Leverage: the lowest whole leverage that keeps the isolated margin <= 25% of the
account, capped at MAX_LEVERAGE and at the level where the liquidation price
(about 1/leverage away, minus maintenance) would sit inside the stop with a
1.5x safety margin. If even the cap cannot carry the notional within the
account, the size is cut (and the risk shown is the reduced one).
Walk-forward check on v6 (2026-12-03): a 3-trade cap kept unseen total R
(+27.5R vs +27.0R, 42 vs 48 trades) and cut max drawdown from 7.1R to 3.9R;
training +0.40R/trade vs +0.43R.
"""
import math
import os

ACCOUNT = float(os.getenv("ACCOUNT_SIZE", "1000"))
RISK_PCT = float(os.getenv("RISK_PCT", os.getenv("RISK_PERCENT", "1")))
MAX_LEV = int(os.getenv("MAX_LEVERAGE", "5"))
MAX_OPEN_RISK = float(os.getenv("MAX_OPEN_RISK_PCT", "3"))
MARGIN_SHARE = float(os.getenv("MAX_MARGIN_PCT", "25")) / 100   # isolated margin per trade, % of account


def size(entry, stop, account=None, risk_pct=None):
    account = account or ACCOUNT
    risk_pct = RISK_PCT if risk_pct is None else risk_pct
    stop_pct = abs(entry - stop) / entry * 100
    if stop_pct <= 0:
        return None
    risk_usd = account * risk_pct / 100
    notional = risk_usd / (stop_pct / 100)
    lev_liq = max(1, int(100 / (stop_pct * 1.5)))         # liquidation stays beyond the stop
    lev_cap = max(1, min(MAX_LEV, lev_liq))
    lev = max(1, math.ceil(notional / (account * MARGIN_SHARE)))
    reduced = False
    if lev > lev_cap:
        lev = lev_cap
        max_notional = account * MARGIN_SHARE * lev
        if notional > max_notional:
            notional, reduced = max_notional, True
            risk_usd = notional * stop_pct / 100
    return {"account": account, "risk_pct": risk_usd / account * 100, "risk_usd": risk_usd,
            "notional": notional, "qty": notional / entry, "lev": lev, "margin": notional / lev,
            "stop_pct": stop_pct, "reduced": reduced}


def open_risk_pct(open_signals):
    """Risk still at stake: signals not yet past TP1 (stop at entry after TP1 = no risk)."""
    return sum(s.get("risk_pct", RISK_PCT) for s in open_signals
               if s.get("type", "SIGNAL") == "SIGNAL" and not s.get("tp1_noted"))


def room(open_signals, new_risk_pct):
    return open_risk_pct(open_signals) + new_risk_pct <= MAX_OPEN_RISK + 1e-9
