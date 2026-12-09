"""刊登時刻：網站的「24 小時內」要準，舊缺被更新／重新刊登不能變回新職缺；教職要排除。

執行：.venv/bin/python -m pytest tests/test_posted_at.py
"""
import logging
import pathlib
import sys
from datetime import datetime, timezone

logging.basicConfig(level=logging.CRITICAL)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from scraper import enrich, main
from scraper.util import PARIS, to_utc_iso

CFG = main.load_cfg()


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def test_to_utc_iso_only_accepts_real_times():
    assert to_utc_iso("2026-12-09T10:22:31.000Z") == "2026-12-09T10:22:31Z"
    assert to_utc_iso("2026-12-09T10:22:31+01:00") == "2026-12-09T09:22:31Z"
    assert to_utc_iso("2026-12-09T10:22:31+0100") == "2026-12-09T09:22:31Z"
    assert to_utc_iso(1796811751) == "2026-12-09T10:22:31Z"          # 秒
    assert to_utc_iso(1796811751000) == "2026-12-09T10:22:31Z"       # 毫秒
    assert to_utc_iso("1796811751") == "2026-12-09T10:22:31Z"
    assert to_utc_iso("2026-12-09T10:22:31", naive_tz=PARIS) == "2026-12-09T09:22:31Z"
    # 只有日期、或剛好零點（日期補零）→ 沒有時刻
    for v in ("2026-12-09", "2026-12-09T00:00:00Z", None, float("nan"), "", "garbage", True):
        assert to_utc_iso(v) is None, v


def test_classify_takes_paris_date_from_posted_at():
    j = enrich.classify({"title": "Assistant Export", "company": "X", "location": "Nantes", "source": "France Travail",
                         "description": "", "url": "u", "date_posted": "2026-12-08",
                         "posted_at": "2026-12-08T23:30:00Z"}, CFG)
    assert j["posted_at"] == "2026-12-08T23:30:00Z"
    assert j["date_posted"] == "2026-12-09"   # 巴黎已經是隔天 00:30


def job(**kw):
    base = {"id": "a", "location": "Nantes", "sources": [{"name": "Welcome to the Jungle", "url": "u1"}]}
    return base | kw


def test_refreshed_date_does_not_make_an_old_job_new():
    old = job(date_posted="2026-11-09", posted_at="2026-11-09T08:00:00Z")
    new = job(date_posted="2026-12-07", posted_at="2026-12-07T09:00:00Z")   # 同網址，日期被刷新
    main.keep_original_posting(new, old)
    assert (new["date_posted"], new["posted_at"]) == ("2026-11-09", "2026-11-09T08:00:00Z")

    # 換了網址、地點相同 → 重新刊登，一樣沿用舊日期
    repost = job(date_posted="2026-12-08", posted_at=None, sources=[{"name": "Indeed", "url": "u2"}])
    assert main.same_posting(repost, old)
    main.keep_original_posting(repost, old)
    assert repost["date_posted"] == "2026-11-09"


def test_same_title_in_another_city_is_a_new_job():
    old = job(location="42 - Saint-Étienne")
    new = job(location="72 - Mans", sources=[{"name": "France Travail", "url": "u9"}])
    assert not main.same_posting(new, old)


def test_real_date_replaces_assumed_and_earlier_wins():
    old = job(date_posted="2026-12-05", date_assumed=True, posted_at="2026-12-04T23:00:00Z", posted_at_assumed=True)
    new = job(date_posted="2026-12-05", posted_at="2026-12-05T14:00:00Z")
    main.keep_original_posting(new, old)
    assert new["posted_at"] == "2026-12-05T14:00:00Z" and not new.get("date_assumed")

    earlier = job(date_posted="2026-12-03", posted_at=None)
    main.keep_original_posting(earlier, old)
    assert earlier["date_posted"] == "2026-12-03" and not earlier.get("date_assumed")

    # 這次沒拿到日期（列表型來源沒補詳情頁）→ 接回上次的，推估的時刻也不重算
    nodate = job(date_posted=None, posted_at=None)
    main.keep_original_posting(nodate, old)
    assert nodate == job(date_posted="2026-12-05", date_assumed=True,
                         posted_at="2026-12-04T23:00:00Z", posted_at_assumed=True)


def test_estimate_is_the_earliest_possible_moment():
    now, prev = utc(2026, 12, 9, 11, 5), utc(2026, 12, 8, 18, 10)
    indeed = {"date_posted": "2026-12-09", "sources": [{"name": "Indeed"}]}
    # 今天的日期、上一輪是昨天 → 今天零點（Indeed 的日是 UTC）
    assert main.estimate_posted_at(indeed, now, prev, True) == "2026-12-09T00:00:00Z"
    # 昨天的日期、這輪才第一次看到 → 上一輪之後才刊登的
    y = {"date_posted": "2026-12-08", "sources": [{"name": "Indeed"}]}
    assert main.estimate_posted_at(y, now, prev, True) == "2026-12-08T18:10:00Z"
    # 不是這輪才出現的（舊資料補算）→ 當天零點
    assert main.estimate_posted_at(y, now, prev, False) == "2026-12-08T00:00:00Z"
    # 巴黎的日（Isarta）與新加坡的日（MyCareersFuture）
    assert main.estimate_posted_at({"date_posted": "2026-12-08", "sources": [{"name": "Isarta"}]},
                                   now, None, True) == "2026-12-07T23:00:00Z"
    assert main.estimate_posted_at({"date_posted": "2026-12-08", "sources": [{"name": "MyCareersFuture"}]},
                                   now, None, True) == "2026-12-07T16:00:00Z"
    # 不會推到未來
    sg = {"date_posted": "2026-12-10", "sources": [{"name": "Indeed SG"}]}
    assert main.estimate_posted_at(sg, now, prev, True) == "2026-12-09T11:05:00Z"


def test_teaching_jobs_are_excluded():
    for t in ("French Primary Teacher", "EIS Primary Mandarin Teacher", "German Language Teacher",
              "Chinese Mandarin Language Teacher (Part-time)", "French Tutor", "Lecturer in Marketing",
              "Assistant or Associate Professor in Marketing Analytics & AI - Nantes",
              "Professeur de français (H/F)", "Enseignant-chercheur en marketing", "Prof d'anglais",
              "Homeroom Teacher Primary School (English Stream)"):
        assert enrich.excluded_title(t, CFG, country="SG"), t
        assert enrich.excluded_title(t, CFG, requires_chinese=True), t
    for t in ("Professional Education Manager", "Operations Manager (French Language Required)",
              "Assistant Export", "Chef de projet marketing", "Profit & Loss Analyst",
              "Responsable formation professionnelle"):
        assert not enrich.excluded_title(t, CFG), t
