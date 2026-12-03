"""新加坡：Indeed Singapore、MyCareersFuture、「新加坡」地區、只標新加坡的「需法文」。

開發環境連不到新加坡的站，用假 HTTP 與假 JobSpy 驅動。

執行：.venv/bin/python tests/test_singapore.py（或 pytest tests/test_singapore.py）
"""
import contextlib
import logging
import pathlib
import sys
import types
from datetime import datetime, timedelta, timezone

import pandas as pd

logging.basicConfig(level=logging.CRITICAL)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import jobspy
from scraper import enrich, main, net
from scraper.main import load_cfg
from scraper.sources import indeed_jobspy
from scraper.sources import mycareersfuture as mcf

cfg = load_cfg()
TODAY = datetime.now(timezone.utc).date()
day = lambda n: (TODAY - timedelta(days=n)).isoformat()


@contextlib.contextmanager
def patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


class Resp:
    def __init__(self, status=200, data=None, text=None, headers=None):
        self.status_code, self._data, self.headers = status, data, headers or {}
        self.text = text if text is not None else ("{}" if data is not None else "")

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeHTTP:
    def __init__(self, robots=Resp(404), search=None):
        self.robots, self.search, self.calls = robots, search or (lambda term: Resp(200, {"results": []})), []

    def get(self, url, params=None, **kw):
        self.calls.append((url, params))
        if url == mcf.ROBOTS_URL:
            return self.robots
        return self.search(params["search"])


def run_mcf(terms, http):
    net.BLOCKED.clear()
    with patched(mcf, HTTP=http, time=types.SimpleNamespace(sleep=lambda s: None)):
        return mcf.fetch(terms, 72)


fail = 0
def ok(c, m):
    global fail
    print(("✅" if c else "❌") + " " + m)
    if not c:
        fail += 1


def mcf_job(uuid, title, posted, **kw):
    return {"uuid": uuid, "title": title, "description": "<p>Fluent in <b>French</b> and English.</p>",
            "postedCompany": {"name": "Acme Pte Ltd"},
            "metadata": {"originalPostingDate": posted, "jobDetailsUrl": f"https://www.mycareersfuture.gov.sg/job/x-{uuid}"},
            "salary": {"minimum": 4000, "maximum": 5500, "type": {"salaryType": "Monthly"}}, **kw}


print("── MyCareersFuture ──")
data = {"results": [mcf_job("a1", "Marketing Coordinator", day(0)), mcf_job("a2", "CRM Coordinator", day(1)),
                    mcf_job("a3", "Marketing Executive", day(10))]}
http = FakeHTTP(search=lambda term: Resp(200, data))
jobs = run_mcf(["marketing coordinator", "crm coordinator"], http)
ok([j["title"] for j in jobs] == ["Marketing Coordinator", "CRM Coordinator"],
   f"只收 72 小時內刊登的，兩個詞撈到同一筆只留一筆：{[j['title'] for j in jobs]}")
j = jobs[0]
ok(j["country"] == "SG" and j["location"] == "Singapore" and j["source"] == "MyCareersFuture", "國家、地點、來源")
ok(j["company"] == "Acme Pte Ltd" and j["date_posted"] == day(0), "公司、公告日用 originalPostingDate")
ok(j["description"] == "Fluent in French and English." and j["salary"] == "4,000–5,500 SGD/monthly",
   f"內文去 HTML、薪資：{j['description']!r} {j['salary']!r}")
ok(j["url"].startswith("https://www.mycareersfuture.gov.sg/job/"), "連結到職缺頁")
ok(http.calls[1][1]["sortBy"] == "new_posting_date" and http.calls[1][1]["search"] == "marketing coordinator",
   "依刊登日新到舊搜尋")
r = enrich.classify(j, cfg)
ok(r["region"] == "singapore" and "french" in r["bonus_tags"] and "coordination" in r["categories"],
   f"分類：地區新加坡、需法文、Coordinator → {r['region']} {r['bonus_tags']} {r['categories']}")
alt = {"jobs": [{"id": "b1", "jobTitle": "Account Manager", "hiringCompany": {"name": "B"},
                 "postingDate": day(0)}]}
jobs = run_mcf(["x"], FakeHTTP(search=lambda t: Resp(200, alt)))
ok(len(jobs) == 1 and jobs[0]["company"] == "B" and jobs[0]["url"].endswith("/job/b1"),
   "欄位名稱不同也認得（防禦性解析）")
jobs = run_mcf(["x", "y"], FakeHTTP(robots=Resp(200, text="User-agent: *\nDisallow: /v2/\n")))
ok(jobs == [], "robots.txt 不允許 → 整組跳過")
http = FakeHTTP(search=lambda t: Resp(403, text="x", headers={"server": "cloudflare"}))
jobs = run_mcf(["x", "y", "z"], http)
ok(jobs == [] and "MyCareersFuture" in net.BLOCKED and len(http.calls) == 2, "被擋就整組收工並回報")

print()
print("── Indeed Singapore ──")
calls = []
def fake_scrape(**kw):
    calls.append(kw)
    return pd.DataFrame([{"title": "International Account Manager", "company": "C", "location": "Singapore",
                          "description": "Fluent French required.", "job_url": "https://sg.indeed.com/1",
                          "job_type": "fulltime", "date_posted": day(0)}])
with patched(jobspy, scrape_jobs=fake_scrape), patched(indeed_jobspy, time=types.SimpleNamespace(sleep=lambda s: None)):
    jobs = indeed_jobspy.fetch(["French speaking"], 72, 50, country="Singapore", source="Indeed SG", country_code="SG")
ok(calls[0]["country_indeed"] == "Singapore" and calls[0]["location"] == "Singapore", "JobSpy 查新加坡的 Indeed")
ok(jobs[0]["source"] == "Indeed SG" and jobs[0]["country"] == "SG" and jobs[0]["contract"] is None,
   "來源標 Indeed SG；fulltime 不換成法國的 CDI")
r = enrich.classify(jobs[0], cfg)
ok(r["region"] == "singapore" and "french" in r["bonus_tags"] and "international_business" in r["categories"],
   f"International Account Manager ＋ 需法文 → {r['categories']} {r['bonus_tags']}")

print()
print("── 需法文：只標新加坡，規則要嚴 ──")
def sg(title, desc):
    return enrich.classify({"title": title, "company": "A", "location": "Singapore", "description": desc,
                            "url": "u", "source": "Indeed SG", "country": "SG"}, cfg)
for title, desc in [("Customer Service Executive", "Fluent in French is required."),
                    ("Receptionist", "Languages: English, French"), ("Sales Executive", "French is a plus."),
                    ("Admin Assistant", "Mandarin and French speaker preferred."),
                    ("Customer Support (French Speaking)", "")]:
    r = sg(title, desc)
    ok(r is not None and "french" in r["bonus_tags"], f"收、掛需法文：{title} / {desc}")
for title, desc in [("Chef", "French cuisine restaurant."), ("Retail Associate", "Luxury French brand boutique."),
                    ("Driver", "Pick up guests at the French embassy.")]:
    ok(sg(title, desc) is None, f"只是提到 French，不是語言要求 → 不收：{title}")
fr = enrich.classify({"title": "Chargé de CRM", "company": "A", "location": "Paris",
                      "description": "Fluent French and English.", "url": "u", "source": "Indeed"}, cfg)
ok("french" not in fr["bonus_tags"] and fr["region"] == "paris" and fr["country"] == "FR",
   "法國的職缺不掛需法文（本來就要法文）、地區照法國規則")

print()
print("── 設定與地區重算 ──")
st = cfg["singapore"]["search_terms"]
ok(st[0].lower().startswith("french") and "international account manager" in st and "marketing operations" in st,
   "新加坡搜尋詞：法文能力排最前，職稱沿用 A、B")
jobs = [{"location": "Singapore", "country": "SG", "city": "Singapore", "region": "singapore"},
        {"location": "Boulogne-Billancourt", "city": "", "region": "other"}]
main.recompute_regions(jobs, cfg)
ok(jobs[0]["region"] == "singapore" and jobs[1]["region"] == "paris",
   "重算地區：新加坡的不動，法國的（含沒有 country 的舊資料）照法國規則")

print()
print("── 新加坡與法國的職缺不能混在一起 ──")
def job(country, title="Business Development Manager", company="Decathlon"):
    return enrich.classify({"title": title, "company": company, "location": "Singapore" if country == "SG" else "Paris",
                            "description": "International clients, export.", "url": f"u-{country}",
                            "source": "MyCareersFuture" if country == "SG" else "Indeed", "country": country}, cfg)
fr_job, sg_job = job("FR"), job("SG")
ok(fr_job["id"] != sg_job["id"], f"同公司同職稱，巴黎與新加坡是兩筆不同的職缺（id {fr_job['id']} / {sg_job['id']}）")
merged = enrich.dedupe([job("FR"), job("SG")])
ok(len(merged) == 2 and {m["region"] for m in merged} == {"paris", "singapore"},
   f"去重不會把兩國的職缺併成一筆 → {len(merged)} 筆")
ok(job("FR")["id"] == enrich.job_id("Decathlon", "Business Development Manager"),
   "法國職缺的 id 跟以前一樣（瀏覽器裡的投遞狀態與封存還對得上）")

print()
print("── 職稱裡自己國家的國旗不算「海外市場」──")
ok(sg("Business Development Manager 🇸🇬", "International clients.") is not None, "新加坡職缺標 🇸🇬 → 收")
ok(not enrich.excluded_title("Account Manager 🇸🇬", cfg, country="SG"), "excluded_title：新加坡職缺的 🇸🇬 放行")
ok(enrich.excluded_title("Account Manager 🇸🇬", cfg), "法國職缺標 🇸🇬 照樣排除（針對海外市場）")
ok(enrich.excluded_title("Account Manager 🇩🇪", cfg, country="SG"), "新加坡職缺標 🇩🇪 照樣排除")
sg_hist = {"title": "Account Manager 🇸🇬", "country": "SG", "first_seen": "2026-12-01", "bonus_tags": []}
ok(main.history_keeps(sg_hist, cfg, "2026-11-01", "2026-12-03"), "歷史資料重新清洗時，新加坡職缺的 🇸🇬 也放行")
ok(not main.history_keeps({**sg_hist, "country": "FR"}, cfg, "2026-11-01", "2026-12-03"),
   "歷史資料：法國職缺標 🇸🇬 照樣清掉")
ok(not main.history_keeps({**sg_hist, "first_seen": "2026-10-01"}, cfg, "2026-11-01", "2026-12-03"),
   "歷史資料：超過 30 天照樣下架")

print()
print("全部通過 ✅" if not fail else f"{fail} 項失敗 ❌")


def test_all():
    assert fail == 0


if __name__ == "__main__":
    sys.exit(1 if fail else 0)
