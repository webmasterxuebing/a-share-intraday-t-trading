"""Intraday data adapter: Eastmoney primary, Tencent fallback.

Both providers are unofficial public endpoints. Validate the broker quote before
trading; provider availability, latency and field semantics can change.
"""
import json
import logging
import re

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

EASTMONEY_URL = "https://push2.eastmoney.com/api/qt/stock/trends2/get"
TENCENT_URL = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
LOGGER = logging.getLogger(__name__)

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


class MarketDataUnavailable(Exception):
    """Raised only when both intraday providers fail."""


def _session():
    retry = Retry(
        total=1,
        connect=1,
        read=1,
        status=1,
        backoff_factor=0.4,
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


def _parse_eastmoney(code, secid):
    params = {
        "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
        "fields2": "f51,f52,f53,f54,f55,f56",
        "secid": secid, "ndays": "1", "iscr": "0"
    }
    with _session() as session:
        response = session.get(
            EASTMONEY_URL, params=params, headers=HEADERS, timeout=(5, 12)
        )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data")
    if not data or not data.get("trends"):
        raise ValueError("东方财富未返回有效分时数据")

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
        raise ValueError("东方财富分时数据为空或格式发生变化")
    latest = points[-1]
    return {
        "symbol": code,
        "name": data.get("name") or code,
        "price": latest["price"],
        "avg_price": latest["avg"],
        "previous_price": points[-2]["price"] if len(points) > 1 else latest["price"],
        "points": points,
        "source": "东方财富",
        "updated_at": latest["time"]
    }


def _parse_tencent(code):
    # Tencent's minute endpoint expects sh/sz-prefixed symbols.
    prefix = "sh" if code.startswith(("5", "6", "9")) else "sz"
    tcode = prefix + code
    params = {"_var": "min_data_" + tcode, "code": tcode}
    headers = dict(HEADERS)
    headers["Referer"] = "https://gu.qq.com/"
    with _session() as session:
        response = session.get(
            TENCENT_URL, params=params, headers=headers, timeout=(5, 12)
        )
    response.raise_for_status()

    body = response.text.strip()
    # Endpoint may return JSONP-style assignment: min_data_sh600519={...};
    if "=" in body and not body.lstrip().startswith("{"):
        body = body.split("=", 1)[1].strip()
    body = body.rstrip(";").strip()
    payload = json.loads(body)
    if payload.get("code") != 0:
        raise ValueError("腾讯分时接口返回非成功状态")
    node = (payload.get("data") or {}).get(tcode)
    if not node:
        raise ValueError("腾讯分时接口没有该股票的数据")

    raw_rows = (node.get("data") or {}).get("data") or []
    quote = (node.get("qt") or {}).get(tcode) or []
    if not raw_rows:
        raise ValueError("腾讯分时数据为空")

    name = quote[1] if len(quote) > 1 and quote[1] else code
    points = []
    previous_cumulative_volume = 0.0
    cumulative_turnover = 0.0
    cumulative_volume = 0.0

    for row in raw_rows:
        parts = row.split()
        if len(parts) < 3:
            continue
        try:
            time_text = parts[0]
            price = float(parts[1])
            cumulative_volume_now = float(parts[2])
        except (ValueError, TypeError):
            continue
        if price <= 0:
            continue

        # Tencent minute rows contain cumulative volume. Convert it to per-minute
        # volume; volume units cancel when computing the volume-weighted average.
        delta_volume = max(0.0, cumulative_volume_now - previous_cumulative_volume)
        previous_cumulative_volume = cumulative_volume_now
        if delta_volume > 0:
            cumulative_volume += delta_volume
            cumulative_turnover += price * delta_volume
        average = cumulative_turnover / cumulative_volume if cumulative_volume else price

        points.append({
            "time": time_text[-5:],
            "price": price,
            "avg": average,
            "volume": delta_volume
        })

    if not points:
        raise ValueError("腾讯分时数据无法解析")
    latest = points[-1]
    return {
        "symbol": code,
        "name": name,
        "price": latest["price"],
        "avg_price": latest["avg"],
        "previous_price": points[-2]["price"] if len(points) > 1 else latest["price"],
        "points": points,
        "source": "腾讯财经（东方财富备用）",
        "updated_at": latest["time"]
    }


def fetch_intraday(symbol: str):
    code, secid = normalize_symbol(symbol)
    try:
        result = _parse_eastmoney(code, secid)
        LOGGER.info("Intraday source=Eastmoney symbol=%s", code)
        return result
    except Exception as eastmoney_error:
        LOGGER.warning(
            "Eastmoney intraday failed for %s: %s; trying Tencent fallback",
            code, eastmoney_error
        )

    try:
        result = _parse_tencent(code)
        LOGGER.info("Intraday source=Tencent fallback symbol=%s", code)
        return result
    except Exception as tencent_error:
        LOGGER.exception("Tencent fallback failed for %s", code)
        raise MarketDataUnavailable(
            "东方财富和腾讯行情源均不可用；已停止生成交易信号。"
            f" 东方财富：{type(eastmoney_error).__name__}；"
            f" 腾讯：{type(tencent_error).__name__}。请稍后重试。"
        ) from tencent_error
