#!/usr/bin/env python3
"""Young-burst scout ladder for the pump.fun 6h paper replay.

Idea: most pump.fun coins die, but a young coin that bursts in its first
minutes with broad unique-buyer inflow and heavy buy flow sometimes keeps
running. Seed such coins with a capped clip, then pyramid only into proven
winners: adds require the position to be in profit, the curve's real quote
reserves to have grown well past entry, and a pullback from the peak.
Harvest in tranches on the way up, cut losers fast, recycle the five seats,
and brake hard when equity drawdown grows. Deterministic: no clock, no
randomness, iteration only over insertion-ordered structures.
"""
import os
import sys
from collections import defaultdict, deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAM = 1_000_000_000
TX_FEE = 105_000

# entry filters (young burst)
MIN_AGE = 10
MAX_AGE = 180
MIN_RQ = 3.0
MAX_RQ = 30.0
MIN_BUYERS = 8
DIP_LO = 0.7
DIP_HI = 1.0
MIN_BUY_FLOW = 1.5
MIN_BUY_SHARE = 0.65
FLOW_WINDOW = 180
MAX_ENTRIES = 3
COOLDOWN = 1200
# sizing
SEED_SOL = 0.35
TARGET_FRAC = 0.30
EXPOSURE_CAP = 0.55
ADD_STEP = 0.035
ADD_BELOW_AVG = 1.1
ADD_COOLDOWN_SLOTS = 12
ADD_MIN_MULT = 1.1
PROMOTE_MULT = 1.4
CLIP_CAP_FRAC = 0.95
# exits
TP1, TP1_FRAC = 1.28, 0.4
TP2, TP2_FRAC = 1.9, 0.45
TP3, TP3_FRAC = 3.0, 0.5
STOP_MULT = 0.72
TRAIL_ARM, TRAIL_DROP = 1.5, 0.72
STALE_SECS = 450
MAX_HOLD = 7200
LOSER_SECS, LOSER_MULT = 1000, 0.9
HARVEST_RQ = 60.0
BUY_SLIP = 300
SELL_SLIP = 40
DD_BRAKE = 0.30


class Coin:
    __slots__ = ("mint", "created_ts", "buyers", "last_ts", "price", "rq", "complete",
                 "peak_price", "flow", "entries", "last_exit_ts", "last_add_slot",
                 "last_add_price", "entry_ts", "entry_rq", "tp_stage",
                 "peak_since_entry", "last_sell_slot", "seeded")

    def __init__(self, mint, ts):
        self.mint = mint
        self.created_ts = ts
        self.buyers = set()
        self.last_ts = ts
        self.price = 0.0
        self.rq = 0.0
        self.complete = False
        self.peak_price = 0.0
        self.flow = deque()
        self.entries = 0
        self.last_exit_ts = -10**9
        self.last_add_slot = -10**9
        self.last_add_price = 0.0
        self.entry_ts = 0
        self.entry_rq = 0.0
        self.tp_stage = 0
        self.peak_since_entry = 0.0
        self.last_sell_slot = -10**9
        self.seeded = False


class Bot:
    def __init__(self):
        self.coins = {}
        self.pending_buys = defaultdict(int)
        self.pending_sells = defaultdict(int)
        self.sent = {}          # client_id -> (side, mint, amount)
        self.next_id = 1
        self.equity_peak = 10.0
        self.now_ts = 0
        self.dd = 0.0

    def _order(self, side, mint, amount, slip):
        cid = "o%d" % self.next_id
        self.next_id += 1
        self.sent[cid] = (side, mint, amount)
        if side == "buy":
            self.pending_buys[mint] += amount
            return {"side": side, "client_id": cid, "mint": mint,
                    "quote_lamports": amount, "max_slippage_bps": slip}
        self.pending_sells[mint] += amount
        return {"side": side, "client_id": cid, "mint": mint,
                "token_amount": amount, "max_slippage_bps": slip}

    def _ingest(self, events, fills):
        for f in fills:
            rec = self.sent.pop(f.get("client_id"), None)
            if rec is None:
                continue
            side, mint, amount = rec
            if side == "buy":
                self.pending_buys[mint] = max(0, self.pending_buys[mint] - amount)
            else:
                self.pending_sells[mint] = max(0, self.pending_sells[mint] - amount)
        for e in events:
            mint = e["mint"]
            ts = int(e.get("timestamp") or 0)
            if ts:
                self.now_ts = max(self.now_ts, ts)
            c = self.coins.get(mint)
            if c is None:
                c = Coin(mint, ts)
                self.coins[mint] = c
            if e["event"] == "CompleteEvent":
                c.complete = True
                continue
            if e["event"] == "TradeEvent":
                c.last_ts = ts
                vq = int(e["virtual_quote_reserves"])
                vt = int(e["virtual_token_reserves"])
                c.price = vq / vt if vt else 0.0
                c.rq = int(e["real_quote_reserves"]) / LAM
                if c.price > c.peak_price:
                    c.peak_price = c.price
                amt = int(e["quote_amount"]) / LAM
                c.flow.append((ts, amt if e["is_buy"] else -amt))
                while c.flow and c.flow[0][0] < ts - 3600:
                    c.flow.popleft()
                if e["is_buy"]:
                    c.buyers.add(e["user"])

    def _flow(self, c):
        buy = sell = 0.0
        cutoff = self.now_ts - FLOW_WINDOW
        for ts, amt in reversed(c.flow):
            if ts < cutoff:
                break
            if amt > 0:
                buy += amt
            else:
                sell -= amt
        return buy, sell

    def on_batch(self, state, batch):
        slot = batch["slot"]
        events = batch["events"]
        self._ingest(events, batch["fills"])
        orders = []
        positions = {m: (h.token_amount, h.cost_lamports)
                     for m, h in state.positions.items() if h.token_amount > 0}
        equity = state.cash / LAM
        for mint, (tokens, _cost) in positions.items():
            c = self.coins.get(mint)
            if c is not None:
                equity += tokens * c.price / LAM
        if equity > self.equity_peak:
            self.equity_peak = equity
        self.dd = (self.equity_peak - equity) / self.equity_peak if self.equity_peak else 0.0
        brake = 0.5 if self.dd > DD_BRAKE else 1.0
        cash = state.cash
        committed = set(positions) | {m for m, v in self.pending_buys.items() if v > 0}
        exposure = sum(v[1] for v in positions.values()) / LAM \
            + sum(self.pending_buys.values()) / LAM

        # exits first: stops, trailing, tranche harvests, stale/loser cuts
        for mint, (tokens, cost) in list(positions.items()):
            c = self.coins.get(mint)
            if c is None or c.complete:
                continue
            avail = tokens - self.pending_sells[mint]
            if avail <= 0 or slot - c.last_sell_slot < 60:
                continue
            avg = cost / tokens
            mult = c.price / avg if avg else 1.0
            if c.price > c.peak_since_entry:
                c.peak_since_entry = c.price
            sell_frac, slip = 0.0, SELL_SLIP
            if mult <= STOP_MULT:
                sell_frac, slip = 1.0, 10000
            elif c.peak_since_entry >= avg * TRAIL_ARM \
                    and c.price <= c.peak_since_entry * TRAIL_DROP:
                sell_frac, slip = 1.0, 10000
            elif c.rq >= HARVEST_RQ:
                sell_frac = 0.6
            elif mult >= TP3 and c.tp_stage < 3:
                sell_frac, c.tp_stage = TP3_FRAC, 3
            elif mult >= TP2 and c.tp_stage < 2:
                sell_frac, c.tp_stage = TP2_FRAC, 2
            elif mult >= TP1 and c.tp_stage < 1:
                sell_frac, c.tp_stage = TP1_FRAC, 1
            elif self.now_ts - c.last_ts > STALE_SECS and mult < 1.1:
                sell_frac, slip = 1.0, 10000
            elif c.entry_ts and self.now_ts - c.entry_ts > MAX_HOLD:
                sell_frac, slip = 1.0, 10000
            elif c.entry_ts and self.now_ts - c.entry_ts > LOSER_SECS and mult < LOSER_MULT:
                sell_frac, slip = 1.0, 10000
            if sell_frac > 0:
                amt = int(avail * sell_frac)
                est_q = amt * c.price / LAM
                if est_q > 0.85 * max(c.rq, 0.01) and est_q > 0:
                    amt = int(amt * 0.85 * c.rq / est_q)
                est_proceeds = amt * c.price / LAM
                if amt > 0 and (est_proceeds >= 0.008
                                or (sell_frac >= 0.99 and slot - c.last_sell_slot > 3000)):
                    orders.append(self._order("sell", mint, amt, slip))
                    c.last_sell_slot = slot
                    if sell_frac >= 0.99:
                        c.last_exit_ts = self.now_ts
                        c.tp_stage = 0
                        c.peak_since_entry = 0.0
                        c.seeded = False

        # pyramid adds into proven winners on pullbacks
        for mint in list(committed):
            if len(orders) >= 14:
                break
            c = self.coins.get(mint)
            if c is None or c.complete or not c.seeded:
                continue
            if slot - c.last_add_slot < ADD_COOLDOWN_SLOTS:
                continue
            tokens, cost = positions.get(mint, (0, 0))
            invested = (cost + self.pending_buys[mint]) / LAM
            target = equity * TARGET_FRAC * brake
            if invested >= target:
                continue
            if exposure >= equity * EXPOSURE_CAP:
                continue
            if self.dd > 0.22:
                continue
            if c.rq < c.entry_rq * PROMOTE_MULT:
                continue
            avg = cost / tokens if tokens else c.price
            if tokens > 0 and c.price / avg < ADD_MIN_MULT:
                continue
            dip_ok = (c.peak_since_entry > 0
                      and c.price <= c.peak_since_entry * (1 - ADD_STEP)) \
                or (tokens > 0 and c.price <= avg * ADD_BELOW_AVG)
            if not dip_ok:
                continue
            buy, sell = self._flow(c)
            if buy / (buy + sell + 1e-9) < 0.45:
                continue
            clip_sol = min(c.rq * 0.01 * CLIP_CAP_FRAC, target - invested, cash / LAM * 0.5)
            if clip_sol < 0.02:
                continue
            clip = int(clip_sol * LAM)
            orders.append(self._order("buy", mint, clip, BUY_SLIP))
            cash -= clip + TX_FEE
            exposure += clip_sol
            c.last_add_slot = slot
            c.last_add_price = c.price

        # seeds into young bursts
        seats = 5 - len(committed)
        if seats > 0 and len(orders) < 14 and exposure < equity * EXPOSURE_CAP \
                and self.dd <= 0.34:
            cands = []
            seen = set()
            for e in events:
                mint = e["mint"]
                if mint in seen or mint in committed:
                    continue
                seen.add(mint)
                c = self.coins.get(mint)
                if c is None or c.complete:
                    continue
                if c.entries >= MAX_ENTRIES:
                    continue
                if self.now_ts - c.last_exit_ts < COOLDOWN:
                    continue
                age = self.now_ts - c.created_ts
                if age < MIN_AGE or age > MAX_AGE:
                    continue
                if not (MIN_RQ <= c.rq <= MAX_RQ):
                    continue
                if len(c.buyers) < MIN_BUYERS:
                    continue
                if c.peak_price <= 0:
                    continue
                ratio = c.price / c.peak_price
                if not (DIP_LO <= ratio <= DIP_HI):
                    continue
                buy, sell = self._flow(c)
                if buy < MIN_BUY_FLOW or buy / (buy + sell + 1e-9) < MIN_BUY_SHARE:
                    continue
                cands.append((buy * (1 + len(c.buyers) / 50.0), mint))
            cands.sort(reverse=True)
            for _score, mint in cands[:seats]:
                if len(orders) >= 14:
                    break
                c = self.coins[mint]
                clip_sol = min(SEED_SOL, c.rq * 0.01 * CLIP_CAP_FRAC, cash / LAM * 0.5)
                if clip_sol < 0.02:
                    continue
                clip = int(clip_sol * LAM)
                orders.append(self._order("buy", mint, clip, BUY_SLIP))
                cash -= clip + TX_FEE
                c.entries += 1
                c.entry_ts = self.now_ts
                c.entry_rq = c.rq
                c.last_add_slot = slot
                c.last_add_price = c.price
                c.tp_stage = 0
                c.peak_since_entry = c.price
                c.seeded = True
        return orders


if __name__ == "__main__":
    bot = Bot()
    makefun_bot.run(bot.on_batch)