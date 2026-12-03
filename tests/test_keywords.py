"""keywords.yml 的分類規則：搜尋詞、需中文／國際標籤、Customer 職類。

直接讀真正的 keywords.yml，所以改設定檔時跑一次，就知道有沒有把規則改壞。

執行：.venv/bin/python tests/test_keywords.py
"""
import pathlib
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from scraper import enrich, main
from scraper.main import load_cfg

cfg = load_cfg()

fail = 0
def ok(c, m):
    global fail
    print(("✅" if c else "❌") + " " + m)
    if not c: fail += 1

def job(title, desc="", **kw):
    return {"title": title, "company": kw.pop("company", "Acme"), "location": "Paris",
            "description": desc, "url": "https://example.com/" + title, "source": "Indeed", **kw}

def run(title, desc=""):
    return enrich.classify(job(title, desc), cfg)

def cats(title, desc=""):
    r = run(title, desc)
    return None if r is None else r["categories"]

def tagged(title, desc="", tag="international"):
    r = run(title, desc)
    return r is not None and tag in r["bonus_tags"]

# ── 需求 1：搜尋詞 ──
print("── 搜尋詞（英法兩種講法）──")
terms = [t.lower() for t in cfg["search_terms"]]
for t in ["crm", "chinese", "chinois", "mandarin",
          "marketing international", "international marketing", "marketing anglais", "english marketing",
          "customer marketing", "customer success", "marketing clientèle"]:
    ok(t in terms, f"搜尋詞有 {t!r}")
for t in ["international", "anglais", "english"]:
    ok(t not in terms, f"不單獨搜 {t!r}（只會掛標籤，單獨搜等於撈回所有職缺再丟掉）")
ok(terms.index("marketing automation") < terms.index("crm"),
   "核心行銷詞排在新的寬詞前面（時間預算不夠時先跳過的是寬詞）")

# ── 需求 2：明確要求中文 → 不論職類都收 ──
print()
print("── 明確要求中文的職缺：不屬於任何職類也收 ──")
r = run("Conseiller de vente (H/F)", "Maison de luxe, avenue Montaigne. Mandarin courant exigé.")
ok(r is not None and r["categories"] == [] and "chinese" in r["bonus_tags"],
   "非行銷職缺＋mandarin → 收進來、沒有職類、掛需中文")
for title, desc, why in [
    ("Assistant commercial (H/F)", "Vous parlez le chinois couramment.", "parlez le chinois"),
    ("Customer Service Representative", "Fluent Chinese and English required.", "fluent chinese（客服本來不收）"),
    ("Traducteur (H/F)", "Bilingue français-chinois.", "français-chinois"),
    ("Vendeur (H/F)", "需要中文能力，會講普通話。", "中文（CJK 字也要對得到）"),
    ("Sales Advisor", "Cantonese is a plus.", "cantonese（英文講法）"),
    ("Réceptionniste (H/F)", "Mandarin Oriental, Paris recherche un réceptionniste parlant mandarin.",
     "飯店名刪掉後仍有 parlant mandarin"),
    ("Assistant (H/F)", "Langues : français, anglais, chinois.", "Langues : …, chinois（列舉語言）"),
    ("Assistant (H/F)", "Langues parlées : français, chinois.", "Langues parlées : …"),
    ("Assistant (H/F)", "Languages: English, Chinese.", "Languages: …, Chinese"),
    ("Assistant (H/F)", "Maîtrise de l'anglais et du chinois.", "maîtrise de l'anglais et du chinois"),
    ("Vendeur (H/F)", "HSK5 requis.", "HSK 後面接數字"),
    # 第二輪 review：修誤判時刪過頭，這些明確的語言要求一度變成不收
    ("Assistant (H/F)", "Chinois obligatoire.", "Chinois obligatoire（列點開頭）"),
    ("Assistant (H/F)", "* Chinois : courant", "* Chinois : courant"),
    ("Assistant (H/F)", "- Chinois courant", "- Chinois courant（前面有空白的 - 是列點）"),
    ("Assistant (H/F)", "Vous parlez couramment chinois.", "parlez couramment chinois"),
    ("Assistant (H/F)", "Vous êtes à l'aise en chinois.", "à l'aise en chinois"),
    ("Assistant (H/F)", "Vous êtes à l’aise en chinois.", "à l’aise en chinois（彎引號）"),
    ("Assistant (H/F)", "Profil : chinois indispensable.", "子句開頭的 chinois indispensable"),
    ("Assistant (H/F)", "Chinois lu, écrit, parlé.", "Chinois lu, écrit, parlé"),
    ("Assistant (H/F)", "Le chinois est un atout.", "le chinois est un atout（冠詞＋語言名詞）"),
    ("Assistant (H/F)", "Le chinois serait un plus.", "le chinois serait un plus"),
    ("Assistant (H/F)", "La maîtrise du chinois est requise.", "du chinois est requise"),
    ("Assistant (H/F)", "Anglais et chinois courants.", "anglais et chinois courants"),
    ("Assistant (H/F)", "Vous parlez anglais et chinois couramment.", "anglais et chinois couramment"),
    ("Assistant (H/F)", "Chinois et anglais courants exigés.", "chinois et anglais courants（中文排前面）"),
    ("Assistant (H/F)", "Bilingue français et chinois.", "bilingue français et chinois"),
    ("Assistant (H/F)", "Fluent in English and Chinese.", "fluent in English and Chinese"),
    ("Assistant (H/F)", "Chinese and English required.", "Chinese and English required"),
]:
    ok(run(title, desc) is not None, f"收：{why}")

print()
print("── 只是提到中國、不代表要會中文：不收 ──")
for title, desc, why in [
    ("Cuisinier (H/F)", "Restaurant chinois recherche cuisinier.", "restaurant chinois"),
    ("Responsable logistique", "Développement sur le marché chinois.", "marché chinois"),
    ("Réceptionniste (H/F)", "Mandarin Oriental, Paris recrute un réceptionniste.", "Mandarin Oriental 是飯店"),
    ("Gestionnaire de portefeuille", "Mandarine Gestion recrute.", "Mandarine Gestion 是公司名"),
    # 以下是 PR #10 review 抓到的：講中國客戶／市場的句子，不是要求中文
    ("Vendeur (H/F)", "Nos clients chinois souhaitent un accueil premium.", "clients chinois souhaitent"),
    ("Vendeur (H/F)", "Les touristes chinois apprécient nos produits.", "touristes chinois apprécient"),
    ("Vendeur (H/F)", "Notre client chinois souhaite ouvrir une boutique.", "client chinois souhaite（單數動詞）"),
    ("Vendeur (H/F)", "Le tourisme chinois apprécie Paris.", "tourisme chinois apprécie（單數動詞）"),
    ("Responsable logistique", "Le marché chinois exige une grande réactivité.", "marché chinois exige"),
    ("Comptable", "Nos partenaires français et chinois.", "partenaires français et chinois"),
    ("Responsable logistique", "Le marché chinois lui-même.", "chinois lui（整字比對，不中 chinois lu）"),
    ("Assistant (H/F)", "Langues : français, anglais. Connaissance du marché chinois.",
     "列舉語言的句子已結束，後面的 marché chinois 不算"),
    # 把語言要求加回來後，這些仍然不能中
    ("Comptable", "Nos clients français et chinois exigeants.", "français et chinois 後面不是語言程度"),
    ("Responsable logistique", "Le visa chinois est obligatoire pour ce déplacement.",
     "visa chinois … obligatoire（chinois 不在開頭、前面不是冠詞）"),
    ("Responsable logistique", "Développement du marché chinois indispensable.", "du marché chinois ≠ du chinois"),
    ("Développeur mobile", "Native app for the Chinese market.", "native app … Chinese market"),
    # 第三輪 review：複合字裡的 - 不是列點
    ("Comptable", "Notre groupe franco-chinois souhaite renforcer son équipe.", "groupe franco-chinois souhaite"),
    ("Comptable", "Partenariat franco-chinois apprécié.", "franco-chinois apprécié"),
]:
    ok(run(title, desc) is None, f"不收：{why}")
ok(run("Stage - Assistant marketing", "Mandarin courant.") is None, "實習照樣硬性排除，要求中文也一樣")

print()
print("── 職稱裡的中文地區國旗：只有要求中文時才不算「海外市場」──")
ok(not enrich.excluded_title("Sales Associate 🇨🇳", cfg, requires_chinese=True), "要求中文：🇨🇳 放行")
ok(not enrich.excluded_title("Account Manager 🇹🇼", cfg, requires_chinese=True), "要求中文：🇹🇼 放行")
ok(enrich.excluded_title("Product Marketing Manager 🇨🇳", cfg), "沒要求中文：🇨🇳 照樣排除")
ok(enrich.excluded_title("Account Manager 🇩🇪", cfg, requires_chinese=True), "🇩🇪 一律排除")
ok(run("Sales Associate 🇨🇳", "Native Chinese speaker.") is not None, "🇨🇳 職缺＋要求中文 → 收")
ok(run("Product Marketing Manager 🇨🇳", "Launch in Shanghai, product marketing.") is None,
   "🇨🇳 行銷職缺、只是派駐中國 → 排除")

# ── 需求 2：international／anglais 等只掛標籤 ──
print()
print("── 國際（英文／國際環境／中國市場）：行銷職缺掛標籤，但不會因此入庫 ──")
for desc, why in [
    ("Anglais courant exigé.", "anglais"),
    ("Maîtrise de la langue anglaise.", "anglaise"),
    ("You will work in an international environment.", "international"),
    ("Relation avec nos clients internationaux.", "internationaux"),
    ("Équipe anglophone.", "anglophone"),
    ("Fluent English.", "english"),
    ("Lancement de la marque sur le marché chinois.", "marché chinois（中國市場算國際）"),
]:
    ok(tagged("Chargé de CRM (H/F)", desc), f"行銷職缺掛標籤：{why}")
ok(not tagged("Chargé de CRM (H/F)", "Fidélisation, emailing, newsletter."), "什麼都沒提 → 不掛")
ok(not tagged("Chargé de CRM (H/F)", "Temps forts : Noël, Saint-Valentin, Nouvel An chinois."),
   "Nouvel An chinois 只是檔期 → 不掛")
ok(not tagged("Chef de produit (H/F)", "Mandarin Oriental, Paris.", tag="chinese"),
   "Mandarin Oriental 的行銷職缺 → 不掛需中文")
ok(run("Comptable (H/F)", "Anglais courant, environnement international.") is None,
   "非行銷職缺只提到英文／國際 → 不收")
r = run("Chargé de CRM (H/F)", "Anglais courant.")
ok("international" in r["bonus_tags"] and "chinese" not in r["bonus_tags"],
   f"只提到英文 → 國際，不是需中文：{r['bonus_tags']}（需中文的篩選才能只篩出要中文的）")
ok(cfg["bonus_tags"]["chinese"]["label"] == "需中文" and cfg["bonus_tags"]["international"]["label"] == "國際",
   "標籤名稱是「需中文」「國際」")
ok(tagged("Chargé de CRM (H/F)", "Création vidéo.") is False and
   "video_content" in run("Chargé de CRM (H/F)", "Création vidéo.")["bonus_tags"],
   "影音內容標籤照舊")

# ── 英文JD：內文用英文寫的 ──
print()
print("── 英文JD（看內文語言，不看職稱）──")
EN_DESC = ("About the role: you will join our marketing team and work with the sales team. "
           "We are looking for a CRM specialist who is passionate about data. This is a great "
           "opportunity to grow with us and to have an impact on the product.")
FR_DESC = ("Au sein de l'équipe marketing, vous serez en charge de la stratégie CRM et vous "
           "travaillerez avec les équipes produit. Nous recherchons un profil autonome pour "
           "développer la fidélisation de nos clients dans un environnement international.")
ok(tagged("Chargé de CRM (H/F)", EN_DESC, tag="english_jd"), "英文內文 → 英文JD")
ok(tagged("Chargé de CRM (H/F)", "<p><strong>About the role:</strong></p><p>" + EN_DESC + "</p>",
          tag="english_jd"), "HTML 內文（WTTJ）也判斷得出來")
ok(not tagged("CRM Specialist", FR_DESC, tag="english_jd"), "職稱英文、內文法文 → 不是英文JD")
ok(not tagged("CRM Specialist", FR_DESC + " Fluent English required.", tag="english_jd"),
   "法文內文只是要求英文 → 不是英文JD（那是「國際」）")
ok(tagged("CRM Specialist", FR_DESC + " Fluent English required.", tag="international"), "……而是掛國際")
ok(not tagged("CRM Specialist", "We are hiring. Join us.", tag="english_jd"), "太短的內文不判斷")
ok(not tagged("CRM Specialist", "", tag="english_jd"), "沒有內文不判斷")
ok(tagged("Chargé de CRM (H/F)", FR_DESC + " " + EN_DESC + " " + EN_DESC, tag="english_jd"),
   "英法雙語、英文佔多數 → 英文JD")
en_tag = cfg["bonus_tags"]["english_jd"]
from scraper.util import norm as _norm
snippet = _norm("Aircall is a unicorn, AI-powered customer communications platform used by 22,000+ "
                "companies worldwide. We are building the future of work with our team and you.")
ok(enrich.is_english(snippet, en_tag, en_tag["snippet_min_words"]) and not enrich.is_english(snippet, en_tag),
   "補判舊職缺用 400 字摘要，門檻較低")
ACCOUNTING_EN = ("You will join our finance team and work with the controllers. We are looking for an "
                 "accountant who is rigorous. This is a great opportunity to grow with us and to have an impact.")
ok(run("Comptable (H/F)", ACCOUNTING_EN) is None, "英文JD 只掛標籤，不會讓非目標職缺入庫")

# ── 需求 3：Customer 職類 ──
print()
print("── Customer 職類 ──")
for title in ["Customer Marketing Specialist", "Customer Success Manager (H/F)",
              "Chargé(e) Expérience Client", "Responsable Marketing Clientèle",
              "Customer Lifecycle Manager", "Responsable Engagement Client Omnicanal"]:
    c = cats(title)
    ok(c is not None and "customer" in c, f"{title} → {c}")
for title in ["Customer Experience - centre d’appels", "Customer Experience - centre d'appels",
              "Customer Service Representative", "Conseiller relation client (H/F)",
              "Conseiller Expérience Client (H/F)", "Customer Experience Agent",
              "Téléconseiller Customer Success (H/F)"]:
    ok(cats(title) is None, f"客服職缺不收：{title}")
c = cats("Chargé de marketing produit", "Améliorer l'expérience client et la customer experience.")
ok(c is not None and "customer" not in c and "marketing_produit" in c,
   f"Customer 只看職稱：描述提到 expérience client 不會掛上 Customer → {c}")
r = run("Customer Success Manager", "Réduire le churn, suivre le NPS.")
ok({"churn", "nps"} <= set(r["skills"]), f"Customer 的技能關鍵字加分：{r['skills']}")
ok(cfg["categories"]["customer"]["label"] == "Customer", "職類名稱是 Customer")

# ── Études / Insights：市場研究，但不收統計、醫療、工程、金融研究 ──
print()
print("── Études / Insights ──")
for t in ["customer insight", "marketing analytics", "market research", "études marketing", "consumer insights"]:
    ok(t in cfg["search_terms"], f"搜尋詞有 {t!r}")
for title in ["Chargé d'études marketing (H/F)", "Chargée d’études marketing", "Chargé(e) d'études marché",
              "Market Research Analyst", "Marketing Research Manager", "Consumer Insights Manager",
              "Chargé d'études consommateurs", "Chargé d'études quantitatives marketing",
              "Responsable des études clients", "Customer Insights Analyst", "Market Intelligence Analyst",
              "Chef de projet études marketing", "Shopper Insights Manager",
              "Chargée d'étude consommateurs"]:
    c = cats(title)
    ok(c is not None and "insights" in c, f"{title} → {c}")
ok("marketing_analytics" in (cats("Marketing Analyst (H/F)") or []), "Marketing Analyst → Analytics")
for title in ["Chargé d'études statistiques", "Chargé d'études (H/F)", "Chargé d'études cliniques",
              "Chargé d'études épidémiologiques", "Biostatisticien", "Ingénieur d'études",
              "Chargé d'études BTP", "Chargé d'études en bureau d'études structure",
              "Chargé d'études techniques", "Chargé d'études électricité", "Chargé d'études marchés publics",
              "Chargé d'études marketing santé", "Clinical Research Associate", "Equity Research Analyst",
              "Research Analyst - Market Risk", "Statistician - Market Research", "Research Engineer",
              "Chargé d'études actuarielles", "Chargé d'étude hydraulique"]:
    ok(cats(title) is None, f"不收：{title}")

# ── 主力 A：International Business／Asia ──
print()
print("── International Business（主力）──")
A_TERMS = ["développement international", "chargé de développement international", "import export",
           "coordinateur import export", "assistant achats international", "international account manager",
           "chargé de clientèle internationale", "clientèle internationale"]
B_TERMS = ["marketing operations", "CRM coordinator", "digital marketing", "marketing analyst",
           "international marketing coordinator"]
st = cfg["search_terms"]
ok(all(t in st for t in A_TERMS + B_TERMS), "A、B 的搜尋詞都在")
ok(max(st.index(t) for t in A_TERMS) < min(st.index(t) for t in B_TERMS),
   "A（International Business）排在 B（Digital Marketing）前面")
ok(max(st.index(t) for t in B_TERMS) < st.index("customer marketing"),
   "B 排在其他原本就有的詞前面（時間預算不夠時被跳過的是後面的詞）")
ok(len(st) == len(set(st)), "搜尋詞沒有重複")
for title in ["Chargée de développement international (H/F)", "Chargé(e) de développement international",
              "Coordinateur import-export (H/F)", "Coordinatrice Import/Export", "Assistant achats internationaux",
              "International Account Manager", "Chargée de clientèle internationale",
              "Chargé de clientèle internationale - ADV", "Commercial export zone Asie", "Assistant(e) ADV export",
              "Business Developer International", "Chargé d'affaires export", "International Marketing Coordinator",
              "Key Account Manager Asia Pacific", "Assistant import export bilingue chinois",
              "Business Development Manager EMEA"]:
    c = cats(title)
    ok(c is not None and "international_business" in c, f"{title} → {c}")
for title in ["Chauffeur poids lourd international", "Déclarant en douane import-export", "Ingénieur export",
              "Comptable international", "Professeur école internationale", "Technicien SAV international",
              "Software Engineer International", "Juriste droit international",
              "Téléconseiller international",
              "Chef de Projet - Hydrogéologue pour la Direction Internationale (H/F)",
              "CDI - Chef de Projet SAP Master Data - Retail International (H/F)"]:
    c = cats(title)
    ok(c is None or "international_business" not in c, f"不收：{title} → {c}")
c = cats("Chargé de clientèle (H/F)", "Vous gérez un portefeuille de clientèle internationale.")
ok(c is not None and "international_business" in c, f"職稱泛稱、內文明講國際客戶 → 也算：{c}")
ok(cats("Chargé de clientèle (H/F)", "Banque de détail, clients particuliers.") is None,
   "沒有國際脈絡的 chargé de clientèle 不收")
ok(cats("Chargé de projet (H/F)", "Groupe international, leader de son marché.") is None,
   "內文只說「groupe international」不算（太常見）")
plain = run("Chargé de clientèle (H/F)", "Clientèle internationale.")["score"]
ok(run("Chargé de CRM (H/F)")["score"] < plain, "International Business 加分，同一天排在前面")
ok(list(cfg["categories"])[0] == "international_business", "職類排第一（網站篩選也排第一）")

# ── Freelance 標籤與合約 ──
print()
print("── Freelance ──")
def fl(title, desc="", contract=None):
    return enrich.classify({"title": title, "company": "A", "location": "Paris", "description": desc,
                            "url": "u", "source": "Indeed", "contract": contract}, cfg)
for t in ["freelance marketing", "mission freelance marketing", "traducteur chinois", "chinese translator"]:
    ok(t in cfg["search_terms"], f"搜尋詞有 {t!r}")
for title, desc, contract, why in [
    ("Traffic Manager - Freelance (H/F)", "", None, "職稱寫 freelance"),
    ("Chargé de CRM (H/F)", "", "freelance", "WTTJ 的合約欄位 freelance"),
    ("Chargé de CRM (H/F)", "", "contract", "Indeed（JobSpy）的 contract"),
    ("Chargé de CRM (H/F)", "", "LIB", "France Travail 的 LIB（libéral）"),
    ("Chargé de CRM (H/F)", "Mission freelance de 6 mois, TJM selon profil.", None, "內文：mission freelance、TJM"),
    ("Chargé de CRM (H/F)", "Statut auto-entrepreneur ou portage salarial.", None, "內文：auto-entrepreneur"),
]:
    r = fl(title, desc, contract)
    ok(r is not None and "freelance" in r["bonus_tags"] and r["contract"] == "Freelance",
       f"Freelance（標籤＋合約）：{why} → {r and (r['bonus_tags'], r['contract'])}")
r = fl("Chargé de CRM (H/F)", "Nous travaillons avec des freelances et des agences.", "CDI")
ok("freelance" not in r["bonus_tags"] and r["contract"] == "CDI", "只是提到跟 freelances 合作 → 不是接案")
for desc in ["Cabinet spécialisé pour des postes en CDI et en freelance.",
             "Nos clients (auto-entrepreneurs, TPE, PME, grands comptes)."]:
    r = fl("Assistant commercial (H/F)", desc, "CDI")
    ok(r is None or "freelance" not in r["bonus_tags"], f"招募套話、客戶類型不算接案：{desc}")
r = fl("Product Marketing Specialist (CDD / freelance)", "", "full_time")
ok(r["contract"] == "Freelance", "WTTJ 標 full_time 但職稱寫 freelance → 以職稱為準")
ok(fl("Chargé de CRM (H/F)", "", "full_time")["contract"] == "CDI", "一般的 full_time 照舊是 CDI")
ok(enrich.freelance_hint("Consultant CRM freelance", "", cfg["bonus_tags"]["freelance"])
   and not enrich.freelance_hint("Chargé de CRM", "Avec nos freelances.", cfg["bonus_tags"]["freelance"]),
   "既有職缺用職稱與摘要補判")

print()
print("── 中文翻譯 ──")
for title, desc in [("Traducteur chinois-français (H/F)", ""), ("Traductrice freelance anglais/chinois", ""),
                    ("Interprète mandarin", ""), ("Chinese Translator", ""),
                    ("Localization Specialist - Chinese", ""), ("Sous-titreur chinois", ""),
                    ("Traducteur (H/F)", "Traduction de documents techniques du chinois vers le français.")]:
    r = fl(title, desc)
    ok(r is not None and "translation" in r["bonus_tags"], f"收、掛中文翻譯：{title} → {r and r['bonus_tags']}")
r = fl("Traductrice freelance anglais/chinois")
ok({"translation", "freelance"} <= set(r["bonus_tags"]), "翻譯接案：中文翻譯＋Freelance 兩個標籤")
for title, desc in [("Traducteur anglais-français", "Traduction juridique."), ("Interprète LSF", ""),
                    ("Sign Language Interpreter - Chinese", "")]:
    ok(fl(title, desc) is None, f"不收（沒有中文／手語）：{title}")
ok("chinese_translation" in cfg["categories"], "中文翻譯用一個職類收進來（網站職類列不顯示，用標籤篩）")

# ── 求職策略的目標職稱：只看職稱，不拿來做描述補判 ──
print()
print("── 求職策略的目標職稱 ──")
for t in ["marketing digital", "digital marketing", "performance marketing", "campaign manager",
          "digital project manager", "digital analyst", "lifecycle marketing", "key account manager",
          "business development APAC", "sales coordinator", "customer onboarding", "business operations",
          "client relationship manager"]:
    ok(t in cfg["search_terms"], f"搜尋詞有 {t!r}")
for title, want in [
    ("Chargé(e) de Marketing Digital (H/F)", "performance_marketing"),
    ("Digital Marketing Specialist", "performance_marketing"),
    ("Acquisition Marketing Specialist", "performance_marketing"),
    ("Growth Marketing Specialist", "performance_marketing"),
    ("CRO Specialist", "performance_marketing"),
    ("Marketing Operations Specialist", "marketing_operations"),
    ("Marketing Campaign Manager", "marketing_operations"),
    ("Marketing Automation Specialist", "marketing_operations"),
    ("Digital Project Manager", "marketing_operations"),
    ("Chef de projet marketing (H/F)", "marketing_operations"),
    ("Marketing Performance Analyst", "marketing_analytics"),
    ("Digital Analyst", "marketing_analytics"),
    ("Marketing Data Analyst", "marketing_analytics"),
    ("CRM Specialist", "crm"),
    ("CRM Campaign Manager", "crm"),
    ("Marketing CRM Analyst", "crm"),
    ("Customer Marketing Specialist", "customer"),
    ("Lifecycle Marketing Specialist", "customer"),
    ("Customer Experience Analyst", "customer"),
    ("Customer Success Manager", "customer"),
    ("Customer Onboarding Specialist", "customer"),
    ("Customer Operations Specialist", "customer"),
    ("International Account Manager", "account_management"),
    ("Key Account Manager", "account_management"),
    ("B2B Account Manager", "account_management"),
    ("Client Relationship Manager", "account_management"),
    ("APAC Business Development", "business_development"),
    ("International Sales Coordinator", "sales_operations"),
    ("Business Operations Specialist", "sales_operations"),
    ("International Project Coordinator", "international_project"),
]:
    c = cats(title)
    ok(c is not None and want in c, f"{title} → {c}")
c = cats("Responsable logistique", "Vous travaillerez avec nos campaign managers et l'équipe marketing digital.")
ok(c is None, f"新職稱只看職稱：描述提到 campaign managers、marketing digital 不會因此入庫 → {c}")
ok(cats("Micro-crédit conseiller") is None and cats("Chargé de projet CRO clinique") is None,
   "CRO 只收 CRO Specialist／Manager：不會中 micro、臨床研究")

# ── Coordinator：入門協調職，但不收工地、物流、醫療、社工、人資的協調職 ──
print()
print("── Coordinator ──")
for t in ["marketing coordinator", "communication coordinator", "event coordinator", "coordinateur événementiel",
          "social media coordinator", "operations coordinator", "coordinateur export"]:
    ok(t in cfg["search_terms"], f"搜尋詞有 {t!r}")
for title in ["Marketing Coordinator", "Coordinateur(trice) Marketing", "Coordinateur.rice communication",
              "Coordinatrice événementiel (H/F)", "Event Coordinator", "Social Media Coordinator",
              "Content Coordinator", "Digital Marketing Coordinator", "Operations Coordinator",
              "Brand Coordinator", "Trade Marketing Coordinator", "Product Marketing Coordinator",
              "CRM Coordinator", "Coordinateur commercial export", "Chargé(e) de coordination marketing",
              "Customer Operations Coordinator", "Coordonnatrice marketing"]:
    c = cats(title)
    ok(c is not None and "coordination" in c, f"{title} → {c}")
for title in ["Coordinateur de travaux", "Coordinateur logistique", "Coordinateur des opérations logistiques",
              "Coordinateur transport", "Coordinateur social", "Coordinatrice sociale", "Coordinateur pédagogique",
              "Coordinateur RH", "Coordinateur maintenance", "Coordinateur QHSE", "Coordinateur service client",
              "Coordinateur médical", "Operations Coordinator - Warehouse", "Coordinateur achats",
              "Coordinateur de projet", "Coordinateur IT", "Coordinateur périscolaire",
              "Coordinateur des opérations-Station de livraison H/F"]:
    c = cats(title)
    ok(c is None or "coordination" not in c, f"不收：{title} → {c}")
ok(run("Marketing Coordinator")["score"] >= 6, "Coordinator 也算目標職級（加分）")

# ── Assistant：入門助理職，但不收醫療、照護、門市、人資、財會等助理職 ──
print()
print("── Assistant ──")
for t in ["assistant marketing", "marketing assistant", "assistant communication", "assistant chef de produit",
          "assistant commercial export", "assistant événementiel"]:
    ok(t in cfg["search_terms"], f"搜尋詞有 {t!r}")
for title in ["Assistant marketing (H/F)", "Assistante marketing", "Assistant(e) Marketing Digital",
              "Marketing Assistant", "Assistant·e communication", "Assistante communication et événementiel",
              "Assistant chef de produit", "Assistant(e) commercial(e) export", "Assistant ADV export",
              "Assistant Brand Manager", "Assistant Product Manager", "Assistant trade marketing",
              "Assistant e-commerce", "Assistante relations presse", "Assistant média planning", "Assistant CRM"]:
    c = cats(title)
    ok(c is not None and "assistant" in c, f"{title} → {c}")
for title in ["Assistant dentaire", "Assistante de vie", "Assistant manager", "Assistant Store Manager",
              "Assistant chef de rayon", "Assistante maternelle", "Assistant RH", "Assistant comptable",
              "Assistant juridique", "Assistant administratif", "Assistant de direction", "Assistant qualité",
              "Assistant logistique", "Assistant achats", "Assistant service client", "Assistante médicale",
              "Assistant commercial immobilier", "Assistant de production",
              "Assistant Director, Recruitment and Business Development",
              "Assistant Sales - Marketing Produits Structurés - Banque de financement",
              "Assistant(e) Chef de Produits / Approvisionneur (H/F)"]:
    c = cats(title)
    ok(c is None or "assistant" not in c, f"不收：{title} → {c}")
r = run("Assistant chef de produit (H/F)")
ok("assistant_role" in r["bonus_tags"] and {"assistant", "marketing_produit"} <= set(r["categories"]),
   f"Assistant 也是標籤，可以跟職類疊著篩（Produit ＋ Assistant）：{r['bonus_tags']}")
ok("assistant_role" not in run("Chargé de CRM (H/F)")["bonus_tags"], "不是助理職就不掛 Assistant 標籤")
ok(enrich.title_in_category("Assistante marketing", "assistant", cfg)
   and not enrich.title_in_category("Assistant dentaire", "assistant", cfg),
   "既有職缺用職稱補判 Assistant 標籤（規則同職類）")
ok(run("Assistant marketing alternance") is None and run("Stage - Assistant marketing") is None
   and run("Marketing Assistant - Work Study F/M") is None,
   "助理職的實習／建教照樣排除")

# ── 巴黎近郊算進「巴黎」地區 ──
print()
print("── 巴黎近郊（Île-de-France）──")
from scraper.util import norm as _n
for loc, city in [("Boulogne-Billancourt", "Boulogne-Billancourt"), ("Issy-les-Moulineaux (92)", None),
                  ("92 - BOULOGNE BILLANCOURT", "Boulogne-Billancourt"), ("La Défense", None),
                  ("Courbevoie, Île-de-France, FR", "Courbevoie"), ("Levallois Perret", None),
                  ("Neuilly-sur-Seine", None), ("Saint-Denis", None), ("Clichy", None), ("Montrouge", None),
                  ("Puteaux", None), ("75008", None), ("Nanterre (92000)", None),
                  ("Bois-Colombes, A8, France", "Bois-Colombes"), ("92 - Garenne-Colombes", "Garenne-Colombes"),
                  ("Vert-Saint-Denis, A8, France", "Vert-Saint-Denis"),
                  ("Saint-Ouen-l'Aumône, A8, France", None)]:
    got = enrich.detect_region(_n(loc), cfg)
    ok(got[1] == "paris" and (city is None or got[0] == city), f"{loc} → {got}")
for loc in ["Saint-Denis (974)", "Boulogne-sur-Mer", "Lyon", "Marseille 13008",
            "41 - Saint-Ouen", "80 - Saint-Ouen", "Lacroix-Saint-Ouen, HDF, France",
            "Montreuil-Juigné (49)", "Bressuire, Deux-Sèvres"]:
    got = enrich.detect_region(_n(loc), cfg)
    ok(got[1] != "paris", f"不是巴黎近郊：{loc} → {got}")
ok(enrich.detect_region(_n("Nantes"), cfg)[1] == "west", "西部城市照舊")

# ── 業務／客戶職類（Account Management、Sales Ops、BizDev APAC…）──
print()
print("── 業務／客戶職類 ──")
terms_raw = cfg["search_terms"]
for t in ["Account Manager mandarin", "Customer Success Chinese", "APAC sales", "Sales Operations",
          "Taiwan", "Client Development", "Key Account trilingue", "International Business Developer"]:
    ok(t in terms_raw, f"搜尋詞有 {t!r}")
for title, desc, want in [
    ("Account Manager (H/F)", "", "account_management"),
    ("Junior Account Manager", "", "account_management"),
    ("Key Account Manager trilingue", "", "account_management"),
    ("Client Relations Manager - Mandarin speaking", "", "account_management"),
    ("Responsable grands comptes", "", "account_management"),
    ("Client Development Manager", "", "account_management"),
    ("Sales Operations Specialist", "", "sales_operations"),
    ("Revenue Operations Analyst", "", "sales_operations"),
    ("Account Executive - APAC", "", "business_development"),
    ("Account Executive", "You will cover Greater China clients.", "business_development"),
    ("Business Development Representative (BDR) - APAC", "", "business_development"),
    ("International Business Developer", "", "business_development"),
    ("Partnership Manager - Asia", "", "business_development"),
    ("Responsable export", "", "business_development"),
    ("International Project Coordinator", "", "international_project"),
    ("Chef de projet international (H/F)", "", "international_project"),
    ("Community Manager", "Profil multilingue (français, anglais, mandarin).", "community"),
    ("Office Manager Taiwan", "", "taiwan_apac"),
    ("Marketing Coordinator APAC", "", "taiwan_apac"),
    ("Supply Chain Analyst Asie-Pacifique", "", "taiwan_apac"),
]:
    c = cats(title, desc)
    ok(c is not None and want in c, f"{title} → {c}")
for title, desc, why in [
    ("Business Developer (H/F)", "Groupe international, prospection en France.",
     "Business Developer 沒有亞洲脈絡（描述的 international 不算）"),
    ("Account Executive", "Clients PME en Île-de-France.", "Account Executive 沒有亞洲脈絡"),
    ("Chef de projet IT (H/F)", "Projet avec nos équipes en Chine.", "chef de projet 要職稱帶國際"),
    ("Community Manager (H/F)", "Anglais courant.", "一般 community manager"),
    ("Technicien de maintenance machine", "", "machine 不是 chine（整字比對）"),
    ("Conseiller Account Manager (H/F)", "", "客服中心的 conseiller"),
]:
    ok(cats(title, desc) is None, f"不收：{why}")
c = cats("Chargé de marketing produit", "En lien avec les account managers et sales operations.")
ok(c == ["marketing_produit"], f"新職類只看職稱：描述提到 account managers 不會掛上 → {c}")

# ── 英文實習（intern）要排除，但 international、interne 不能被誤殺 ──
print()
print("── intern 整字排除 ──")
for t in ["Marketing Specialist Intern", "Intern, Consultant Cyber Threat Intelligence",
          "Business Development Intern (Mandarin Speaker)", "Marketing Manager - Intern",
          "Product Marketing Interns 2027"]:
    ok(enrich.excluded_title(t, cfg), f"排除：{t}")
ok(run("Business Development Intern (Mandarin Speaker)", "Mandarin native.") is None,
   "要求中文的實習也排除（實習一律不收）")
for t in ["International Marketing Manager", "Chef de produit international junior",
          "Chargé de communication interne (H/F)", "Internal Communications Specialist"]:
    ok(not enrich.excluded_title(t, cfg), f"不誤殺：{t}")

# ── 彎引號 ’ 與直引號 ' 要一樣 ──
print()
print("── 彎引號與直引號視為相同 ──")
from scraper.util import norm
ok(norm("Centre d’appels") == norm("centre d'appels") == "centre d'appels", "norm 把 ’ 統一成 '")
c = cats("Chargée d’acquisition (H/F)")
ok(c is not None and "performance_marketing" in c, f"Chargée d’acquisition（彎引號）→ {c}")

# ── 設定檔裡寫大寫、重音也要對得到 ──
print()
print("── keep_keywords／ignore_phrases 也會正規化 ──")
raw = yaml.safe_load((main.ROOT / "keywords.yml").read_text(encoding="utf-8"))
raw["bonus_tags"]["chinese"]["keep_keywords"].append("Chinois Apprécié Exprès")
raw["bonus_tags"]["chinese"]["ignore_phrases"].append("Hôtel Pékin")
raw["bonus_tags"]["video_content"]["ignore_phrases"] = None   # 清單項目全被註解掉的樣子
with tempfile.TemporaryDirectory() as tmp:
    (pathlib.Path(tmp) / "keywords.yml").write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    real_root, main.ROOT = main.ROOT, pathlib.Path(tmp)
    try:
        tags = load_cfg()["bonus_tags"]
    finally:
        main.ROOT = real_root
ok("chinois apprecie expres" in tags["chinese"]["keep_keywords"], "keep_keywords 去重音、轉小寫")
ok("hotel pekin" in tags["chinese"]["ignore_phrases"], "ignore_phrases 去重音、轉小寫")
ok(tags["video_content"]["ignore_phrases"] == [], "清單全被註解掉（YAML 給 None）不會崩潰")

# ── 去重：標籤取聯集 ──
print()
print("── 去重時標籤取聯集 ──")
a = enrich.classify(job("Chargé de CRM (H/F)", "", source="Isarta"), cfg)  # Isarta 沒有描述
b = enrich.classify(job("Chargé de CRM (H/F)", "Mandarin courant."), cfg)
merged = enrich.dedupe([a, b])
ok(len(merged) == 1 and merged[0]["bonus_tags"] == ["chinese"],
   f"沒描述的那筆排前面，合併後仍保有標籤 → {merged[0]['bonus_tags']}")

print()
print("全部通過 ✅" if not fail else f"{fail} 項失敗 ❌")
sys.exit(1 if fail else 0)
