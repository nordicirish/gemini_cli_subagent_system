# GEM Dashboard — Plain-English User Guide

Welcome! This guide explains how to use the dashboard without options-desk jargon or developer setup details. Every number and suggestion comes from local deterministic analytics and optional Google Colab research, and **nothing ever changes your trading rules or portfolio — or places a broker order — without your click**.

> Screenshots in this guide use demo data (a fictional NVDA / PLTR / AMD portfolio), not real holdings.

---

## 1. Finding Your Way Around

The dashboard has five views. Switch with the tabs under the header or press **`1`–`5`**:

| View | What lives there |
|---|---|
| **Today** (`1`) | Market overview cards, your portfolio summary, **Today's Brief**, and the live stock table |
| **Portfolio** (`2`) | Positions with value & P&L, holdings/cash editor, watchlist, portfolio health & trim plan |
| **Opportunities** (`3`) | Stock Finder (500+ stocks), Sector Themes, and **Sector rotation & early warning** (with 5D alert hit-rate & tunable thresholds) |
| **Alerts** (`4`) | Every active alert, your price/indicator triggers, and automatic trigger tuning |
| **Research** (`5`) | Google Colab cloud research and strategy evidence |

Badges on the tabs show counts (holdings, stock ideas, active alerts). Links like `http://127.0.0.1:8000/#portfolio` open a view directly.

**⚙ Settings** (top right) holds *Manage tracked indices*, your *Nordea fee level* (used for the fees in trade plans and the minimum gain the Council looks for) and *Clear decision log*. The decision log also keeps itself tidy: entries older than 90 days are deleted automatically (checked when the app starts and once a day). Set `DECISION_LOG_RETENTION_DAYS` to another number of days, or `0` to keep everything.

![Today view](images/ui-today.png)

---

## 2. Quick Daily Workflow (1 Minute)

1. Open **`http://127.0.0.1:8000`** — you land on **Today**.
2. Check the **alert bar** at the very top. It shows the two most serious alerts and a **+N more → Alerts** link; it disappears when nothing needs attention.
3. Glance at **Mood** (e.g. `Bullish · Calm`, `Bearish · Volatile`) and the **Macro** pill, which warns before big releases (Fed decisions, jobs report, CPI) and notes when stops are tightened for them.
   Next to it, the **Bonds** pill shows whether the 10-year Treasury yield and the high-yield credit spread (the extra yield junk bonds pay over Treasuries) are **both rising**. Each is compared with its value 20 trading days earlier, using daily data: the yield from the US Treasury and the spread from the St. Louis Fed (FRED):
   - **🏦 Calm**: they are not both rising meaningfully.
   - **⚠️ Watch**: the yield is up at least 0.10 percentage points **and** the spread is up at least 0.15.
   - **🚨 Rates + spreads ↑**: the yield is up at least 0.25 **and** the spread is up at least 0.50. Bonds and credit are selling off at the same time, which has often come before stock-market stress.

   Hover over the pill to see both moves and their dates. FRED publishes the spread a day late, so the pill can show the previous business day's close. It shows **🏦 —** when the data is missing or stale. The spread needs your free FRED API key: create one at fredaccount.stlouisfed.org (**API Keys**) and add the line `FRED_API_KEY=your_key` to the `.env` file in the GEM folder, then restart GEM. Without a key GEM tries FRED's public download, which is often blocked. The AI Council sees the same reading. Under your rule **A-3**, new buys are limited while bonds and credit are under stress:
   - **Watch**: new buys are capped at 75% of normal size.
   - **Warning**: new buys are capped at 50%, and breakout and episodic-pivot buys are blocked. Those setups show as blocked in the Opportunities panel and on the watchlist.

   When the macro shield is also active, the stricter cap applies; the two are not multiplied. The cap is shown in the analytics panel and the trade plan. A-3 only limits new buying: it never forces sells or moves stops.
4. Read **Today's brief** — beside the stock table on a wide screen, below it in **Pro (14)** or when the docked Council leaves little room, and above it on a phone. It shows up to four plain-English items (risk guards, macro protection, filing risk, stretched holdings, new stock ideas). Hover over a shortened description to read all of it. Each item's button takes you straight to the right place, e.g. **Review risk** opens the Portfolio view.
5. Scan the stock table (below).

---

## 3. The Stock Table

- **Simple** view shows 6 columns: Ticker, Price, Day %, Trend, Target, and **Signal** (`▲ Strong Setup`, `↗ Favorable`, `— Steady`, `↘ Weakening`, `▼ High Risk`, or `🔥 Overheated` plus a score from −6 to +6).
- **Pro (14)** adds Gap %, Volume, rVol, ATR %, RSI, VWAP, MACD and **Dealer (GEX)**. Thin dividers group the columns into *Price & Session · Activity · Technicals · Options & Signal*.
- Not sure what a column means? Click **? Metric guide** for a one-sentence explanation of each.
- Filter with the search box (`/`) or the **All / Held / Watchlist / Strong Signals** pills. Click a column header (or Tab to it and press Enter) to sort — MACD, Target (by distance) and Dealer (GEX) sort too. Drag a row up or down to set your own ticker order; the Portfolio positions table uses the same order, and this browser remembers it.
- **`—` means "no data yet"** (still scanning, or no source). GEM never fills gaps with made-up numbers, and it never shows your EUR cost as a USD price.

![Metric guide](images/ui-metric-guide.png)

![Pro (14) view](images/ui-table-pro.png)

---

## 4. Stock Inspector & Charts

Click any row (or Tab to it and press **Enter**) to open its **stock details**. The **Stock Inspector** shows Price, Day %, VWAP (above/below), rVol, RSI, ATR %, Dealer (GEX) and Signal in one place — handy in Simple view. Hover any value for a plain-English hint.

- **🔔 Set alert** opens the Alerts view with the ticker and current price already filled in.
- **💬 Ask Council** opens the AI Council with a ready-to-send question about that stock.
- **Half-hour rhythm** checks whether the stock moves the same way at the same time of day, using its last 60 days of 5-minute prices. A time is named only if the pattern passes a strict test, e.g. *"AKAM tends to fall 10:00–10:30 ET (avg −0.21%, 69% of days)"*. Most stocks show *"no reliable time-of-day pattern"*. That is normal: popular rules such as "stocks dip at 10:00 and 11:30" don't hold up consistently. The figures include whole-market moves, and a pattern can stop working.
- **⚡ Execution Ticket** (held stocks), **📈 Chart** and **🎯 Chart with fib targets** sit at the bottom. Both chart buttons open Quant Terminal.

**📈 Charts** (top bar) and the 📈 icon beside each ticker open **Quant Terminal**, a full charting app, in its own tab. Its right-hand panel lists your holdings, then your dashboard watchlist with each stock's day change (stocks you hold appear only under holdings), and the chart marks your break-even price and current stop. It only reads your holdings and watchlist and cannot change them. Alerts that fire there also appear in the dashboard while both apps are running, including any from the last 24 hours. **To dashboard**, beside a trade in its paper trading history, fills in the Trade journal form; nothing is recorded until you check it and press **Record trade**. It needs Node.js 18 or newer.

**Fib targets** (Quant Terminal's top bar) turns Fibonacci price targets on or off for the selected chart. For stocks the dashboard follows, these are the same levels the Council and the **Fib** column use: targets on an up day, or recovery levels when the stock is down or below VWAP. They refresh every 30 seconds. For other symbols, in bar replay, or when the dashboard is closed, it works out *Automatic* levels instead (you can also choose these in the indicator's settings; the chart's top-left label says which you are seeing). Automatic finds the latest session's biggest rise (A to B) and the lowest price since (C), then draws the levels above C, with the next one above the current price in bold. On charts slower than 1 hour it uses the last 120 bars instead. To choose the three points yourself, pick **Fib extension** in the left toolbar and click the low, the high and the pullback low. The **copy** button in the top bar copies the chart as an image.

---

## 5. Portfolio & Exit Plans

The **Portfolio** view opens with a 5-metric summary strip (**Total equity**, **Holdings**, **Today**, **Unrealized P&L**, **Cash**), followed by the **Positions** table: shares, live price ($), average cost (€, with the $ equivalent at today's rate below it), value, **Today** (the % move since the last close, with the change in value below it), unrealized P&L, and each holding's weight, with a **Trade plan** button per row. Value and P&L are in $ with € on a second line; the € P&L is measured against your € average cost. A footer adds up your holdings, then shows cash and the total. Click a heading to sort by it; click again to reverse, and a third time to return to your own order (rows can only be dragged while no sort is active). If a holding has no live price yet it shows `—` rather than an estimate. Outside market hours (after 16:00 ET, overnight and weekends) holdings are valued at the last close, marked with a small **close** tag (or **last** for an older quote); hover it for the quote time. Trade plans still wait for a live price.

**Trade journal** (bottom of the Portfolio view): record buys and sells you have already made at your broker, so you can review them later. Click **+ Record a trade** to show the form, then enter the side, ticker, shares and your fill price in USD (a decimal comma such as `1,5` is fine). Optionally add:
- **Fee:** the exact fee from your contract note, in € or $. The app never estimates fees, because broker fees (e.g. Nordea's) depend on your trading volume.
- **EUR/USD:** the rate from your contract note. Leave it empty to use the live rate.
- **When:** the date and time of the trade. Leave it empty for now.
- **Note:** any comment.

Recording a trade updates your holdings and cash in one step:
- **Sell:** shares go down and the net proceeds are added to your € cash. Realized P&L (€) is shown in the history.
- **Buy:** shares go up, and your average cost (€) is recalculated including the fee. The cost is taken from your € cash.

If a buy costs more than the cash the app has recorded, the trade is still saved, cash is set to €0 and you are asked to check your real cash balance and fix it under **Edit holdings & cash**. You cannot sell more shares than are recorded; record the missing buy first. Each trade also stores the price the app had at that moment, so the history shows your fill against the market (for example `$120.00 (+1.25%)`).

The history lists every trade, newest first, and scrolls inside the card after about ten. Use **Show** to see the trades for one stock only. Tick **Group by month** to list trades under each month, with its trade count and realized P&L; click a month to open or close it. The app remembers this choice.

If any detail on a recorded buy or sell needs correcting (shares, fill price, fee, EUR/USD rate, average cost for a sale, or note), press **Edit** next to its realized P&L. The inline form shows a live preview of the recalculated totals and realized P&L, and lets you choose whether to also reconcile your live holdings & cash (`Also update holdings & cash`). Saving logs both old and new values in the audit log. To remove an accidental or duplicate entry, click **Delete** inside the inline Edit row and confirm — when `Also update holdings & cash` is ticked (on the stock's latest trade), GEM reverses its exact shares and cash effect atomically while recording the deletion in the audit log.

- **Edit holdings & cash:** click **Edit holdings** above Positions to add symbols, enter shares and average cost in EUR, or adjust cash, then **Save changes**. Unsaved rows are protected while you edit. If you change the average cost of a stock you have recorded trades for, and it differs from the cost those trades give, the app asks before saving. It also tells you when the number you typed is the dollar price you paid. **Keep the old cost** puts the previous value back.
- **Watchlist:** sits beside **Portfolio health & trim plan** and shows each watched stock's live USD price and Day % (click a symbol to open its chart); use **Scan watchlist** to force a fresh signal check.
- **Portfolio health & trim plan:** which strategies suit the current market, active risk guards, trim sizes, how much of your risk each holding carries (explained below), which two move most alike, and your decision backtest hit rate (automatically refreshed when you open the Portfolio tab).

**Where Your Risk Is** (information only; it never changes a rule, stop or position size):
- **Beta**: how much a stock has tended to move for each 1% move of the S&P 500, over about six months. The line above the table gives the same for all your holdings together, without cash.
- **From high**: the latest daily close compared with the highest close of the past year.
- **Volatility**: how jumpy the stock is now compared with its own past year, from 0 (calmest) to 100. 80 or more is marked **High**, 20 or less **Low**.
- **Worst fall**: the largest drop you would have seen over the past year holding today's shares. If a stock is newer than that, it covers only the days they all traded.
- **—** means there is not enough price history. The AI Council sees the same figures as background.

**Reaction to Past Events** (information only) shows how your holdings and SPY moved when past US figures came out. Pick **Fed** (interest rate decisions), **CPI** (inflation), **Jobs** or **PCE** (the Fed's preferred inflation measure); the next one due is marked and opens first.
- **Release** and **Normal**: the typical size of the move on release days and on other days, up or down. Orange means release days have been at least 1.5 times as large as normal days.
- **Up**: how many of those days the stock closed higher. **Next 5d**: the typical change over the five trading days after.
- It covers two years at most, about 8 Fed decisions and 12 of each other figure a year, so treat it as a rough guide, not a forecast. **—** means fewer than 6 releases. The AI Council sees only the table for the next release, as background.

![Portfolio view](images/ui-portfolio.png)

**Trade plans (Execution Ticket)** refresh every 15 seconds while open (the buy-back checklist about once a minute). They open from **Trade plan**, the `⚡` on a row, the summary bar, or stock details. Each starts with a one-line summary (*"Protective stop at $X. Scale-out sell limits at $Y / $Z."*), then shows the trailing stop, profit-taking limits (set 0.25% below each Fibonacci level), defensive trims (0.50% below price), the typical time the stock tops out, and a cash balance check. Each sell target and trim also shows the euros you would receive after estimated Nordea fees (trading fee for the level chosen in ⚙ Settings, plus the 0.3% currency fee); ⚠ marks sales where fees take 1% or more. The Peak Zone runs from a typical to a strong day for that stock, limited to what it can still reach before the close. **Drop after morning high** shows how far the stock usually falls after its high before 11:30 ET, to help you judge a buy-back price. The **Buy-back checklist** shows whether the stock has dropped enough since its morning high (at least what it does on 3 days in 4, and more than the fees), whether its price is above its 9 EMA with the 9 EMA above the 20 EMA, and whether VIX is falling and SPY and QQQ are rising (each against its 20 EMA on 5-minute prices). It is not a buy signal. **Cost to short** shows what short sellers pay to borrow the shares, with a warning from 5% and a stronger one from 20% a year, because rises in such stocks have tended to fade; from 20% the checklist also looks for a surge in the last 5 days. After selling everything, open it with the `⚡` on the stock's row; keep the stock on your watchlist so the row stays. **Exhausted** in the table means today’s range is at least 1.5 times the stock’s normal daily range. Its early sell limit steps from the bottom to the top of today's Peak Zone once price enters that range, and switches to **Above Peak Zone** if price breaks above the whole Peak Zone so it never recommends a sell limit below the current price. Use **🔔 Arm** to set an alert or **📋 Copy** to copy an order — **GEM never places broker orders**.

**Daily target check:** after each market close (or when you next start the app), your holdings' peak targets are compared with what really happened. A change is suggested only if it would also have been more accurate on recent days it was not chosen from, so most days there are none. Suggestions raise an alert and wait in Ask AI Council for **Apply new target** or **Discard**; nothing changes until you apply one. ⚙ Settings shows the last result.

![Execution Ticket](images/ui-execution-ticket.png)

---

## 6. Finding New Stocks (**Opportunities**)

The Stock Finder is at the top of the view, with the sector rotation board below it.

**Sector rotation board** shows where money is moving between 15 sector ETFs, compared with the S&P 500 (SPY). It is advisory only.
- **Market rotation** card: how much money is moving between sectors (0–100), **where it is heading** (e.g. `→ toward Defensives`, or `led by Energy` when there is no clear group), and a **▲/▼ 5D** chip showing whether rotation is speeding up or calming down compared with 5 trading days ago.
- **Rotation map**: each sector is a dot. Left–right is its **Flow** (is it beating SPY more or less than it usually does?); up–down is its **Momentum** (is that getting better or worse?). The four corners are **Leading** (strong and still improving), **Weakening** (strong but fading), **Lagging** (weak and still getting weaker) and **Improving** (weak but recovering). Sectors usually move clockwise through them: Improving → Leading → Weakening → Lagging. The arrowhead on each dot points the way it has moved over the last 3 trading days. Hover over (or tab to) a sector to see the path it took over the last 10 trading days while the others fade, or tick **Show all 10-day trails** to see every path at once. Held sectors have a white ring. Click a dot to jump to its row in the table. The map follows the table's filter buttons.
- **Flow** column: a signed score from −100 to +100. **Plus (green, bar to the right)** means money is rotating **into** the sector; **minus (red, bar to the left)** means it is rotating **out**. Each sector is compared with **its own last 40 trading days**, so a quiet sector and a jumpy one are judged on the same footing; **±100 is a very unusual move** (about three times the sector's normal swing). The table sorts by Flow, so the strongest inflows are at the top and the strongest outflows at the bottom. Hover for the underlying RS-Ratio and the sector's corner on the map.
- **Momentum** column: a small line of Flow over the last 10 trading days, plus a score from −100 to +100 for how fast Flow is changing (**▲** improving, **▼** deteriorating, **▶** steady). `+40 ▲ +60` means inflow is building; `+40 ▼ −50` means it is fading even though it is still positive.
- These scores need about 92 trading days of prices. Until a sector has that, its Flow falls back to a simpler 3-day average (or today's reading) and the hover text says so.
- The **Sector** column in **Portfolio → Positions** uses the same Flow and Momentum for each holding's sector; click it to jump to that sector on the board.
- The **Phase** pills and the rotation alerts still use the original 5-day / 20-day rules, which react faster. The two often disagree around turning points: a sector that has surged for a few days shows *Leading* in Phase but may still have a negative Flow with a high Momentum (on the map: **Improving**) until the move lasts long enough to beat its own 40-day norm. Read Phase as "what happened this week" and the map as "where the sector stands against its own recent history, and which way it is moving".

1. **Stock Finder (500+):** screens 500+ individual stocks (no indices, VIX products or macro ETFs) for strong momentum and low correlation to what you already hold. Click **📊 Top 20+ Table** for the full ranked list with sector filter and search, and **+ Watch** to add a pick to your watchlist.
2. **Sector Themes:** choose sectors (e.g. Semiconductors, Biotech), set max RSI and max picks, then **🔭 Scout New Sectors**.

---

## 7. Alerts

The **Alerts** view lists every active alert in a readable, stationary list — acknowledge each with **×** once reviewed. Below it you can arm **price & indicator triggers** (ticker, metric, condition, level) and turn on **⚡ Auto-tune alerts**, which re-tunes triggers to current price levels on a schedule (default engine: local rules, no AI). Advanced engine choices are tucked under **Engine settings**.

**Opening noise guard.** In the first 15 minutes after the 09:30 ET open, VWAP is based on very little trading and the price often crosses it back and forth. During that window, **VWAP Breakdown** and **VWAP Reclaim** alerts fire only if the price stays on the new side of VWAP for 2 minutes. A quick dip that snaps back is ignored. From 09:45 ET they fire straight away again.

**Timing notes.** Some alerts carry a grey **⏱** note saying they fired at a time known for whipsaw. These times are: around a scheduled release in the macro calendar (CPI, payrolls, PCE, FOMC through its press conference, plus ISM Manufacturing, ISM Services and JOLTS at 10:00 ET), the 10:00 ET data-release slot on other days (sentiment and housing data often land here), or within 10 minutes of the European close. The European close is 16:30 London time: 11:30 ET most of the year, 12:30 ET for a few weeks when US and UK clocks change on different dates. ISM and JOLTS only add these notes. Unlike CPI, payrolls, PCE and FOMC, they don't switch on the macro shield that tightens stops and reduces sizing. The note is context only. It never blocks or delays an alert, but the move deserves a second look before you act.

**Predicted Daily Peak Sell** (held stocks only) fires once, when the price climbs up through the predicted sell limit, e.g. *"AKAM: Predicted Daily Peak Sell — price reached sell limit $91.82"*. The limit sits slightly below the predicted top so a sell order there can fill. If the price is already above the limit, no new alert is set. After it fires, it won't repeat that day unless the predicted limit moves at least 0.5% higher.

**📰 News alerts (optional, off by default).** Turn the **ON/OFF** toggle in the *News alerts* box to have GEM watch public news for you while the dashboard is running. Pick **Check every** 5, 10, 15 (default), 20 or 30 minutes, or press **📰 Check News Now** for an immediate check. By default it only runs on weekdays from 04:00 to 20:00 Eastern.
- **Where it looks:** Federal Reserve, White House, FDA and SEC 8-K filings, trade-policy and presidential-remarks news, Yahoo Finance headlines for your holdings and watchlist, and Finnhub news if you have set a Finnhub key.
- **What it flags:** headlines that mention your tickers or company names, or high-impact topics such as tariffs, sanctions, export controls, executive orders, Fed meetings, offerings, trading halts, downgrades and guidance. Repeats are hidden for 72 hours.
- **How it is scored:** items that look important are rated 1–10 by the free Gemini model using only the public headline text. Your holdings, shares, cost and cash are never sent. Without a Gemini key a simpler built-in scorer is used, and it will raise fewer alerts.
- **What you see:** strong items (7 or higher, or 5 or higher on a stock you hold) show in the top alert bar and the Alerts list with a pill (**MACRO**, **POLICY**, **8-K**, **STOCK**, **SECTOR**), a **↗** link to the source, and the usual **×** to acknowledge. The box also lists recent market-moving headlines.
- **One alert per story:** when several outlets report the same news about a stock within 6 hours, you get one alert (the strongest version) with a **+N related** tag instead of several. Related headlines appear in the list marked *↳ related*. If you already acknowledged the story, related headlines stay quiet; a clearly bigger development (2+ points higher) still raises a new alert.

![Alerts view](images/ui-alerts.png)

---

## 8. Cloud Research (**Research**)

Open **Cloud jobs** at the top for the job cards and offline import; results (market regime, tail risk, backtests) are below it. While jobs run, a progress bar appears here (and above the page on other tabs), and each card shows **Running…** or **Failed**. Turn on **Auto-run during US session**, then tick **Auto** on each job you want included. Each card also has a **▶ Run** button (Stock Finder is run from **Opportunities**) and a badge showing how old its result is.

- Click **▶ Refresh All Cloud Insights** to run three Google Colab steps with live progress: **⚡ Options Flow**, **📑 Filing Risk**, and **🔭 Stock Finder**. (It no longer starts automatically — set `COLAB_AUTO_RUN_ON_STARTUP=1` if you want that.)
- The Stock Finder's ideas are listed in **Opportunities**. Once it has run, the Research card shows how many ideas it ranked, with an **Opportunities →** button, and the finished **✓ Stock Finder** chip in the progress banner opens them too.
- **Options Flow (V+ / V− vanna tags) and GEX now stay current by themselves** while the market is open, on your own PC — no Colab session needed. Option data is downloaded from Yahoo every 15 minutes (Yahoo's free option data is about 15 minutes delayed, and open interest only changes overnight). Between downloads, vanna is recalculated every minute and GEX every price update (about 30 seconds) against the live stock price, without extra downloads. If Yahoo says "too many requests", downloads pause (1 minute, doubling up to 15) and the last results stay on screen. Vanna also refreshes once at startup if the last result is over a day old. Only ticker symbols are used. Set `VANNA_AUTO_REFRESH=0` to turn the vanna schedule off.
- The status pill shows **Cloud: Ready** or **Cloud: Setup needed**; one-time setup steps are under a collapsed *show steps* section.
- **Deeper AI review of filings** (checkbox) adds an *advisory* plain-English read of each stock's SEC filings from an open-weight model (Qwen2.5-7B) running on a Colab L4 GPU. It appears in the **Filing risk** badge tooltip and the Stock Inspector as *"AI filing read (advisory)"*. It never changes the filing risk score; when the AI and the rule-based score differ by more than 30 points you'll see **⚠ Models disagree — read the filing**. If no suitable GPU is available, the scan runs without it and says so.
- **Dismissing a filing risk that is out of context.** The filing scan reads keywords, so it can flag something that no longer matters (for example, shares issued for an acquisition that has already closed). Open the stock's details: under the key numbers, a high filing risk shows **✕ Dismiss**. Type a short reason (required). The badge turns grey and reads *"Filing risk 91 · dismissed"*, and it drops out of Today's filing-risk notice. The AI Council still sees the original score, plus your reason. The dismissal is tied to the SEC filings you saw: it stays in place when later scans re-read the same filings, and the badge comes back as soon as the company files something new, so you can re-check it. (Dismissals made against an older scan that didn't record filing IDs still last only for that scan.) Use **↺ Restore** to undo. Filing risk is not part of the Favorable / High Risk signal score, which uses only price and volume indicators.
- **📰 Run News & Earnings Digest (L4)** is a separate, manual cloud job (about 10–15 minutes, uses Colab compute units). It is not part of *Refresh All Cloud Insights*. It reads headlines for 500+ stocks, then writes a short plain-English summary, a sentiment score and (where available) the tone of the earnings call for the most relevant 40–60. A status line shows how fresh it is and which model was used. Only ticker symbols are sent — never your shares, cost or cash. Results show in the **Stock Finder** notes column and in a **📰 Universe Catalysts & Earnings Tone** block in Today's Brief, and the AI Council can read them. If no GPU model is available, or the first model download uses up the time window, it falls back to a simpler headline score instead of failing.
- **Suggested Rule Tweaks** are read-only until you approve them. **Offline Colab Calibration (JSON)** lets you export/import results without a live connection.

---

## 9. Consulting the AI Council

Click **Ask AI Council** (or press `C`). The Council opens as a **docked side panel**, so you can keep using the table, charts and views while you read. The single-row header gives you **Update** (runs a fresh briefing), **+ New** (archives and resets), Sessions history, Settings, **Expand / Dock** for full-screen reading (GEM remembers your choice), and Close.

- Open **`+`** in the message bar for quick prompts (**News Scan**, **Market Analysis**, **Audit Portfolio**, **Risk Regime**, **Deep Dive Watchlist**, **Review Log**), pick your Gemini model directly inside the composer (defaults to **Gemini Helium (High)**), and toggle **⚡ Quick** or **1m** intraday chart context before sending with the circular send button.
- The Council can look up the exact wording of any trading rule by its ID when it needs it, but its replies describe rules in plain English rather than quoting internal codes such as ENH_47 or MANDATE_06.
- **Apply and push** on a proposed rule saves it and publishes it to GitHub. For an existing rule, the card shows the current rule next to the full new text, which you can edit first. Removed and added words are marked. If other rule changes are waiting, nothing is pushed until you read them all and click **Commit and push**.
- Within one chat, the Council remembers the conversation, so follow-up questions and tool steps only send what's new. That makes them cheaper, and usually quicker. **New Chat** (or switching model) starts it fresh. The Council's AI engine (agy) saves a copy of each conversation on your computer; GEM deletes those copies when they're no longer needed, so your holdings don't pile up there.
- The Council can also search your past trade lessons and Council decisions by meaning (a local, private search — nothing leaves your computer). It works out of the box; for better matching, optionally run `pip install fastembed`.
- Every question (typed or a quick prompt) sends the Council your full live data. The first question of a chat also carries the Council's instructions and rules; when that is too big for one message to the AI model, GEM sends it as two messages in the same conversation (instructions first, then your data and question). That first answer takes a few seconds longer, but nothing is left out. If the data alone ever gets too large for the AI model's input limit, GEM leaves out whole optional sections first, in this order: SEC filing analysis, the options volatility surface, your oldest trade lessons, then the 1m chart summary. The Council is told which sections are missing, and a yellow notice at the top of the chat names them. Prices, positions, cash and the trading rules are never left out this way.
- The Council's AI engine runs with its built-in tools switched off: it cannot open files, run commands, search the web or use a browser on its own. It only sees what GEM sends it and asks GEM for anything else. If it ever manages to use one of those capabilities anyway, GEM throws that answer away and shows an error instead; if it only tries and is blocked, you see a yellow notice and the answer is kept.
- Web searches (for example in **News Scan**) and the background news check for each ticker go through a separate search-only engine. It can search the web and nothing else, and it only ever receives the search question or the ticker symbol, never your portfolio. The sector scout uses it too, and only ever sends today's date and the sector name.
- The price proofs, cash reconciliation and regime read-out are folded into a closed **🧮 Calculation audit** panel at the end of the reply. Click it if you want to check the numbers.
- Every verdict is labelled **AI Advisory** (e.g. *AI Advisory: Hold*) with *"Advisory only — no order placed"*.
- Suggested portfolio or rule changes appear as **Proposal Cards** you can inspect, edit, **Apply**, or **Discard** — nothing changes automatically.
- Reloading the page keeps your current conversation; opening a new browser session archives it under **SESSIONS** and starts fresh.

![AI Council docked beside the dashboard](images/ui-ai-council-docked.png)

---

## 10. On Your Phone

Every view works on a phone: the tabs scroll sideways, and wide tables scroll inside their cards.

<p><img src="images/ui-mobile-today.png" alt="Today view on a phone" width="300"></p>

---

## 11. Keyboard Shortcuts

- `1`–`5` — Switch view (Today, Portfolio, Opportunities, Alerts, Research)
- `/` — Focus the table filter
- `C` — Open/close the AI Council
- `Tab` / `Enter` — Move through table rows and sortable headers; Enter opens a chart or sorts
- `Esc` — Close the open chart, ticket, popover or dialog
- `Enter` / `Shift + Enter` — Send chat message / new line

Animations are switched off automatically if your system is set to reduce motion.
