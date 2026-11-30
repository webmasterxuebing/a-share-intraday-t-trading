"""Flexible intraday T signal engine. Signals are advisory, never auto-trade."""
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

    # Flexible thresholds deliberately require multiple confirmations.
    sell_score = 0
    buy_score = 0
    if deviation >= 0.45: sell_score += 1
    if momentum <= -0.15: sell_score += 1
    if volume_ratio >= 1.25 and price < points[-2]["price"]: sell_score += 1
    if deviation <= -0.45: buy_score += 1
    if momentum >= 0.15: buy_score += 1
    if volume_ratio >= 1.15 and price > points[-2]["price"]: buy_score += 1

    qty = min(max_qty, (max_qty // 100) * 100)
    qty = max(100, qty)
    sell_qty = min(qty, (max(0, sellable) // 100) * 100)
    if sell_score >= 2 and sell_qty >= 100:
        signal, action, suggested = "考虑高抛", "价格偏离分时均价且短线走弱，可考虑分批卖出已持有且可卖的底仓", sell_qty
    elif buy_score >= 2:
        signal, action, suggested = "观察低吸", "价格低于分时均价后出现短线转强迹象；等待回踩企稳再考虑买入", qty
    else:
        signal, action, suggested = "观望等待", "多项条件尚未形成一致信号，不必为了做T而频繁交易", 0

    if signal == "考虑高抛" and sellable < 100:
        signal, action, suggested = "观望等待", "当前可卖数量不足100股（A股通常T+1），不能按该信号卖出", 0

    return {
        "symbol": market["symbol"], "name": market["name"], "price": price,
        "avg_price": vwap, "deviation_pct": round(deviation, 3),
        "momentum_pct": round(momentum, 3), "volume_ratio": round(volume_ratio, 2),
        "signal": signal, "action": action, "suggested_qty": suggested,
        "shares": shares, "sellable": sellable, "avg_cost": avg_cost,
        "updated_at": market["updated_at"], "source": market["source"],
        "points": points[-120:],
        "risk": "仅为技术指标辅助提示，不构成投资建议；行情可能延迟或中断。买入当日通常不可卖出；卖出数量不得超过券商显示的可卖数量。"
    }
