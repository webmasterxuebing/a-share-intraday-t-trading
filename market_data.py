"""Eastmoney intraday quote adapter. No API key required; upstream availability may vary."""
import re
import requests

BASE = "https://push2.eastmoney.com/api/qt/stock/trends2/get"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}

def normalize_symbol(symbol: str):
    raw = re.sub(r"[^0-9]", "", symbol or "")
    if len(raw) != 6:
        raise ValueError("请输入6位A股代码，例如 600519")
    market = "1" if raw.startswith(("5", "6", "9")) else "0"
    return raw, f"{market}.{raw}"

def fetch_intraday(symbol: str):
    code, secid = normalize_symbol(symbol)
    params = {
        "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
        "fields2": "f51,f52,f53,f54,f55,f56",
        "secid": secid, "ndays": "1", "iscr": "0"
    }
    response = requests.get(BASE, params=params, headers=HEADERS, timeout=12)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data")
    if not data or not data.get("trends"):
        raise RuntimeError("行情接口暂未返回分时数据，请检查代码或稍后重试")
    points = []
    for line in data["trends"]:
        parts = line.split(",")
        if len(parts) < 6:
            continue
        try:
            points.append({
                "time": parts[0][-8:],
                "price": float(parts[1]),
                "avg": float(parts[2]),
                "volume": float(parts[5])
            })
        except (ValueError, TypeError):
            continue
    if not points:
        raise RuntimeError("分时数据为空或格式发生变化")
    latest = points[-1]
    previous = points[-2] if len(points) > 1 else latest
    return {
        "symbol": code,
        "name": data.get("name") or code,
        "price": latest["price"],
        "avg_price": latest["avg"],
        "previous_price": previous["price"],
        "points": points,
        "source": "东方财富公开分时接口",
        "updated_at": latest["time"]
    }
