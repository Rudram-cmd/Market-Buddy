MARKET BUDDY v2 — NSE STOCKS, FOREX & GOLD CHAT APP
====================================================

WHAT'S NEW IN v2
- Forex watchlist added: USD/INR, EUR/USD, GBP/USD, USD/JPY, EUR/INR, GBP/INR, AUD/USD
- Gold & Silver added: Gold Futures (GC=F, USD/oz), Nippon India Gold ETF (GOLDBEES.NS), Silver Futures (SI=F)
- Live derived Gold 24K estimate in INR per 10g using GC=F and USD/INR (spot equivalent before import duty & GST)
- Redesigned ChatGPT & Gemini inspired interface:
  * Collapsible left sidebar with New chat, saved chat history (localStorage), and market scope switcher
  * Centered welcome screen with quick-start cards
  * Full Markdown replies, 30-session SVG sparkline charts, 4-condition indicator checklist, and filterable scan tables
  * Floating pill composer (Enter to send, Shift+Enter for newline)
  * Dark / Light mode toggle
- Side-by-side comparison support (e.g., "Compare gold and USD/INR" or "Compare TCS and INFY")
- Optional AI chat mode: set GEMINI_API_KEY or OPENAI_API_KEY in your .env file to enable full LLM responses grounded in live market data. Without a key, the built-in Local Market Engine works out of the box with no extra setup.

INSTALL INTO YOUR EXISTING BOT FOLDER
1. Keep your existing stock_paper_bot.py, .env, and paper_state.json (do NOT overwrite them).
2. Extract this ZIP into the same folder as stock_paper_bot.py, merging the static folder when prompted.
3. Run INSTALL_CHAT_APP.bat once if you haven't already.
4. Run START_CHAT_APP.bat and open http://127.0.0.1:8765 on your laptop (or the printed Wi-Fi URL on your phone).

OPTIONAL: ENABLE GEMINI OR OPENAI AI REPLIES
Add one of these lines to your .env file in the same folder:
  GEMINI_API_KEY=your_key_here
  # optional: GEMINI_MODEL=gemini-2.0-flash
OR:
  OPENAI_API_KEY=your_key_here
  # optional: OPENAI_MODEL=gpt-4o-mini

EXAMPLE PROMPTS
- "Scan all markets"
- "Scan forex"
- "Gold price"
- "Analyse USD/INR"
- "Compare gold and USD/INR"
- "Analyse TCS"
- "Show my P/L"
- "Explain the strategy"

NOTE
Yahoo Finance prices may be delayed or unavailable. All analysis and ₹1 paper trading are educational only and never place real orders.
