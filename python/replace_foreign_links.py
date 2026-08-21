"""将延伸阅读中所有国外链接替换为国内权威资源。"""
import sqlite3, os, re
DB = os.path.join(os.path.dirname(__file__), '..', 'coach.db')
conn = sqlite3.connect(DB)
cur = conn.cursor()

REPLACE = {
    "https://www.who.int/zh/news-room/fact-sheets/detail/mental-health":
        "https://www.nhc.gov.cn/zwgk/wslwhyj/list.shtml",
    "https://www.who.int/news-room/fact-sheets/detail/mental-health":
        "https://www.nhc.gov.cn/zwgk/wslwhyj/list.shtml",
    "https://www.who.int/zh/news-room/fact-sheets/detail/mental-health-strengthening-our-response":
        "https://www.cpsbeijing.org/",
    "https://www.apa.org/topics/mental-health": "https://www.cpsbeijing.org/",
    "https://www.apa.org/topics/depression": "https://psy.pku.edu.cn/",
    "https://www.apa.org/topics/anxiety": "https://www.cpsbeijing.org/",
    "https://www.apa.org/topics/stress": "https://www.cpsbeijing.org/",
    "https://www.apa.org/topics/sleep": "https://www.cpsbeijing.org/",
    "https://www.apa.org/topics/mindfulness/mindfulness-meditation": "https://psy.tsinghua.edu.cn/",
    "https://www.apa.org/topics/research/multitasking": "https://psy.pku.edu.cn/",
    "https://www.apa.org/topics/research/learning-memory": "https://psy.pku.edu.cn/",
    "https://www.apa.org/topics/research/self-efficacy": "https://psy.pku.edu.cn/",
    "https://www.apa.org/topics/research/relationships": "https://www.cpsbeijing.org/",
    "https://www.apa.org/topics/resilience": "https://psy.tsinghua.edu.cn/",
    "https://www.apa.org/topics/emotions": "https://www.cpsbeijing.org/",
    "https://www.mayoclinic.org/diseases-conditions/depression/symptoms-causes/syc-20356007":
        "https://www.nhc.gov.cn/zwgk/wslwhyj/list.shtml",
    "https://www.mayoclinic.org/healthy-lifestyle/stress-management/basics/stress-basics/hlv-20049495":
        "https://www.cpsbeijing.org/",
    "https://www.mayoclinic.org/healthy-lifestyle/adult-health/in-depth/time-management/art-20048103":
        "https://psy.pku.edu.cn/",
    "https://www.mayoclinic.org/healthy-lifestyle/adult-health/in-depth/sleep/art-20048379":
        "https://www.nhc.gov.cn/zwgk/wslwhyj/list.shtml",
    "https://www.mayoclinic.org/healthy-lifestyle/adult-health/in-depth/self-esteem/art-20047976":
        "https://psy.pku.edu.cn/",
    "https://www.mayoclinic.org/healthy-lifestyle/adult-health/in-depth/self-esteem/art-20045374":
        "https://psy.pku.edu.cn/",
    "https://www.nhs.uk/mental-health/self-help/guides-tools-and-activities/mindfulness/":
        "https://psy.tsinghua.edu.cn/",
    "https://www.nhs.uk/every-mind-matters/relationships/healthy-relationships/":
        "https://psy.pku.edu.cn/",
    "https://www.nhlbi.nih.gov/health/sleep": "https://www.nhc.gov.cn/zwgk/wslwhyj/list.shtml",
    "https://www.cdc.gov/suicide/index.html": "https://psy.pku.edu.cn/",
    "https://www.cdc.gov/healthyyouth/health-services/study-skills.htm": "https://psy.pku.edu.cn/",
    "https://www.psychologytoday.com/us/basics/emotional-intelligence": "https://www.cpsbeijing.org/",
}

ORG_REPLACE = {
    "WHO · 世界卫生组织": "国家卫生健康委员会",
    "APA · 美国心理学会": "中国心理学会",
    "Mayo Clinic · 梅奥诊所": "国家卫生健康委员会",
    "NHS UK · 英国国民保健署": "北京大学心理健康教育与咨询中心",
    "NHLBI · 美国国家心肺血液研究所": "国家卫生健康委员会",
    "CDC · 美国疾病控制与预防中心": "北京大学心理健康教育与咨询中心",
    "Psychology Today · 今日心理学": "中国心理学会",
}

total = 0
for old_url, new_url in REPLACE.items():
    cur.execute("UPDATE kb_article_links SET url=? WHERE url=?", (new_url, old_url))
    if cur.rowcount:
        total += cur.rowcount
        print(f"  替换 {cur.rowcount} 条: {old_url[:60]}...")

for old_org, new_org in ORG_REPLACE.items():
    cur.execute("UPDATE kb_article_links SET source_org=? WHERE source_org=?", (new_org, old_org))
    if cur.rowcount:
        print(f"  机构 {cur.rowcount} 条: {old_org} -> {new_org}")

# 通用兜底：把仍未替换的国外链接统一替换
cur.execute("SELECT id, url FROM kb_article_links")
rows = cur.fetchall()
fallback_count = 0
for row_id, url in rows:
    if any(d in url for d in ["who.int", "apa.org", "mayoclinic.org", "nhs.uk", "nhlbi", "cdc.gov", "psychologytoday.com"]):
        if "who.int" in url or "mayoclinic.org" in url or "nhlbi" in url:
            new_url = "https://www.nhc.gov.cn/zwgk/wslwhyj/list.shtml"
        elif "cdc.gov" in url or "nhs.uk" in url:
            new_url = "https://psy.pku.edu.cn/"
        else:
            new_url = "https://www.cpsbeijing.org/"
        cur.execute("UPDATE kb_article_links SET url=? WHERE id=?", (new_url, row_id))
        fallback_count += 1
        print(f"  兜底 id={row_id}: {url[:60]} -> {new_url}")
conn.commit()
print(f"\n精替换 {total} 条，兜底 {fallback_count} 条")

cur.execute("SELECT DISTINCT url FROM kb_article_links")
urls = [r[0] for r in cur.fetchall()]
foreign = [u for u in urls if re.search(r'who\.int|apa\.org|mayoclinic|nhs\.uk|nhlbi|cdc\.gov|psychologytoday', u)]
print(f"残留国外链接: {len(foreign)} 条")
if foreign:
    for f in foreign[:5]:
        print(f"  {f}")
conn.close()
