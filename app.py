from __future__ import annotations

import importlib.util
import csv
import io
import math
import json
import hashlib
import hmac
import secrets
from fastapi import Header
import os
import re
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time as dtime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

try:
    import yfinance as yf
except Exception:
    yf = None

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
EVENTS_FILE = BASE_DIR / "chat_app_events.json"
SCAN_CACHE_FILE = BASE_DIR / "chat_app_scan_cache.json"
VIRTUAL_PORTFOLIO_FILE = BASE_DIR / "virtual_portfolio.json"
VIRTUAL_PORTFOLIO_LOCK = threading.RLock()
VIRTUAL_STARTING_CASH = 100000.0
IST = ZoneInfo("Asia/Kolkata")
TROY_OZ_TO_GRAMS = 31.1034768

DEFAULT_STOCKS = [
    "RELIANCE.NS", "TCS.NS", "INFY.NS", "HDFCBANK.NS",
    "ICICIBANK.NS", "SBIN.NS", "ITC.NS", "LT.NS",
    "BHARTIARTL.NS", "AXISBANK.NS", "MARUTI.NS", "SUNPHARMA.NS",
]

# NSE publishes separate official CSV files for main-board equity and SME Emerge.
# The universe is refreshed weekly and cached locally; the app scans stock batches
# so a full 2,000+ symbol universe is never requested from Yahoo in one burst.
NSE_MAIN_EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_SME_EQUITY_URL = "https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"
NSE_EXCLUSION_URLS = {
    "ETF": "https://nsearchives.nseindia.com/content/equities/eq_etfseclist.csv",
    "INVIT": "https://nsearchives.nseindia.com/content/equities/INVITS_L.csv",
    "REIT": "https://nsearchives.nseindia.com/content/equities/REITS_L.csv",
}
STOCK_UNIVERSE_FILE = BASE_DIR / "nse_stock_universe.json"
STOCK_BATCH_FILE = BASE_DIR / "stock_scan_cursor.json"
FOREX_BATCH_FILE = BASE_DIR / "forex_scan_cursor.json"
STOCK_UNIVERSE_STALE_DAYS = 7
STOCK_BATCH_SIZE = 30
FOREX_BATCH_SIZE = 15

# Yahoo Finance currency symbols. This includes major, commonly followed crosses,
# and several USD/exotic pairs. Data availability varies by instrument/provider.
FOREX_LABELS: dict[str, str] = {
    "USDINR=X": "USD/INR", "JPY=X": "USD/JPY", "CAD=X": "USD/CAD", "CHF=X": "USD/CHF",
    "EURUSD=X": "EUR/USD", "GBPUSD=X": "GBP/USD", "AUDUSD=X": "AUD/USD", "NZDUSD=X": "NZD/USD",
    "EURJPY=X": "EUR/JPY", "GBPJPY=X": "GBP/JPY", "EURGBP=X": "EUR/GBP",
    "EURCAD=X": "EUR/CAD", "EURSEK=X": "EUR/SEK", "EURCHF=X": "EUR/CHF", "EURAUD=X": "EUR/AUD", "EURNZD=X": "EUR/NZD",
    "EURINR=X": "EUR/INR", "GBPINR=X": "GBP/INR",
    "GBPEUR=X": "GBP/EUR", "GBPAUD=X": "GBP/AUD", "GBPCAD=X": "GBP/CAD", "GBPCHF=X": "GBP/CHF", "GBPBRL=X": "GBP/BRL", "GBPCNY=X": "GBP/CNY",
    "AUDGBP=X": "AUD/GBP", "AUDJPY=X": "AUD/JPY", "AUDNZD=X": "AUD/NZD", "AUDCAD=X": "AUD/CAD", "AUDCHF=X": "AUD/CHF",
    "NZDJPY=X": "NZD/JPY", "NZDCAD=X": "NZD/CAD", "NZDCHF=X": "NZD/CHF", "CADJPY=X": "CAD/JPY", "CHFJPY=X": "CHF/JPY",
    "CNY=X": "USD/CNY", "HKD=X": "USD/HKD", "SGD=X": "USD/SGD", "MXN=X": "USD/MXN", "KRW=X": "USD/KRW",
    "ZAR=X": "USD/ZAR", "BRL=X": "USD/BRL", "RUB=X": "USD/RUB", "TRY=X": "USD/TRY", "SEK=X": "USD/SEK",
    "NOK=X": "USD/NOK", "DKK=X": "USD/DKK", "HUF=X": "USD/HUF", "ILS=X": "USD/ILS", "THB=X": "USD/THB",
    "PHP=X": "USD/PHP", "IDR=X": "USD/IDR", "MYR=X": "USD/MYR", "PLN=X": "USD/PLN",
}
FOREX_WATCHLIST = list(dict.fromkeys(FOREX_LABELS.keys()))

GOLD_WATCHLIST = [
    "GC=F", "GOLDBEES.NS", "SI=F",
]

STOCK_UNIVERSE: list[dict[str, str]] = []
STOCK_NAME_BY_SYMBOL: dict[str, str] = {}
STOCK_UNIVERSE_UPDATED_AT: str | None = None
STOCK_UNIVERSE_SOURCE: str | None = None
STOCK_UNIVERSE_STATUS = "Using starter NSE watchlist; full NSE list has not synced yet."
STOCK_UNIVERSE_LOCK = threading.Lock()
STOCK_CURSOR_LOCK = threading.Lock()
FOREX_CURSOR_LOCK = threading.Lock()

COMPANY_NAMES: dict[str, str] = {
    # NSE Stocks
    "RELIANCE.NS": "Reliance Industries",
    "TCS.NS": "Tata Consultancy Services",
    "INFY.NS": "Infosys",
    "HDFCBANK.NS": "HDFC Bank",
    "ICICIBANK.NS": "ICICI Bank",
    "SBIN.NS": "State Bank of India",
    "ITC.NS": "ITC",
    "LT.NS": "Larsen & Toubro",
    "BHARTIARTL.NS": "Bharti Airtel",
    "AXISBANK.NS": "Axis Bank",
    "MARUTI.NS": "Maruti Suzuki",
    "SUNPHARMA.NS": "Sun Pharmaceutical",
    # Forex labels are populated from FOREX_LABELS below.
    # Gold & Metals
    "GC=F": "Gold Futures (USD / oz)",
    "GOLDBEES.NS": "Nippon India Gold ETF",
    "SI=F": "Silver Futures (USD / oz)",
}

DISPLAY_LABELS: dict[str, str] = {
    # Forex labels are merged from FOREX_LABELS below.
    "GC=F": "GOLD (XAU)",
    "GOLDBEES.NS": "GOLDBEES",
    "SI=F": "SILVER (XAG)",
}

DISPLAY_LABELS.update(FOREX_LABELS)
for _fx_symbol, _fx_label in FOREX_LABELS.items():
    COMPANY_NAMES[_fx_symbol] = _fx_label.replace("/", " / ")


SYMBOL_ALIASES: list[tuple[str, str]] = [
    # Longer / more specific first
    ("GOLDBEES", "GOLDBEES.NS"),
    ("GOLDETF", "GOLDBEES.NS"),
    ("XAUUSD", "GC=F"),
    ("XAU/USD", "GC=F"),
    ("XAU", "GC=F"),
    ("GC=F", "GC=F"),
    ("GOLD", "GC=F"),
    ("XAGUSD", "SI=F"),
    ("XAG", "SI=F"),
    ("SILVER", "SI=F"),
    ("SI=F", "SI=F"),
    ("USDINR", "USDINR=X"),
    ("USD/INR", "USDINR=X"),
    ("DOLLAR", "USDINR=X"),
    ("EURINR", "EURINR=X"),
    ("EUR/INR", "EURINR=X"),
    ("GBPINR", "GBPINR=X"),
    ("GBP/INR", "GBPINR=X"),
    ("EURUSD", "EURUSD=X"),
    ("EUR/USD", "EURUSD=X"),
    ("EURO", "EURUSD=X"),
    ("GBPUSD", "GBPUSD=X"),
    ("GBP/USD", "GBPUSD=X"),
    ("POUND", "GBPUSD=X"),
    ("USDJPY", "JPY=X"),
    ("USD/JPY", "JPY=X"),
    ("YEN", "JPY=X"),
    ("AUDUSD", "AUDUSD=X"),
    ("AUD/USD", "AUDUSD=X"),
    ("RELIANCE", "RELIANCE.NS"),
    ("INFOSYS", "INFY.NS"),
    ("HDFCBANK", "HDFCBANK.NS"),
    ("HDFC", "HDFCBANK.NS"),
    ("ICICIBANK", "ICICIBANK.NS"),
    ("ICICI", "ICICIBANK.NS"),
    ("BHARTIARTL", "BHARTIARTL.NS"),
    ("AIRTEL", "BHARTIARTL.NS"),
    ("SUNPHARMA", "SUNPHARMA.NS"),
    ("LARSEN", "LT.NS"),
    ("AXISBANK", "AXISBANK.NS"),
    ("AXIS", "AXISBANK.NS"),
    ("MARUTI", "MARUTI.NS"),
    ("TCS", "TCS.NS"),
    ("INFY", "INFY.NS"),
    ("SBIN", "SBIN.NS"),
    ("SBI", "SBIN.NS"),
    ("ITC", "ITC.NS"),
    ("LT", "LT.NS"),
]

# Add searchable aliases for every loaded Forex symbol and display label.
for _fx_symbol, _fx_label in FOREX_LABELS.items():
    for _fx_alias in (_fx_label, _fx_label.replace("/", "")):
        if _fx_alias and (_fx_alias, _fx_symbol) not in SYMBOL_ALIASES:
            SYMBOL_ALIASES.insert(0, (_fx_alias, _fx_symbol))

BOT_FILE = BASE_DIR / "stock_paper_bot.py"
BOT_AVAILABLE = False
bot: Any = None

if BOT_FILE.exists():
    try:
        _spec = importlib.util.spec_from_file_location("stock_paper_bot_module", BOT_FILE)
        if _spec is not None and _spec.loader is not None:
            _mod = importlib.util.module_from_spec(_spec)
            sys.modules[_spec.name] = _mod
            _spec.loader.exec_module(_mod)
            bot = _mod
            BOT_AVAILABLE = True
    except Exception as exc:
        print(f"Warning: Could not load stock_paper_bot.py ({type(exc).__name__}: {exc}). Running in standalone market-analysis mode.")

app = FastAPI(title="Market Buddy", version="2.1.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

EVENT_LOCK = threading.Lock()
SCAN_LOCK = threading.Lock()
PAPER_LOCK = threading.Lock()
SCHEDULER_STARTED = False
SCHEDULER_LOCK = threading.Lock()


def _load_stock_universe_cache() -> None:
    """Load the last successful NSE symbol snapshot, if one exists."""
    global STOCK_UNIVERSE, STOCK_NAME_BY_SYMBOL, STOCK_UNIVERSE_UPDATED_AT, STOCK_UNIVERSE_SOURCE, STOCK_UNIVERSE_STATUS
    try:
        payload = json.loads(STOCK_UNIVERSE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        return
    items = [x for x in payload["items"] if isinstance(x, dict) and x.get("symbol")]
    if items:
        STOCK_UNIVERSE = items
        STOCK_NAME_BY_SYMBOL = {str(x["symbol"]): str(x.get("company") or x["symbol"]) for x in items}
        STOCK_UNIVERSE_UPDATED_AT = payload.get("updated_at")
        STOCK_UNIVERSE_SOURCE = payload.get("source")
        STOCK_UNIVERSE_STATUS = f"Loaded {len(items):,} NSE equity symbols from local cache."
        COMPANY_NAMES.update(STOCK_NAME_BY_SYMBOL)


def _parse_nse_csv(content: bytes, source_kind: str) -> list[dict[str, str]]:
    text = content.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    rows: list[dict[str, str]] = []
    if not reader.fieldnames:
        return rows
    normalized_fields = {str(k).strip().upper(): k for k in reader.fieldnames if k}
    sym_col = normalized_fields.get("SYMBOL")
    name_col = normalized_fields.get("NAME OF COMPANY") or normalized_fields.get("COMPANY NAME")
    series_col = normalized_fields.get("SERIES")
    if not sym_col:
        return rows
    allowed = {"EQ", "BE", "BZ"} if source_kind == "main" else {"SM", "ST", "SZ"}
    for row in reader:
        symbol = str(row.get(sym_col, "") or "").strip().upper()
        company = str(row.get(name_col, "") or symbol).strip() if name_col else symbol
        series = str(row.get(series_col, "") or "").strip().upper() if series_col else ""
        if not symbol or not re.fullmatch(r"[A-Z0-9&._-]{1,40}", symbol):
            continue
        if series and series not in allowed:
            continue
        if "RIGHTS ENTITLEMENT" in company.upper() or "ETF" in company.upper() or "MUTUAL FUND" in company.upper():
            continue
        rows.append({"symbol": f"{symbol}.NS", "nse_symbol": symbol, "company": company, "series": series or "N/A", "segment": "SME" if source_kind == "sme" else "Main Board"})
    return rows


def refresh_stock_universe(force: bool = False) -> dict[str, Any]:
    """Refresh the stock list from NSE's published main-board and SME CSV files."""
    global STOCK_UNIVERSE, STOCK_NAME_BY_SYMBOL, STOCK_UNIVERSE_UPDATED_AT, STOCK_UNIVERSE_SOURCE, STOCK_UNIVERSE_STATUS
    with STOCK_UNIVERSE_LOCK:
        cached = _read_json(STOCK_UNIVERSE_FILE, None)
        if not force and isinstance(cached, dict) and cached.get("items"):
            try:
                updated = datetime.fromisoformat(str(cached.get("updated_at")))
                age_days = (datetime.now(IST).replace(tzinfo=None) - updated.replace(tzinfo=None)).total_seconds() / 86400
                if age_days < STOCK_UNIVERSE_STALE_DAYS:
                    _load_stock_universe_cache()
                    return {"count": len(STOCK_UNIVERSE), "updated_at": STOCK_UNIVERSE_UPDATED_AT, "source": STOCK_UNIVERSE_SOURCE, "cached": True}
            except Exception:
                pass

        combined: dict[str, dict[str, str]] = {}
        errors: list[str] = []

        # Prefer manually downloaded official CSVs when present (useful if NSE blocks automated requests).
        local_sources = (("main", BASE_DIR / "EQUITY_L.csv"), ("sme", BASE_DIR / "SME_EQUITY_L.csv"))
        for kind, path in local_sources:
            if path.exists():
                try:
                    parsed = _parse_nse_csv(path.read_bytes(), kind)
                    for item in parsed:
                        combined[item["symbol"]] = item
                except Exception as exc:
                    errors.append(f"local {path.name}: {type(exc).__name__}: {exc}")

        session = requests.Session()
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
            "Accept": "text/csv,application/csv,text/plain,*/*",
            "Referer": "https://www.nseindia.com/",
        }
        try:
            # Warm NSE session to obtain cookies before requesting archive CSVs.
            session.get("https://www.nseindia.com/", headers=headers, timeout=12)
        except requests.RequestException:
            pass

        if len(combined) < 1000:
            for kind, url in (("main", NSE_MAIN_EQUITY_URL), ("sme", NSE_SME_EQUITY_URL)):
                try:
                    response = session.get(url, headers=headers, timeout=25)
                    response.raise_for_status()
                    parsed = _parse_nse_csv(response.content, kind)
                    if not parsed:
                        raise ValueError("CSV did not contain recognizable tradable equity rows")
                    for item in parsed:
                        combined[item["symbol"]] = item
                except Exception as exc:
                    errors.append(f"{kind}: {type(exc).__name__}: {exc}")

        # Exclude non-company instruments listed by NSE in separate ETF/REIT/INVIT files.
        excluded_symbols: set[str] = set()
        for exclusion_kind, exclusion_url in NSE_EXCLUSION_URLS.items():
            try:
                exclusion_response = session.get(exclusion_url, headers=headers, timeout=12)
                exclusion_response.raise_for_status()
                exclusion_reader = csv.DictReader(io.StringIO(exclusion_response.content.decode("utf-8-sig", errors="replace")))
                if exclusion_reader.fieldnames:
                    exclusion_fields = {str(k).strip().upper(): k for k in exclusion_reader.fieldnames if k}
                    exclusion_symbol_col = exclusion_fields.get("SYMBOL") or exclusion_reader.fieldnames[0]
                    excluded_symbols.update(str(row.get(exclusion_symbol_col, "")).strip().upper() for row in exclusion_reader)
            except Exception as exc:
                errors.append(f"{exclusion_kind} exclusion list: {type(exc).__name__}: {exc}")
        if excluded_symbols:
            combined = {k: v for k, v in combined.items() if v["nse_symbol"] not in excluded_symbols}

        items = sorted(combined.values(), key=lambda x: x["nse_symbol"])
        if len(items) < 1000:
            detail = "; ".join(errors) if errors else f"Only {len(items)} symbols returned"
            STOCK_UNIVERSE_STATUS = f"NSE refresh did not return at least 1,000 stocks. Using last saved list or starter list. {detail}"
            if STOCK_UNIVERSE:
                return {"count": len(STOCK_UNIVERSE), "updated_at": STOCK_UNIVERSE_UPDATED_AT, "error": STOCK_UNIVERSE_STATUS}
            raise RuntimeError(STOCK_UNIVERSE_STATUS)

        updated_at = datetime.now(IST).isoformat(timespec="seconds")
        payload = {"updated_at": updated_at, "source": "NSE official equity and SME CSV files", "count": len(items), "items": items}
        _write_json(STOCK_UNIVERSE_FILE, payload)
        STOCK_UNIVERSE = items
        STOCK_NAME_BY_SYMBOL = {x["symbol"]: x["company"] for x in items}
        STOCK_UNIVERSE_UPDATED_AT = updated_at
        STOCK_UNIVERSE_SOURCE = payload["source"]
        STOCK_UNIVERSE_STATUS = f"Refreshed {len(items):,} NSE listed equity symbols from official NSE files."
        COMPANY_NAMES.update(STOCK_NAME_BY_SYMBOL)
        return {"count": len(items), "updated_at": updated_at, "source": payload["source"], "cached": False, "errors": errors}


_load_stock_universe_cache()


def _next_stock_batch() -> tuple[list[str], dict[str, int]]:
    symbols = _stock_watchlist()
    if not symbols:
        return [], {"number": 0, "total_batches": 0, "batch_size": STOCK_BATCH_SIZE, "total_symbols": 0}
    total_batches = max(1, math.ceil(len(symbols) / STOCK_BATCH_SIZE))
    with STOCK_CURSOR_LOCK:
        cursor_data = _read_json(STOCK_BATCH_FILE, {"next_batch": 0})
        try:
            batch_number = int(cursor_data.get("next_batch", 0)) % total_batches
        except Exception:
            batch_number = 0
        start = batch_number * STOCK_BATCH_SIZE
        batch = symbols[start:start + STOCK_BATCH_SIZE]
        _write_json(STOCK_BATCH_FILE, {"next_batch": (batch_number + 1) % total_batches})
    return batch, {"number": batch_number + 1, "total_batches": total_batches, "batch_size": STOCK_BATCH_SIZE, "total_symbols": len(symbols)}


def _next_forex_batch() -> tuple[list[str], dict[str, int]]:
    symbols = list(FOREX_WATCHLIST)
    total_batches = max(1, math.ceil(len(symbols) / FOREX_BATCH_SIZE))
    with FOREX_CURSOR_LOCK:
        cursor_data = _read_json(FOREX_BATCH_FILE, {"next_batch": 0})
        try:
            batch_number = int(cursor_data.get("next_batch", 0)) % total_batches
        except Exception:
            batch_number = 0
        start = batch_number * FOREX_BATCH_SIZE
        batch = symbols[start:start + FOREX_BATCH_SIZE]
        _write_json(FOREX_BATCH_FILE, {"next_batch": (batch_number + 1) % total_batches})
    return batch, {"number": batch_number + 1, "total_batches": total_batches, "batch_size": FOREX_BATCH_SIZE, "total_symbols": len(symbols)}


def _stock_watchlist() -> list[str]:
    if STOCK_UNIVERSE:
        return [x["symbol"] for x in STOCK_UNIVERSE]
    return list(DEFAULT_STOCKS)


def _watchlist_for(market: str) -> list[str]:
    key = market.lower().strip()
    if key == "stocks":
        return _stock_watchlist()
    if key == "forex":
        return list(FOREX_WATCHLIST)
    if key in ("gold", "metals", "commodities"):
        return list(GOLD_WATCHLIST)
    return _stock_watchlist() + list(FOREX_WATCHLIST) + list(GOLD_WATCHLIST)


def _asset_type(symbol: str) -> str:
    if symbol in GOLD_WATCHLIST:
        return "gold"
    if symbol in FOREX_WATCHLIST or symbol.endswith("=X"):
        return "forex"
    return "stocks"


def _currency_for(symbol: str) -> str:
    if _asset_type(symbol) == "forex":
        code = symbol[:-2]
        if len(code) == 3:  # Yahoo shorthand such as JPY=X means USD/JPY.
            return code
        if len(code) >= 6:
            return code[-3:]
    if symbol.endswith(".NS") or symbol in ("USDINR=X", "EURINR=X", "GBPINR=X"):
        return "INR"
    if symbol == "GC=F" or symbol == "SI=F":
        return "USD"
    return "USD"


def _display_symbol(symbol: str) -> str:
    if symbol in DISPLAY_LABELS:
        return DISPLAY_LABELS[symbol]
    return symbol.replace(".NS", "")


def _format_price(price: float, symbol: str) -> str:
    atype = _asset_type(symbol)
    if atype == "forex":
        quote = _currency_for(symbol)
        decimals = 2 if quote in {"JPY", "KRW", "IDR", "VND"} else 4
        prefixes = {"INR": "₹", "JPY": "¥", "USD": "$", "GBP": "£", "EUR": "€", "CNY": "¥", "KRW": "₩", "THB": "฿", "PHP": "₱", "BRL": "R$", "RUB": "₽", "TRY": "₺", "ILS": "₪", "IDR": "Rp", "MYR": "RM"}
        prefix = prefixes.get(quote, quote + " ")
        return f"{prefix}{price:,.{decimals}f}"
    if _currency_for(symbol) == "USD":
        return f"${price:,.2f}"
    return f"₹{price:,.2f}"


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return fallback


def _write_json(path: Path, value: Any) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def _events() -> list[dict[str, Any]]:
    value = _read_json(EVENTS_FILE, [])
    return value if isinstance(value, list) else []


def record_event(message: str) -> None:
    """Store alerts locally instead of contacting external messaging services."""
    now = datetime.now(IST)
    upper = message.upper()
    if "POSITION OPENED" in upper:
        kind = "entry"
        title = "Paper position opened"
    elif "POSITION CLOSED" in upper:
        kind = "exit"
        title = "Paper position closed"
    elif "POSITION UPDATE" in upper:
        kind = "update"
        title = "Paper position update"
    elif "DAILY STOCK SCAN" in upper:
        kind = "scan"
        title = "Daily stock scan"
    else:
        kind = "info"
        title = "Market Buddy alert"

    with EVENT_LOCK:
        events = _events()
        next_id = (int(events[-1].get("id", 0)) + 1) if events else 1
        events.append({
            "id": next_id,
            "kind": kind,
            "title": title,
            "message": message,
            "created_at": now.isoformat(timespec="seconds"),
        })
        events = events[-150:]
        _write_json(EVENTS_FILE, events)
    print(f"\n[{title}]\n{message}\n")


if BOT_AVAILABLE:
    bot.notify = record_event


def _normalize_frame(df: pd.DataFrame | None) -> pd.DataFrame | None:
    if df is None or df.empty:
        return None
    frame = df.copy()
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = frame.columns.get_level_values(0)
    if "Close" not in frame.columns:
        return None
    frame = frame.dropna(subset=["Close"])
    if frame.empty or len(frame) < 20:
        return None
    return frame


def _fetch_history(symbol: str, period: str = "6mo", interval: str = "1d") -> pd.DataFrame | None:
    if BOT_AVAILABLE and period == "6mo" and interval == "1d":
        try:
            frame = _normalize_frame(bot.fetch_history(symbol))
            if frame is not None:
                return frame
        except Exception:
            pass
    if yf is None:
        return None
    try:
        raw = yf.download(symbol, period=period, interval=interval, progress=False, auto_adjust=False)
        frame = _normalize_frame(raw)
        if frame is not None:
            return frame
    except Exception:
        pass
    try:
        raw = yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=False)
        return _normalize_frame(raw)
    except Exception:
        return None


def _session_date(frame: pd.DataFrame) -> str:
    if BOT_AVAILABLE:
        try:
            return bot.latest_session_date(frame).isoformat()
        except Exception:
            pass
    idx = frame.index[-1]
    if hasattr(idx, "date"):
        return idx.date().isoformat()
    return str(idx)[:10]


def _analyse_frame(frame: pd.DataFrame) -> dict[str, Any]:
    close = frame["Close"].astype(float)
    prev_close = float(close.iloc[-2]) if len(close) >= 2 else float(close.iloc[-1])
    last_close = float(close.iloc[-1])
    change_pct = ((last_close / prev_close) - 1.0) * 100.0 if prev_close else 0.0

    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])

    delta = close.diff()
    gain = delta.clip(lower=0.0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0.0)).ewm(alpha=1 / 14, adjust=False).mean()
    last_gain = float(gain.iloc[-1]) if pd.notna(gain.iloc[-1]) else 0.0
    last_loss = float(loss.iloc[-1]) if pd.notna(loss.iloc[-1]) else 0.0
    if last_loss == 0.0 and last_gain > 0.0:
        rsi = 100.0
    elif last_loss == 0.0 and last_gain == 0.0:
        rsi = 50.0
    else:
        rsi = 100.0 - (100.0 / (1.0 + (last_gain / last_loss)))

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal_line = macd.ewm(span=9, adjust=False).mean()
    macd_hist = float((macd - signal_line).iloc[-1])

    cond_ema20 = last_close > ema20
    cond_trend = ema20 > ema50
    cond_rsi = 50.0 <= rsi <= 68.0
    cond_macd = macd_hist > 0.0

    score = int(cond_ema20) + int(cond_trend) + int(cond_rsi) + int(cond_macd)
    signal = score == 4

    # Use bot's native analyse if available for NSE stocks to stay 100% consistent
    history = [round(float(x), 4) for x in close.tail(30).tolist()]
    return {
        "close": last_close,
        "prev_close": prev_close,
        "change_pct": change_pct,
        "ema20": ema20,
        "ema50": ema50,
        "rsi": rsi,
        "macd_hist": macd_hist,
        "score": score,
        "signal": signal,
        "history": history,
        "conditions": [
            {"label": "Price above EMA 20", "passed": cond_ema20, "detail": f"{last_close:,.4g} vs {ema20:,.4g}"},
            {"label": "EMA 20 above EMA 50", "passed": cond_trend, "detail": f"{ema20:,.4g} vs {ema50:,.4g}"},
            {"label": "RSI in 50–68 zone", "passed": cond_rsi, "detail": f"{rsi:.1f}"},
            {"label": "MACD histogram > 0", "passed": cond_macd, "detail": f"{macd_hist:+.4f}"},
        ],
    }


def _scan_one(symbol: str, period: str = "6mo", interval: str = "1d") -> dict[str, Any] | None:
    frame = _fetch_history(symbol, period=period, interval=interval)
    if frame is None:
        return None
    result = _analyse_frame(frame)
    # Keep stock_paper_bot's exact signal/score if available for NSE stocks
    if BOT_AVAILABLE and _asset_type(symbol) == "stocks":
        try:
            bot_res = bot.analyse(frame)
            result["score"] = int(bot_res.get("score", result["score"]))
            result["signal"] = bool(bot_res.get("signal", result["signal"]))
        except Exception:
            pass
    decimals = 4 if _asset_type(symbol) == "forex" and symbol != "USDJPY=X" else 2
    return {
        "symbol": symbol,
        "display_symbol": _display_symbol(symbol),
        "company": COMPANY_NAMES.get(symbol, _display_symbol(symbol)),
        "market": _asset_type(symbol),
        "currency": _currency_for(symbol),
        "price": round(float(result["close"]), decimals),
        "formatted_price": _format_price(float(result["close"]), symbol),
        "change_pct": round(float(result["change_pct"]), 2),
        "ema20": round(float(result["ema20"]), decimals),
        "ema50": round(float(result["ema50"]), decimals),
        "rsi": round(float(result["rsi"]), 1),
        "macd_hist": round(float(result["macd_hist"]), 4),
        "score": int(result["score"]),
        "signal": bool(result["signal"]),
        "session_date": _session_date(frame),
        "history": result["history"],
        "conditions": result["conditions"],
    }


def _compute_gold_inr_10g(results: list[dict[str, Any]], period: str = "6mo", interval: str = "1d") -> dict[str, Any] | None:
    gc = next((x for x in results if x["symbol"] == "GC=F"), None)
    usdinr = next((x for x in results if x["symbol"] == "USDINR=X"), None)
    if not gc:
        gc = _scan_one("GC=F", period=period, interval=interval)
    if not usdinr:
        usdinr = _scan_one("USDINR=X", period=period, interval=interval)
    if not gc or not usdinr:
        return None
    inr_per_10g = (gc["price"] * usdinr["price"] / TROY_OZ_TO_GRAMS) * 10.0
    return {
        "gold_usd_oz": round(gc["price"], 2),
        "usdinr": round(usdinr["price"], 4),
        "gold_inr_10g_est": round(inr_per_10g, 2),
        "gold_change_pct": gc["change_pct"],
        "session_date": gc["session_date"],
        "note": "International spot/futures equivalent before Indian import duty, GST, and local premiums.",
    }


def _latest_scan() -> dict[str, Any] | None:
    value = _read_json(SCAN_CACHE_FILE, None)
    return value if isinstance(value, dict) else None


def perform_scan(market: str = "all", period: str = "6mo", interval: str = "1d") -> dict[str, Any]:
    target_market = market.lower().strip()
    if target_market not in ("all", "stocks", "forex", "gold"):
        target_market = "all"

    if not SCAN_LOCK.acquire(blocking=False):
        cached = _latest_scan()
        if cached:
            return cached
        raise HTTPException(status_code=409, detail="A market scan is already running. Please try again shortly.")
    try:
        stock_batch = None
        forex_batch = None
        if target_market in ("stocks", "all"):
            stock_symbols, stock_batch = _next_stock_batch()
            symbols = list(stock_symbols)
            if target_market == "all":
                fx_symbols, forex_batch = _next_forex_batch()
                symbols += list(fx_symbols) + list(GOLD_WATCHLIST)
        elif target_market == "forex":
            symbols, forex_batch = _next_forex_batch()
        else:
            symbols = _watchlist_for(target_market)

        results: list[dict[str, Any]] = []
        failures: list[str] = []
        # Keep concurrency deliberately modest; Yahoo Finance can throttle large bursts.
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(_scan_one, symbol, period, interval): symbol for symbol in symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    item = future.result()
                    if item:
                        results.append(item)
                    else:
                        failures.append(symbol)
                except Exception:
                    failures.append(symbol)

        results.sort(key=lambda item: (item["score"], item["change_pct"], item["rsi"]), reverse=True)
        gold_inr = _compute_gold_inr_10g(results, period, interval) if target_market in ("all", "gold") else None
        scan = {
            "market": target_market,
            "period": period,
            "interval": interval,
            "time_window": f"{period} · {interval}",
            "scanned_at": datetime.now(IST).isoformat(timespec="seconds"),
            "count": len(results),
            "watchlist_count": len(symbols),
            "total_stock_universe": len(_stock_watchlist()),
            "stock_batch": stock_batch,
            "forex_batch": forex_batch,
            "total_forex_universe": len(FOREX_WATCHLIST),
            "failures": failures,
            "results": results,
            "gold_inr": gold_inr,
        }
        _write_json(SCAN_CACHE_FILE, scan)
        return scan
    finally:
        SCAN_LOCK.release()


def _position_snapshot() -> dict[str, Any] | None:
    if not BOT_AVAILABLE:
        return None
    state = bot.load_state()
    position = state.get("position")
    if not position:
        return None
    symbol = position["symbol"]
    frame = _fetch_history(symbol)
    if frame is None:
        return {
            "symbol": symbol,
            "company": COMPANY_NAMES.get(symbol, symbol),
            "entry_price": float(position["entry_price"]),
            "entry_date": position["entry_date"],
            "paper_amount": float(position.get("paper_amount_inr", 1.0)),
            "price_available": False,
        }
    price = float(frame["Close"].iloc[-1])
    entry = float(position["entry_price"])
    amount = float(position.get("paper_amount_inr", 1.0))
    virtual_units = float(position["virtual_units"])
    value = virtual_units * price
    pnl = value - amount
    return {
        "symbol": symbol,
        "company": COMPANY_NAMES.get(symbol, symbol),
        "entry_price": round(entry, 2),
        "current_price": round(price, 2),
        "entry_date": position["entry_date"],
        "paper_amount": round(amount, 4),
        "virtual_units": virtual_units,
        "current_value": round(value, 6),
        "pnl": round(pnl, 6),
        "pnl_pct": round((price / entry - 1) * 100, 3),
        "price_date": _session_date(frame),
        "price_available": True,
    }


def _status_payload(include_price: bool = True) -> dict[str, Any]:
    raw_position = None
    last_processed = None
    if BOT_AVAILABLE:
        state = bot.load_state()
        raw_position = state.get("position")
        last_processed = state.get("last_processed_date")

    if raw_position and include_price:
        position = _position_snapshot()
    elif raw_position:
        symbol = raw_position["symbol"]
        position = {
            "symbol": symbol,
            "company": COMPANY_NAMES.get(symbol, symbol),
            "entry_price": float(raw_position["entry_price"]),
            "entry_date": raw_position["entry_date"],
            "paper_amount": float(raw_position.get("paper_amount_inr", 1.0)),
            "price_available": False,
        }
    else:
        position = None

    llm_provider = _detect_llm_provider()
    return {
        "bot_available": BOT_AVAILABLE,
        "llm_provider": llm_provider,
        "position": position,
        "last_processed_date": last_processed,
        "scan": _latest_scan(),
        "events": _events()[-12:][::-1],
        "watchlists": {
            "stocks": len(_stock_watchlist()),
            "forex": len(FOREX_WATCHLIST),
            "gold": len(GOLD_WATCHLIST),
        },
        "stock_universe_updated_at": STOCK_UNIVERSE_UPDATED_AT,
        "stock_universe_source": STOCK_UNIVERSE_SOURCE,
        "stock_universe_status": STOCK_UNIVERSE_STATUS,
        "server_time": datetime.now(IST).isoformat(timespec="seconds"),
    }


def _detect_llm_provider() -> str | None:
    if os.getenv("GEMINI_API_KEY"):
        return "gemini"
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    return None


def _call_optional_llm(user_message: str, history: list[dict[str, str]], market_context: str, lang: str = 'en') -> str | None:
    """Enhance replies using Gemini or OpenAI REST API if an API key is configured in .env."""
    gemini_key = os.getenv("GEMINI_API_KEY")
    openai_key = os.getenv("OPENAI_API_KEY")
    if not gemini_key and not openai_key:
        return None

    system_prompt = (
        "You are Market Buddy, a crisp, helpful conversational assistant styled like Gemini and ChatGPT "
        "for NSE stocks, global Forex pairs, and Gold/Silver analysis. "
        "Always ground numbers strictly in the provided live market context below. "
        "Use clear Markdown formatting (short paragraphs, concise bullets, bold key levels). "
        "Never give guaranteed return promises or pretend to place real orders. "
        "Remind briefly that paper trading / analysis is educational when appropriate. "
        f"Respond in language code: {lang}."
    )
    context_block = f"\n\nLive market context:\n{market_context}" if market_context else ""

    if gemini_key:
        model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
        contents = []
        for msg in history[-8:]:
            role = "user" if msg.get("role") == "user" else "model"
            contents.append({"role": role, "parts": [{"text": str(msg.get("content", ""))[:1500]}]})
        contents.append({"role": "user", "parts": [{"text": user_message + context_block}]})
        try:
            resp = requests.post(
                url,
                json={"system_instruction": {"parts": [{"text": system_prompt}]}, "contents": contents},
                timeout=18,
            )
            if resp.ok:
                data = resp.json()
                parts = data["candidates"][0]["content"]["parts"]
                return "".join(p.get("text", "") for p in parts).strip() or None
        except Exception:
            pass

    if openai_key:
        base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        messages = [{"role": "system", "content": system_prompt}]
        for msg in history[-8:]:
            role = "user" if msg.get("role") == "user" else "assistant"
            messages.append({"role": role, "content": str(msg.get("content", ""))[:1500]})
        messages.append({"role": "user", "content": user_message + context_block})
        try:
            resp = requests.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {openai_key}"},
                json={"model": model, "messages": messages, "temperature": 0.4},
                timeout=18,
            )
            if resp.ok:
                data = resp.json()
                return str(data["choices"][0]["message"]["content"]).strip() or None
        except Exception:
            pass

    return None


class HistoryItem(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[HistoryItem] = Field(default_factory=list)
    market: str = Field(default="all")
    lang: str = Field(default="en")
    period: str = Field(default="6mo")
    interval: str = Field(default="1d")


def _money(value: float) -> str:
    return f"₹{value:,.4f}"


def _scan_summary(scan: dict[str, Any]) -> str:
    label_map = {
        "all": "all markets (NSE stocks, Forex & Gold)",
        "stocks": "NSE stocks",
        "forex": "Forex pairs",
        "gold": "Gold & Silver",
    }
    scope_label = label_map.get(scan.get("market", "all"), "markets")
    if not scan["results"]:
        return (
            f"I couldn't retrieve usable price data for **{scope_label}** right now. "
            "Yahoo Finance may be delayed or temporarily unavailable. Please try again shortly."
        )
    signals = [row for row in scan["results"] if row["signal"]]
    top = scan["results"][:3]
    date_label = scan["results"][0]["session_date"]
    window_label = scan.get("time_window", "6mo · 1d")
    lines = [
        f"Scanned **{scan['count']} of {scan['watchlist_count']}** assets across **{scope_label}** using the **{window_label}** analysis window (latest data: `{date_label}`).",
    ]
    batch = scan.get("stock_batch")
    if batch and scan.get("market") in ("stocks", "all"):
        lines.append(
            f"\n**NSE stock universe:** {batch.get('total_symbols', 0):,} symbols · scanning batch **{batch.get('number', 0)}/{batch.get('total_batches', 0)}** ({batch.get('batch_size', 0)} symbols per batch). "
            "Ask **`Scan next NSE stock batch`** to continue through the universe."
        )
    fx_batch = scan.get("forex_batch")
    if fx_batch:
        lines.append(
            f"\n**Forex universe:** {fx_batch.get('total_symbols', 0)} configured pairs · scanning batch **{fx_batch.get('number', 0)}/{fx_batch.get('total_batches', 0)}** ({fx_batch.get('batch_size', 0)} pairs per batch). "
            "Ask **`Scan next Forex batch`** to continue."
        )
    if scan.get("gold_inr"):
        g = scan["gold_inr"]
        lines.append(
            f"\n**Gold snapshot:** **${g['gold_usd_oz']:,.2f}/oz** ({g['gold_change_pct']:+.2f}%) · Est. **₹{g['gold_inr_10g_est']:,.0f} / 10g** using USD/INR `{g['usdinr']:.4f}` *(international equivalent before Indian duty/GST)*."
        )
    if signals:
        names = ", ".join(f"**{x['display_symbol']}**" for x in signals[:6])
        lines.append(f"\n**{len(signals)} bullish 4/4 setup(s):** {names}.")
    else:
        lines.append("\nNo asset currently meets all four technical test conditions.")
    lines.append(
        "**Highest scores:** " + ", ".join(f"**{x['display_symbol']}** ({x['score']}/4)" for x in top) + "."
    )
    if scan["failures"]:
        lines.append(f"*Data unavailable for {len(scan['failures'])} ticker(s).*")
    return "\n".join(lines)


def _position_summary(position: dict[str, Any] | None) -> str:
    if not BOT_AVAILABLE:
        return "Paper trading is inactive because `stock_paper_bot.py` isn't in this folder. **NSE, Forex, and Gold analysis** are still live and ready."
    if not position:
        return "You have **no open simulated position** right now. No real order has been placed."
    if not position.get("price_available"):
        return f"Open paper position: **{position['symbol']}**, entered at {_money(position['entry_price'])}. Live close price is temporarily unavailable."
    direction = "profit" if position["pnl"] >= 0 else "loss"
    return (
        f"**Open simulated position:** {position['company']} (`{position['symbol']}`)\n"
        f"- **Entry:** {_money(position['entry_price'])} ({position['entry_date']})\n"
        f"- **Latest close:** {_money(position['current_price'])} ({position['price_date']})\n"
        f"- **Gross {direction}:** **{_money(abs(position['pnl']))}** ({position['pnl_pct']:+.2f}%)"
    )


def _find_symbols_in_text(text: str) -> list[str]:
    upper = text.upper()
    compact = re.sub(r"[\s_\-]+", "", upper)
    found: list[str] = []
    for alias, symbol in SYMBOL_ALIASES:
        if symbol in found:
            continue
        if len(alias) <= 3:
            # Word-boundary check for short tickers like LT, SBI, ITC, TCS, XAU
            if re.search(rf"(?<![A-Z]){re.escape(alias)}(?![A-Z])", upper):
                found.append(symbol)
        else:
            if alias in compact or alias in upper:
                found.append(symbol)
    # Resolve names/symbols from the periodically refreshed NSE universe.
    if STOCK_NAME_BY_SYMBOL:
        for symbol, company in sorted(STOCK_NAME_BY_SYMBOL.items(), key=lambda item: len(item[1]), reverse=True):
            nse_symbol = symbol[:-3] if symbol.endswith(".NS") else symbol
            if symbol in found:
                continue
            if re.search(rf"(?<![A-Z0-9]){re.escape(nse_symbol)}(?![A-Z0-9])", upper):
                found.append(symbol)
            elif len(company) >= 5 and company.upper() in upper:
                found.append(symbol)
            if len(found) >= 4:
                break
    return found


def _asset_reply_text(item: dict[str, Any], gold_inr: dict[str, Any] | None = None) -> str:
    status = "Bullish test setup (4/4)" if item["signal"] else f"Wait ({item['score']}/4 conditions met)"
    lines = [
        f"**{item['company']} (`{item['display_symbol']}`)**",
        f"Latest close is **{item['formatted_price']}** ({item['change_pct']:+.2f}% session) as of `{item['session_date']}`.",
    ]
    if gold_inr and item["symbol"] == "GC=F":
        lines.append(
            f"Estimated **₹{gold_inr['gold_inr_10g_est']:,.0f} / 10g** at USD/INR `{gold_inr['usdinr']:.4f}` *(spot equivalent before duty & GST)*."
        )
    lines.append(
        f"- **Technical status:** {status}\n"
        f"- **EMA 20 / EMA 50:** `{item['ema20']:,.4g}` / `{item['ema50']:,.4g}`\n"
        f"- **RSI (14):** `{item['rsi']}` · **MACD hist:** `{item['macd_hist']:+.4f}`"
    )
    lines.append("*Educational indicator summary — not financial advice.*")
    return "\n".join(lines)


def _compare_reply(items: list[dict[str, Any]]) -> str:
    lines = ["Here's a quick side-by-side comparison:\n"]
    lines.append("| Asset | Price | Change | Score | RSI | Status |")
    lines.append("| :--- | ---: | ---: | :---: | ---: | :---: |")
    for item in items:
        state = "BULLISH" if item["signal"] else "WAIT"
        lines.append(
            f"| **{item['display_symbol']}** | {item['formatted_price']} | {item['change_pct']:+.2f}% | {item['score']}/4 | {item['rsi']} | {state} |"
        )
    best = max(items, key=lambda x: (x["score"], x["change_pct"]))
    lines.append(f"\n**Strongest technical score:** {best['display_symbol']} ({best['score']}/4).")
    return "\n".join(lines)


def _gold_overview(period: str = "6mo", interval: str = "1d") -> dict[str, Any]:
    scan = perform_scan("gold", period=period, interval=interval)
    return {"reply": _scan_summary(scan), "kind": "scan", "scan": scan}


def _build_base_reply(message: str, market_hint: str, lang: str = "en", period: str = "6mo", interval: str = "1d") -> dict[str, Any]:
    text = message.strip()
    low = text.lower()

    if _extract_youtube_id(text):
        return _analyze_youtube(text, lang=lang)
    if "youtube" in low and ("analy" in low or "summarise" in low or "summarize" in low or "how" in low):
        return _analyze_youtube("", lang=lang)

    if "refresh" in low and ("nse" in low or "stock list" in low or "universe" in low):
        try:
            refreshed = refresh_stock_universe(force=True)
            return {"reply": f"Refreshed the NSE stock universe: **{refreshed.get('count', 0):,} symbols**. Source: NSE official equity and SME CSV files.", "kind": "universe"}
        except Exception as exc:
            return {"reply": f"I couldn't refresh the NSE stock list right now. The app will keep using its saved list or starter watchlist. Details: `{type(exc).__name__}: {exc}`", "kind": "error"}


    if re.fullmatch(r"(hi|hello|hey|yo|good morning|good afternoon|good evening)[!. ]*", low):
        return {
            "reply": (
                "Hey! I'm **Market Buddy** — your assistant for **NSE stocks**, **Forex**, and **Gold**.\n\n"
                "Try asking:\n"
                "- **\"Scan all markets\"** or **\"Scan forex\"**\n"
                "- **\"Gold price\"** (USD/oz + estimated INR per 10g)\n"
                "- **\"Compare gold and USD/INR\"**\n"
                "- **\"Show my P/L\"** or **\"Analyse TCS\"**"
            ),
            "kind": "help",
        }

    if any(word in low for word in ["help", "what can you do", "commands"]):
        return {
            "reply": (
                "I cover three markets plus your local paper-trading bot:\n"
                "- **NSE Stocks:** Scan the expanded NSE equity universe in rotating batches or ask about any listed ticker (`TCS`, `Reliance`, `LT`, `INFY`, `HDFC`…)\n"
                f"- **Forex:** {len(FOREX_WATCHLIST)} major, cross, INR and selected exotic currency pairs; scanned in batches of {FOREX_BATCH_SIZE}\n"
                "- **Gold & Silver:** Live Futures (`GC=F`, `SI=F`), `GOLDBEES.NS`, and estimated **INR / 10g** conversion\n"
                "- **Portfolio:** Track your simulated ₹1 NSE position and daily paper cycle"
            ),
            "kind": "help",
        }

    if any(word in low for word in ["strategy", "indicators", "how do you analyse", "how does it work", "how does the strategy"]):
        return {
            "reply": (
                "Every asset (stocks, forex, and gold) is scored out of **4 daily-chart conditions**:\n"
                "1. **Close > EMA 20** — short-term momentum is upward\n"
                "2. **EMA 20 > EMA 50** — medium-term trend is bullish\n"
                "3. **RSI (14) between 50 and 68** — strength without extreme overbought levels\n"
                "4. **MACD histogram > 0** — positive momentum acceleration\n\n"
                "For NSE paper trading, the bot uses a ₹1 virtual notional position with a **+2% target**, **-1% stop**, and a **5-session hold limit**. This is educational and not guaranteed profitable."
            ),
            "kind": "info",
        }

    if any(word in low for word in ["status", "portfolio", "position", "profit", "loss", "p/l", "pnl", "holding", "my trade"]):
        status = _status_payload(include_price=True)
        return {"reply": _position_summary(status["position"]), "kind": "status", "status": status}

    # Explicit market scans
    is_scan_intent = any(w in low for w in ["scan", "overview", "summary", "check all", "market analysis", "rates", "watchlist", "next batch"])
    if is_scan_intent:
        if "forex" in low or "currency" in low or "fx" in low:
            scan = perform_scan("forex", period=period, interval=interval)
            return {"reply": _scan_summary(scan), "kind": "scan", "scan": scan}
        if any(w in low for w in ["gold", "silver", "metal", "xau", "commodity"]):
            return _gold_overview(period, interval)
        if "stock" in low or "nse" in low or "next batch" in low:
            scan = perform_scan("stocks", period=period, interval=interval)
            return {"reply": _scan_summary(scan), "kind": "scan", "scan": scan}
        target = market_hint if market_hint in ("stocks", "forex", "gold") else "all"
        scan = perform_scan(target, period=period, interval=interval)
        return {"reply": _scan_summary(scan), "kind": "scan", "scan": scan}

    # Specific symbols / comparison
    matched = _find_symbols_in_text(text)
    if len(matched) >= 2:
        items = []
        for sym in matched[:4]:
            one = _scan_one(sym, period=period, interval=interval)
            if one:
                items.append(one)
        if len(items) >= 2:
            gold_inr = _compute_gold_inr_10g(items, period, interval) if any(x["symbol"] == "GC=F" for x in items) else None
            return {"reply": _compare_reply(items), "kind": "compare", "items": items, "gold_inr": gold_inr}

    if len(matched) == 1:
        symbol = matched[0]
        one = _scan_one(symbol, period=period, interval=interval)
        if one:
            gold_inr = _compute_gold_inr_10g([one], period, interval) if symbol == "GC=F" else None
            return {"reply": _asset_reply_text(one, gold_inr), "kind": "asset", "asset": one, "gold_inr": gold_inr}
        return {"reply": f"I couldn't retrieve live daily data for `{_display_symbol(symbol)}` right now. Please try again shortly.", "kind": "error"}

    # Broad keyword fallbacks
    if any(w in low for w in ["forex", "currency", "currencies", "fx", "exchange rate"]):
        scan = perform_scan("forex", period=period, interval=interval)
        return {"reply": _scan_summary(scan), "kind": "scan", "scan": scan}
    if any(w in low for w in ["gold", "silver", "bullion", "xau", "metal"]):
        return _gold_overview(period, interval)
    if any(w in low for w in ["stock", "nse", "nifty", "equity"]):
        scan = perform_scan("stocks", period=period, interval=interval)
        return {"reply": _scan_summary(scan), "kind": "scan", "scan": scan}

    return {
        "reply": (
            f"I can analyse the expanded NSE stock universe, **{len(FOREX_WATCHLIST)} configured Forex pairs**, and **Gold & Silver** (`GC=F`, `GOLDBEES`, `SI=F`).\n\n"
            "Try **\"Scan all markets\"**, **\"Gold price\"**, **\"Scan forex\"**, **\"Analyse LT\"**, or **\"Show my P/L\"**."
        ),
        "kind": "help",
    }


def chat_reply(message: str, history: list[dict[str, str]] | None = None, market: str = "all", lang: str = "en", period: str = "6mo", interval: str = "1d") -> dict[str, Any]:
    result = _build_base_reply(message, market, lang=lang, period=period, interval=interval)
    # Optional LLM polish if user configured GEMINI_API_KEY or OPENAI_API_KEY
    llm_provider = _detect_llm_provider()
    if llm_provider:
        context_snapshot = json.dumps(
            {k: v for k, v in result.items() if k in ("reply", "asset", "gold_inr", "items", "status", "youtube")},
            ensure_ascii=False,
        )[:6000]
        if result.get("kind") == "scan" and result.get("scan"):
            compact_rows = [
                {
                    "symbol": r["display_symbol"],
                    "price": r["formatted_price"],
                    "change_pct": r["change_pct"],
                    "score": r["score"],
                    "rsi": r["rsi"],
                    "signal": r["signal"],
                }
                for r in result["scan"].get("results", [])[:15]
            ]
            context_snapshot = json.dumps(
                {"market": result["scan"]["market"], "gold_inr": result["scan"].get("gold_inr"), "rows": compact_rows},
                ensure_ascii=False,
            )
        enhanced = _call_optional_llm(message, history or [], context_snapshot, lang=lang)
        if enhanced:
            result["reply"] = enhanced
            result["llm_provider"] = llm_provider
    return result


def _scheduler_loop() -> None:
    if not BOT_AVAILABLE:
        return
    attempted_date: date | None = None
    while True:
        now = datetime.now(IST)
        today = now.date()
        if now.weekday() < 5 and now.time() >= dtime(16, 30) and attempted_date != today:
            try:
                with PAPER_LOCK:
                    processed = bot.run_session(expected_date=today, force=False)
                if processed or now.time() >= dtime(20, 0):
                    attempted_date = today
            except Exception as exc:
                record_event(f"Automatic daily check failed: {type(exc).__name__}: {exc}")
        time.sleep(45)


def _start_scheduler() -> None:
    global SCHEDULER_STARTED
    with SCHEDULER_LOCK:
        if not SCHEDULER_STARTED and BOT_AVAILABLE:
            worker = threading.Thread(target=_scheduler_loop, name="stock-paper-scheduler", daemon=True)
            worker.start()
            SCHEDULER_STARTED = True


@app.on_event("startup")
def startup_event() -> None:
    _start_scheduler()
    # Refresh the NSE symbol master in the background so startup remains responsive.
    def _refresh_if_needed() -> None:
        try:
            refresh_stock_universe(force=False)
        except Exception as exc:
            print(f"NSE universe refresh note: {type(exc).__name__}: {exc}")
    threading.Thread(target=_refresh_if_needed, name="nse-universe-refresh", daemon=True).start()


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/manifest.webmanifest")
def manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker() -> FileResponse:
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "app": "Market Buddy",
        "version": "2.1.0",
        "markets": ["stocks", "forex", "gold"],
        "llm_provider": _detect_llm_provider(),
        "time": datetime.now(IST).isoformat(timespec="seconds"),
    }


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    try:
        return _status_payload(include_price=False)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not read status: {exc}") from exc


@app.get("/api/universe")
def api_universe(q: str = "", limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    query = q.strip().lower()
    items = STOCK_UNIVERSE
    if query:
        items = [x for x in items if query in str(x.get("nse_symbol", "")).lower() or query in str(x.get("company", "")).lower()]
    return {
        "count": len(STOCK_UNIVERSE) if not query else len(items),
        "total_count": len(STOCK_UNIVERSE),
        "updated_at": STOCK_UNIVERSE_UPDATED_AT,
        "source": STOCK_UNIVERSE_SOURCE,
        "status": STOCK_UNIVERSE_STATUS,
        "items": items[:limit],
    }


@app.post("/api/universe/refresh")
def api_universe_refresh() -> dict[str, Any]:
    try:
        result = refresh_stock_universe(force=True)
        return {"ok": True, **result, "status": STOCK_UNIVERSE_STATUS}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"NSE list refresh failed: {type(exc).__name__}: {exc}") from exc


@app.get("/api/events")
def api_events(since: int = 0) -> dict[str, Any]:
    events = _events()
    return {
        "events": [event for event in events if int(event.get("id", 0)) > since],
        "latest_id": int(events[-1]["id"]) if events else since,
    }


@app.post("/api/chat")
def api_chat(request: ChatRequest) -> dict[str, Any]:
    try:
        hist = [{"role": h.role, "content": h.content} for h in request.history]
        valid_windows = {"1d": "5m", "5d": "15m", "1mo": "1h", "3mo": "1d", "6mo": "1d", "1y": "1d", "5y": "1wk"}
        period = request.period if request.period in valid_windows else "6mo"
        interval = valid_windows[period]
        return chat_reply(request.message, history=hist, market=request.market, lang=request.lang, period=period, interval=interval)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"I couldn't complete that request: {type(exc).__name__}: {exc}") from exc




class YouTubeRequest(BaseModel):
    url: str = Field(min_length=5, max_length=500)
    lang: str = Field(default="en")


@app.post("/api/youtube")
def api_youtube(req: YouTubeRequest) -> dict[str, Any]:
    return _analyze_youtube(req.url, lang=req.lang)


@app.post("/api/scan")
def api_scan(market: str = Query(default="all")) -> dict[str, Any]:
    try:
        return perform_scan(market)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Market scan failed: {type(exc).__name__}: {exc}") from exc


@app.get("/api/asset/{symbol:path}")
def api_asset(symbol: str) -> dict[str, Any]:
    upper = symbol.upper().strip()
    one = _scan_one(upper)
    if not one:
        raise HTTPException(status_code=404, detail=f"Could not load data for {upper}")
    gold_inr = _compute_gold_inr_10g([one]) if upper == "GC=F" else None
    return {"asset": one, "gold_inr": gold_inr}



# ---------- Virtual trading portfolio (separate from the legacy ₹1 paper bot) ----------
class VirtualTradeRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=40)
    quantity: float = Field(gt=0, le=1000000000)


def _empty_virtual_portfolio() -> dict[str, Any]:
    return {
        "starting_cash": VIRTUAL_STARTING_CASH,
        "cash": VIRTUAL_STARTING_CASH,
        "holdings": {},
        "trades": [],
        "realized_pnl": 0.0,
        "created_at": datetime.now(IST).isoformat(timespec="seconds"),
    }


def _load_virtual_portfolio() -> dict[str, Any]:
    data = _read_json(VIRTUAL_PORTFOLIO_FILE, None)
    if not isinstance(data, dict) or not isinstance(data.get("holdings"), dict):
        return _empty_virtual_portfolio()
    data.setdefault("starting_cash", VIRTUAL_STARTING_CASH)
    data.setdefault("cash", float(data["starting_cash"]))
    data.setdefault("trades", [])
    data.setdefault("realized_pnl", 0.0)
    return data


def _save_virtual_portfolio(data: dict[str, Any]) -> None:
    _write_json(VIRTUAL_PORTFOLIO_FILE, data)


def _resolve_virtual_symbol(raw: str) -> str:
    value = raw.strip().upper().replace(" ", "")
    aliases = {
        "GOLD": "GC=F", "GOLDUSD": "GC=F", "XAUUSD": "GC=F", "SILVER": "SI=F", "XAGUSD": "SI=F",
        "GOLDBEES": "GOLDBEES.NS", "USDINR": "USDINR=X", "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X",
        "USDJPY": "JPY=X", "NIFTYBEES": "NIFTYBEES.NS", "BANKBEES": "BANKBEES.NS",
    }
    value = aliases.get(value, value)
    if value in GOLD_WATCHLIST or value in FOREX_WATCHLIST:
        return value
    if value.endswith("=X") or value.endswith("=F") or value.endswith(".NS"):
        return value
    # Accept common six-letter FX pair notation without the Yahoo suffix.
    if len(value) == 6 and value.isalpha() and value[:3] in {"USD", "EUR", "GBP", "AUD", "NZD", "CAD", "CHF", "JPY"}:
        return "JPY=X" if value == "USDJPY" else value + "=X"
    return value + ".NS"


def _latest_virtual_quote(symbol: str) -> dict[str, Any]:
    item = None
    for period, interval in (("1d", "5m"), ("5d", "15m"), ("1mo", "1h"), ("6mo", "1d")):
        try:
            item = _scan_one(symbol, period=period, interval=interval)
        except Exception:
            item = None
        if item and float(item.get("price") or 0) > 0:
            break
    if not item or float(item.get("price") or 0) <= 0:
        raise HTTPException(status_code=422, detail=f"Could not fetch a usable latest price for {symbol}. Check the symbol or try again later.")
    native_price = float(item["price"])
    quote_currency = _currency_for(symbol)
    if quote_currency == "INR" or _asset_type(symbol) == "stocks" or symbol == "GOLDBEES.NS":
        fx_to_inr = 1.0
    else:
        usd_inr_item = _scan_one("USDINR=X", period="5d", interval="15m")
        if not usd_inr_item:
            usd_inr_item = _scan_one("USDINR=X", period="6mo", interval="1d")
        if not usd_inr_item:
            raise HTTPException(status_code=503, detail="USD/INR conversion data is unavailable. Try again later.")
        usd_inr = float(usd_inr_item["price"])
        if quote_currency == "USD":
            fx_to_inr = usd_inr
        elif quote_currency == "JPY":
            usd_jpy = _scan_one("JPY=X", period="5d", interval="15m") or _scan_one("JPY=X", period="6mo", interval="1d")
            if not usd_jpy or float(usd_jpy["price"]) <= 0:
                raise HTTPException(status_code=503, detail="USD/JPY conversion data is unavailable.")
            fx_to_inr = usd_inr / float(usd_jpy["price"])
        else:
            direct = _scan_one(f"{quote_currency}INR=X", period="5d", interval="15m")
            if direct and float(direct["price"]) > 0:
                fx_to_inr = float(direct["price"])
            else:
                cross = _scan_one(f"{quote_currency}USD=X", period="5d", interval="15m")
                reverse = _scan_one(f"USD{quote_currency}=X", period="5d", interval="15m")
                if cross and float(cross["price"]) > 0:
                    fx_to_inr = float(cross["price"]) * usd_inr
                elif reverse and float(reverse["price"]) > 0:
                    fx_to_inr = usd_inr / float(reverse["price"])
                else:
                    raise HTTPException(status_code=422, detail=f"Cannot convert {quote_currency} to INR for this instrument yet.")
    return {
        "symbol": symbol,
        "display_symbol": _display_symbol(symbol),
        "company": COMPANY_NAMES.get(symbol, _display_symbol(symbol)),
        "native_price": native_price,
        "currency": quote_currency,
        "fx_to_inr": fx_to_inr,
        "price_inr": native_price * fx_to_inr,
        "change_pct": float(item.get("change_pct", 0)),
        "price_date": item.get("session_date"),
    }


def _virtual_portfolio_summary(refresh_prices: bool = True) -> dict[str, Any]:
    with VIRTUAL_PORTFOLIO_LOCK:
        data = _load_virtual_portfolio()
        holdings_out = []
        market_value = 0.0
        unrealized = 0.0
        for symbol, holding in list(data["holdings"].items()):
            qty = float(holding.get("quantity", 0))
            if qty <= 0:
                continue
            quote = None
            if refresh_prices:
                try:
                    quote = _latest_virtual_quote(symbol)
                except HTTPException:
                    quote = None
            last_native = float(quote["native_price"]) if quote else float(holding.get("last_native_price", holding.get("avg_price_inr", 0)))
            last_inr = float(quote["price_inr"]) if quote else float(holding.get("last_price_inr", holding.get("avg_price_inr", 0)))
            avg_cost = float(holding.get("avg_cost_inr", 0))
            value = qty * last_inr
            cost = qty * avg_cost
            pnl = value - cost
            market_value += value
            unrealized += pnl
            holdings_out.append({
                "symbol": symbol, "display_symbol": holding.get("display_symbol", _display_symbol(symbol)),
                "company": holding.get("company", COMPANY_NAMES.get(symbol, symbol)), "quantity": qty,
                "avg_cost_inr": avg_cost, "last_native_price": last_native,
                "currency": holding.get("currency", _currency_for(symbol)), "last_price_inr": last_inr,
                "market_value_inr": value, "cost_value_inr": cost, "unrealized_pnl_inr": pnl,
                "unrealized_pnl_pct": ((last_inr / avg_cost - 1) * 100) if avg_cost else 0,
                "change_pct": quote.get("change_pct", 0) if quote else 0,
            })
            if quote:
                holding["last_native_price"] = last_native
                holding["last_price_inr"] = last_inr
        if refresh_prices:
            _save_virtual_portfolio(data)
        cash = float(data.get("cash", 0))
        starting = float(data.get("starting_cash", VIRTUAL_STARTING_CASH))
        realized = float(data.get("realized_pnl", 0))
        return {
            "starting_cash": starting, "cash": cash, "market_value": market_value,
            "equity": cash + market_value, "realized_pnl": realized,
            "unrealized_pnl": unrealized, "total_pnl": realized + unrealized,
            "total_pnl_pct": ((cash + market_value - starting) / starting * 100) if starting else 0,
            "holdings": sorted(holdings_out, key=lambda x: x["market_value_inr"], reverse=True),
            "trades": list(data.get("trades", []))[:100],
        }


@app.get("/api/virtual/chart")
def api_virtual_chart(
    symbol: str = Query(..., min_length=1, max_length=40),
    period: str = Query("3mo"),
    interval: str = Query("1d"),
) -> dict[str, Any]:
    """Return historical OHLC/close data for the virtual trading chart."""
    allowed = {
        ("1d", "5m"), ("5d", "15m"), ("1mo", "1h"),
        ("3mo", "1d"), ("6mo", "1d"), ("1y", "1d"), ("5y", "1wk"),
    }
    if (period, interval) not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported chart timeframe.")
    resolved = _resolve_virtual_symbol(symbol)
    frame = _fetch_history(resolved, period=period, interval=interval)
    if frame is None or frame.empty:
        raise HTTPException(status_code=422, detail=f"Historical chart data is unavailable for {_display_symbol(resolved)} right now.")
    bars: list[dict[str, Any]] = []
    for stamp, row in frame.tail(220).iterrows():
        try:
            close = float(row["Close"])
            if not math.isfinite(close):
                continue
            def safe_col(name: str, fallback: float) -> float:
                try:
                    value = float(row[name])
                    return value if math.isfinite(value) else fallback
                except Exception:
                    return fallback
            try:
                label = stamp.isoformat()
            except Exception:
                label = str(stamp)
            bars.append({
                "time": label,
                "open": safe_col("Open", close),
                "high": safe_col("High", close),
                "low": safe_col("Low", close),
                "close": close,
                "volume": safe_col("Volume", 0.0),
            })
        except Exception:
            continue
    if not bars:
        raise HTTPException(status_code=422, detail="No usable chart candles were returned.")
    last = bars[-1]["close"]
    previous = bars[-2]["close"] if len(bars) > 1 else last
    return {
        "symbol": resolved,
        "display_symbol": _display_symbol(resolved),
        "company": COMPANY_NAMES.get(resolved, _display_symbol(resolved)),
        "currency": _currency_for(resolved),
        "price": last,
        "change_pct": ((last / previous) - 1) * 100 if previous else 0,
        "period": period,
        "interval": interval,
        "bars": bars,
    }


@app.get("/api/virtual/portfolio")
def api_virtual_portfolio() -> dict[str, Any]:
    try:
        return _virtual_portfolio_summary(refresh_prices=True)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not load virtual portfolio: {type(exc).__name__}: {exc}") from exc


@app.post("/api/virtual/buy")
def api_virtual_buy(req: VirtualTradeRequest) -> dict[str, Any]:
    symbol = _resolve_virtual_symbol(req.symbol)
    quote = _latest_virtual_quote(symbol)
    qty = float(req.quantity)
    total = qty * float(quote["price_inr"])
    with VIRTUAL_PORTFOLIO_LOCK:
        data = _load_virtual_portfolio()
        cash = float(data.get("cash", 0))
        if total > cash + 1e-8:
            raise HTTPException(status_code=400, detail=f"Insufficient virtual cash. Required ₹{total:,.2f}; available ₹{cash:,.2f}.")
        holdings = data["holdings"]
        old = holdings.get(symbol, {})
        old_qty = float(old.get("quantity", 0))
        old_cost = float(old.get("avg_cost_inr", 0))
        new_qty = old_qty + qty
        avg_cost = ((old_qty * old_cost) + total) / new_qty
        holdings[symbol] = {
            "symbol": symbol, "display_symbol": quote["display_symbol"], "company": quote["company"],
            "quantity": new_qty, "avg_cost_inr": avg_cost, "currency": quote["currency"],
            "last_native_price": quote["native_price"], "last_price_inr": quote["price_inr"],
        }
        data["cash"] = cash - total
        trade = {"id": secrets.token_hex(6), "side": "BUY", "symbol": symbol, "display_symbol": quote["display_symbol"],
                 "quantity": qty, "native_price": quote["native_price"], "currency": quote["currency"],
                 "price_inr": quote["price_inr"], "total_inr": total, "realized_pnl_inr": 0.0,
                 "created_at": datetime.now(IST).isoformat(timespec="seconds")}
        data["trades"] = [trade] + list(data.get("trades", []))
        _save_virtual_portfolio(data)
    return {"ok": True, "message": f"Virtual BUY placed: {qty:g} {quote['display_symbol']} at ₹{quote['price_inr']:,.4f} equivalent per unit.", "trade": trade, "portfolio": _virtual_portfolio_summary(refresh_prices=False)}


@app.post("/api/virtual/sell")
def api_virtual_sell(req: VirtualTradeRequest) -> dict[str, Any]:
    symbol = _resolve_virtual_symbol(req.symbol)
    quote = _latest_virtual_quote(symbol)
    qty = float(req.quantity)
    with VIRTUAL_PORTFOLIO_LOCK:
        data = _load_virtual_portfolio()
        holding = data["holdings"].get(symbol)
        if not holding or float(holding.get("quantity", 0)) + 1e-9 < qty:
            available = float(holding.get("quantity", 0)) if holding else 0.0
            raise HTTPException(status_code=400, detail=f"You hold only {available:g} units of {quote['display_symbol']}.")
        avg_cost = float(holding.get("avg_cost_inr", 0))
        proceeds = qty * float(quote["price_inr"])
        realized = (float(quote["price_inr"]) - avg_cost) * qty
        holding["quantity"] = float(holding["quantity"]) - qty
        if holding["quantity"] <= 1e-9:
            del data["holdings"][symbol]
        data["cash"] = float(data.get("cash", 0)) + proceeds
        data["realized_pnl"] = float(data.get("realized_pnl", 0)) + realized
        trade = {"id": secrets.token_hex(6), "side": "SELL", "symbol": symbol, "display_symbol": quote["display_symbol"],
                 "quantity": qty, "native_price": quote["native_price"], "currency": quote["currency"],
                 "price_inr": quote["price_inr"], "total_inr": proceeds, "realized_pnl_inr": realized,
                 "created_at": datetime.now(IST).isoformat(timespec="seconds")}
        data["trades"] = [trade] + list(data.get("trades", []))
        _save_virtual_portfolio(data)
    return {"ok": True, "message": f"Virtual SELL placed: {qty:g} {quote['display_symbol']} at ₹{quote['price_inr']:,.4f} equivalent per unit. Realised P/L: ₹{realized:,.2f}.", "trade": trade, "portfolio": _virtual_portfolio_summary(refresh_prices=False)}


TICKER_SYMBOLS = ["GC=F", "USDINR=X", "EURUSD=X", "GOLDBEES.NS", "RELIANCE.NS", "TCS.NS"]
TICKER_CACHE: dict[str, Any] = {"ts": 0.0, "items": []}
TICKER_LOCK = threading.Lock()



# ---------- Auth (scrypt + local users.json) ----------
USERS_FILE = BASE_DIR / "users.json"
SESSIONS_FILE = BASE_DIR / "sessions.json"
AUTH_LOCK = threading.Lock()


class SignupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=4, max_length=120)
    password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(min_length=4, max_length=120)
    password: str = Field(min_length=1, max_length=128)


def _hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return salt.hex(), digest.hex()


def _verify_password(password: str, salt_hex: str, expected_hex: str) -> bool:
    _, calc = _hash_password(password, salt_hex)
    return hmac.compare_digest(calc, expected_hex)


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


@app.post("/api/auth/signup")
def auth_signup(req: SignupRequest) -> dict[str, Any]:
    email = req.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    with AUTH_LOCK:
        users = _read_json(USERS_FILE, {})
        if not isinstance(users, dict):
            users = {}
        if email in users:
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        salt_hex, pw_hash = _hash_password(req.password)
        user_record = {
            "name": req.name.strip(),
            "email": email,
            "salt": salt_hex,
            "password_hash": pw_hash,
            "created_at": datetime.now(IST).isoformat(timespec="seconds"),
        }
        users[email] = user_record
        _write_json(USERS_FILE, users)
        sessions = _read_json(SESSIONS_FILE, {})
        if not isinstance(sessions, dict):
            sessions = {}
        token = secrets.token_urlsafe(32)
        sessions[token] = {"email": email, "created_at": user_record["created_at"]}
        _write_json(SESSIONS_FILE, sessions)
    return {"token": token, "user": {"name": user_record["name"], "email": email}}


@app.post("/api/auth/login")
def auth_login(req: LoginRequest) -> dict[str, Any]:
    email = req.email.strip().lower()
    with AUTH_LOCK:
        users = _read_json(USERS_FILE, {})
        user_record = users.get(email) if isinstance(users, dict) else None
        if not user_record or not _verify_password(req.password, user_record["salt"], user_record["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        sessions = _read_json(SESSIONS_FILE, {})
        if not isinstance(sessions, dict):
            sessions = {}
        token = secrets.token_urlsafe(32)
        sessions[token] = {"email": email, "created_at": datetime.now(IST).isoformat(timespec="seconds")}
        _write_json(SESSIONS_FILE, sessions)
    return {"token": token, "user": {"name": user_record["name"], "email": email}}


@app.get("/api/auth/me")
def auth_me(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    token = _bearer_token(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Not signed in.")
    sessions = _read_json(SESSIONS_FILE, {})
    sess = sessions.get(token) if isinstance(sessions, dict) else None
    if not sess:
        raise HTTPException(status_code=401, detail="Session expired.")
    users = _read_json(USERS_FILE, {})
    user_record = users.get(sess["email"]) if isinstance(users, dict) else None
    if not user_record:
        raise HTTPException(status_code=401, detail="User not found.")
    return {"user": {"name": user_record["name"], "email": user_record["email"]}}


@app.post("/api/auth/logout")
def auth_logout(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    token = _bearer_token(authorization)
    if token:
        with AUTH_LOCK:
            sessions = _read_json(SESSIONS_FILE, {})
            if isinstance(sessions, dict) and token in sessions:
                del sessions[token]
                _write_json(SESSIONS_FILE, sessions)
    return {"ok": True}



# ---------- YouTube Video Analyzer ----------
try:
    from youtube_transcript_api import YouTubeTranscriptApi
except Exception:
    YouTubeTranscriptApi = None

_YT_ID_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?(?:youtube\.com/(?:watch\?.*?v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)
_BULL_WORDS = {"buy", "bullish", "breakout", "rally", "upside", "accumulate", "support", "growth", "strong", "surge", "long", "target", "profit", "uptrend", "momentum"}
_BEAR_WORDS = {"sell", "bearish", "breakdown", "crash", "downside", "resistance", "risk", "weak", "drop", "short", "loss", "downtrend", "overvalued", "warning", "fall"}


def _extract_youtube_id(text: str) -> str | None:
    m = _YT_ID_RE.search(text or "")
    return m.group(1) if m else None


def _fetch_youtube_metadata(video_id: str) -> dict[str, str]:
    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    meta = {
        "video_id": video_id,
        "url": watch_url,
        "title": f"YouTube Video ({video_id})",
        "channel": "YouTube",
        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
    }
    try:
        r = requests.get(
            "https://www.youtube.com/oembed",
            params={"url": watch_url, "format": "json"},
            timeout=8,
        )
        if r.ok:
            data = r.json()
            meta["title"] = str(data.get("title") or meta["title"])
            meta["channel"] = str(data.get("author_name") or meta["channel"])
            meta["thumbnail"] = str(data.get("thumbnail_url") or meta["thumbnail"])
    except Exception:
        pass
    return meta


def _fetch_youtube_transcript(video_id: str, lang: str = "en") -> tuple[str, str]:
    if YouTubeTranscriptApi is None:
        return "", "Transcript library not installed (run INSTALL_CHAT_APP.bat or pip install youtube-transcript-api)."
    pref_langs = [lang, "en", "hi"] if lang not in ("en", "hi") else ["en", "hi"]
    # Support both youtube-transcript-api v1.x (instance .fetch) and v0.6.x (class .get_transcript)
    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            fetched = api.fetch(video_id, languages=pref_langs)
            text = " ".join(getattr(snippet, "text", "") for snippet in fetched)
            if text.strip():
                return text.strip(), "ok"
    except Exception:
        pass
    try:
        if hasattr(YouTubeTranscriptApi, "get_transcript"):
            entries = YouTubeTranscriptApi.get_transcript(video_id, languages=pref_langs)
            text = " ".join(str(e.get("text", "")) for e in entries)
            if text.strip():
                return text.strip(), "ok"
    except Exception:
        pass
    try:
        if hasattr(YouTubeTranscriptApi, "list_transcripts"):
            tlist = YouTubeTranscriptApi.list_transcripts(video_id)
            for tr in tlist:
                entries = tr.fetch()
                text = " ".join(str(e.get("text", "")) for e in entries)
                if text.strip():
                    return text.strip(), f"ok ({tr.language_code})"
    except Exception as exc:
        return "", f"Captions unavailable ({type(exc).__name__})."
    return "", "No captions/transcript available for this video."


def _analyze_youtube(url_or_text: str, lang: str = "en") -> dict[str, Any]:
    video_id = _extract_youtube_id(url_or_text)
    if not video_id:
        return {
            "reply": "Paste any **YouTube link** (`youtube.com/watch?v=...`, `youtu.be/...`, or Shorts) and I'll analyze its title, transcript, sentiment, and mentioned NSE/Forex/Gold tickers!",
            "kind": "help",
        }
    meta = _fetch_youtube_metadata(video_id)
    transcript, tr_status = _fetch_youtube_transcript(video_id, lang=lang)
    corpus = f"{meta['title']} {transcript}".strip()
    words = re.findall(r"[a-zA-Z]+", corpus.lower())
    bull_hits = sum(1 for w in words if w in _BULL_WORDS)
    bear_hits = sum(1 for w in words if w in _BEAR_WORDS)
    total_hits = bull_hits + bear_hits
    if total_hits == 0:
        sentiment = "NEUTRAL"
        bull_pct = 50
    else:
        bull_pct = int(round((bull_hits / total_hits) * 100))
        if bull_pct >= 60:
            sentiment = "BULLISH"
        elif bull_pct <= 40:
            sentiment = "BEARISH"
        else:
            sentiment = "NEUTRAL"

    mentioned_syms = _find_symbols_in_text(corpus)[:6]
    mentioned_labels = [_display_symbol(s) for s in mentioned_syms]
    word_count = len(transcript.split()) if transcript else 0

    excerpts: list[str] = []
    if transcript:
        sentences = re.split(r"(?<=[.!?])\s+", transcript)
        for s in sentences:
            clean = s.strip()
            if 45 <= len(clean) <= 240:
                if any(k in clean.lower() for k in _BULL_WORDS | _BEAR_WORDS) or len(excerpts) < 2:
                    excerpts.append(clean)
            if len(excerpts) >= 3:
                break

    lines = [
        f"**YouTube Analysis:** [{meta['title']}]({meta['url']}) *(by {meta['channel']})*",
        f"- **Tone / Sentiment:** **{sentiment}** ({bull_hits} bullish vs {bear_hits} bearish cues)",
    ]
    if mentioned_labels:
        lines.append("- **Assets mentioned:** " + ", ".join(f"`{x}`" for x in mentioned_labels))
    if transcript:
        lines.append(f"- **Transcript:** `{word_count:,}` words fetched (`{tr_status}`)")
        if excerpts:
            lines.append("\n**Key transcript highlights:**")
            for ex in excerpts:
                lines.append(f"- {ex}")
    else:
        lines.append(f"- **Transcript note:** {tr_status}")
    lines.append("\n*Automated analysis for educational purposes — always verify claims with live charts.*")

    yt_payload = {
        **meta,
        "sentiment": sentiment,
        "bull_pct": bull_pct,
        "bull_hits": bull_hits,
        "bear_hits": bear_hits,
        "mentioned": mentioned_labels,
        "word_count": word_count,
        "transcript_status": tr_status,
        "transcript_snippet": transcript[:4500],
    }
    return {"reply": "\n".join(lines), "kind": "youtube", "youtube": yt_payload}


@app.get("/api/ticker")
def api_ticker() -> dict[str, Any]:
    now_ts = time.time()
    with TICKER_LOCK:
        if TICKER_CACHE["items"] and (now_ts - TICKER_CACHE["ts"]) < 300:
            return {"items": TICKER_CACHE["items"], "cached": True}
    items: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(_scan_one, sym): sym for sym in TICKER_SYMBOLS}
        for future in as_completed(futures):
            try:
                res = future.result()
                if res:
                    items.append({
                        "symbol": res["symbol"],
                        "display_symbol": res["display_symbol"],
                        "formatted_price": res["formatted_price"],
                        "change_pct": res["change_pct"],
                        "market": res["market"],
                    })
            except Exception:
                pass
    order = {s: i for i, s in enumerate(TICKER_SYMBOLS)}
    items.sort(key=lambda x: order.get(x["symbol"], 99))
    with TICKER_LOCK:
        TICKER_CACHE["ts"] = now_ts
        TICKER_CACHE["items"] = items
    return {"items": items, "cached": False}


@app.post("/api/paper-cycle")
def api_paper_cycle() -> dict[str, Any]:
    if not BOT_AVAILABLE:
        raise HTTPException(status_code=400, detail="stock_paper_bot.py not found in app folder.")
    try:
        with PAPER_LOCK:
            processed = bot.run_session(expected_date=None, force=False)
        return {
            "processed": bool(processed),
            "status": _status_payload(include_price=False),
            "events": _events()[-5:][::-1],
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Paper-trading cycle failed: {type(exc).__name__}: {exc}") from exc


def _local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    import uvicorn
    ip = _local_ip()
    print("\nMARKET BUDDY (NSE · Forex · Gold) is starting")
    print("Laptop: http://127.0.0.1:8765")
    print(f"Phone on the same Wi-Fi: http://{ip}:8765")
    llm = _detect_llm_provider()
    print(f"AI Mode: {llm.upper() + ' API connected' if llm else 'Local Market Engine (set GEMINI_API_KEY or OPENAI_API_KEY in .env for LLM chat)'}")
    print(f"NSE symbol cache: {len(_stock_watchlist()):,} stocks currently loaded; list refresh runs in background.")
    print(f"Forex universe: {len(FOREX_WATCHLIST)} pairs (batches of {FOREX_BATCH_SIZE}). NSE scanning uses batches of {STOCK_BATCH_SIZE} stocks.")
    print("Keep this window open. Do not expose port 8765 to the public internet.\n")
    port = int(os.getenv("PORT", "8765"))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=False)
