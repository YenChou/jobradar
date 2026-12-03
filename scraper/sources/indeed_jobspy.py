"""Indeed France — 透過 JobSpy (https://github.com/speedyapply/JobSpy)。

JobSpy 走 Indeed 內部 API，目前不需 proxy，是最穩的來源。
之後要加 LinkedIn 時，把 site_name 加上 "linkedin" 並配置 proxies 即可。
"""
from __future__ import annotations

import logging
import time

from scraper.net import Budget, retry_call
from scraper.util import clean_str, is_missing, to_date_str

log = logging.getLogger("chasse.indeed")
TIME_BUDGET_S = 600


def fetch(search_terms: list[str], hours_old: int = 72, results_per_term: int = 50,
          country: str = "France", source: str = "Indeed", country_code: str = "FR",
          time_budget_s: int = TIME_BUDGET_S) -> list[dict]:
    """country：JobSpy 的 Indeed 國家（"France"、"Singapore"）；source：網站上顯示的來源名；
    country_code：寫進職缺的國家碼，enrich 依它決定地區與只適用某國的標籤（新加坡的「需法文」）。"""
    try:
        from jobspy import scrape_jobs
    except ImportError:
        log.error("python-jobspy 未安裝：pip install python-jobspy")
        return []

    jobs: list[dict] = []
    budget = Budget(time_budget_s)
    for term in search_terms:
        if budget.expired():
            log.warning("%s 時間預算用完，%r 之後的搜尋詞跳過", source, term)
            break
        # JobSpy 內部自己發請求，用不到 net.session 那層重試，所以包在外面。
        try:
            df = retry_call(
                lambda: scrape_jobs(
                    site_name=["indeed"],
                    search_term=term,
                    location=country,
                    country_indeed=country,
                    results_wanted=results_per_term,
                    hours_old=hours_old,
                    description_format="markdown",
                ),
                what=f"{source} {term!r}",
            )
        except Exception as e:  # 重試到底仍失敗；單一搜尋詞失敗不影響其他
            log.warning("%s 搜尋 %r 失敗: %s", source, term, e)
            continue

        for _, row in df.iterrows():
            jobs.append(
                {
                    "title": clean_str(row.get("title")),
                    "company": clean_str(row.get("company")),
                    "location": clean_str(row.get("location")),
                    "description": clean_str(row.get("description")),
                    "url": clean_str(row.get("job_url")),
                    "source": source,
                    "country": country_code,
                    "date_posted": to_date_str(row.get("date_posted")),
                    # CDI／CDD 是法國的合約制度；新加坡的 fulltime 不換成 CDI
                    "contract": (clean_str(row.get("job_type")) or None) if country_code == "FR" else None,
                    "work_mode": "remote" if row.get("is_remote") is True else None,
                    "salary": _salary(row),
                }
            )
        log.info("%s %r → %d 筆", source, term, len(df))
        time.sleep(3)  # 對來源友善，降低被限流風險
    return jobs


def _salary(row) -> str | None:
    lo, hi = row.get("min_amount"), row.get("max_amount")
    if is_missing(lo) or is_missing(hi) or not lo or not hi:
        return None
    # currency/interval 也可能是 NaN——truthy，所以 `or "EUR"` 擋不住，
    # 使用者會看到「40,000–50,000 nan/an」。
    currency = clean_str(row.get("currency")) or "EUR"
    interval = clean_str(row.get("interval")) or "an"
    try:
        return f"{int(lo):,}–{int(hi):,} {currency}/{interval}"
    except (TypeError, ValueError):
        return None
