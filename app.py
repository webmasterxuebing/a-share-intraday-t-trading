from flask import Flask, jsonify, render_template, request
from market_data import fetch_intraday
from strategy import analyze
import os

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
    except Exception as exc:
        return jsonify({"error": str(exc), "symbol": symbol}), 502

@app.get("/health")
def health():
    return jsonify({"status": "ok"})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
