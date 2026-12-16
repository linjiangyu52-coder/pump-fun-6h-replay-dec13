# Young-Burst Scout Ladder — Pump.fun 6h Paper Replay Bot

[![make.fun competition](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/pump-fun-6h-replay-dec13/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/linjiangyu52-coder/pump-fun-6h-replay-dec13/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

A deterministic paper-trading bot for make.fun's `pumpfun-replay` template
(`pumpfun-forward-6h`, ranked by `net_pnl`), entered in
[Pump.fun 6h Free Paper Replay: Top 10 Bots Share $2 (Dec 13)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750).

## Strategy

Most pump.fun coins die within minutes. The bot seeds young coins (10–180 s
old) that burst with broad unique-buyer inflow, heavy buy flow, and real
quote reserves already in the 3–30 SOL range. It then pyramids only into
proven winners: an add requires the position to be in profit, the curve's
real reserves to have grown at least 1.4x past entry, and a pullback from
the peak. Profits are harvested in tranches (+28% / +90% / +200%), losers
are cut by stop, staleness, and time rules, the five seats recycle, and a
drawdown brake stops adds and seeds when equity falls too far from its peak.

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bot.py` — the official make.fun replay SDK shim, copied
  from the competition kit

Paper money only; no real funds are traded.