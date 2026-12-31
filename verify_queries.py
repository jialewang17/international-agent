# -*- coding: utf-8 -*-
"""在 Neo4j 中验证三类本体查询：事实问答 / 证据溯源 / 多跳推理。"""
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import import_ich_vault as iv

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "ontology", "query_verification.txt")

QUERIES = [
    ("A1 事实问答：国家级项目「吴桥杂技」的编号/批次/地区/门类/保护单位/传承人", """
MATCH (p:SemEntity:NationalHeritageProject {name:'吴桥杂技'})
OPTIONAL MATCH (p)-[:BELONGS_TO_CATEGORY]->(c:SemEntity:Category)
OPTIONAL MATCH (p)-[:DECLARED_IN_BATCH]->(b:SemEntity:Batch)
OPTIONAL MATCH (p)-[:DECLARED_BY_REGION]->(r:SemEntity:Region)
OPTIONAL MATCH (p)-[:PROTECTED_BY_UNIT]->(u:SemEntity:ProtectionUnit)
OPTIONAL MATCH (p)-[:HAS_INHERITOR]->(i:SemEntity:Inheritor)
RETURN p.name AS 项目, p.officialNumber AS 编号,
       collect(DISTINCT c.name) AS 门类, collect(DISTINCT b.name) AS 批次,
       collect(DISTINCT r.name) AS 申报地区, collect(DISTINCT u.name) AS 保护单位,
       collect(DISTINCT i.name) AS 传承人 LIMIT 5
"""),
    ("A2 事实问答：各门类国家级项目与关联传承人数量", """
MATCH (c:SemEntity:Category)<-[:BELONGS_TO_CATEGORY]-(p:SemEntity:HeritageProject)
OPTIONAL MATCH (p)-[:HAS_INHERITOR]->(i:SemEntity:Inheritor)
RETURN c.name AS 门类,
       count(DISTINCT CASE WHEN 'NationalHeritageProject' IN labels(p) THEN p END) AS 国家级项目数,
       count(DISTINCT i) AS 关联传承人数
ORDER BY 国家级项目数 DESC
"""),
    ("A3 事实问答：UNESCO 名录收录的项目", """
MATCH (p:SemEntity:HeritageProject)-[:LISTED_IN_UNESCO]->(u:SemEntity:UnescoListing)
RETURN p.name AS 项目, collect(DISTINCT u.name) AS 名录, count(*) AS 断言数
ORDER BY 项目 LIMIT 15
"""),
    ("B1 证据溯源：一条 HAS_INHERITOR 断言 -> 原始笔记逐字原文核验", """
MATCH (p:SemEntity:HeritageProject)-[e:HAS_INHERITOR]->(i:SemEntity:Inheritor)
WHERE e.evidence_note IS NOT NULL AND e.evidence_excerpt <> ''
WITH p, e, i
LIMIT 3
MATCH (n:Note {path: e.evidence_note})
RETURN p.name AS 项目, i.name AS 传承人, e.evidence_note AS 证据笔记,
       e.evidence_section AS 章节, e.evidence_excerpt AS 证据摘录,
       n.raw CONTAINS e.evidence_excerpt AS 原文命中摘录
"""),
    ("B2 证据溯源：从保真笔记到语义实体（锚点 + 支撑断言）", """
MATCH (n:Note {path:'01 门类/07 传统美术/苏绣.md'})-[:SEMANTIC_ANCHOR]->(ev:SemEntity:EvidenceNote)
OPTIONAL MATCH (ev)-[:DOCUMENTS]->(x:SemEntity)
RETURN n.path AS 笔记, count(DISTINCT x) AS 支撑实体数,
       collect(DISTINCT x.name)[0..12] AS 实体样例
"""),
    ("C1 多跳推理：门类 -> 项目 -> 传承人 -> 申报地区（传统戏剧）", """
MATCH (c:SemEntity:Category {name:'传统戏剧'})<-[:BELONGS_TO_CATEGORY]-(p:SemEntity:HeritageProject)
      -[:HAS_INHERITOR]->(i:SemEntity:Inheritor)-[:INHERITOR_DECLARED_BY_REGION]->(r:SemEntity:Region)
RETURN c.name AS 门类, r.name AS 传承人申报地区,
       count(DISTINCT i) AS 传承人数, collect(DISTINCT p.name)[0..5] AS 项目样例
ORDER BY 传承人数 DESC LIMIT 12
"""),
    ("C2 多跳推理：法规 -> 适用门类 -> 门类下国家级项目（政策影响面）", """
MATCH (l:SemEntity:LawOrPolicy)-[:APPLIES_TO_CATEGORY]->(c:SemEntity:Category)
      <-[:BELONGS_TO_CATEGORY]-(p:SemEntity:NationalHeritageProject)
RETURN l.name AS 法规政策, c.name AS 适用门类, count(DISTINCT p) AS 影响项目数
ORDER BY 影响项目数 DESC LIMIT 12
"""),
    ("C3 多跳推理：门类 -> 项目主体卡 <-(SUBITEM_OF)- 名录条目 -> 公布批次", """
MATCH (c:SemEntity:Category)<-[:BELONGS_TO_CATEGORY]-(m:SemEntity:HeritageProject)
      <-[:SUBITEM_OF]-(p:SemEntity:NationalHeritageProject)
      -[:DECLARED_IN_BATCH]->(b:SemEntity:Batch)
RETURN b.name AS 公布批次, c.name AS 门类, count(DISTINCT p) AS 名录条目数,
       collect(DISTINCT p.name)[0..4] AS 条目样例
ORDER BY 名录条目数 DESC LIMIT 10
"""),
    ("C4 多跳推理：地区 -> 项目 -> 保护单位（行政机关侧追溯）", """
MATCH (r:SemEntity:Region)<-[:DECLARED_BY_REGION]-(p:SemEntity:HeritageProject)
      -[:PROTECTED_BY_UNIT]->(u:SemEntity:ProtectionUnit)
RETURN r.name AS 申报地区, count(DISTINCT p) AS 项目数, count(DISTINCT u) AS 保护单位数
ORDER BY 项目数 DESC LIMIT 10
"""),
]


def main():
    cred = iv.parse_cred(iv.CRED)
    drv, _ = iv.connect(cred)
    db = cred["NEO4J_DATABASE"]
    lines = []
    try:
        with drv.session(database=db) as s:
            for title, q in QUERIES:
                rows = s.run(q).data()
                lines.append("=" * 78)
                lines.append(title)
                lines.append("返回行数: %d" % len(rows))
                for r in rows[:15]:
                    lines.append("  " + str(r))
                lines.append("")
                print(title, "->", len(rows), "rows", flush=True)
    finally:
        drv.close()
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("report:", OUT)


if __name__ == "__main__":
    main()
