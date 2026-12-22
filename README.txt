NSE ₹1 PAPER-TRADING BOT (NO REAL ORDERS)
========================================

WHAT IT DOES
- Checks a starter watchlist of NSE stocks.
- Uses EMA 20, EMA 50, RSI 14 and MACD to identify a simple bullish test signal.
- Opens one simulated position worth ₹1.00 when all four conditions are true.
- Uses fractional virtual units only for simulation.
- Checks the position after subsequent daily market closes.
- Tracks simulated P/L and closes at +2%, -1%, or after five trading sessions.
- Sends Telegram messages if you configure Telegram; otherwise messages appear in the console.

IMPORTANT
This bot does NOT connect to a broker and does NOT buy or sell real shares.
The ₹1 position is virtual. Fractional quantities in this project are only a
calculation to demonstrate how a ₹1 notional position would move with price.
Yahoo Finance data can be delayed, incomplete, or unavailable. Reported paper P/L
is gross and ignores taxes, brokerage, bid/ask spread and slippage. This is an
educational experiment, not a proven investment strategy or a profit guarantee.

WINDOWS SETUP
1. Install Python 3.11 or newer from https://www.python.org/downloads/.
   During installation, tick "Add Python to PATH".
2. Extract this folder somewhere convenient, such as your Desktop.
3. Open Command Prompt inside this folder.
4. Install the required packages:
      py -m pip install -r requirements.txt
   If the 'py' command is unavailable, use:
      python -m pip install -r requirements.txt
5. Test one cycle:
      py stock_paper_bot.py --once
6. To keep it running and check daily after 4:30 PM India time:
      py stock_paper_bot.py
   Or double-click START_BOT.bat.

TELEGRAM NOTIFICATIONS (OPTIONAL)
1. Open Telegram and message @BotFather.
2. Send /newbot and follow the steps. Copy the bot token.
3. Open your new bot and press Start (or send /start).
4. To find your chat ID, open this URL in a browser after replacing TOKEN:
      https://api.telegram.org/botTOKEN/getUpdates
   Find the value after "chat": {"id": ...} in the response.
5. Copy .env.example to a file named .env in this same folder.
6. Add your bot token and chat ID to .env. Keep this file private. Never send
   your token to anyone or post it publicly.
7. Run the bot again.

FILES
- stock_paper_bot.py : bot code
- .env.example       : Telegram configuration template
- paper_state.json   : automatically created trade state; keep it to remember
                       the open simulated position between runs
- START_BOT.bat      : starts the daily bot
- RUN_ONCE.bat       : runs one immediate test cycle

SCHEDULE AND LOGIC
- The continuous bot checks once per weekday after 4:30 PM IST.
- It needs a fresh daily price candle for the current date before processing a
  scheduled session. Exchange holidays or data-provider delays may cause it to
  skip a day.
- Test entry: Close > EMA20 > EMA50, RSI between 50 and 68, MACD histogram > 0.
- Test exit: +2% target, -1% stop, or five later trading sessions.
- The thresholds and indicators are examples only; they have not been
  backtested or validated for profitability.

TROUBLESHOOTING
- If 'python' is not recognised, reinstall Python and enable Add Python to PATH.
- If package installation fails, run: py -m pip install --upgrade pip
  followed by: py -m pip install -r requirements.txt
- If Telegram does not notify, check the token, chat ID, and that you pressed
  Start in your Telegram bot conversation.
- If no stock qualifies, the bot will say so and will not open a position.
