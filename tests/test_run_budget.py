"""整輪的時間預算：各來源的 Budget 被它截短；時間不夠時，排在後面的來源整個跳過。

執行：.venv/bin/python tests/test_run_budget.py（或 pytest tests/test_run_budget.py）
"""
import contextlib
import logging
import pathlib
import sys
import time

logging.basicConfig(level=logging.CRITICAL)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from scraper import main, net
from scraper.sources import (apec, career_pages, france_travail, hellowork, indeed_jobspy, isarta,
                             mycareersfuture, wttj)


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


def test_budget_is_capped_by_run_deadline():
    """有整輪上限時，來源的 Budget 取兩者中較早的；取消上限後恢復"""
    net.set_run_budget(30)
    try:
        b = net.Budget(600, margin=0)
        assert b.remaining() <= 30, b.remaining()
        assert net.run_remaining() <= 30
    finally:
        net.set_run_budget(None)
    assert net.Budget(600, margin=0).remaining() > 500
    assert net.run_remaining() == float("inf")


def test_scrape_all_skips_late_sources_when_time_runs_out():
    """時間用完：已經跑的來源照收，排在後面的整個跳過、筆數記 0、Actions 上警告"""
    ran = []

    def src(name, slow=False):
        def fetch(*a, **k):
            ran.append(name)
            if slow:   # 模擬一個把整輪時間吃光的來源
                net.set_run_budget(0)
            return [{"title": name}]
        return fetch

    with patched(indeed_jobspy, fetch=src("Indeed")), patched(wttj, fetch=src("WTTJ", slow=True)), \
            patched(france_travail, fetch=src("FT")), patched(apec, fetch=src("APEC")), \
            patched(hellowork, fetch=src("HW")), patched(isarta, fetch=src("Isarta")), \
            patched(mycareersfuture, fetch=src("MCF")), \
            patched(career_pages, fetch_greenhouse=src("GH"), fetch_lever=src("Lever")), \
            patched(main, local_apec=lambda: None), contextlib.redirect_stdout(None):
        raw, stats = main.scrape_all(main.load_cfg(), set())
    assert ran == ["Indeed", "WTTJ"], ran
    assert stats["Indeed"] == 1 and stats["Welcome to the Jungle"] == 1
    assert stats["France Travail"] == 0 and stats["Indeed SG"] == 0
    assert "MyCareersFuture" not in stats, "MyCareersFuture 已停用（只開放新加坡公民與永久居民投遞）"
    assert len(raw) == 2
    assert net.RUN_DEADLINE is None, "抓完要取消整輪上限，不影響之後的程式"


def test_scrape_all_sets_run_budget_from_env():
    """RUN_BUDGET_MIN 環境變數可以改整輪上限（預設 55 分鐘）"""
    seen = []
    stub = lambda *a, **k: seen.append(net.run_remaining()) or []
    import os
    old = os.environ.get("RUN_BUDGET_MIN")
    os.environ["RUN_BUDGET_MIN"] = "10"
    try:
        with patched(indeed_jobspy, fetch=stub), patched(wttj, fetch=stub), patched(france_travail, fetch=stub), \
                patched(apec, fetch=stub), patched(hellowork, fetch=stub), patched(isarta, fetch=stub), \
                patched(mycareersfuture, fetch=stub), \
                patched(career_pages, fetch_greenhouse=stub, fetch_lever=stub), \
                patched(main, local_apec=lambda: None):
            main.scrape_all(main.load_cfg(), set())
    finally:
        if old is None:
            os.environ.pop("RUN_BUDGET_MIN", None)
        else:
            os.environ["RUN_BUDGET_MIN"] = old
    assert seen and 590 < seen[0] <= 600, seen[:1]
    assert main.RUN_BUDGET_MIN == 55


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
