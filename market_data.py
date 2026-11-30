"""Eastmoney intraday quote adapter. No API key required; upstream availability may vary."""
import logging
import re

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE = "https://push2.eastmoney.com/api/qt/stock/trends2/get"
LOGGER = logging.getLogger(__name__)

# More browser-like headers: direct browser navigation works, while datacenter
# requests may be treated differently by the upstream service.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://quote.eastmoney.com/",
    "Origin": "https://quote.eastmoney.com",
    "Connection": "keep-alive",
}

def _session():
    retry = Retry(
        total=2,
        connect=2,
        read=1,
        status=2,
        backoff_factor=0.6,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
        raise_on_status=False,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session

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
    try:
        with _session() as session:
            response = session.get(
                BASE, params=params, headers=HEADERS, timeout=(5, 15)
            )
        response.raise_for_status()
        payload = response.json()
    except requests.HTTPError:
        LOGGER.exception(
            "Eastmoney HTTP error: status=%s url=%s body=%s",
            response.status_code, response.url, response.text[:500]
        )
        raise
    except requests.RequestException:
        LOGGER.exception("Eastmoney request failed for %s", secid)
        raise

    data = payload.get("data")
    if not data or not data.get("trends"):
        LOGGER.warning("Eastmoney returned no trends for %s: %s", secid, str(payload)[:500])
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
                "volume": float(parts[3])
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
