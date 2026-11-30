from flask import Flask, jsonify, render_template, request
from market_data import fetch_intraday, fetch_history, MarketDataUnavailable
from strategy import analyze, replay_history
import os
import requests

app = Flask(__name__)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/analyze")
def api_analyze():
    symbol = request.args.get("symbol", "600519").strip()
    try:
        shares = max(0, int(request.args.get("shares", "0")))
        sellable = max(0, int(request.args.get("sellable", "0")))
        avg_cost = max(0.0, float(request.args.get("cost", "0")))
        max_qty = max(100, int(request.args.get("max_qty", "500")))
        interval = max(1, min(60, int(request.args.get("interval", "10"))))
    except ValueError:
        return jsonify({"error": "持仓、成本、数量参数格式不正确"}), 400

    try:
        market = fetch_intraday(symbol)
        result = analyze(market, shares, sellable, avg_cost, max_qty)
        result["refresh_seconds"] = interval
        return jsonify(result)
    except MarketDataUnavailable as exc:
        app.logger.warning("All intraday providers unavailable for %s: %s", symbol, exc)
        return jsonify({"error": str(exc), "symbol": symbol, "market_available": False}), 503
    except requests.RequestException:
        app.logger.exception("Unexpected market network error for %s", symbol)
        return jsonify({
            "error": "行情网络请求失败，已停止生成交易信号，请稍后重试。",
            "symbol": symbol, "market_available": False
        }), 503
    except ValueError as exc:
        return jsonify({"error": str(exc), "symbol": symbol, "market_available": False}), 400
    except Exception:
        app.logger.exception("行情分析失败")
        return jsonify({
            "error": "行情数据解析或分析失败，已停止生成交易信号，请稍后重试。",
            "symbol": symbol, "market_available": False
        }), 502


@app.get("/api/history")
def api_history():
    symbol = request.args.get("symbol", "600519").strip()
    try:
        period = int(request.args.get("period", "5"))
        qty = int(request.args.get("qty", "100"))
        mode = request.args.get("mode", "-T").strip()
        if mode not in ("+T", "-T"):
            return jsonify({"error": "回测方向仅支持 +T 或 -T"}), 400
        history = fetch_history(symbol, period=period, limit=1000)
        replay = replay_history(history["bars"], qty=qty, mode=mode)
        return jsonify({
            "symbol": history["symbol"],
            "name": history["name"],
            "period": history["period"],
            "source": history["source"],
            "bars": replay["bars"],
            "backtest": replay["backtest"],
        })
    except MarketDataUnavailable as exc:
        app.logger.warning("Historical data sources unavailable for %s: %s", symbol, exc)
        return jsonify({"error": str(exc), "symbol": symbol, "history_available": False}), 503
    except ValueError as exc:
        return jsonify({"error": str(exc), "symbol": symbol}), 400
    except requests.RequestException:
        app.logger.exception("Historical K-line request failed for %s", symbol)
        return jsonify({"error": "历史K线数据源连接失败，已尝试备用源，请稍后重试。", "symbol": symbol}), 503
    except Exception:
        app.logger.exception("Historical backtest failed for %s", symbol)
        return jsonify({"error": "历史回测计算失败，请稍后重试。"}), 500


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
