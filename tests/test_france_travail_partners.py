"""France Travail：每個搜尋詞只查一次（一般查詢本來就含合作網站的職缺），合作職缺連回
原站，時間預算用完只警告一次。

真的 API 需要金鑰、開發環境也連不到，用假 HTTP 直接驅動。

執行（兩種都可以）：
    .venv/bin/python tests/test_france_travail_partners.py
    .venv/bin/python -m pytest tests/test_france_travail_partners.py
"""
import contextlib
import logging
import os
import pathlib
import sys
import types

logging.basicConfig(level=logging.CRITICAL)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from scraper.sources import france_travail as ft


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


def offer(oid, partner=None, title="Chargé CRM"):
    o = {"id": oid, "intitule": title, "entreprise": {"nom": "Acme"},
         "lieuTravail": {"libelle": "75 - Paris"}, "description": "CRM, emailing",
         "dateCreation": "2026-10-06T10:00:00Z"}
    if partner:
        o["origineOffre"] = {"origine": "2", "urlOrigine": f"https://ft.example/{oid}",
                             "partenaires": [{"nom": partner, "url": f"https://{partner.lower()}.example/{oid}"}]}
    else:
        o["origineOffre"] = {"origine": "1",
                             "urlOrigine": f"https://candidat.francetravail.fr/offres/recherche/detail/{oid}"}
    return o


class Resp:
    def __init__(self, data):
        self.status_code, self._data = 200, data
    def json(self): return self._data
    def raise_for_status(self): pass


class FakeHTTP:
    """每次查詢都回同一批職缺（含合作網站的）。記下每次查詢的參數。"""
    def __init__(self, offers):
        self.offers, self.params = offers, []
    def post(self, url, data=None, timeout=None):
        return Resp({"access_token": "t"})
    def get(self, url, params=None, headers=None, timeout=None):
        self.params.append(dict(params))
        return Resp({"resultats": self.offers})


@contextlib.contextmanager
def captured_logs():
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    ft.log.addHandler(handler)
    old_level = ft.log.level
    ft.log.setLevel(logging.INFO)
    try:
        yield records
    finally:
        ft.log.removeHandler(handler)
        ft.log.setLevel(old_level)


def run(offers, terms=("crm",), budget=None):
    http = FakeHTTP(offers)
    env = {"FT_CLIENT_ID": "id", "FT_CLIENT_SECRET": "secret"}
    extra = {"Budget": budget} if budget else {}
    with patched(ft, HTTP=http, time=types.SimpleNamespace(sleep=lambda s: None), **extra), \
            patched(os, environ={**os.environ, **env}):
        jobs = ft.fetch(list(terms))
    return jobs, http


def test_one_query_per_term():
    """每個搜尋詞只查一次、不帶 origineOffre（一般查詢本來就含合作職缺）"""
    _, http = run([offer("1")], terms=("crm", "marketing"))
    assert [p.get("motsCles") for p in http.params] == ["crm", "marketing"], http.params
    assert all("origineOffre" not in p for p in http.params), http.params


def test_apec_partner_offer_is_labelled_apec():
    """合作網站是 APEC 的職缺：來源標 APEC、連到 APEC 原站"""
    jobs, _ = run([offer("A1", partner="APEC")])
    assert jobs[0]["source"] == "APEC", jobs[0]["source"]
    assert jobs[0]["url"] == "https://apec.example/A1", jobs[0]["url"]


def test_other_partners_stay_france_travail():
    """其他合作網站維持 France Travail 標籤，連結也指向 France Travail 的職缺頁"""
    jobs, _ = run([offer("H1", partner="HelloWork")])
    assert jobs[0]["source"] == "France Travail"
    # 連到 France Travail 自己的職缺頁，不是合作網站
    assert jobs[0]["url"] == "https://candidat.francetravail.fr/offres/recherche/detail/H1", jobs[0]["url"]


def test_own_offers_unchanged():
    """France Travail 自己的職缺：來源 France Travail、連到它的職缺頁"""
    jobs, _ = run([offer("1")])
    assert jobs[0]["source"] == "France Travail"
    assert jobs[0]["url"].startswith("https://candidat.francetravail.fr/"), jobs[0]["url"]


def test_same_offer_from_two_terms_not_duplicated():
    """不同搜尋詞回同一則職缺，用 id 去重"""
    jobs, _ = run([offer("1"), offer("A1", partner="APEC")], terms=("crm", "marketing"))
    assert sorted(j["source"] for j in jobs) == ["APEC", "France Travail"], jobs


def test_budget_warning_logged_once():
    """時間預算用完只警告一次，並寫出剩幾個詞沒查（以前每個剩下的詞都印一行）"""
    class TwoTerms:
        """每個詞檢查兩次預算（詞層級、頁層級）：前 4 次沒到期＝只夠查兩個詞。"""
        def __init__(self, seconds):
            self.checks = 0
        def expired(self):
            self.checks += 1
            return self.checks > 4
    budget = TwoTerms
    terms = [f"t{i}" for i in range(10)]
    with captured_logs() as records:
        _, http = run([offer("1")], terms=terms, budget=budget)
    warnings = [r.getMessage() for r in records if "時間預算用完" in r.getMessage()]
    assert len(http.params) == 2, len(http.params)
    assert len(warnings) == 1 and "8 個搜尋詞跳過" in warnings[0], warnings


def test_origin_breakdown_logged():
    """log 寫出職缺來源分布（France Travail 自己的、哪些合作網站）"""
    with captured_logs() as records:
        run([offer("1"), offer("A1", partner="APEC")])
    summary = [r.getMessage() for r in records if "來源分布" in r.getMessage()]
    assert summary and "合作夥伴 APEC" in summary[0] and "France Travail" in summary[0], summary


if __name__ == "__main__":
    fail = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("✅", fn.__doc__)
            except AssertionError as e:
                fail += 1
                print("❌", fn.__doc__, "→", e)
    print(f"\n失敗: {fail}")
    sys.exit(1 if fail else 0)
