"""MyCareersFuture — 新加坡政府的求職入口（Workforce Singapore）。

為什麼要抓這個：新加坡要替外國人申請 Employment Pass／S Pass 的職缺，雇主得先在這裡
刊登一段時間，所以「願意聘外國人」的職缺幾乎都會出現在這裡。

網站前端是 SPA，背後打的是公開的 JSON API（不用登入）：
    GET https://api.mycareersfuture.gov.sg/v2/jobs?search=<關鍵字>&limit=100&page=0&sortBy=new_posting_date
這個 API 沒有官方文件，加這個來源時開發環境也連不到它，所以欄位名稱做了多候選防禦性解析
（跟 APEC 一樣）：認不出來時 log 會印出回應的 keys，照著修就好。

每輪先讀 api 主機的 robots.txt，不允許 /v2/jobs 就整組跳過（讀不到也跳過；404 表示沒有限制）。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from scraper.net import TIMEOUT, Budget, blocked_reason, report_blocked, session
from scraper.util import clean_str, to_date_str

log = logging.getLogger("chasse.mcf")
HTTP = session()

SOURCE = "MyCareersFuture"
API = "https://api.mycareersfuture.gov.sg/v2/jobs"
ROBOTS_URL = "https://api.mycareersfuture.gov.sg/robots.txt"
JOB_PAGE = "https://www.mycareersfuture.gov.sg/job/{uuid}"
HEADERS = {
    "accept": "application/json",
    "user-agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
}
PAGE_SIZE = 100
# Budget 會預留一次最壞請求（約 92 秒）的邊際：設 120 秒時實際只剩約 28 秒，
# 2026-12-03 那輪 23 個搜尋詞只跑了 7 個。每個詞約 2 秒（含 1 秒間隔），300 秒很夠。
TIME_BUDGET_S = 300
PAUSE_S = 1


class _Blocked(Exception):
    pass


def _pick(d, *keys, default=None):
    """依序試多個候選欄位；值是 dict 也接受（例如 postedCompany: {name: ...}）。"""
    if not isinstance(d, dict):
        return default
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return default


def fetch(search_terms: list[str], hours_old: int = 72) -> list[dict]:
    if not search_terms or not _robots_allow():
        return []
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours_old)).date().isoformat()
    budget = Budget(TIME_BUDGET_S)
    jobs: list[dict] = []
    seen: set[str] = set()
    for i, term in enumerate(search_terms):
        if budget.expired():
            log.warning("MyCareersFuture 時間預算用完，%r 之後的搜尋詞跳過", term)
            break
        try:
            found = _search(term, cutoff, seen)
        except _Blocked as e:
            report_blocked(SOURCE, f"{e}；剩 {len(search_terms) - i - 1} 個搜尋詞不送")
            break
        jobs += found
        log.info("MyCareersFuture %r → %d 筆（%d 小時內）", term, len(found), hours_old)
        time.sleep(PAUSE_S)
    log.info("MyCareersFuture 合計 → %d 筆", len(jobs))
    return jobs


def _search(term: str, cutoff: str, seen: set[str]) -> list[dict]:
    params = {"search": term, "limit": PAGE_SIZE, "page": 0, "sortBy": "new_posting_date"}
    try:
        r = HTTP.get(API, params=params, headers=HEADERS, timeout=TIMEOUT)
    except Exception as e:   # 連線失敗：只影響這個詞（net.session 已經重試過）
        log.warning("MyCareersFuture 搜尋 %r 失敗: %s", term, e)
        return []
    reason = blocked_reason(r)
    if reason:
        raise _Blocked(reason)
    try:
        r.raise_for_status()
        data = r.json()
    except ValueError:
        if (getattr(r, "text", "") or "").lstrip().startswith("<"):
            raise _Blocked(f"HTTP {r.status_code}，回了 HTML 頁面而不是 JSON")
        log.warning("MyCareersFuture 搜尋 %r 回應不是 JSON", term)
        return []
    except Exception as e:
        log.warning("MyCareersFuture 搜尋 %r 失敗: %s", term, e)
        return []

    results = _pick(data, "results", "jobs", "data", default=[])
    if not isinstance(results, list):
        log.warning("MyCareersFuture 回應格式認不出來；keys=%s", list(data)[:10] if isinstance(data, dict) else type(data))
        return []
    out = []
    for o in results:
        job = _to_job(o)
        if not job or job["url"] in seen:
            continue
        # 依日期新到舊排序：比 cutoff 舊就不收（沒有日期的保留，交給 30 天滾動下架）
        if job["date_posted"] and job["date_posted"] < cutoff:
            continue
        seen.add(job["url"])
        out.append(job)
    return out


def _to_job(o) -> dict | None:
    if not isinstance(o, dict):
        return None
    title = clean_str(_pick(o, "title", "jobTitle"))
    if not title:
        return None
    meta = _pick(o, "metadata", default={})
    company = _pick(o, "postedCompany", "hiringCompany", "company", default={})
    company_name = clean_str(company.get("name") if isinstance(company, dict) else company)
    uuid = clean_str(_pick(o, "uuid", "id", "jobPostId"))
    url = clean_str(_pick(meta, "jobDetailsUrl")) or (JOB_PAGE.format(uuid=uuid) if uuid else "")
    # 公告日：原始刊登日優先（newPostingDate 是重新刊登後的日期，舊缺重新上架也會變新）
    posted = to_date_str(_pick(meta, "originalPostingDate", "newPostingDate", "createdAt")
                         or _pick(o, "postingDate", "originalPostingDate", "newPostingDate"))
    desc = clean_str(_pick(o, "description", "jobDescription"))
    return {
        "title": title,
        "company": company_name,
        "location": "Singapore",
        "description": BeautifulSoup(desc, "html.parser").get_text(" ", strip=True) if "<" in desc else desc,
        "url": url,
        "source": SOURCE,
        "country": "SG",
        "date_posted": posted,
        "contract": None,
        "work_mode": None,
        "salary": _salary(_pick(o, "salary", default={})),
    }


def _salary(s) -> str | None:
    if not isinstance(s, dict):
        return None
    lo, hi = s.get("minimum"), s.get("maximum")
    try:
        lo, hi = int(lo), int(hi)
    except (TypeError, ValueError):
        return None
    if not lo or not hi:
        return None
    kind = s.get("type")
    interval = clean_str(kind.get("salaryType") if isinstance(kind, dict) else kind) or "Monthly"
    return f"{lo:,}–{hi:,} SGD/{interval.lower()}"


def _robots_allow() -> bool:
    try:
        r = HTTP.get(ROBOTS_URL, headers=HEADERS, timeout=TIMEOUT)
    except Exception as e:
        log.warning("MyCareersFuture robots.txt 讀不到，這輪跳過：%s", e)
        return False
    reason = blocked_reason(r)
    if reason:
        report_blocked(SOURCE, f"robots.txt {reason}；整組跳過")
        return False
    if r.status_code == 404:
        return True
    if r.status_code != 200:
        log.warning("MyCareersFuture robots.txt HTTP %d，這輪跳過", r.status_code)
        return False
    rp = RobotFileParser()
    rp.parse((r.text or "").splitlines())
    if not rp.can_fetch("*", f"{API}?search=marketing"):
        log.error("MyCareersFuture 的 robots.txt 不允許 %s，整組跳過", API)
        print(f"::warning title=MyCareersFuture robots.txt::不允許 {API}，這個來源整組跳過", flush=True)
        return False
    return True
