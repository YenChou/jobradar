"""France Travail 官方 API（francetravail.io，免費）。

需要環境變數 FT_CLIENT_ID / FT_CLIENT_SECRET（沒有就自動跳過，不影響其他來源）。

註冊步驟（一次性，約 5 分鐘）：
1. 到 https://francetravail.io 註冊帳號
2. 建立一個 application，訂閱「API Offres d'emploi v2」
3. 拿到 client_id / client_secret，設成 GitHub repo secrets：
   FT_CLIENT_ID、FT_CLIENT_SECRET
"""
from __future__ import annotations

import collections
import logging
import re
import os
import time

import requests

from scraper.net import TIMEOUT, Budget, session

from scraper.util import to_date_str, to_utc_iso

log = logging.getLogger("chasse.francetravail")
HTTP = session()

PAGE_SIZE = 150  # API 單次上限
PAGES = 2
# 搜尋詞已有一百多個（每個約 1.2 秒）。Budget 會預留一次最壞請求（約 92 秒）的邊際，
# 實際可用的時間是這個數字減掉邊際。
TIME_BUDGET_S = 420

# origineOffre：1＝France Travail 自己收的職缺，2＝合作職缺網站轉來的。一般查詢本來就含
# 合作職缺（2026-10-07 實測：「CRM」43 筆中 16 筆是合作職缺；另查 origineOffre=2 只多約 5 筆），
# 所以每個搜尋詞只查一次。APEC 不在合作網站裡，APEC 改由本機抓（scraper/local_apec.py）。

TOKEN_URL = "https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=%2Fpartenaire"
SEARCH_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"


def fetch(search_terms: list[str], max_days_old: int = 7) -> list[dict]:
    client_id = os.environ.get("FT_CLIENT_ID")
    client_secret = os.environ.get("FT_CLIENT_SECRET")
    if not client_id or not client_secret:
        log.info("France Travail：未設定 FT_CLIENT_ID / FT_CLIENT_SECRET，跳過（其他來源照常）")
        return []

    token = _get_token(client_id, client_secret)
    if not token:
        return []

    jobs: list[dict] = []
    seen_ids: set[str] = set()
    origins: collections.Counter = collections.Counter()   # 職缺實際來自哪裡，寫進 log
    budget = Budget(TIME_BUDGET_S)
    for i, term in enumerate(search_terms):
        if budget.expired():
            # 只警告一次：以前在迴圈裡每個剩下的詞都印一行
            log.warning("France Travail 時間預算用完，%r 之後的 %d 個搜尋詞跳過", term, len(search_terms) - i)
            break
        for page in range(PAGES):
            if budget.expired():
                break
            offers = _search(token, term, max_days_old, page)
            for o in offers:
                oid = o.get("id")
                if oid in seen_ids:
                    continue
                seen_ids.add(oid)
                job = _to_job(o)
                origins[_origin_label(o)] += 1
                jobs.append(job)
            log.info("France Travail %r p%d → %d 筆", term, page, len(offers))
            time.sleep(1)
            if len(offers) < PAGE_SIZE:
                break  # 不足一頁代表沒有下一頁
    # 職缺來自 France Travail 自己還是哪個合作網站
    log.info("France Travail 職缺來源分布：%s", dict(origins.most_common()))
    return jobs


def _get_token(client_id: str, client_secret: str) -> str | None:
    try:
        r = HTTP.post(
            TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": f"api_offresdemploiv2 o2dsoffre",
            },
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        return r.json()["access_token"]
    except Exception as e:
        log.warning("France Travail 取得 token 失敗: %s", e)
        return None


def _search(token: str, term: str, max_days_old: int, page: int = 0) -> list[dict]:
    lo = page * PAGE_SIZE
    params = {
        "motsCles": term,
        # 新鮮度。API 只接受 1/3/7/14/31：取「夠涵蓋」的最小值
        "publieeDepuis": str(next((d for d in (1, 3, 7, 14, 31) if d >= max_days_old), 31)),
        "sort": "0",  # 0=關聯度遞減（1=日期、2=距離）。新鮮度已由 publieeDepuis 把關
        "range": f"{lo}-{lo + PAGE_SIZE - 1}",
    }
    try:
        r = HTTP.get(
            SEARCH_URL,
            params=params,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=TIMEOUT,
        )
        if r.status_code == 204:  # 無結果
            return []
        if r.status_code == 206:  # 部分內容：正常，代表還有更多筆
            return r.json().get("resultats", [])
        r.raise_for_status()
        return r.json().get("resultats", [])
    except Exception as e:
        log.warning("France Travail 搜尋 %r 失敗: %s", term, e)
        return []


def _partner(o: dict) -> dict | None:
    """合作職缺的來源網站（{"nom": "APEC", "url": ...}）；France Travail 自己的職缺回 None。"""
    origine = o.get("origineOffre") or {}
    partners = [p for p in (origine.get("partenaires") or []) if isinstance(p, dict)]
    if str(origine.get("origine")) != "2" and not partners:
        return None
    return partners[0] if partners else {}


def _origin_label(o: dict) -> str:
    p = _partner(o)
    if p is None:
        return "France Travail"
    return f"合作夥伴 {p.get('nom') or '（未具名）'}"


def _to_job(o: dict) -> dict:
    lieu = o.get("lieuTravail") or {}
    contrat = o.get("typeContrat") or None  # CDI / CDD / MIS(intérim)…
    if contrat == "MIS":
        contrat = "Intérim"
    elif contrat == "CDD":
        # typeContratLibelle 帶期間（「CDD - 3 Mois」「Contrat à durée déterminée - 15 Jour(s)」）：
        # 整理成「CDD 3 mois」交給 enrich，據此擋掉不到 6 個月的
        m = re.search(r"(\d+)\s*(mois|semaine|jour)", str(o.get("typeContratLibelle") or "").lower())
        if m:
            n, unit = int(m.group(1)), m.group(2)
            contrat = f"CDD {n} mois" if unit == "mois" else f"CDD {n if unit == 'semaine' else max(1, round(n / 7))} semaines"
    partner = _partner(o)
    origine = o.get("origineOffre") or {}
    # APEC 的職缺標成 APEC、連到 apec.fr 的那則職缺：網站的 APEC 篩選與統計照舊適用，
    # 使用者不必知道它是繞 France Travail 進來的。
    # 其他的一律標 France Travail、連到 France Travail 自己的職缺頁——合作網站轉貼來的
    # 也一樣（那一頁本身就有通往原站的連結）。以前合作職缺直接連原站，結果勾了
    # France Travail 點進去卻是六十幾個不同的網站。
    is_apec = bool(partner) and "apec" in (partner.get("nom") or "").lower()
    source = "APEC" if is_apec else "France Travail"
    ft_page = f"https://candidat.francetravail.fr/offres/recherche/detail/{o.get('id')}"
    if is_apec:
        url = partner.get("url") or origine.get("urlOrigine") or ft_page
    else:
        url = ft_page if o.get("id") else (origine.get("urlOrigine") or ft_page)
    return {
        "title": o.get("intitule") or "",
        "company": (o.get("entreprise") or {}).get("nom") or "",
        "location": lieu.get("libelle") or "France",
        "description": o.get("description") or "",
        "url": url,
        "source": source,
        "date_posted": to_date_str(o.get("dateCreation")),
        # 用 dateCreation（建立）而不是 dateActualisation（更新）：舊缺更新不算新缺
        "posted_at": to_utc_iso(o.get("dateCreation")),
        "contract": contrat,
        "work_mode": None,  # 由 pipeline 從描述判斷 télétravail 字樣
        "salary": (o.get("salaire") or {}).get("libelle"),
    }
