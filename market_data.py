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
        total=1, connect=1, read=1, status=1, backoff_factor=0.4,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]), raise_on_status=False,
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
        response = session.get(EASTMONEY_URL, params=params, headers=HEADERS, timeout=(5, 12))
    response.raise_for_status()
    data = response.json().get("data")
    if not data or not data.get("trends"):
        raise ValueError("东方财富未返回有效分时数据")
    points = []
    for line in data["trends"]:
        parts = line.split(",")
        if len(parts) < 6:
            continue
        try:
            points.append({
                "time": parts[0][-8:], "price": float(parts[1]),
                "avg": float(parts[2]), "volume": float(parts[3])
            })
        except (ValueError, TypeError):
            continue
    if not points:
        raise ValueError("东方财富分时数据为空或格式发生变化")
    latest = points[-1]
    return {
        "symbol": code, "name": data.get("name") or code,
        "price": latest["price"], "avg_price": latest["avg"],
        "previous_price": points[-2]["price"] if len(points) > 1 else latest["price"],
        "points": points, "source": "东方财富", "updated_at": latest["time"]
    }


def _parse_tencent(code):
    prefix = "sh" if code.startswith(("5", "6", "9")) else "sz"
    tcode = prefix + code
    params = {"_var": "min_data_" + tcode, "code": tcode}
    headers = dict(HEADERS)
    headers["Referer"] = "https://gu.qq.com/"
    with _session() as session:
        response = session.get(TENCENT_URL, params=params, headers=headers, timeout=(5, 12))
    response.raise_for_status()
    body = response.text.strip()
    if "=" in body and not body.lstrip().startswith("{"):
        body = body.split("=", 1)[1].strip()
    payload = json.loads(body.rstrip(";").strip())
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
    cumulative_volume = 0.0
    cumulative_turnover = 0.0
    for row in raw_rows:
        parts = row.split()
        if len(parts) < 3:
            continue
        try:
            time_text, price, cumulative_volume_now = parts[0], float(parts[1]), float(parts[2])
        except (ValueError, TypeError):
            continue
        if price <= 0:
            continue
        delta_volume = max(0.0, cumulative_volume_now - previous_cumulative_volume)
        previous_cumulative_volume = cumulative_volume_now
        if delta_volume:
            cumulative_volume += delta_volume
            cumulative_turnover += price * delta_volume
        average = cumulative_turnover / cumulative_volume if cumulative_volume else price
        points.append({
            "time": time_text[-5:], "price": price,
            "avg": average, "volume": delta_volume
        })
    if not points:
        raise ValueError("腾讯分时数据无法解析")
    latest = points[-1]
    return {
        "symbol": code, "name": name, "price": latest["price"],
        "avg_price": latest["avg"],
        "previous_price": points[-2]["price"] if len(points) > 1 else latest["price"],
        "points": points, "source": "腾讯财经（东方财富备用）",
        "updated_at": latest["time"]
    }


def fetch_intraday(symbol: str):
    code, secid = normalize_symbol(symbol)
    try:
        result = _parse_eastmoney(code, secid)
        LOGGER.info("Intraday source=Eastmoney symbol=%s", code)
        return result
    except Exception as exc:
        eastmoney_error_type = type(exc).__name__
        LOGGER.warning(
            "Eastmoney intraday failed for %s: %s; trying Tencent fallback", code, exc
        )

    try:
        result = _parse_tencent(code)
        LOGGER.info("Intraday source=Tencent fallback symbol=%s", code)
        return result
    except Exception as exc:
        tencent_error_type = type(exc).__name__
        LOGGER.exception("Tencent fallback failed for %s", code)
        raise MarketDataUnavailable(
            "东方财富和腾讯行情源均不可用；已停止生成交易信号。"
            f" 东方财富：{eastmoney_error_type}；腾讯：{tencent_error_type}。请稍后重试。"
        ) from exc


EASTMONEY_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


def _parse_eastmoney_history(code, secid, period, limit):
    params = {
        "secid": secid, "klt": str(period), "fqt": "1",
        "lmt": str(limit), "end": "20500101",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
    }
    with _session() as session:
        response = session.get(
            EASTMONEY_KLINE_URL, params=params, headers=HEADERS, timeout=(5, 20)
        )
    response.raise_for_status()
    data = response.json().get("data")
    if not data or not data.get("klines"):
        raise ValueError("东方财富历史K线未返回有效数据")
    bars = []
    for line in data["klines"]:
        parts = line.split(",")
        if len(parts) < 7:
            continue
        try:
            bars.append({
                "time": parts[0], "open": float(parts[1]),
                "close": float(parts[2]), "high": float(parts[3]),
                "low": float(parts[4]), "volume": float(parts[5]),
                "amount": float(parts[6]),
            })
        except (ValueError, TypeError):
            continue
    if not bars:
        raise ValueError("东方财富历史K线格式无法识别")
    return {"symbol": code, "name": data.get("name") or code,
            "period": period, "bars": bars,
            "source": "东方财富历史K线（前复权）"}


def _parse_tencent_history(code, period, limit):
    prefix = "sh" if code.startswith(("5", "6", "9")) else "sz"
    tcode = prefix + code
    period_key = {1: "m1", 5: "m5", 15: "m15", 30: "m30", 60: "m60"}[period]
    # 腾讯分钟K线最多取最近320根；正确参数格式为 code,period,,count。
    count = max(1, min(int(limit), 320))
    param = f"{tcode},{period_key},,{count}"
    hosts = [
        "https://web.ifzq.gtimg.cn",
        "https://proxy.finance.qq.com/ifzqgtimg",
        "https://ifzq.gtimg.cn",
    ]
    errors = []
    payload = None
    used_host = None
    for host in hosts:
        try:
            headers = dict(HEADERS)
            headers["Referer"] = "https://gu.qq.com/"
            with _session() as session:
                response = session.get(
                    host + "/appstock/app/kline/mkline",
                    params={"param": param}, headers=headers, timeout=(8, 20)
                )
            response.raise_for_status()
            candidate = response.json()
            data = candidate.get("data") if isinstance(candidate, dict) else None
            node = data.get(tcode) if isinstance(data, dict) else None
            rows = node.get(period_key) if isinstance(node, dict) else None
            if isinstance(rows, list) and rows:
                payload = candidate
                used_host = host
                break
            errors.append(f"{host}: 返回中没有 data.{tcode}.{period_key} 分钟数组")
        except Exception as exc:
            errors.append(f"{host}: {type(exc).__name__}: {exc}")
    if payload is None:
        raise ValueError("腾讯分钟K线三个入口均无有效数据；" + " | ".join(errors))

    node = payload["data"][tcode]
    rows = node[period_key]
    bars = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        try:
            # 腾讯行结构：[时间,开,收,高,低,成交量(手/股),...,换手率基点]
            open_price = float(row[1])
            close_price = float(row[2])
            high_price = float(row[3])
            low_price = float(row[4])
            volume = float(row[5])
            if min(open_price, close_price, high_price, low_price) <= 0:
                continue
            bars.append({
                "time": str(row[0]),
                "open": open_price, "close": close_price,
                "high": high_price, "low": low_price,
                "volume": volume,
                "amount": 0.0,
            })
        except (ValueError, TypeError, IndexError):
            continue
    if not bars:
        raise ValueError(
            f"腾讯分钟K线 {tcode} {period_key} 返回{len(rows)}行，但没有可解析的有效OHLC数据"
        )
    return {
        "symbol": code, "name": code, "period": period, "bars": bars,
        "source": f"腾讯财经分钟K线（备用源，未复权，{used_host}）"
    }

def fetch_history(symbol: str, period: int = 5, limit: int = 1000):
    """Fetch adjusted historical OHLCV candles with Eastmoney/Tencent fallback."""
    code, secid = normalize_symbol(symbol)
    if period not in (1, 5, 15, 30, 60):
        raise ValueError("K线周期仅支持1、5、15、30、60分钟")
    limit = max(100, min(int(limit), 1000))
    try:
        result = _parse_eastmoney_history(code, secid, period, limit)
        LOGGER.info("Historical K-line source=Eastmoney symbol=%s period=%s bars=%s",
                    code, period, len(result["bars"]))
        return result
    except Exception as exc:
        LOGGER.warning(
            "Eastmoney historical K-line failed for %s period=%s: %s; trying Tencent",
            code, period, exc
        )
    try:
        result = _parse_tencent_history(code, period, limit)
        LOGGER.info("Historical K-line source=Tencent fallback symbol=%s period=%s bars=%s",
                    code, period, len(result["bars"]))
        return result
    except Exception as exc:
        LOGGER.exception("Tencent historical K-line fallback failed for %s", code)
        raise MarketDataUnavailable(
            "东方财富历史K线不可用，腾讯历史K线备用源也未能获取数据；"
            "请稍后重试。详情：" + type(exc).__name__
        ) from exc
