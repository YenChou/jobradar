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


def test_estimate_is_the_latest_possible_moment():
    now = utc(2026, 12, 9, 11, 5)
    est = lambda date, src: main.estimate_posted_at({"date_posted": date, "sources": [{"name": src}]}, now)
    # 今天的日期 → 現在（抓到的這一刻），不會推到未來
    assert est("2026-12-09", "Indeed") == "2026-12-09T11:05:00Z"
    assert est("2026-12-10", "Indeed SG") == "2026-12-09T11:05:00Z"
    # 之前的日期 → 那一天結束（Indeed 的日是 UTC、Isarta 是巴黎、MyCareersFuture 是新加坡）
    assert est("2026-12-08", "Indeed") == "2026-12-08T23:59:59Z"
    assert est("2026-12-08", "Isarta") == "2026-12-08T22:59:59Z"
    assert est("2026-12-08", "MyCareersFuture") == "2026-12-08T15:59:59Z"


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


def test_removed_source_is_dropped_from_history():
    hist = {"a": {"id": "a", "sources": [{"name": "MyCareersFuture", "url": "m"}]},
            "b": {"id": "b", "sources": [{"name": "Indeed SG", "url": "i"}, {"name": "MyCareersFuture", "url": "m"}]},
            "c": {"id": "c", "sources": [{"name": "Indeed", "url": "x"}]}}
    out = main.drop_removed_sources(hist)
    assert sorted(out) == ["b", "c"]
    assert out["b"]["sources"] == [{"name": "Indeed SG", "url": "i"}]


def test_singapore_residents_only_jobs_are_excluded():
    from scraper.util import norm
    yes = ["Open to Singaporeans and Permanent Residents only.", "Singaporeans only", "Only Singaporeans may apply",
           "Singapore Citizens / PRs only", "Candidates must be a Singapore Citizen or PR",
           "Singaporeans and PRs may apply", "No work pass sponsorship is available",
           "have the permanent right to work in Singapore, and do not require Google's sponsorship of a visa",
           "We are unable to sponsor a work pass for this role", "Only for Singaporean",
           "able to work in Singapore without sponsorship"]
    no = ["PR & Influencer Marketing Executive", "We regret that only shortlisted candidates will be notified",
          "communicate effectively with citizens", "trusted advisor of customer's executive sponsors",
          "As a PR Manager you will be the voice", "Singaporeans and PRs are welcome", "sponsored examinations",
          "French speaking account manager, local market knowledge", "Work pass will be applied for the candidate"]
    for t in yes:
        assert enrich.residents_only(norm(t), "SG"), t
        assert not enrich.residents_only(norm(t), "FR"), t   # 只套在新加坡
    for t in no:
        assert not enrich.residents_only(norm(t), "SG"), t
    base = {"title": "Marketing Coordinator", "company": "X", "location": "Singapore", "source": "Indeed SG",
            "country": "SG", "url": "u"}
    assert enrich.classify(base | {"description": "marketing campaigns. Singaporeans only."}, CFG) is None
    assert enrich.classify(base | {"description": "marketing campaigns, CRM, emailing."}, CFG) is not None


def test_senior_and_director_titles_are_excluded():
    for t in ("Senior Account Manager", "Sr. Product Marketing Manager", "Sr Sales Enablement Lead EMEA",
              "Marketing Director", "Directeur Commercial Export (F/H)", "DIRECTEUR / DIRECTRICE EXPORT (H/F)",
              "Directrice marketing", "Chef de projet senior H/F", "Senior Executive / Assistant Manager",
              "Assistant Director of Sales"):
        assert enrich.excluded_title(t, CFG), t
        assert enrich.excluded_title(t, CFG, requires_chinese=True, country="SG"), t
    for t in ("Assistant / Assistante au directeur / à la directrice marketing (H/F)",
              "Assistante du directeur - Direction de l'évènementiel H/F", "Assistant to the Managing Director",
              "Assistant(e) de direction", "Chargé de marketing direct", "Account Manager", "Responsable export",
              "Chef de projet CRM"):
        assert not enrich.excluded_title(t, CFG), t


def test_short_cdd_is_excluded():
    from scraper.util import norm
    short = ["CDD 3 mois", "CDD de 2 mois, renouvelable", "CDD - 3 Mois", "en CDD d'une durée de 4 mois",
             "CDD pour 5 mois", "(EN CDD 3 MOIS) F/H", "Type de contrat : CDD. Durée : 3 mois", "CDD de 8 semaines",
             "pour une durée de 4 mois", "3-month fixed-term contract", "contrat de 5 mois"]
    keep = ["CDD 6 mois", "CDD de 12 mois", "CDD pour 6 mois minimum", "CDD de 3 à 6 mois", "CDD de 18 mois",
            "Durée : à partir de 6 mois", "CDD à pourvoir dès que possible", "CDD, 2 jours de télétravail",
            "CDD 35h, 3 ans d'expérience", "CDD de 30 semaines", "CDD de remplacement"]
    for t in short:
        assert enrich.short_cdd("CDD", norm(t)), t
        assert not enrich.short_cdd("CDI", norm(t)) and not enrich.short_cdd("Intérim", norm(t)), t
    for t in keep:
        assert not enrich.short_cdd("CDD", norm(t)), t
    base = {"title": "Assistant Export", "company": "X", "location": "Nantes", "source": "France Travail", "url": "u",
            "description": "export international anglais"}
    assert enrich.classify(base | {"contract": "CDD - 3 Mois"}, CFG) is None
    assert enrich.classify(base | {"contract": "CDD - 6 Mois"}, CFG)["contract"] == "CDD"
    assert enrich.classify(base | {"contract": "CDD"}, CFG)["contract"] == "CDD"
    assert enrich.classify(base | {"contract": "CDD", "description": "export. CDD de 4 mois."}, CFG) is None


def test_france_travail_passes_cdd_duration():
    from scraper.sources import france_travail as ft
    job = lambda lib: ft._to_job({"id": "1", "intitule": "Assistant Export", "typeContrat": "CDD", "typeContratLibelle": lib})
    assert job("CDD - 3 Mois")["contract"] == "CDD 3 mois"
    assert job("Contrat à durée déterminée - 15 Jour(s)")["contract"] == "CDD 2 semaines"
    assert job("Contrat à durée déterminée - 12 Mois")["contract"] == "CDD 12 mois"
    assert job(None)["contract"] == "CDD"
    c = enrich.classify(job("CDD - 12 Mois") | {"description": "export international anglais"}, CFG)
    assert c["contract"] == "CDD"
    assert enrich.classify(job("CDD - 3 Mois") | {"description": "export international anglais"}, CFG) is None
