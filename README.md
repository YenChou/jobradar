# Jo's Chasse 📡

每天自動抓取法國求職平台。主力是 **International Business／Asia**（國際業務、進出口、國際客戶、
國際採購，能當國際團隊之間的橋樑）：這一類排第一、加分，搜尋詞也排最前面。其次篩出九類行銷職缺（Marketing Operations、Performance
Marketing、CRM、Customer、Marketing Analytics、Marketing Produit、Études / Insights、Coordinator、Assistant）與六類業務／客戶職缺
（Account Management、Sales Ops、BizDev APAC、International Project、Community、
Taiwan / APAC），再加上明確要求中文的職缺（不限職類），發布成可篩選的靜態網站。

業務類的職稱在法國很多，所以 BizDev APAC、International Project、Community 要帶
亞洲／國際脈絡才收（例如 Account Executive - APAC、International Project Coordinator、
描述要求多語的 Community Manager），規則見 `keywords.yml` 的 `require_title`／`require_text`。

網站：https://yenchou.github.io/jobradar/

規劃書（來源分級、關鍵字規格、付費選項）：見專案 Artifact「Jo's Chasse 規劃書」。

## 架構

```
GitHub Actions（每天巴黎 12:00 與 19:00 兩輪）
  │  cron 只吃 UTC，巴黎有日光節約時間，所以排四條 cron，
  │  再由 gate 步驟挑出當季正確的那兩條（另外兩條會跳過）
  └─ python -m scraper.main
       ├─ net.py                       共用 HTTP 層：重試、逾時、時間預算
       ├─ sources/indeed_jobspy.py     Indeed（JobSpy）
       ├─ sources/wttj.py              Welcome to the Jungle（Algolia API）
       ├─ sources/france_travail.py    France Travail 官方 API（需金鑰，無則跳過）
       ├─ sources/apec.py              APEC（站內搜尋 webservice）
       ├─ sources/isarta.py            Isarta（行銷／傳播職缺板列表頁）
       ├─ sources/hellowork.py         HelloWork（列表走 JobSpy，詳情頁自己抓、有名額上限）
       ├─ sources/mycareersfuture.py   新加坡 MyCareersFuture（公開 JSON API；Indeed Singapore 共用 indeed_jobspy.py）
       ├─ sources/career_pages.py      公司官網職缺頁：Greenhouse、Lever 的公開 API（公司名單在 keywords.yml）
       ├─ enrich.py                    分類、過濾、加權、去重
       └─ docs/data/jobs.json          （30 天滾動資料）
docs/index.html                        GitHub Pages 網站（職缺／封存兩個分頁）
keywords.yml                           所有分類與排序規則（改這裡，不用改程式）
```

每個來源獨立：一個掛掉不影響其他，Actions log 會顯示每個來源抓到幾筆。

## 網站功能

- **Freelance**：搜尋詞另有行銷接案與中文翻譯接案；「Freelance」標籤看合約欄位（WTTJ 的 freelance、
  Indeed 的 contract、France Travail 的 LIB）、職稱的 freelance，或內文的 mission freelance／TJM／
  portage salarial／auto-entrepreneur。「中文翻譯」標籤：翻譯、口譯、在地化、字幕、審稿且要中文的職缺，
  不屬於行銷職類也收。合約篩選也多一個 Freelance。
- **新加坡**：另外抓 Indeed Singapore（MyCareersFuture 已停用：投遞要用 Singpass 登入，
  只開放新加坡公民與永久居民）。職稱沿用同一套，加上法文能力的搜尋詞；地區篩選選「新加坡」。
  「需法文」標籤只標新加坡的職缺，跟「需中文」一樣，明確要求法文的職缺不限職類都收。
- **篩選**：時間、職類、地區、工作型態、合約、標籤（需中文／國際／英文JD／Assistant／影音內容）、來源、投遞狀態。
- **英文JD**：職缺內文是用英文寫的（數英文、法文常用虛詞的比例判斷，只看內文不看職稱）。
  跟「國際」不同：法文 JD 寫「anglais courant」是國際，不是英文JD。沒有內文的職缺不判斷。
- **需中文**：明確要求中文的職缺（mandarin、chinois courant、Langues : …chinois⋯）
  不論職類都收，非行銷職缺也會出現。
- **國際**：提到國際環境、英文、中國市場（international、anglais、english、chinois⋯）
  的職缺掛這個標籤，但不會只因為這樣就被收進來——anglais 幾乎每個職缺都會提。
- **投遞追蹤**：每筆可標記「已投遞／面試中／略過」，存在瀏覽器 localStorage，不用帳號。
- **封存分頁**：按卡片右下角的「封存」把職缺留下來；標記「已投遞」「面試中」會自動封存。
  職缺超過 30 天會從 `jobs.json` 下架，但**封存的職缺會保留**——封存當下就把整筆
  快照存進 localStorage，所以下架後仍查得到（會標示「已下架」）。
  附匯出／匯入 JSON 備份：localStorage 只存在這台瀏覽器，換裝置或清資料就沒了。
- **LinkedIn 聯絡追蹤**：封存頁每筆有一個勾選項。投遞之後通常要去聯絡 HR 或
  該 team 的人，聯絡完勾起來就會記下日期；未勾的標「待聯絡」並排在最前面，
  另有「只看待聯絡（n）」可以只列還沒做的。
- **手動貼職缺**：JobTeaser、TrueUp 的 email alert 看到好職缺，貼網址就能入庫。

## 本地測試

系統 Python 可能太舊（JobSpy 需要 3.10+），用 uv 建虛擬環境：

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt

.venv/bin/python tests/test_keywords.py          # 改過 keywords.yml 就跑一次，確認分類規則沒壞
.venv/bin/python tests/test_apec_blocking.py     # 站方擋人時的處理（也可以用 pytest tests/ 跑）
.venv/bin/python tests/test_fashionjobs_blocking.py
.venv/bin/python -m pytest tests/test_posted_at.py   # 刊登時刻（24 小時內的篩選）、重新刊登不算新缺、教職排除
.venv/bin/python -m scraper.main --demo          # 不上網，用示範資料跑完整 pipeline
.venv/bin/python -m scraper.main                 # 真實抓取（HOURS_OLD=168 可回抓一週）
.venv/bin/python -m http.server -d docs 8000     # 開 http://localhost:8000 看網站
```

真實抓取約 10 分鐘，會覆寫 `docs/data/jobs.json`，測完記得 `git checkout --` 還原。

## 日常調整

- **漏抓／誤抓**：改 `keywords.yml`（關鍵字、排除詞、城市加權），commit 即生效。
  排除規則會**回溯套用**——既有的 `jobs.json` 下次執行時會用新規則重新過濾。
- **需中文 誤判**：`bonus_tags.chinese` 的 `keep_keywords`（整字比對）與
  `keep_patterns`（正規表示式）命中就收，不論職類，所以寧缺勿濫——不要加
  「chinois + 動詞」這種也能指中國客戶、市場的片語。含關鍵字卻無關的片語（例如飯店
  Mandarin Oriental）加進 `ignore_phrases`，比對前會先刪掉。
- **加來源**：在 `scraper/sources/` 加一個模組，回傳同樣欄位的 dict list，
  在 `main.py` 的 `scrape_all()` 註冊一行。**先看對方的 `robots.txt`。**
- **LinkedIn**（Phase 3）：JobSpy 已支援，把 `site_name` 加上 `"linkedin"`；
  穩定抓取需要 residential proxy（約 $5–10/月），設定 `proxies=[...]`。

## APEC 本機抓取

APEC 自 2026-10-01 起用 DataDome 擋掉 GitHub Actions 的機房 IP（雲端每輪只送 1 個請求、
網站統計列標「被擋」）。改在自己的電腦上抓：家裡的網路是一般使用者的 IP，每天一次的
少量查詢可以正常抓。結果存成 `docs/data/apec.json` 推上 GitHub，雲端下一輪把它併進網站
（48 小時內的才算數，網站統計列會顯示「APEC N（本機）」）。

**一次性設定**（Mac／Windows／Linux 都一樣，指令在 repo 根目錄執行）：

```bash
git clone https://github.com/YenChou/jobradar.git && cd jobradar   # 已經有就 git pull
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt       # Windows：.venv\Scripts\python

.venv/bin/python -m scraper.local_apec run --no-push   # 先試抓一次（不推送），看會不會被擋
.venv/bin/python -m scraper.local_apec run             # 確認能推上 GitHub（第一次可能要登入）
.venv/bin/python -m scraper.local_apec install         # 每天 11:00 自動執行；--time 08:30 可改時間
```

**看結果**：`.venv/bin/python -m scraper.local_apec ui` 會開本地介面（只有這台電腦連得到），
列出每次執行的結果（成功／被擋／失敗、抓到幾筆、有沒有推上去），以及最近一次會上網站的
職缺，也可以按「立即執行」。執行紀錄只存在本機的 `local/`，不進 git。

- 排程：Mac 用 launchd（睡眠時錯過的那次醒來會補跑）、Windows 用工作排程器、Linux 用 cron。
  取消：`python -m scraper.local_apec uninstall`。
- 只在 `main` 分支上推送；家裡也被擋時不會覆寫上一次的結果，介面上會標「被擋」。
- 預設 11:00 是為了趕上雲端巴黎時間 12:00 那一輪；電腦沒開的那天就沒有 APEC 新職缺，
  其他來源不受影響。

## 維運

- **France Travail 金鑰**：到 https://francetravail.io 註冊 → 建 application →
  訂閱「API Offres d'emploi v2」→ repo Settings → Secrets and variables → Actions
  設 `FT_CLIENT_ID`、`FT_CLIENT_SECRET`。沒設金鑰時這個來源自動跳過。
- **排程延遲**：GitHub 的排程可能延遲 10–30 分鐘，屬正常現象。
- **時間預算**：每個來源有自己的上限，另外整輪抓取有一個總上限（`main.py` 的 `RUN_BUDGET_MIN`，
  預設 55 分鐘，也可以用環境變數 `RUN_BUDGET_MIN` 改）。各來源的上限會被「整輪還剩多少時間」截短，
  時間不夠時排在後面的來源整個跳過（Actions 頁面會警告），所以不管加了多少來源，抓取最多就是 55 分鐘，
  一定趕得上 workflow 的 `timeout-minutes: 75`，結果都會 commit。**來源在 `scrape_all()` 的順序就是優先順序。**
  正常一輪約 20 分鐘；會用到預算代表某個站在異常拖慢。
- **來源被擋**：403／405／429／503 或挑戰頁（Cloudflare、DataDome）算「被擋」，
  該來源整組收工（判斷在 `net.blocked_reason`）。網站統計列會把它標成黃色的「被擋」，
  滑鼠移上去看原因；Actions 執行結果頁最上面也會有警告。
- **重試**：連線失敗（含 DNS）與 429/5xx 會自動重試 2 次。注意每次重試都會
  重新吃掉完整 timeout，不只是退避秒數——單一請求最壞約 93 秒。

## 注意

- 只抓公開頁面、只存摘要＋原站連結，個人使用。抓取節奏刻意放慢（站與站之間、
  每個請求之間都有間隔），對來源網站友善也降低被封風險。

- **Fashion Jobs 已於 2026-09-14 移除**（模組檔與測試保留，未註冊使用）：

  - 該站的 `robots.txt` 對 `User-agent: *` 明確 `Disallow: /s/?keyword=*` 與
    `/s/?page=*`，而那是這個來源唯一可用的入口（robots.txt 公告的 sitemap
    子項是空的，無法用來發現職缺）。
  - 該站在 Cloudflare 後面。曾嘗試改用 `tls_client` 模擬瀏覽器 TLS 指紋，
    本機（住宅 IP）可行，但 **GitHub Actions 的機房 IP 仍被擋**——與指紋無關，
    是 IP 層級的封鎖。每天真正在跑的是 Actions，所以正式環境永遠抓不到。
  - 留著只剩成本：每次執行仍會送一個請求到對方明確不希望被存取的路徑，
    換回 0 筆資料。因此從 `main.py` 的 `scrape_all()` 移除註冊。
  - 唯一能讓它在雲端運作的方法是住宅 proxy（約 $5–10/月），但那是花錢繞過
    對方明確表達的拒絕，除非其 robots.txt 先改變，否則不建議。

- **HelloWork（2026-10 加入）**：加的時候開發環境連不到 hellowork.com，`robots.txt` 沒能人工確認，
  所以程式每輪先讀 `robots.txt`，搜尋頁或詳情頁被 Disallow 就整組跳過並在 Actions 頁面警告；
  讀不到也跳過。列表上沒有內文，所以另外抓詳情頁（每輪最多 100 則、每則間隔 1.5 秒，
  中文相關搜尋詞的結果優先），補過的下一輪不重抓。
- **Greenhouse、Lever（2026-11 加入）**：走兩家公開的 Job Board／Postings API（不用登入、本來就給人串接），
  不是爬網頁。要查哪些公司寫在 `keywords.yml` 的 `career_pages`；名單是依印象挑的，網址沒能逐一確認，
  找不到的公司會在 Actions 頁面列出來。只收地點在法國、72 小時內刊登的職缺，公告日用「第一次刊登」
  （Greenhouse 的 first_published、Lever 的 createdAt），不用「最後更新」。
- 其餘五個來源的 `robots.txt` 都查過：Indeed、Welcome to the Jungle、APEC、
  Isarta 均允許我們使用的路徑。France Travail 的 API 主機雖有 `Disallow: /`，
  但那是擋爬蟲用的；我們走的是註冊過、帶 `client_id`／`client_secret` 的官方
  認證端點，規範我們的是 API 使用條款而非 robots.txt。
