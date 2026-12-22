"""NSE stock analysis + ₹1 paper-trading notifier.

This program DOES NOT place real orders. It simulates a ₹1 position using
fractional units for learning/testing only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "paper_state.json"
ENV_FILE = BASE_DIR / ".env"
IST = ZoneInfo("Asia/Kolkata")

# A compact watchlist of relatively well-known NSE-listed companies.
# This is a watchlist, not a recommendation to buy these shares.
WATCHLIST = [
    "RELIANCE.NS",
    "TCS.NS",
    "INFY.NS",
    "HDFCBANK.NS",
    "ICICIBANK.NS",
    "SBIN.NS",
    "ITC.NS",
    "LT.NS",
    "BHARTIARTL.NS",
    "AXISBANK.NS",
    "MARUTI.NS",
    "SUNPHARMA.NS",
]

PAPER_AMOUNT_INR = 1.00
TAKE_PROFIT_PCT = 2.0
STOP_LOSS_PCT = 1.0
MAX_HOLDING_SESSIONS = 5
CHECK_AFTER = dtime(16, 30)  # After the NSE cash-market close.


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return {"position": None, "last_processed_date": None}
    try:
        with STATE_FILE.open("r", encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            raise ValueError("State file must contain a JSON object")
        state.setdefault("position", None)
        state.setdefault("last_processed_date", None)
        return state
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(
            f"Cannot read {STATE_FILE.name}: {exc}. Back it up, then fix or remove it."
        ) from exc


def save_state(state: dict[str, Any]) -> None:
    temp_file = STATE_FILE.with_suffix(".tmp")
    with temp_file.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    temp_file.replace(STATE_FILE)


def notify(message: str) -> None:
    """Send configured WhatsApp and/or Telegram notifications."""
    print("\n" + message + "\n")
    sent = False

    # Twilio WhatsApp. Use Body only during an open 24-hour customer-service
    # window; set TWILIO_CONTENT_SID to use an approved WhatsApp template instead.
    twilio_sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    twilio_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    wa_from = os.getenv("TWILIO_WHATSAPP_FROM", "").strip()
    wa_to = os.getenv("TWILIO_WHATSAPP_TO", "").strip()
    content_sid = os.getenv("TWILIO_CONTENT_SID", "").strip()
    twilio_values = [twilio_sid, twilio_token, wa_from, wa_to]

    if any(twilio_values) or content_sid:
        missing = [
            name for name, value in [
                ("TWILIO_ACCOUNT_SID", twilio_sid),
                ("TWILIO_AUTH_TOKEN", twilio_token),
                ("TWILIO_WHATSAPP_FROM", wa_from),
                ("TWILIO_WHATSAPP_TO", wa_to),
            ] if not value
        ]
        if missing:
            print(
                "WhatsApp is not fully configured. Missing: " + ", ".join(missing),
                file=sys.stderr,
            )
        else:
            def whatsapp_address(value: str) -> str:
                value = value.strip()
                return value if value.startswith("whatsapp:") else f"whatsapp:{value}"

            payload = {
                "From": whatsapp_address(wa_from),
                "To": whatsapp_address(wa_to),
            }
            if content_sid:
                payload["ContentSid"] = content_sid
                payload["ContentVariables"] = json.dumps({"1": message})
            else:
                payload["Body"] = message

            url = (
                "https://api.twilio.com/2010-04-01/Accounts/"
                f"{twilio_sid}/Messages.json"
            )
            try:
                response = requests.post(
                    url,
                    data=payload,
                    auth=(twilio_sid, twilio_token),
                    timeout=20,
                )
                if not response.ok:
                    try:
                        detail = response.json().get("message", response.text)
                    except ValueError:
                        detail = response.text
                    raise RuntimeError(f"Twilio HTTP {response.status_code}: {detail}")
                result = response.json()
                print(
                    "WhatsApp message accepted by Twilio "
                    f"(message SID: {result.get('sid', 'not returned')}, "
                    f"status: {result.get('status', 'unknown')})."
                )
                sent = True
            except (requests.RequestException, RuntimeError, ValueError) as exc:
                print(f"WhatsApp notification failed: {exc}", file=sys.stderr)

    # Telegram remains available as an optional second channel.
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat_id:
        url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        try:
            response = requests.post(
                url,
                json={"chat_id": tg_chat_id, "text": message},
                timeout=15,
            )
            response.raise_for_status()
            result = response.json()
            if not result.get("ok"):
                raise RuntimeError(result.get("description", "Telegram API error"))
            print("Telegram notification sent.")
            sent = True
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            print(f"Telegram notification failed: {exc}", file=sys.stderr)

    if not sent and not any(twilio_values) and not content_sid and not (tg_token and tg_chat_id):
        print("No notification service configured; message shown in this window only.")


def fetch_history(symbol: str) -> pd.DataFrame | None:
    """Fetch daily adjusted history. Yahoo data may be delayed or incomplete."""
    try:
        frame = yf.Ticker(symbol).history(
            period="6mo",
            interval="1d",
            auto_adjust=True,
            actions=False,
        )
        if frame is None or frame.empty or "Close" not in frame.columns:
            print(f"No price data for {symbol}")
            return None
        frame = frame.dropna(subset=["Close"]).copy()
        if len(frame) < 55:
            print(f"Not enough history for {symbol}")
            return None
        frame["Close"] = pd.to_numeric(frame["Close"], errors="coerce")
        frame = frame.dropna(subset=["Close"])
        return frame
    except Exception as exc:  # yfinance can raise several provider-specific errors.
        print(f"Data fetch failed for {symbol}: {exc}")
        return None


def analyse(frame: pd.DataFrame) -> dict[str, float | bool]:
    close = frame["Close"].astype(float)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()

    delta = close.diff()
    average_gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    average_loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = average_gain / average_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    rsi = rsi.fillna(100)

    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    macd_signal = macd.ewm(span=9, adjust=False).mean()
    macd_hist = macd - macd_signal

    last_close = float(close.iloc[-1])
    last_ema20 = float(ema20.iloc[-1])
    last_ema50 = float(ema50.iloc[-1])
    last_rsi = float(rsi.iloc[-1])
    last_macd_hist = float(macd_hist.iloc[-1])

    conditions = {
        "price_above_ema20": last_close > last_ema20,
        "ema20_above_ema50": last_ema20 > last_ema50,
        "rsi_in_bullish_band": 50 <= last_rsi <= 68,
        "macd_histogram_positive": last_macd_hist > 0,
    }
    score = sum(conditions.values())
    return {
        "close": last_close,
        "ema20": last_ema20,
        "ema50": last_ema50,
        "rsi": last_rsi,
        "macd_hist": last_macd_hist,
        "score": float(score),
        "signal": score == 4,
    }


def latest_session_date(frame: pd.DataFrame) -> date:
    stamp = pd.Timestamp(frame.index[-1])
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert(IST)
    return stamp.date()


def holding_sessions(frame: pd.DataFrame, entry_date: str) -> int:
    entry_day = date.fromisoformat(entry_date)
    dates = [latest_session_date(frame.iloc[[i]]) for i in range(len(frame))]
    return max(0, sum(1 for day in dates if day > entry_day))


def money(value: float) -> str:
    return f"₹{value:,.4f}"


def run_session(expected_date: date | None = None, force: bool = False) -> bool:
    """Run one daily paper-trading cycle. Returns True when a session is processed."""
    state = load_state()
    frames: dict[str, pd.DataFrame] = {}
    analyses: dict[str, dict[str, float | bool]] = {}

    for symbol in WATCHLIST:
        frame = fetch_history(symbol)
        if frame is None:
            continue
        session_day = latest_session_date(frame)
        if expected_date is not None and session_day != expected_date:
            continue
        frames[symbol] = frame
        analyses[symbol] = analyse(frame)

    if not frames:
        print("No fresh market data found. The bot will try again at its next scheduled check.")
        return False

    session_day = max(latest_session_date(frame) for frame in frames.values())
    previous = state.get("last_processed_date")
    if not force and previous == session_day.isoformat():
        print(f"Today's session ({session_day}) has already been processed.")
        return True

    position = state.get("position")
    if position:
        symbol = position["symbol"]
        if symbol not in frames:
            frame = fetch_history(symbol)
            if frame is None or latest_session_date(frame) != session_day:
                print(f"Could not obtain fresh closing price for open position {symbol}.")
                return False
            frames[symbol] = frame
        frame = frames[symbol]
        current_price = float(frame["Close"].iloc[-1])
        entry_price = float(position["entry_price"])
        virtual_units = float(position["virtual_units"])
        current_value = virtual_units * current_price
        pnl = current_value - PAPER_AMOUNT_INR
        pnl_pct = (current_price / entry_price - 1) * 100
        sessions = holding_sessions(frame, position["entry_date"])

        exit_reason = None
        if pnl_pct >= TAKE_PROFIT_PCT:
            exit_reason = f"take-profit level reached (+{TAKE_PROFIT_PCT:.1f}%)"
        elif pnl_pct <= -STOP_LOSS_PCT:
            exit_reason = f"stop-loss level reached (-{STOP_LOSS_PCT:.1f}%)"
        elif sessions >= MAX_HOLDING_SESSIONS:
            exit_reason = f"maximum holding period reached ({MAX_HOLDING_SESSIONS} sessions)"

        if exit_reason:
            notify(
                "PAPER POSITION CLOSED\n"
                f"Stock: {symbol}\n"
                f"Entry: {money(entry_price)}\n"
                f"Latest close: {money(current_price)}\n"
                f"Simulated value: {money(current_value)}\n"
                f"Profit/Loss: {money(pnl)} ({pnl_pct:+.2f}%)\n"
                f"Reason: {exit_reason}\n"
                "Gross simulated P/L; excludes taxes, brokerage, spread and slippage. Not a real order."
            )
            state["position"] = None
        else:
            notify(
                "PAPER POSITION UPDATE\n"
                f"Stock: {symbol}\n"
                f"Entry: {money(entry_price)}\n"
                f"Latest close: {money(current_price)}\n"
                f"Simulated value: {money(current_value)}\n"
                f"Profit/Loss: {money(pnl)} ({pnl_pct:+.2f}%)\n"
                f"Trading sessions elapsed: {sessions}\n"
                "Gross simulated P/L; excludes taxes, brokerage, spread and slippage.\n"
                "The bot will check again after the next market close."
            )

        state["last_processed_date"] = session_day.isoformat()
        save_state(state)
        return True

    candidates = []
    for symbol, result in analyses.items():
        if result["signal"]:
            candidates.append((symbol, result))

    if not candidates:
        notify(
            f"DAILY STOCK SCAN — {session_day}\n"
            "No watchlist stock met all four test conditions today.\n"
            "No paper position was opened. No actual investment was made."
        )
        state["last_processed_date"] = session_day.isoformat()
        save_state(state)
        return True

    # Prefer the candidate with the strongest RSI trend confirmation, not an investment ranking.
    symbol, result = max(candidates, key=lambda item: float(item[1]["rsi"]))
    entry_price = float(result["close"])
    virtual_units = PAPER_AMOUNT_INR / entry_price
    state["position"] = {
        "symbol": symbol,
        "entry_price": entry_price,
        "entry_date": session_day.isoformat(),
        "virtual_units": virtual_units,
        "paper_amount_inr": PAPER_AMOUNT_INR,
    }
    state["last_processed_date"] = session_day.isoformat()
    save_state(state)

    notify(
        "NEW PAPER POSITION OPENED\n"
        f"Stock: {symbol}\n"
        f"Simulated investment: {money(PAPER_AMOUNT_INR)}\n"
        f"Entry closing price: {money(entry_price)}\n"
        f"Virtual fractional quantity: {virtual_units:.8f}\n"
        f"Test indicators: EMA20 {money(float(result['ema20']))}, "
        f"EMA50 {money(float(result['ema50']))}, RSI {float(result['rsi']):.1f}, "
        f"MACD histogram {float(result['macd_hist']):.4f}\n"
        f"Test exit: +{TAKE_PROFIT_PCT:.1f}% target, -{STOP_LOSS_PCT:.1f}% stop, "
        f"or {MAX_HOLDING_SESSIONS} trading sessions.\n"
        "This is a simulated fractional position, not a real order.\n"
        "P/L is gross and excludes taxes, brokerage, spread and slippage."
    )
    return True


def run_once() -> int:
    # Manual run uses the most recent available daily candle, even on a weekend.
    try:
        run_session(expected_date=None, force=False)
        return 0
    except Exception as exc:
        print(f"Bot error: {exc}", file=sys.stderr)
        return 1


def run_loop() -> int:
    print("NSE ₹1 PAPER-TRADING BOT is running.")
    print("It checks once per trading day after 4:30 PM India time.")
    print("Keep this window open. Press Ctrl+C to stop.\n")
    attempted_date: date | None = None
    while True:
        now = datetime.now(IST)
        today = now.date()
        if now.weekday() < 5 and now.time() >= CHECK_AFTER and attempted_date != today:
            try:
                processed = run_session(expected_date=today, force=False)
                if processed:
                    attempted_date = today
                elif now.time() >= dtime(20, 0):
                    # Avoid retrying indefinitely on exchange holidays or unavailable data.
                    attempted_date = today
            except Exception as exc:
                print(f"Bot error: {exc}", file=sys.stderr)
            time.sleep(600)
        else:
            time.sleep(30)


def main() -> int:
    load_dotenv(ENV_FILE)
    parser = argparse.ArgumentParser(description="NSE stock paper-trading analysis bot")
    parser.add_argument(
        "--once",
        action="store_true",
        help="run one analysis cycle immediately using the latest available daily prices",
    )
    parser.add_argument(
        "--test-notification",
        action="store_true",
        help="send a test notification without analysing or changing a paper position",
    )
    args = parser.parse_args()
    if args.test_notification:
        notify(
            "STOCK BOT TEST\n"
            "WhatsApp notification setup is working.\n"
            "This is a test message; no stock trade was placed."
        )
        return 0
    return run_once() if args.once else run_loop()


if __name__ == "__main__":
    raise SystemExit(main())
