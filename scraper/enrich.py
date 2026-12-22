"""過濾、分類、加權、去重 — pipeline 的核心邏輯。

規則全部來自 keywords.yml（見規劃書第 3 節）：
- 職稱關鍵字 → 分類（一個職缺可屬多類；職稱沒中再用描述補判，title_only 的類別除外；
  有 require_title／require_text 的類別還要帶亞洲／國際脈絡）
- 職類全沒中 → 不收；例外是明確要求中文的職缺（bonus_tags 的 keep_keywords）
- 技能關鍵字 → 描述加分
- Stage/Alternance → 硬性排除
- 職級/合約 → 加分排序（非硬過濾）；Senior/Director → 降權
- 西部城市 +10、Remote +6、其他城市 +2
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from scraper.util import PARIS, clean_str, job_id, norm, norm_title_for_dedupe, to_date_str, to_utc_iso

FLAG_PAT = re.compile(r"[\U0001F1E6-\U0001F1FF]{2}")  # 國旗 emoji
FR_FLAG = "\U0001F1EB\U0001F1F7"  # 🇫🇷
# 中文地區的國旗：職缺明確要求中文時，職稱標 🇨🇳 是「要會中文」的意思，不算「針對海外市場」。
# 沒要求中文的（例如 "Product Marketing Manager 🇨🇳" 派駐上海）照樣排除。
ZH_FLAGS = frozenset({"\U0001F1E8\U0001F1F3", "\U0001F1F9\U0001F1FC", "\U0001F1ED\U0001F1F0"})  # 🇨🇳 🇹🇼 🇭🇰
REMOTE_PAT = re.compile(r"\b(remote|teletravail|full remote|100% remote)\b")
HYBRID_PAT = re.compile(r"\b(hybride|hybrid|teletravail partiel)\b")
CONTRACT_PAT = re.compile(r"\b(cdi|cdd|interim)\b")
FREELANCE_TITLE_PAT = re.compile(r"\bfree[- ]?lance\b|\bfreelancer\b")
# Île-de-France 的郵遞區號（92100）、「(92)」、France Travail 的「92 - Boulogne-Billancourt」
IDF_CODE_PAT = re.compile(r"\b(75|77|78|91|92|93|94|95)\d{3}\b|\((75|77|78|91|92|93|94|95)\)|^(75|77|78|91|92|93|94|95) - ")
REUNION_PAT = re.compile(r"\b974\d{0,3}\b|reunion")   # Saint-Denis 也是留尼旺的首府
# 地點自己帶的省碼、郵遞區號或 Indeed 的地區碼（「41 - Saint-Ouen」「Montreuil-Juigné (49)」
# 「Lacroix-Saint-Ouen, HDF, France」）：帶了而且不是 Île-de-France 的，就不用城市名判斷
LOC_CODE_PAT = re.compile(r"^(\d{2}|2a|2b) - |\((\d{2,3}|2a|2b)\)|\b\d{5}\b|, [a-z0-9]{1,4}, france$")


# 新加坡職缺內文明寫「只限公民／永久居民」或「不提供工作簽」的，外國人投不了。
# 比對的是 norm() 過的文字（小寫、無重音）。寧可漏抓，不要誤殺：
# 單純提到 Singaporeans／PR（公關也叫 PR）不算，要有 only、must be、不贊助簽證這類字眼。
_SG = r"(?:singaporeans?|singapore citizens?|sg citizens?|citizens?|locals?)"
_PR = r"(?:singapore |sg )?(?:prs?|permanent residents?)"
_SG_OR_PR = rf"{_SG}(?:\s*(?:and|or|/|&|,)\s*{_PR})?"
RESIDENTS_ONLY_PAT = re.compile("|".join([
    rf"\b{_SG_OR_PR}\s+only\b",                                   # Singaporeans and PRs only
    rf"\bonly\s+(?:for\s+|open\s+to\s+)?{_SG_OR_PR}\b(?!\s+shortlisted)",   # only Singaporeans / only open to …
    rf"\b(?:open|applicable|available)\s+(?:only\s+)?to\s+{_SG_OR_PR}\s+only\b",
    rf"\bmust\s+be\s+(?:a\s+)?{_SG}\b",                          # must be a Singapore citizen …
    rf"\b{_SG}\s*(?:and|or|/|&)\s*{_PR}\s+(?:may|need|can)\s+apply\b",
    r"\bno\s+(?:work\s+pass|work\s+visa|visa|employment\s+pass|ep)\s+(?:sponsorship|application)",
    r"\b(?:do|does|will)\s+not\s+(?:require|need|provide|offer|sponsor)\b[^.]{0,60}\b(?:sponsorship|work\s+pass(?:es)?|work\s+visas?|employment\s+pass(?:es)?)\b",
    r"\b(?:unable|not\s+able)\s+to\s+(?:sponsor|provide)\b[^.]{0,40}\b(?:work\s+pass|visa|employment\s+pass)",
    r"\bwithout\s+(?:the\s+need\s+for\s+)?(?:visa\s+|work\s+pass\s+)?sponsorship\b",
]))


def residents_only(text_n: str, country: str) -> bool:
    return country == "SG" and bool(RESIDENTS_ONLY_PAT.search(text_n))


# CDD 的期間。比對 norm() 過的文字（小寫、無重音）。
_NUM = r"(\d{1,2})(?:\s*(?:a|-|ou|/|to)\s*(\d{1,2}))?\s*(mois|semaines?|months?|weeks?)\b"
_LINK = r"(?:\s*(?:\(|:|-|de|d'|du|pour|sur|une|duree|d'une|minimum|min|environ|a partir de|of|for))*\s*"
CDD_DURATION_PATS = [re.compile(p) for p in (
    rf"\bcdd\b{_LINK}{_NUM}",                                   # CDD 3 mois／CDD de 3 mois／CDD d'une durée de 3 mois
    rf"\bcontrat\b{_LINK}{_NUM}",                               # contrat de 3 mois
    rf"\bduree\b(?:\s+(?:du contrat|du cdd|du poste|de la mission))?{_LINK}{_NUM}",   # durée : 3 mois
    rf"\bfixed[- ]term(?:\s+contract)?{_LINK}{_NUM}",            # fixed-term contract of 3 months
    r"\b(\d{1,2})()[- ](months?|weeks?)\s+(?:fixed[- ]term|contract|cdd)\b",   # 3-month contract
)]
MIN_CDD_MONTHS = 6


def cdd_months(text_n: str) -> float | None:
    """文字裡寫的 CDD 期間（月）；沒寫就回 None。寫成範圍（3 à 6 mois）的取上限。"""
    for rx in CDD_DURATION_PATS:
        m = rx.search(text_n)
        if m:
            n = max(int(x) for x in m.group(1, 2) if x)
            return n / 4.345 if m.group(3).startswith(("sem", "week")) else float(n)
    return None


def short_cdd(contract: str | None, text_n: str) -> bool:
    """明寫期間不到 6 個月的 CDD。沒寫期間的 CDD 照收（不知道就不擋）。"""
    if contract != "CDD":
        return False
    months = cdd_months(text_n)
    return months is not None and months < MIN_CDD_MONTHS


def classify(job: dict, cfg: dict) -> dict | None:
    """回傳補完欄位的職缺；被硬性排除時回傳 None。"""
    title_n = norm(job.get("title"))
    desc_n = norm(job.get("description"))
    text_n = f"{title_n} \n {desc_n}"
    loc_n = norm(job.get("location"))

    # 附加標籤（影音內容、需中文、國際）先算：「是否明確要求中文」會影響下面兩步
    # ——中文地區國旗放不放行，以及職類全沒中時收不收。比對職稱＋描述，語言要求
    # 常寫在職稱裡（例如 "Marketing Strategy Manager - Mandarin speaker"）。
    country = clean_str(job.get("country")) or "FR"
    bonus_tags, keep = _bonus_tags(text_n, cfg, desc_n, country)

    # 1) 硬性排除：Stage/Alternance 與針對其他國家市場的職缺
    if excluded_title(clean_str(job.get("title")), cfg, requires_chinese=keep, country=country):
        return None
    if residents_only(text_n, country):
        return None

    # 2) 分類：職稱優先，職稱沒中用描述補判
    categories: list[str] = []
    skills_hit: list[str] = []
    score = 0
    for key, cat in cfg["categories"].items():
        if _in_category(cat, title_n, desc_n, text_n):
            categories.append(key)
            hits = [kw for kw in cat["skill_keywords"] if kw in desc_n]
            skills_hit += hits
            score += min(len(hits) * 2, 10) + cat.get("boost", 0)   # boost：主力職類（International Business）

    # 職類衍生的標籤（Assistant）：跟職類同一套規則，但標籤篩選是「且」，
    # 可以跟職類疊著用（Produit ＋ Assistant 標籤＝產品行銷的助理職）
    for key, tag in cfg.get("bonus_tags", {}).items():
        if tag.get("from_category") in categories and key not in bonus_tags:
            bonus_tags.append(key)

    # 3) 職類全沒中就不收，除非明確要求中文
    if not categories and not keep:
        return None  # 職類全沒中，也沒有明確要求中文 → 不收

    # 4) 職級加分／降權
    if any(kw in title_n for kw in cfg["seniority_boost_title"]):
        score += 6
    if any(kw in title_n for kw in cfg["seniority_penalty_title"]):
        score -= 8

    # 5) 合約：來源欄位優先，否則從文字判斷
    contract = _detect_contract(clean_str(job.get("contract")), text_n, title_n)
    if not contract and any(cfg["bonus_tags"].get(k, {}).get("from_contract") == "Freelance" for k in bonus_tags):
        contract = "Freelance"   # 來源沒給合約、內文明講 mission freelance／TJM 的，合約也算 Freelance
    # 不到 6 個月的 CDD 不收。來源的合約欄位也看（France Travail 寫成「CDD - 3 Mois」）
    if short_cdd(contract, f"{norm(job.get('contract'))} \n {text_n}"):
        return None
    if contract:
        score += 4
    # 合約判斷成 Freelance 的，也掛 Freelance 標籤（標籤可以跟其他篩選疊著用）
    for key, tag in cfg.get("bonus_tags", {}).items():
        if tag.get("from_contract") == contract and contract and key not in bonus_tags:
            bonus_tags.append(key)

    # 6) 工作型態：來源欄位優先，否則從文字判斷；預設 onsite
    work_mode = clean_str(job.get("work_mode")) or _detect_work_mode(text_n) or "onsite"

    # 7) 地區加權
    city, region = ("Singapore", "singapore") if country == "SG" else detect_region(loc_n, cfg)
    if region == "west":
        score += cfg.get("west_boost", 10)
    elif work_mode == "remote":
        score += cfg.get("remote_boost", 6)
    elif region == "other":
        score += cfg.get("other_city_boost", 2)

    # 來源給得出刊登時刻的，公告日一律換成那個時刻的巴黎當地日（站上的日期都以巴黎為準）
    posted_at = to_utc_iso(job.get("posted_at"))
    date_posted = to_date_str(job.get("date_posted"))
    if posted_at:
        date_posted = (datetime.strptime(posted_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                       .astimezone(PARIS).strftime("%Y-%m-%d"))

    desc = clean_str(job.get("description"))
    # 公司名缺失時用 URL 當識別，避免不同公司同職稱被誤併
    company_key = clean_str(job.get("company")) or clean_str(job.get("url"))
    # 國家要算進 id 與去重鍵：同公司、同職稱在巴黎和新加坡各開一個缺是常見的，
    # 少了國家會被當成同一筆合併（歷史資料也以 id 覆寫）。法國維持原本的鍵，
    # 既有職缺的 id 不變，瀏覽器裡的投遞狀態與封存才對得上。
    if country != "FR":
        company_key = f"{company_key}|{country}"
    return {
        "id": job_id(company_key, job.get("title", "")),
        "_dedupe_key": company_key,
        "title": clean_str(job.get("title")),
        "company": clean_str(job.get("company")),
        "location": clean_str(job.get("location")),
        "city": city,
        "region": region,  # west / paris / other / unknown / singapore
        "country": country,
        "work_mode": work_mode,  # remote / hybrid / onsite
        "contract": contract,
        "categories": categories,
        "skills": sorted(set(skills_hit)),
        "bonus_tags": bonus_tags,
        "score": score,
        "date_posted": date_posted,
        "posted_at": posted_at,   # 精確到秒的刊登時刻（UTC）；來源只給日期的是 None，main() 再推估
        "salary": clean_str(job.get("salary")) or None,
        "description_snippet": re.sub(r"\s+", " ", desc)[:400],
        # url 也要過 clean_str：裸 NaN 會讓 json.dumps 寫出非法 JSON，
        # 前端 JSON.parse 失敗後整個網站空白。
        "sources": [{"name": clean_str(job["source"]), "url": clean_str(job.get("url"))}],
    }


def _in_category(cat: dict, title_n: str, desc_n: str, text_n: str) -> bool:
    if any(re.search(rf"\b{re.escape(kw)}\b", title_n) for kw in cat.get("exclude_title") or []):
        return False  # 這一類的排除詞（例如 Customer 不收客服中心的 conseiller／agent）
    matched = any(_hit(kw, title_n, cat.get("whole_word"))
                  for kw in cat["title_keywords"] + cat.get("title_only_keywords", []))
    if matched and (cat.get("require_title") or cat.get("require_text")):
        # 寬泛的職稱（Business Developer、Chef de projet）要帶亞洲／國際脈絡才算：
        # require_title 只看職稱，require_text 看職稱＋描述，都是整字比對，命中一個就行
        matched = (any(_hit(kw, title_n, True) for kw in cat.get("require_title", []))
                   or any(_hit(kw, text_n, True) for kw in cat.get("require_text", [])))
    if not matched and not cat.get("title_only"):
        # 描述補判：標題泛稱（如 "Marketing Specialist"）但描述明確時仍可歸類
        matched = sum(1 for kw in cat["title_keywords"] if kw in desc_n) >= 1 and "marketing" in text_n
    return matched


def freelance_hint(title: str, snippet: str, tag: dict) -> bool:
    """既有職缺補判 Freelance 標籤：職稱寫 freelance，或摘要裡有接案的片語。"""
    t = norm(title)
    s = f"{t} \n {norm(snippet)}"
    return bool(FREELANCE_TITLE_PAT.search(t)) or any(kw in s for kw in tag.get("skill_keywords", []))


def title_in_category(title: str, key: str, cfg: dict) -> bool:
    """只看職稱判斷是否屬於某個 title_only 職類（main.py 替既有職缺補標籤用）。"""
    cat = cfg["categories"].get(key)
    t = norm(title)
    return bool(cat and cat.get("title_only") and _in_category(cat, t, "", t))


def _hit(kw: str, text: str, whole_word: bool | None) -> bool:
    """whole_word：前後不能接字母或數字（"chine" 不中 "machine"、"bdr" 不中別的字）。"""
    if whole_word:
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text) is not None
    return kw in text


# 判斷內文語言用的虛詞：只收不會在另一種語言裡出現的字（英文的 on、as、or 法文也有，不收）
EN_WORDS = frozenset("the and you your with will our are we this that for of to is be have an who what "
                     "which from at by it".split())
FR_WORDS = frozenset("le la les et vous votre vos avec pour nous notre nos des du une est dans sur au aux "
                     "de en un que qui sont ce cette ces se il elle par plus ou son sa ses".split())
TAG_PAT = re.compile(r"<[^>]+>")


def is_english(text_n: str, tag: dict, min_words: int | None = None) -> bool:
    """內文是不是英文寫的（text_n 已經過 norm：小寫、去重音）。HTML 標籤先拿掉——
    WTTJ 的內文是 HTML，<strong>、<span> 不該被當成字。"""
    words = re.findall(r"[a-z]+", TAG_PAT.sub(" ", text_n))
    en = sum(1 for w in words if w in EN_WORDS)
    fr = sum(1 for w in words if w in FR_WORDS)
    need = min_words if min_words is not None else tag.get("min_words", 12)
    return en >= max(need, 1) and en / (en + fr) >= tag.get("min_ratio", 0.6)


def _bonus_tags(text_n: str, cfg: dict, desc_n: str = "", country: str = "FR") -> tuple[list[str], bool]:
    """回傳 (命中的標籤 key, 是否不論職類都要收)。

    標籤只負責標示，不影響收不收——唯一的例外是 keep_keywords／keep_patterns：
    明確要求中文的職缺即使職類全沒中也收（中文是 Yen 最大的優勢，非行銷職缺也值得看）。
    這組誤判的代價是把無關職缺放上網站，所以整字比對；skill_keywords 只掛標籤，
    維持子字串比對（anglais 也要對到 anglaise）。
    """
    tags: list[str] = []
    keep = False
    for key, tag in cfg.get("bonus_tags", {}).items():
        if tag.get("countries") and country not in tag["countries"]:
            continue   # 只適用某些國家的標籤（新加坡的「需法文」）
        if tag.get("language") == "en":
            if is_english(desc_n, tag):   # 只看內文，職稱常是英文、內文卻是法文
                tags.append(key)
            continue
        # 先刪掉含關鍵字卻無關的片語（"mandarin oriental" 是飯店，不是語言）
        text = text_n
        for phrase in tag.get("ignore_phrases", []):
            text = text.replace(phrase, " ")
        if any(rx.search(text) for rx in tag.get("_keep_rx", [])):
            tags.append(key)
            keep = True
        elif any(kw in text for kw in tag.get("skill_keywords", [])):
            tags.append(key)
    return tags, keep


def keep_regexes(tag: dict) -> list[re.Pattern]:
    """把 keep_keywords 編成整字比對、keep_patterns 原樣編譯（load_cfg 呼叫）。

    整字的「字」只看拉丁字母：前後接字母就不算（"chinois lui" 不中 "chinois lu"、
    "souhaitent" 不中 "souhaite"），接數字可以（HSK5）。中文字前後沒有空白，
    所以中文關鍵字不受影響。
    """
    rx = [re.compile(rf"(?<![a-z]){re.escape(kw)}(?![a-z])") for kw in tag.get("keep_keywords", [])]
    rx += [re.compile(p) for p in tag.get("keep_patterns", [])]
    return rx


# 「Assistant / Assistante au directeur / à la directrice marketing」「Assistante du directeur」
# 「Assistant to the Managing Director」：助理職，後面的 director 是他的主管
_DIR = r"(?:directeur|directrice|director)s?"
ASSISTANT_TO_PAT = re.compile(
    rf"\bassistan\w*\b(?:\s*/\s*assistan\w*)?\s*(?:\([^)]*\)\s*)?"
    rf"(?:au|aupres du|du|de la|de|a la|to the|to|of the)\s+(?:\w+\s+)?{_DIR}"
    rf"(?:\s*/\s*(?:a la|de la|du|au)?\s*{_DIR})?")


def excluded_title(title: str, cfg: dict, requires_chinese: bool = False, country: str = "FR") -> bool:
    """職稱層級的硬性排除。也用在 main.py 清洗歷史資料，
    所以規則更新後，既有的 jobs.json 也會在下一次執行時被重新過濾。

    requires_chinese：職缺明確要求中文時，職稱裡的中文地區國旗不算「海外市場」。
    country：職缺所在國家。職稱裡是自己國家的國旗（新加坡職缺標 🇸🇬）不算「海外市場」。"""
    title = clean_str(title)   # 來源可能給 NaN／None，下面有直接對字串做的比對
    title_n = norm(title)

    # Stage / Alternance
    for kw in cfg["exclude_title"]:
        if kw in title_n:
            return True

    # 同樣是實習／建教，但寫成縮寫（Stg - / Alt - ）。整字比對，避免誤殺。
    for kw in cfg.get("exclude_title_abbrev", []):
        if re.search(rf"\b{re.escape(kw)}\b", title_n):
            return True

    # 教職（老師、教授、講師）：新加坡搜「French speaking」會撈到一堆法文老師，
    # 法國也有商學院的 Assistant Professor 被當成 Assistant。整字比對。
    for kw in cfg.get("exclude_title_teaching", []):
        if re.search(rf"\b{re.escape(kw)}\b", title_n):
            return True

    # 資深／總監級。「主管的助理」不算：先把「assistant … du directeur」這段拿掉再比。
    rank_n = ASSISTANT_TO_PAT.sub(" ", title_n)
    for kw in cfg.get("exclude_title_seniority", []):
        if re.search(rf"\b{re.escape(kw)}\b", rank_n):
            return True

    # 針對其他國家市場的職缺（法國公司替海外市場開缺會掛在巴黎辦公室下，
    # 騙過來源端的國家過濾）。職稱同時提到 France 就不套用（如 "France & BENELUX"）。
    # 明確要求中文的職缺不論職類都要收，不能因為職稱標了 🇨🇳 就先在這裡被擋掉。
    mentions_fr = FR_FLAG in title or re.search(r"\bfrance\b|\bfrancais|\bfr\b", title_n)
    if not mentions_fr:
        for fl in FLAG_PAT.findall(title):
            if fl != FR_FLAG and fl != _flag(country) and not (requires_chinese and fl in ZH_FLAGS):
                return True
        for kw in cfg.get("exclude_title_foreign", []):
            if re.search(rf"\b{re.escape(kw)}\b", title_n):
                return True
    return False


def _flag(country: str) -> str:
    """國家碼 → 國旗 emoji（"SG" → 🇸🇬）：兩個 regional indicator 字元。"""
    cc = (country or "").upper()
    if len(cc) != 2 or not cc.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in cc)


def _detect_contract(raw: str, text_n: str, title_n: str = "") -> str | None:
    """raw 必須是已經過 clean_str 的字串——pandas 的 pd.NA 連 `if raw:` 都會
    拋 TypeError（boolean value of NA is ambiguous）。

    Freelance 先判斷：職稱寫 freelance 的以職稱為準（WTTJ 常把 freelance 缺標成 full_time）；
    來源欄位 WTTJ 是 "freelance"、Indeed（JobSpy）是 "contract"、France Travail 是 "LIB"（libéral）。"""
    if FREELANCE_TITLE_PAT.search(title_n):
        return "Freelance"
    if raw:
        r = norm(raw)
        if re.search(r"freelance|independant|liberal|\bcontract\b|^lib$", r):
            return "Freelance"
        if "cdi" in r or "full" in r or "permanent" in r:
            return "CDI"
        if "cdd" in r or "temporary" in r or "fixed" in r:
            return "CDD"
        if "interim" in r:
            return "Intérim"
    m = CONTRACT_PAT.search(text_n)
    if m:
        return {"cdi": "CDI", "cdd": "CDD", "interim": "Intérim"}[m.group(1)]
    return None


def _detect_work_mode(text_n: str) -> str | None:
    if HYBRID_PAT.search(text_n):
        return "hybrid"
    if REMOTE_PAT.search(text_n):
        return "remote"
    if "presentiel" in text_n:
        return "onsite"
    return None


def detect_region(loc_n: str, cfg: dict) -> tuple[str, str]:
    if not loc_n:
        return "", "unknown"
    for city in cfg["west_cities"]:
        if city in loc_n:
            return city.title(), "west"
    if "paris" in loc_n:
        return "Paris", "paris"
    # 巴黎近郊算進「巴黎」地區（城市名或 75、77、78、91–95 的郵遞區號／省碼）。
    # 排在 ile-de-france 前面：「Boulogne-Billancourt, Île-de-France」要顯示城市名，不是 Paris
    # Saint-Ouen、Montreuil、Saint-Denis 在外省也有同名或含這個名字的城市，所以：
    # 地點帶的代碼指向別的地區就不比對；城市名要從地點開頭的那段比起（Lacroix-Saint-Ouen 不算）
    outside = (LOC_CODE_PAT.search(loc_n) and not IDF_CODE_PAT.search(loc_n)
               and not loc_n.endswith(", a8, france"))   # A8 是 Indeed 的 Île-de-France
    seg = re.sub(r"^\d{2} - ", "", loc_n).split(",")[0].split("(")[0].replace("-", " ").strip()
    for city in cfg.get("idf_cities", []):
        c = city.replace("-", " ")
        if (seg == c or seg.startswith(c + " ")) and not outside and not REUNION_PAT.search(loc_n):
            return city.title(), "paris"
    if "ile-de-france" in loc_n or "la defense" in loc_n:
        return "Paris", "paris"
    if IDF_CODE_PAT.search(loc_n) or loc_n.endswith(", a8, france"):
        return loc_n.split(",")[0].split("(")[0].strip(" -0123456789").title(), "paris"
    if "france" == loc_n or "remote" in loc_n:
        return "", "unknown"
    city = loc_n.split(",")[0].split("(")[0].strip().title()
    return city, "other"


def dedupe(jobs: list[dict]) -> list[dict]:
    """同公司＋正規化職稱視為同一職缺，合併來源連結。"""
    merged: dict[str, dict] = {}
    for j in jobs:
        key = f"{norm(j.pop('_dedupe_key', j['company']))}|{norm_title_for_dedupe(j['title'])}"
        if key in merged:
            m = merged[key]
            known = {s["name"] for s in m["sources"]}
            m["sources"] += [s for s in j["sources"] if s["name"] not in known]
            # 有刊登時刻的來源優先（日期跟著那個時刻走，兩者才對得上）
            if j.get("posted_at") and not m.get("posted_at"):
                m["posted_at"], m["date_posted"] = j["posted_at"], j["date_posted"]
            # 保留較完整的欄位與較早的發布日
            for f in ("date_posted", "salary", "contract", "city"):
                if not m.get(f) and j.get(f):
                    m[f] = j[f]
            if len(j.get("description_snippet", "")) > len(m.get("description_snippet", "")):
                m["description_snippet"] = j["description_snippet"]
            m["categories"] = sorted(set(m["categories"]) | set(j["categories"]))
            m["skills"] = sorted(set(m["skills"]) | set(j["skills"]))
            # 標籤也要取聯集：各來源的描述長短不一（Isarta 根本沒有描述），只留第一筆
            # 的話，因「明確要求中文」入庫的職缺可能被合併成一筆沒有標籤、也沒有職類的卡片
            m["bonus_tags"] += [t for t in j["bonus_tags"] if t not in m["bonus_tags"]]
            m["score"] = max(m["score"], j["score"])
        else:
            merged[key] = j
    out = list(merged.values())
    for j in out:
        j["score"] += (len(j["sources"]) - 1) * 2  # 多平台上架 = 熱門訊號，小幅加分
    return out
