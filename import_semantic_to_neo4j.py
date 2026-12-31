# -*- coding: utf-8 -*-
"""把 OWL 本体语义层（实体 + SPO 断言 + 证据锚点）写入 Neo4j。

保留原有 (:Note)/(:Folder) 保真层不动；新增 (:SemEntity) 语义层：
  - 节点标签：SemEntity + 本体类（HeritageProject / NationalHeritageProject /
    Inheritor / Region / Category / Batch / LawOrPolicy / Source / EvidenceNote ...）
  - 关系：SPO 谓词（BELONGS_TO_CATEGORY / HAS_INHERITOR / DECLARED_IN_BATCH ...）
          每条边带 predicate / evidence_note / evidence_section / evidence_excerpt
  - (:Note)-[:SEMANTIC_ANCHOR]->(:SemEntity:EvidenceNote) 连接保真层与语义层

用法：python import_semantic_to_neo4j.py [import|verify|all]
"""
import collections
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import import_ich_vault as iv

HERE = os.path.dirname(os.path.abspath(__file__))
ONTO = os.path.join(HERE, "ontology")
NODE_FILE = os.path.join(ONTO, "sem_nodes.jsonl")
EDGE_FILE = os.path.join(ONTO, "sem_edges.jsonl")


def run_batch(driver, db, query, rows, tag, retries=5):
    for attempt in range(retries):
        try:
            with driver.session(database=db) as s:
                s.execute_write(lambda tx: tx.run(query, rows=rows).consume())
            return
        except Exception as ex:
            if attempt == retries - 1:
                raise
            print(f"  retry {attempt+1} on {tag} after {type(ex).__name__}: {str(ex)[:120]}", flush=True)
            time.sleep(2 * (attempt + 1))


NODE_Q = """UNWIND $rows AS r
MERGE (e:SemEntity {uri: r.uri})
SET e = r.props
%s"""

EDGE_Q = """UNWIND $rows AS r
MATCH (a:SemEntity {uri: r.src}), (b:SemEntity {uri: r.dst})
MERGE (a)-[x:%s]->(b)
SET x.predicate = r.predicate,
    x.evidence_note = r.evidence_note,
    x.evidence_section = r.evidence_section,
    x.evidence_excerpt = r.evidence_excerpt"""

ANCHOR_Q = """UNWIND $rows AS r
MATCH (n:Note {path: r.path}), (e:SemEntity {uri: r.uri})
MERGE (n)-[:SEMANTIC_ANCHOR]->(e)"""


def do_import(driver, db):
    t0 = time.time()
    with driver.session(database=db) as s:
        s.run("CREATE CONSTRAINT sem_entity_uri_unique IF NOT EXISTS "
              "FOR (e:SemEntity) REQUIRE e.uri IS UNIQUE").consume()
        # 幂等重导：只清空语义层，保真层完全不动
        while True:
            cnt = s.run("MATCH (e:SemEntity) WITH e LIMIT 5000 DETACH DELETE e RETURN count(e) AS c").single()["c"]
            if cnt == 0:
                break
    print("semantic layer cleared, constraint ready", flush=True)

    # 1. 语义实体
    nodes = list(iv.iter_jsonl(NODE_FILE))
    groups = collections.defaultdict(list)
    for x in nodes:
        lbs = sorted(set(x["labels"]) | {"SemEntity"})
        groups[tuple(lbs)].append({"uri": x["uri"], "props": x["props"]})
    for lbs, rows in groups.items():
        set_clause = "".join("SET e:`%s`\n" % lb.replace("`", "``") for lb in lbs)
        q = NODE_Q % set_clause
        for batch in iv.chunks(rows, 100, 300_000):
            run_batch(driver, db, q, batch, "sem_nodes")
    print("semantic nodes:", len(nodes), f"({time.time()-t0:.1f}s)", flush=True)

    # 2. SPO 关系（按关系类型分组，静态 Cypher 类型）
    edges = list(iv.iter_jsonl(EDGE_FILE))
    egroups = collections.defaultdict(list)
    for x in edges:
        egroups[x["type"]].append(x)
    for typ, rows in sorted(egroups.items()):
        q = EDGE_Q % typ
        for batch in iv.chunks(rows, 200, 400_000):
            run_batch(driver, db, q, batch, typ)
        print(" ", typ, len(rows), flush=True)
    print("semantic edges:", len(edges), f"({time.time()-t0:.1f}s)", flush=True)

    # 3. 保真层 -> 语义层锚点
    anchors = [{"path": x["props"]["notePath"], "uri": x["uri"]}
               for x in nodes if "EvidenceNote" in x["labels"] and x["props"].get("notePath")]
    for batch in iv.chunks(anchors, 200):
        run_batch(driver, db, ANCHOR_Q, batch, "anchors")
    print("anchors:", len(anchors), f"({time.time()-t0:.1f}s)", flush=True)
    print("IMPORT_DONE", flush=True)


def do_verify(driver, db):
    with driver.session(database=db) as s:
        n = s.run("MATCH (e:SemEntity) RETURN count(e) AS c").single()["c"]
        rels = dict(s.run("MATCH ()-[x]->() WHERE x.predicate IS NOT NULL "
                          "RETURN type(x) AS t, count(*) AS c ORDER BY c DESC").values())
        a = s.run("MATCH ()-[:SEMANTIC_ANCHOR]->() RETURN count(*) AS c").single()["c"]
        note = s.run("MATCH (n:Note) RETURN count(n) AS c").single()["c"]
        folder = s.run("MATCH (f:Folder) RETURN count(f) AS c").single()["c"]
        fidelity = s.run("MATCH ()-[r:CONTAINS|LINKS_TO|SUBFOLDER_OF]->() RETURN count(r) AS c").single()["c"]
    exp_nodes = sum(1 for _ in iv.iter_jsonl(NODE_FILE))
    exp_edges = collections.Counter(x["type"] for x in iv.iter_jsonl(EDGE_FILE))
    ok = (n == exp_nodes and a == 6090 and dict(exp_edges) == rels)
    print("expected nodes:", exp_nodes, "db:", n)
    print("expected rels :", sum(exp_edges.values()), "db:", sum(rels.values()))
    print("by type match :", dict(exp_edges) == rels)
    print("anchors       :", a, "fidelity layer: Note", note, "Folder", folder, "rels", fidelity)
    print("VERIFY_OK" if ok else "VERIFY_MISMATCH")
    return ok


if __name__ == "__main__":
    cred = iv.parse_cred(iv.CRED)
    drv, uri = iv.connect(cred)
    db = cred["NEO4J_DATABASE"]
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    print("connected:", uri, "db:", db, flush=True)
    try:
        if cmd in ("import", "all"):
            do_import(drv, db)
        if cmd in ("verify", "all"):
            do_verify(drv, db)
    finally:
        drv.close()
