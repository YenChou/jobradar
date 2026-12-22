"""Jo's Chasse — 每日抓取主程式。

用法：
    python -m scraper.main            # 正常抓取（Actions 每天跑這個）
    python -m scraper.main --demo     # 不上網，用內建示範資料跑完整 pipeline（本地看網站用）

環境變數（都可不設）：
    HOURS_OLD=72          Indeed 抓最近幾小時的職缺（首次建議 168）
    RESULTS_PER_TERM=50   每個搜尋詞抓幾筆
    FT_CLIENT_ID / FT_CLIENT_SECRET   France Travail API 金鑰（沒有就跳過該來源）
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from scraper import enrich, net
from scraper.util import PARIS, norm, paris_today, utcnow_iso

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "jobs.json"
# 本機抓的 APEC（scraper/local_apec.py）。雲端被 APEC 擋下，改在使用者電腦上抓再推上來。
LOCAL_APEC = ROOT / "docs" / "data" / "apec.json"
LOCAL_MAX_AGE_H = 48   # 超過就不併：電腦好幾天沒開時，別把舊結果當成這一輪抓到的
# 這一輪併進來的本機資料 → {"generated_at", "count"}；main() 寫進 jobs.json 的 local_sources
LOCAL_SOURCES: dict[str, dict] = {}
RETENTION_DAYS = 30
# 整輪抓取的時間上限（分鐘）。workflow 的 timeout-minutes 是 75：裝套件約 1 分鐘、
# 分類與 commit 約 2 分鐘，留 55 分鐘給抓取，還有十幾分鐘的餘裕。
# 時間不夠時，排在後面的來源會被縮短或跳過（來源的順序就是優先順序）。
RUN_BUDGET_MIN = 55
MIN_SOURCE_S = 60   # 剩不到這麼多秒就不開始下一個來源

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("chasse")


def load_cfg() -> dict:
    with open(ROOT / "keywords.yml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    # 關鍵字全部先正規化（去重音、小寫），比對時才一致
    for cat in cfg["categories"].values():
        cat["title_keywords"] = [norm(k) for k in cat["title_keywords"]]
        cat["skill_keywords"] = [norm(k) for k in cat["skill_keywords"]]
        cat["exclude_title"] = [norm(k) for k in cat.get("exclude_title") or []]
        for key in ("require_title", "require_text", "title_only_keywords"):
            cat[key] = [norm(k) for k in cat.get(key) or []]
    for tag in cfg.get("bonus_tags", {}).values():
        # `or []`：清單項目全被註解掉時 YAML 給的是 None，不擋的話整輪抓取會直接崩潰
        for key in ("skill_keywords", "keep_keywords", "ignore_phrases"):
            tag[key] = [norm(k) for k in tag.get(key) or []]
        # keep_patterns 是正規表示式，不能過 norm（會壓掉空白等）；本來就該寫成小寫、無重音
        tag["keep_patterns"] = tag.get("keep_patterns") or []
        tag["_keep_rx"] = enrich.keep_regexes(tag)
    for key in ("exclude_title", "exclude_title_foreign", "exclude_title_abbrev", "exclude_title_teaching", "exclude_title_seniority",
                "seniority_boost_title",
                "seniority_penalty_title", "contract_boost", "west_cities", "idf_cities"):
        cfg[key] = [norm(k) for k in cfg.get(key, [])]
    return cfg


def scrape_all(cfg: dict, known_urls: set[str], ft_days: int | None = None) -> tuple[list[dict], dict]:
    from scraper.sources import (apec, career_pages, france_travail, hellowork, indeed_jobspy, isarta,
                                 wttj)

    hours_old = int(os.environ.get("HOURS_OLD", "72"))
    per_term = int(os.environ.get("RESULTS_PER_TERM", "50"))

    terms = cfg["search_terms"]
    pages = cfg.get("career_pages") or {}
    sg_terms = (cfg.get("singapore") or {}).get("search_terms") or []
    net.BLOCKED.clear()   # 各來源被擋時會用 net.report_blocked 登記；main() 寫進 jobs.json

    raw: list[dict] = []
    stats: dict[str, int] = {}
    net.set_run_budget(float(os.environ.get("RUN_BUDGET_MIN", RUN_BUDGET_MIN)) * 60)
    sources = [
        ("Indeed", lambda: indeed_jobspy.fetch(terms, hours_old, per_term)),
        ("Welcome to the Jungle", lambda: wttj.fetch(terms)),
        ("France Travail", lambda: france_travail.fetch(terms, max_days_old=ft_days or max(1, hours_old // 24))),
        ("APEC", lambda: apec.fetch(terms, results_per_term=per_term)),
        ("HelloWork", lambda: hellowork.fetch(terms, hours_old, known_urls)),
        ("Greenhouse", lambda: career_pages.fetch_greenhouse(pages.get("greenhouse"), hours_old, cfg["idf_cities"])),
        ("Lever", lambda: career_pages.fetch_lever(pages.get("lever"), hours_old, cfg["idf_cities"])),
        # Fashion Jobs 已移除，詳見 README「注意」與模組 docstring。
        # 要重新啟用的話，除了這行註冊，還要把 detail_priority()（排詳情頁名額
        # 順序用）加回來——git log 找 remove-fashionjobs 那個 commit。
        ("Isarta", lambda: isarta.fetch(known_urls)),
        # 新加坡：同一套職類規則，地區一律「新加坡」，另外看「需法文」
        ("Indeed SG", lambda: indeed_jobspy.fetch(sg_terms, hours_old, per_term, country="Singapore",
                                                  source="Indeed SG", country_code="SG", time_budget_s=240)),
        # MyCareersFuture 已移除：投遞要用 Singpass 登入，只開放新加坡公民與永久居民，
        # 使用者沒辦法註冊投遞。模組（sources/mycareersfuture.py）留著，要重新啟用把這行加回來：
        #   ("MyCareersFuture", lambda: mycareersfuture.fetch(sg_terms, hours_old)),
        # 並把它從下面的 REMOVED_SOURCES 拿掉。
    ]
    try:
        for i, (name, fn) in enumerate(sources):
            if net.run_remaining() < MIN_SOURCE_S:
                skipped = [n for n, _ in sources[i:]]
                log.warning("整輪時間預算用完，這些來源這輪跳過：%s", "、".join(skipped))
                print(f"::warning title=時間預算用完::這輪跳過：{'、'.join(skipped)}", flush=True)
                for n in skipped:
                    stats[n] = 0
                break
            try:
                batch = fn()
            except Exception as e:  # 一個來源整組失敗也不中斷其他來源
                log.error("%s 整體失敗: %s", name, e)
                batch = []
            stats[name] = len(batch)
            raw += batch
    finally:
        net.set_run_budget(None)   # 只管抓取這一段；之後的分類、測試不受影響

    LOCAL_SOURCES.clear()
    local = local_apec()
    if local:
        raw += local["jobs"]
        stats["APEC"] = stats.get("APEC", 0) + len(local["jobs"])
        LOCAL_SOURCES["APEC"] = {"generated_at": local["generated_at"], "count": len(local["jobs"])}
    return raw, stats


def local_apec() -> dict | None:
    """讀本機推上來的 APEC 結果；沒有、讀不了或太舊就回 None。"""
    try:
        d = json.loads(LOCAL_APEC.read_text(encoding="utf-8"))
        generated = datetime.strptime(d["generated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.warning("本機 APEC 資料讀不了，略過：%s", e)
        return None
    age_h = (datetime.now(timezone.utc) - generated).total_seconds() / 3600
    if age_h > LOCAL_MAX_AGE_H:
        log.warning("本機 APEC 資料是 %.0f 小時前的（上限 %d），略過——本機排程可能沒在跑", age_h, LOCAL_MAX_AGE_H)
        return None
    log.info("併入本機 APEC 資料：%d 筆（%s）", len(d.get("jobs", [])), d["generated_at"])
    return {"generated_at": d["generated_at"], "jobs": d.get("jobs", [])}


# 已停用的來源：歷史資料裡的連結一併拿掉，只剩這些來源的職缺整筆下架。
REMOVED_SOURCES = {"MyCareersFuture"}


def drop_removed_sources(jobs: dict[str, dict]) -> dict[str, dict]:
    out = {}
    for jid, j in jobs.items():
        srcs = [s for s in j.get("sources") or [] if s.get("name") not in REMOVED_SOURCES]
        if srcs:
            j["sources"] = srcs
            out[jid] = j
    return out


def history_keeps(j: dict, cfg: dict, cutoff: str, today: str) -> bool:
    """歷史職缺留不留：30 天內，而且用「目前的」排除規則仍然不排除（規則更新即回溯生效）。
    國家要帶進去：新加坡職缺職稱裡的 🇸🇬 不算海外市場，少了它會在下一輪被清掉。"""
    return ((j.get("first_seen") or today) >= cutoff
            and not enrich.excluded_title(j.get("title", ""), cfg,
                                          requires_chinese="chinese" in (j.get("bonus_tags") or []),
                                          country=j.get("country") or "FR")
            and not enrich.short_cdd(j.get("contract"), norm(f"{j.get('title', '')} {j.get('description_snippet', '')}"))
            # 存下來的只有摘要前 400 字，能擋多少算多少；完整內文在抓取時由 classify 把關
            and not enrich.residents_only(norm(f"{j.get('title', '')} {j.get('description_snippet', '')}"),
                                          j.get("country") or "FR"))


def recompute_regions(jobs: list[dict], cfg: dict) -> None:
    """地區用目前的規則重算（巴黎近郊這類規則更新後，舊職缺不用等重抓就套用）。
    新加坡的職缺不套法國的地區規則；沒有 country 的是加新加坡之前的舊資料，都是法國。"""
    for j in jobs:
        if j.get("location") and j.get("country", "FR") == "FR":
            j["city"], j["region"] = enrich.detect_region(norm(j["location"]), cfg)


def keep_detail_info(j: dict, old: dict) -> None:
    """詳情頁補過的職缺下一輪不再重抓（HelloWork），這次就只剩職稱可以分類。
    別讓沒有內文的結果抹掉上次從內文得到的摘要、標籤與技能。"""
    if j.get("description_snippet") or not old.get("description_snippet"):
        return
    j["description_snippet"] = old["description_snippet"]
    for f in ("categories", "skills"):
        j[f] = sorted(set(j[f]) | set(old.get(f) or []))
    j["bonus_tags"] += [t for t in old.get("bonus_tags") or [] if t not in j["bonus_tags"]]
    j["score"] = max(j["score"], old.get("score", j["score"]))


def _urls(j: dict) -> set[str]:
    return {s.get("url") for s in j.get("sources") or [] if s.get("url")}


def same_posting(j: dict, old: dict) -> bool:
    """這次抓到的 j 跟歷史裡同 id（同公司＋同職稱）的 old 是不是「同一則缺」。

    同一個網址，或同一個地點 → 同一則（地點相同但網址換了的，是雇主把舊缺重新刊登）。
    地點不同、網址也不同 → 另一個缺（人力公司常用同一個職稱在不同城市各開一個）。"""
    if _urls(j) & _urls(old):
        return True
    a, b = norm(j.get("location")), norm(old.get("location"))
    return not a or not b or a == b


POSTED_FIELDS = ("date_posted", "posted_at", "date_assumed", "posted_at_assumed")


def keep_original_posting(j: dict, old: dict) -> None:
    """公告日／刊登時刻以「第一次知道的」為準。

    來源會把舊缺的日期往後推：WTTJ 的 published_at 在雇主更新職缺時會刷新，Indeed 上
    雇主重新刊登會拿到新的日期。照單全收的話，一個月前的缺改個字就會重新出現在
    「24 小時內」。所以同一則缺只要以前記過比較早的日期，就沿用舊的。"""
    od, nd = old.get("date_posted"), j.get("date_posted")
    if not od or (nd and nd < od):
        return                      # 以前沒日期，或這次的更早 → 用這次的
    if nd == od and (old.get("date_assumed") or not old.get("posted_at") or old.get("posted_at_assumed")):
        if j.get("posted_at") or old.get("date_assumed"):
            return                  # 同一天，這次才拿到真日期／精確時刻 → 用這次的
    for f in POSTED_FIELDS:
        j.pop(f, None)
        if old.get(f):
            j[f] = old[f]


# 只給日期的來源，那個「日」是哪個時區的日。Indeed 經 JobSpy 是 UTC（它用執行環境的
# 時區換算，Actions 是 UTC）；MyCareersFuture 是新加坡當地日；其他都是巴黎。
SOURCE_DAY_TZ = {"Indeed": timezone.utc, "Indeed SG": timezone.utc,
                 "MyCareersFuture": ZoneInfo("Asia/Singapore")}
ISO = "%Y-%m-%dT%H:%M:%SZ"


def estimate_posted_at(j: dict, now: datetime) -> str:
    """來源只給日期時，推估刊登時刻（UTC ISO）——取「最晚可能」的那一刻。

    取最晚，是為了不讓真的在 24 小時內的職缺提早從網站的「24 小時內」消失：
    推估的時刻只會比實際晚，所以該留的都留著（代價是少數職缺會多留最多一天）。
    最晚可能＝公告日當天結束；公告日是今天的，就是現在（抓到的這一刻）。"""
    src = (j.get("sources") or [{}])[0].get("name")
    tz = SOURCE_DAY_TZ.get(src, PARIS)
    try:
        end = datetime.strptime(j["date_posted"], "%Y-%m-%d").replace(tzinfo=tz) + timedelta(days=1, seconds=-1)
    except (ValueError, TypeError, KeyError):
        end = now
    return min(end, now).astimezone(timezone.utc).strftime(ISO)


def demo_jobs() -> tuple[list[dict], dict]:
    with open(ROOT / "scraper" / "demo_data.json", encoding="utf-8") as f:
        raw = json.load(f)
    return raw, {"Demo": len(raw)}


def _desc(datestr: str | None) -> str:
    """日期字串反向排序鍵（新在前；缺日期排最後）。"""
    if not datestr:
        return "9999"
    return "".join(chr(255 - ord(c)) for c in datestr)


def main() -> int:
    demo = "--demo" in sys.argv
    cfg = load_cfg()

    # 先讀既有資料：讓列表型來源知道哪些職缺「已經補過詳情頁」，省去重抓。
    # 只收 date_posted 有值的——列表型來源的詳情頁預算有限，當天沒補到的
    # 職缺會缺日期／地點，下次執行要能再排進預算，否則永遠補不完。
    known_urls: set[str] = set()
    # 以前 France Travail 的合作職缺直接連原站，現在一律連 France Travail 的職缺頁。
    # 舊職缺要重新抓到才換得了連結，所以只要還有舊連結，France Travail 就回頭抓 31 天；
    # 換完（或舊的滿 30 天下架）之後自動回到平常的範圍。
    legacy_ft = False
    if OUT.exists():
        try:
            for j in json.loads(OUT.read_text(encoding="utf-8")).get("jobs", []):
                # date_assumed 的日期是推定值、不代表詳情頁補過，仍要重排進預算
                if j.get("date_posted") and not j.get("date_assumed"):
                    known_urls.update(s.get("url", "") for s in j.get("sources", []))
                legacy_ft = legacy_ft or any(
                    s.get("name") == "France Travail" and "francetravail.fr" not in s.get("url", "")
                    for s in j.get("sources", []))
        except (json.JSONDecodeError, KeyError):
            pass

    raw, stats = demo_jobs() if demo else scrape_all(cfg, known_urls, ft_days=31 if legacy_ft else None)
    log.info("原始抓到 %d 筆：%s", len(raw), stats)
    blocked = {} if demo else dict(net.BLOCKED)
    if blocked:
        log.warning("被站方擋下的來源：%s", blocked)

    # 分類 + 過濾
    kept = [j for j in (enrich.classify(r, cfg) for r in raw) if j]
    log.info("過濾後 %d 筆（排除 Stage/Alternance，以及職類全沒中又沒明確要求中文者）", len(kept))

    # 本次去重
    kept = enrich.dedupe(kept)

    # 與歷史合併（保留 first_seen 與第一次知道的公告日／刊登時刻）
    today = paris_today()
    now = datetime.now(timezone.utc)
    history = {}
    if OUT.exists():
        try:
            history = {j["id"]: j for j in json.loads(OUT.read_text(encoding="utf-8")).get("jobs", [])}
            history = drop_removed_sources(history)
        except (json.JSONDecodeError, KeyError):
            log.warning("既有 jobs.json 無法解析，視為首次執行")

    for j in kept:
        old = history.get(j["id"])
        if old and not same_posting(j, old):
            old = None   # 同公司同職稱、但在別的城市另開的缺：當成新職缺
        j["first_seen"] = old.get("first_seen", today) if old else today
        # kept 裡的 j 是這次重新分類出來的新物件，會整筆蓋掉舊紀錄。公告日要接回
        # 上次的：(1) 列表型來源這次若沒花詳情頁名額，date_posted 會是 None，被補成
        # 推定值後下次又當成「沒補過」重抓，無限循環；(2) 來源把舊缺的日期刷新
        # （更新、重新刊登）時，不能讓它變回「新職缺」。
        if old:
            keep_original_posting(j, old)
            keep_detail_info(j, old)
        history[j["id"]] = j

    # 30 天過期下架 + 用「目前的」排除規則重新清洗歷史（規則更新即回溯生效）
    cutoff = (datetime.now(PARIS) - timedelta(days=RETENTION_DAYS)).strftime("%Y-%m-%d")
    jobs = [j for j in history.values() if history_keeps(j, cfg, cutoff, today)]

    recompute_regions(jobs, cfg)

    # 職類衍生的標籤（Assistant）：既有職缺不用等重抓，用職稱補判（只補不刪）
    for key, tag in (cfg.get("bonus_tags") or {}).items():
        if tag.get("from_category"):
            for j in jobs:
                tags = j.setdefault("bonus_tags", [])
                if key not in tags and enrich.title_in_category(j.get("title", ""), tag["from_category"], cfg):
                    tags.append(key)

    # Freelance 是新加的標籤：既有職缺用職稱與摘要補判（只補不刪），職稱寫 freelance 的合約也改成 Freelance
    for key, tag in (cfg.get("bonus_tags") or {}).items():
        if tag.get("from_contract") == "Freelance":
            for j in jobs:
                tags = j.setdefault("bonus_tags", [])
                if key not in tags and enrich.freelance_hint(j.get("title", ""), j.get("description_snippet", ""), tag):
                    tags.append(key)
                    if enrich.FREELANCE_TITLE_PAT.search(norm(j.get("title", ""))):
                        j["contract"] = "Freelance"

    # 英文JD 是新加的標籤：之前入庫的職缺沒判斷過，用存下來的摘要補判（只補不刪）。
    # 摘要只有 400 字，所以用較低的門檻（snippet_min_words）。
    en_tag = cfg.get("bonus_tags", {}).get("english_jd")
    if en_tag:
        for j in jobs:
            tags = j.setdefault("bonus_tags", [])
            if "english_jd" not in tags and enrich.is_english(
                    norm(j.get("description_snippet")), en_tag, en_tag.get("snippet_min_words", 6)):
                tags.append("english_jd")

    # 來源沒給公告日：假設「首次抓到的那天」就是公告日，並標記成推定值，
    # 讓前端顯示成「約 YYYY-MM-DD」而不是冒充精確資料。
    # 放在這裡而不是上面的迴圈，是為了連同「這次沒重抓到的歷史紀錄」一起補。
    # 公告日比「首次抓到的那天」還晚也一樣：我們那天就看過它了，後來的日期是
    # 來源刷新出來的（更新／重新刊登），不是真的公告日。
    for j in jobs:
        seen = j.get("first_seen") or today
        if not j.get("date_posted") or j["date_posted"] > seen:
            j["date_posted"] = seen
            j["date_assumed"] = True
            j.pop("posted_at", None)
            j.pop("posted_at_assumed", None)

    # 刊登時刻：網站的「24 小時內／3 天內／7 天內」用它滾動計算。來源有給時刻的照用；
    # 只給日期的推估一個最晚可能的時刻，標成 posted_at_assumed（畫面顯示「約」）。
    # 推估過的不重算，免得同一筆職缺每一輪換一個時刻。
    for j in jobs:
        if not j.get("posted_at"):
            j["posted_at"] = estimate_posted_at(j, now)
            j["posted_at_assumed"] = True
        elif not j.get("posted_at_assumed"):
            j.pop("posted_at_assumed", None)

    # 排序：分數高在前，同分者新的在前（網站畫面另外依公告日期重排，見 docs/index.html 的 render）
    jobs.sort(key=lambda j: (-j["score"], _desc(j.get("first_seen")), _desc(j.get("date_posted"))))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(
            {
                "generated_at": utcnow_iso(),
                "source_stats": stats,
                # 被擋的來源 → 原因。網站據此標「被擋」，免得和「今天剛好 0 筆」混在一起
                "blocked_sources": blocked,
                # 改在本機抓、這一輪併進來的來源（APEC），網站據此顯示「本機」而不是「被擋」
                "local_sources": {} if demo else dict(LOCAL_SOURCES),
                "count": len(jobs),
                "new_today": sum(1 for j in jobs if j.get("first_seen") == today),
                "jobs": jobs,
            },
            ensure_ascii=False,
            indent=1,
            # 標準 JSON 沒有 NaN／Infinity。Python 預設會寫出裸 NaN，前端的
            # JSON.parse 直接失敗、整個網站空白——與其悄悄寫出壞檔案，不如
            # 讓這次執行失敗、網站留著昨天的資料。
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    log.info("輸出 %d 筆 → %s（今日新增 %d）", len(jobs), OUT, sum(1 for j in jobs if j.get("first_seen") == today))
    return 0


if __name__ == "__main__":
    sys.exit(main())
