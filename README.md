# TRAD PUBLIC

在本機設計交易策略，回測台股、美股、加密貨幣現貨與永續合約。用滑鼠在 K 線上查看價格與指標，點選交易編號回到進出場位置，或逐根重播最近的 100 根 K 棒。

**[下載 Windows 啟動包 v2.4.0](https://github.com/efwfewfwf/TRAD-PUBLIC/releases/download/v2.4.0/TRAD-PUBLIC-v2.4.0.zip)**　·　[查看發行說明](https://github.com/efwfewfwf/TRAD-PUBLIC/releases)

![圖表復盤與逐筆交易明細](docs/chart.png)

## 在 Windows 啟動

1. 安裝 [Python 3.13](https://www.python.org/downloads/windows/)，並確認終端機可執行 `python --version`。
2. 下載上方的啟動包，完整解壓縮後雙擊 `Start-TRAD.cmd`。首次啟動需要連網安裝 Python 套件。
3. 瀏覽器自動開啟 [本機回測頁面](http://127.0.0.1:8877)。結束時回到終端機按 Ctrl+C。

直接從 Git 取得原始碼時，請一併安裝 Node.js 22.12 以上與 npm。首次啟動會自動執行 `npm ci` 和前端建置。

### 用命令列啟動（uv）

已安裝 [uv](https://docs.astral.sh/uv/) 時，不必另外安裝 Python 3.13 或建立虛擬環境，uv 會自動下載。在專案根目錄執行：

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
uv run --no-project --python 3.13 --with-requirements requirements.txt python run.py
```

前兩行只在第一次或修改 `frontend/src` 後執行。之後啟動只需要最後一行。

若出現 `WinError 10048`，代表 8877 埠已被其他程式占用，先關掉另一個 TRAD 再啟動。

執行後端測試：

```powershell
uv run --no-project --python 3.13 --with-requirements requirements.txt --with pytest --with httpx python -m pytest backend/tests -q
```

## 第一次回測

1. 在左上選擇市場，點放大鏡搜尋代碼、交易對或名稱，例如 6488、AMD、ADA/USDT。選擇 1、5、15、30 分鐘、1 小時或日線，加密市場另有 4 小時。輸入 20 到 3,000 根，按「套用根數」。日線也可直接選 1、3 或 5 年，每年按 365 個日曆日回推。也可以填入起日和迄日，再按「執行回測」。日期按 UTC 計算，包含首尾兩日，需有 2 到 3,000 根已收盤 K 棒。指標另取暖機資料，頁面顯示實際回測起訖與根數。選定日期後，頂端仍可看最新報價，圖表和績效只使用選定期間的已收盤資料。按「前一期」或「後一期」可向前或向後平移同樣的日曆天數，「清除日期」會回到最近區間。
2. 打開「回測參數」，調整本金、倉位上限、波動目標、ATR 停損與停利、冷卻期及交易成本，按「套用並回測」。
3. 在圖表選擇主圖與副圖指標，移動游標查看每根 K 棒的數值。B 代表買進，S 代表賣出。點逐筆交易編號可跳到對應區間，每筆百分比按起始本金計算。
4. 在「策略指標」選擇九套做多策略之一，可掛載 20 種內建指標，修改週期、進出場條件與連續確認根數。編輯完再按「套用並回測」。
5. 按「新增策略」設定自己的條件，或按「另存新策略」複製當前設定。命名後按「儲存並回測」，之後可從首頁選用。個人策略存在目前瀏覽器的本機儲存空間，清除網站資料後會遺失。
6. 打開「會計總帳」，查看這次回測的期末淨值、現金、持倉與損益。所有金額與分錄均為模擬結果，不涉及真實資金，也不會實際下單或扣款。每筆分錄列出入帳時間、會計科目和借貸金額。本金在暖機起日入帳，策略從回測起日開始交易。滑點已反映在成交價，備查分錄不重複扣款。
7. 按左側「投資組合」，用目前的策略、週期與回測參數同時回測 2 到 8 個標的，報酬按等權重合併。標的須屬於同一市場並使用相同計價幣別。頁面列出組合與等權持有的 Sharpe、最大回撤、各標的績效及分年報酬。組合每根 K 棒再平衡，未計再平衡成本。

![策略選擇、條件編輯與資料匯入](docs/strategy.png)

「NEW」標示本次新增的多頭排列帶量突破、短線回升（RSI 2）和布林下軌回歸。三套策略共用回測參數，實際績效會隨市場、區間與交易成本改變。

![會計總帳與複式分錄](docs/ledger.png)

![投資組合與等權持有比較](docs/portfolio.png)

## 從命令列掃描策略參數

在專案根目錄執行下列指令，使用內附的 BTC 日線比較 102 組參數，並將結果寫入 `sweep.csv`。需先啟動過 Windows 啟動包或依下方開發步驟建立 Python 環境。

```powershell
$env:PYTHONPATH = "backend/src"
.\backend\.venv\Scripts\python.exe -m trad.analytics.sweep BTC --out sweep.csv
```

可將 `BTC` 換成 `BTC ETH SPY` 或 `ALL`。掃描器以前 75% 的資料選擇參數，保留後 25% 檢查表現。若根據保留期間的結果反覆調整策略，就不能再把這段期間視為獨立驗證。

## 自訂指標與行情

- 公式支援四則運算和 `sma`、`ema`、`rsi`、`atr`、`shift`。例如 `(ema(close, fast) - ema(close, slow)) / atr(14)` 搭配 `{"fast": 12, "slow": 26}`。Python 格式只解析單一 return 表達式，無法執行外部程式。掛載前會用不同長度的資料檢查先前的指標值是否一致。
- CSV 可直接貼上或選擇檔案。首列為 `timestamp,open,high,low,close,volume`，另可加 `dividend` 欄。日期用 YYYY-MM-DD，按日期遞增且不得重複，只接受已收盤日線。檔案上限 1 MB，最多 10,000 根，需預留暖機期。
- 匯入時沿用目前標的的幣別與成本。匯入行情只用於當次操作，重新整理會還原。CSV 適用於股票和現貨日線。

## 成交與成本

策略只做多，不借款。收盤訊號最快在下一根開盤成交。跳空低於停損價時，按開盤價計入滑點。同根同時觸及停損和停利時，優先執行停損。

股票按市場估算交易成本。加密貨幣現貨預設每次成交收取 0.1% 手續費。基本滑點預設為 5 個基點，另估計成交量衝擊。右側顯示毛報酬、扣費淨報酬、最大回撤與樣本外門檻，點開門檻可查看未達標的原因。交易筆數按已平倉交易計算。

永續合約支援逐倉做多，首頁或回測參數可選 1 至 20 倍槓桿上限，預設 1 倍。現貨、台股和美股固定 1 倍。波動目標決定槓桿前的部位，套用保證金上限後再乘上受風控限制的槓桿。系統在進場時檢查預估強平距離至少為停損距離的兩倍，必要時降低倍數或放棄進場。逐筆明細會列出實際進場槓桿與初始保證金。平均曝險以持倉期間每根 K 棒的部位市值除以淨值計算。

強平以 BTC 分級維持保證金表和 K 棒成交價估算，可能與個別合約的實際級距、標記價及成交情況不同。資金費按歷史資金費率和結算標記價格估算。來源缺少標記價格時使用該根開盤價。開盤結算按開盤成交前部位計算，棒內其餘結算按收盤仍持有的部位計算，這會影響同根停損或停利時的費用。可選較短週期降低誤差。未模擬交易所完整下單限制。

各次回測獨立計算，沒有針對反覆挑選參數做跨次統計校正。歷史模擬無法保證未來表現。本程式僅供本機回測，不連接交易帳戶。

## 行情來源與更新頻率

選單使用 [Binance](https://www.binance.com/)、[FinMind](https://finmindtrade.com/) 與 [Nasdaq Trader](https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt) 的商品名錄。執行 `backend/src/trad/data/universe.py` 後重啟即可更新名錄。名錄涵蓋多個市場，可能包含已下市、暫停交易或無歷史行情的商品。自行選股可能有存活者偏差。

報價與回測需要網路，僅向行情來源查詢標的和週期。Binance 現貨與永續合約先查詢一次，之後由 WebSocket 推送最新價格，斷線時約 3 秒後重新連線。台股日線取自 [FinMind](https://finmindtrade.com/)，每檔約每小時更新一次；FinMind 無法提供時改用 [Yahoo Finance](https://finance.yahoo.com/)，並在畫面提示。台股盤中 K 線與美股取自 Yahoo Finance，報價約 10 秒再次查詢，可能有延遲或休市。Yahoo 資料沿用來源提供的分割調整價格與股息；FinMind 資料依除權息紀錄換算，配股視為分割。畫面上方為來源最近成交的本機時間，盤中 K 線與交易明細使用 UTC。未收盤 K 棒只在圖上顯示，指標與回測在收盤後更新。重播及 CSV 模式暫停連線報價。

18 檔標的另附截至 2026-11-30 的日線，連線失敗而改用這些資料時會顯示「離線快照」。各市場可用歷史長度不同，尤其是分鐘資料。

圖表採用 [TradingView Lightweight Charts™](https://www.tradingview.com/)，© 2026 TradingView, Inc.，採用 Apache License 2.0。

## 開發與驗證

```powershell
python -m venv backend/.venv
.\backend\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\backend\.venv\Scripts\python.exe -m pip install pytest httpx ruff pyright
.\backend\.venv\Scripts\python.exe -m ruff check backend/src backend/tests
.\backend\.venv\Scripts\python.exe -m pyright --project backend
.\backend\.venv\Scripts\python.exe -m pytest backend/tests -v
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\backend\.venv\Scripts\python.exe run.py
```
