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
        t_label = "+T 正T"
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
