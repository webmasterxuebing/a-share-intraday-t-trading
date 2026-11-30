"""Flexible intraday T signal engine. Signals are advisory, never auto-trade.

+T (positive T): buy first, then sell an equal amount of pre-existing sellable shares
after a rebound. -T (reverse T): sell first, then buy back lower.
"""
def analyze(market, shares, sellable, avg_cost, max_qty):
    points = market["points"]
    price = market["price"]
    vwap = market["avg_price"] or price
    recent = points[-6:]
    first = recent[0]["price"]
    momentum = (price / first - 1) * 100 if first else 0
    deviation = (price / vwap - 1) * 100 if vwap else 0
    volumes = [p["volume"] for p in points[-12:]]
    volume_now = volumes[-1] if volumes else 0
    volume_base = sum(volumes[:-1]) / max(1, len(volumes) - 1)
    volume_ratio = volume_now / volume_base if volume_base > 0 else 1.0

    sell_score = 0
    buy_score = 0
    if deviation >= 0.45:
        sell_score += 1
    if momentum <= -0.15:
        sell_score += 1
    if volume_ratio >= 1.25 and len(points) > 1 and price < points[-2]["price"]:
        sell_score += 1
    if deviation <= -0.45:
        buy_score += 1
    if momentum >= 0.15:
        buy_score += 1
    if volume_ratio >= 1.15 and len(points) > 1 and price > points[-2]["price"]:
        buy_score += 1

    qty = min(max_qty, (max_qty // 100) * 100)
    qty = max(100, qty)
    sell_qty = min(qty, (max(0, sellable) // 100) * 100)

    # A same-day round trip still needs pre-existing sellable shares under A-share T+1.
    if sell_score >= 2 and sell_qty >= 100:
        signal = "考虑高抛"
        t_type = "-T"
        t_label = "-T 反T"
        action = "反T：先卖出已有可卖底仓，等待价格回落后买回；卖出后不追高回补。"
        suggested = sell_qty
    elif buy_score >= 2 and sell_qty >= 100:
        signal = "观察低吸"
        t_type = "+T"
        t_label = "T 正T"
        action = "正T：先分批低吸，待价格反弹后再卖出等量的原有可卖底仓；买入的新股当日不能卖出。"
        suggested = qty
    else:
        signal = "观望等待"
        t_type = "WAIT"
        t_label = "暂不做T"
        if sellable < 100:
            action = "可卖底仓不足100股，无法完成当日T+1回转；先等待，不生成正T或反T指令。"
        else:
            action = "多项条件尚未形成一致信号，不必为了做T而频繁交易。"
        suggested = 0

    return {
        "symbol": market["symbol"], "name": market["name"], "price": price,
        "avg_price": vwap, "deviation_pct": round(deviation, 3),
        "momentum_pct": round(momentum, 3), "volume_ratio": round(volume_ratio, 2),
        "signal": signal, "t_type": t_type, "t_label": t_label,
        "action": action, "suggested_qty": suggested,
        "shares": shares, "sellable": sellable, "avg_cost": avg_cost,
        "updated_at": market["updated_at"], "source": market["source"],
        "points": points[-120:],
        "risk": "仅为技术指标辅助提示，不构成投资建议；行情可能延迟或中断。A股T+1：正T先买后卖、反T先卖后买，完成当日回转都必须有足够的原有可卖底仓；卖出数量不得超过券商显示的可卖数量。"
    }



def replay_history(bars, qty=100, mode="-T"):
    """Replay same-session T cycles using contrarian low-buy/high-sell signals.

    Signals are confirmed at candle close and filled at the next candle open.
    """
    mode = mode if mode in ("+T", "-T") else "-T"
    qty = max(100, (int(qty) // 100) * 100)
    enriched = []
    session_volume = 0.0
    session_turnover = 0.0
    session_bars = []
    current_day = None

    for i, bar in enumerate(bars):
        day = str(bar["time"])[:10]
        if day != current_day:
            current_day = day
            session_volume = 0.0
            session_turnover = 0.0
            session_bars = []

        volume = max(0.0, float(bar.get("volume") or 0))
        amount = max(0.0, float(bar.get("amount") or 0))
        typical_price = (
            float(bar["high"]) + float(bar["low"]) + float(bar["close"])
        ) / 3.0

        # Eastmoney amount is yuan while volume is lots; Tencent fallback
        # may not provide amount at all. In that case use typical-price x volume
        # as a consistent volume-weighted VWAP proxy instead of close == VWAP.
        bar_turnover = amount / 100.0 if amount > 0 else typical_price * volume
        session_volume += volume
        session_turnover += bar_turnover
        vwap = session_turnover / session_volume if session_volume > 0 else typical_price

        session_bars.append(bar)
        momentum_start = session_bars[max(0, len(session_bars) - 6)]
        momentum = (
            (float(bar["close"]) / float(momentum_start["close"]) - 1) * 100
            if float(momentum_start["close"]) else 0.0
        )
        prior_volumes = [max(0.0, float(x.get("volume") or 0))
                         for x in session_bars[-11:-1]]
        avg_volume = sum(prior_volumes) / len(prior_volumes) if prior_volumes else 0.0
        volume_ratio = volume / avg_volume if avg_volume > 0 else 1.0
        deviation = (float(bar["close"]) / vwap - 1) * 100 if vwap else 0.0

        # T: buy weakness near/below VWAP; -T: sell strength above VWAP.
        buy_score = int(deviation <= -0.35) + int(momentum <= -0.15)
        sell_score = int(deviation >= 0.35) + int(momentum >= 0.15)
        if volume_ratio >= 1.15 and float(bar["close"]) > float(bar["open"]):
            buy_score += 1
        if volume_ratio >= 1.15 and float(bar["close"]) < float(bar["open"]):
            sell_score += 1

        t_type = "-T" if sell_score >= 2 else "+T" if buy_score >= 2 else "WAIT"
        enriched.append({
            **bar,
            "vwap": round(vwap, 3),
            "deviation_pct": round(deviation, 3),
            "momentum_pct": round(momentum, 3),
            "volume_ratio": round(volume_ratio, 2),
            "t_type": t_type,
        })

    # Only completed same-day cycles count. Each signal is filled next bar open.
    trades = []
    pending = None
    for i, bar in enumerate(enriched[:-1]):
        next_bar = enriched[i + 1]
        if str(bar["time"])[:10] != str(next_bar["time"])[:10]:
            pending = None
            continue

        if pending is None:
            if bar["t_type"] == mode:
                pending = {
                    "type": bar["t_type"],
                    "entry_time": next_bar["time"],
                    "entry_price": float(next_bar["open"]),
                }
            continue

        if bar["t_type"] in ("+T", "-T") and bar["t_type"] != pending["type"]:
            exit_price = float(next_bar["open"])
            pnl = (
                (exit_price - pending["entry_price"]) if pending["type"] == "+T"
                else (pending["entry_price"] - exit_price)
            ) * qty
            trades.append({
                "type": pending["type"],
                "entry_time": pending["entry_time"],
                "exit_time": next_bar["time"],
                "entry_price": round(pending["entry_price"], 3),
                "exit_price": round(exit_price, 3),
                "qty": qty,
                "pnl": round(pnl, 2),
            })
            pending = None

    total = round(sum(t["pnl"] for t in trades), 2)
    wins = sum(1 for t in trades if t["pnl"] > 0)
    buy_signals = sum(1 for b in enriched if b["t_type"] == "+T")
    sell_signals = sum(1 for b in enriched if b["t_type"] == "-T")
    return {
        "bars": enriched,
        "backtest": {
            "completed_trades": len(trades),
            "wins": wins,
            "win_rate": round(wins / len(trades) * 100, 1) if trades else 0,
            "total_pnl": total,
            "avg_pnl": round(total / len(trades), 2) if trades else 0,
            "qty": qty,
            "trades": trades[-50:],
            "mode": mode,
            "mode_label": "T→-T（先买后卖）" if mode == "+T" else "-T→T（先卖后买）",
            "buy_signals": buy_signals,
            "sell_signals": sell_signals,
            "method": (
                "T→-T：低位/弱势信号先买入，后续高位/强势信号卖出；"
                "或 -T→T：高位/强势信号先卖出，后续低位/弱势信号买回。"
                "收盘确认信号、下一根K线开盘价模拟成交；仅统计同一交易日内完成的回转；"
                "缺少成交额时以典型价格×成交量估算VWAP；未计手续费、滑点、排队成交及涨跌停影响。"
            ),
        }
    }
