# -*- coding: utf-8 -*-
"""把 Obsidian「非遗事实库」按原结构原样导入 Neo4j AuraDB。

原则：只搬运，不创作。
- 每个 .md = 一个 (:Note) 节点，唯一键 path（相对库根，正斜杠）
  - raw:      整篇文件逐字原文（含 frontmatter、原始 CRLF/LF、空行、标点）
  - fm_raw:   YAML frontmatter 原文（不含 --- 行），逐字
  - content:  frontmatter 之后的正文，逐字
  - 其余属性: frontmatter 键值原样（空值跳过，原文仍在 raw/fm_raw 中）
  - path / folder / stem / raw_sha256 / has_frontmatter
  - 标签: Note + 各级目录名 + frontmatter type
- 每个目录 = 一个 (:Folder) 节点，唯一键 path；根为 '.'
  - (:Folder)-[:SUBFOLDER_OF]->(:Folder)  目录层级
  - (:Folder)-[:CONTAINS]->(:Note)        文件归属
- 双链: (:Note)-[:LINKS_TO {raw}]->(:Note)，按 Obsidian 文件名解析（零重名、零悬空）

用法: python import_ich_vault.py [build|import|verify|all]
"""
import collections
import hashlib
import json
import os
import re
import ssl
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
from neo4j import GraphDatabase

VAULT = r"C:\Users\He\CodeBuddy\20260917103314\非遗事实库"
HERE = os.path.dirname(os.path.abspath(__file__))
SNAP = os.path.join(HERE, "ich_vault_snapshot")
CRED = r"C:\Users\He\Downloads\Neo4j-2dc2a38e-Created-2026-12-20.txt"
SKIP_DIRS = {".obsidian", ".trash", ".archive"}

FM_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.S)
KEY_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_\-]*)\s*:\s*(.*)$")
LINK_RE = re.compile(r"\[\[([^\[\]]*)\]\]")
LABEL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def parse_cred(path):
    d = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip().strip('"')
    return d


def connect(cred, retries=3):
    uri = cred["NEO4J_URI"]
    auth = (cred.get("NEO4J_USERNAME") or cred.get("NEO4J_USER") or "neo4j", cred["NEO4J_PASSWORD"])
    variants = [uri, "bolt+s://" + uri.split("://", 1)[1], "bolt://" + uri.split("://", 1)[1]]
    last = None
    for _ in range(retries):
        for u in variants:
            try:
                kw = {"auth": auth, "connection_timeout": 30}
                if u.startswith("bolt://"):
                    kw["ssl_context"] = CTX
                drv = GraphDatabase.driver(u, **kw)
                drv.verify_connectivity()
                return drv, u
            except Exception as e:
                last = e
                try:
                    drv.close()
                except Exception:
                    pass
        time.sleep(1)
    raise last


def split_array(inner):
    out, buf, quote = [], [], None
    for ch in inner:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch == ",":
            out.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        out.append("".join(buf).strip())
    return out


def unquote(v):
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
        return v[1:-1]
    return v


def parse_fm(block):
    props = collections.OrderedDict()
    odd = []
    lines = block.splitlines(keepends=True)
    i = 0
    last_key = None
    while i < len(lines):
        line = lines[i].rstrip("\r\n")
        if not line.strip():
            i += 1
            continue
        # YAML 块序列项（- item）归属上一个键
        if line.lstrip().startswith("- ") and last_key is not None:
            item = unquote(line.lstrip()[2:].strip())
            cur = props.get(last_key)
            if isinstance(cur, list):
                cur.append(item)
            elif cur in (None, ""):
                props[last_key] = [item]
            else:
                props[last_key] = [cur, item]
            i += 1
            continue
        m = KEY_RE.match(line)
        if not m:
            odd.append(line)
            i += 1
            continue
        k, v = m.group(1), m.group(2).strip()
        last_key = k

        def unclosed(s):
            if len(s) < 2:
                return False
            return (s[0] == '"' and not s.endswith('"')) or (s[0] == "'" and not s.endswith("'"))

        while unclosed(v) and i + 1 < len(lines):
            i += 1
            nl = "\r\n" if lines[i].endswith("\r\n") else "\n"
            v += nl + lines[i].strip()

        if v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            props[k] = [unquote(x) for x in split_array(inner)] if inner else []
        else:
            props[k] = unquote(v)
        i += 1
    return props, odd


def jdump(path, obj):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def iter_jsonl(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def chunks(it, n, max_bytes=None):
    buf, size = [], 0
    for x in it:
        w = len(json.dumps(x, ensure_ascii=False).encode("utf-8")) if max_bytes else 0
        if buf and (len(buf) >= n or (max_bytes and size + w > max_bytes)):
            yield buf
            buf, size = [], 0
        buf.append(x)
        size += w
    if buf:
        yield buf


def build():
    os.makedirs(SNAP, exist_ok=True)
    raw_files = []
    for root, dirs, fs in os.walk(VAULT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in fs:
            if fn.endswith(".md"):
                p = os.path.join(root, fn)
                rel = os.path.relpath(p, VAULT).replace("\\", "/")
                raw_files.append((p, rel))
    raw_files.sort(key=lambda x: x[1])

    stems = collections.defaultdict(list)
    for _, rel in raw_files:
        stems[os.path.splitext(os.path.basename(rel))[0]].append(rel)

    folders = {"."}
    nodes, contains, edges = [], [], []
    edge_keys = set()
    odd_lines, no_fm, dangling, ambiguous = [], [], collections.Counter(), collections.Counter()
    label_counter = collections.Counter()
    link_total = 0

    for p, rel in raw_files:
        folder = os.path.dirname(rel) or "."
        parts = folder.split("/") if folder != "." else []
        cur = ""
        for part in parts:
            cur = part if not cur else cur + "/" + part
            folders.add(cur)

        raw = open(p, encoding="utf-8", newline="").read()
        m = FM_RE.match(raw)
        if m:
            fm_raw, body = m.group(1), raw[m.end():]
            props, odd = parse_fm(fm_raw)
            odd_lines.extend((rel, x) for x in odd)
            has_fm = True
        else:
            fm_raw, body, props, odd = "", raw, collections.OrderedDict(), []
            no_fm.append(rel)
            has_fm = False

        # 严格校验：raw 可由 fm_raw + content 无损还原
        if has_fm:
            assert "---\n" + fm_raw + "\n---\n" + body == raw or \
                   "---\r\n" + fm_raw + "\r\n---\r\n" + body == raw, rel
        else:
            assert body == raw, rel

        stem = os.path.splitext(os.path.basename(rel))[0]
        labels = ["Note"] + parts + ([props["type"]] if isinstance(props.get("type"), str)
                                     and LABEL_RE.match(props["type"]) else [])
        for lb in labels:
            label_counter[lb] += 1

        node_props = collections.OrderedDict()
        for k, v in props.items():
            if v is None:
                continue
            node_props[k] = v
        node_props.update({
            "path": rel,
            "folder": folder,
            "stem": stem,
            "has_frontmatter": has_fm,
            "fm_raw": fm_raw,
            "content": body,
            "raw": raw,
            "raw_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        })
        nodes.append({"labels": labels, "props": node_props})
        contains.append({"folder": folder, "note": rel})

        for x in LINK_RE.findall(body):
            link_total += 1
            target = x.split("|")[0].split("#")[0].strip().split("/")[-1]
            if not target:
                continue
            cand = stems.get(target, [])
            if not cand:
                dangling[target] += 1
                continue
            if len(cand) > 1:
                ambiguous[target] += 1
                continue
            dst = cand[0]
            key = (rel, dst, x)
            if key not in edge_keys:
                edge_keys.add(key)
                edges.append({"src": rel, "dst": dst, "raw": x})

    folder_rows = []
    subfolder_rows = []
    for d in sorted(folders):
        if d == ".":
            folder_rows.append({"path": ".", "name": ".", "level": 0, "labels": ["Folder"]})
            continue
        parts = d.split("/")
        folder_rows.append({
            "path": d,
            "name": parts[-1],
            "level": len(parts),
            "labels": ["Folder"] + parts,
        })
        parent = "/".join(parts[:-1]) if len(parts) > 1 else "."
        subfolder_rows.append({"child": d, "parent": parent})

    for fn, obj in [
        ("nodes.jsonl", nodes),
        ("folders.jsonl", folder_rows),
        ("subfolders.jsonl", subfolder_rows),
        ("contains.jsonl", contains),
        ("links.jsonl", edges),
    ]:
        with open(os.path.join(SNAP, fn), "w", encoding="utf-8", newline="\n") as f:
            for x in obj:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")

    report = {
        "vault": VAULT,
        "md_files": len(nodes),
        "folders": len(folder_rows),
        "contains": len(contains),
        "subfolders": len(subfolder_rows),
        "links_occurrences": link_total,
        "links_unique": len(edges),
        "links_dangling": sum(dangling.values()),
        "links_ambiguous": sum(ambiguous.values()),
        "top_dangling": dict(dangling.most_common(10)),
        "notes_without_frontmatter": no_fm,
        "frontmatter_odd_lines_count": len(odd_lines),
        "label_distribution": dict(label_counter.most_common()),
        "raw_bytes": sum(os.path.getsize(p) for p, _ in raw_files),
    }
    jdump(os.path.join(SNAP, "report.json"), report)
    print(json.dumps({k: v for k, v in report.items() if k != "label_distribution"},
                     ensure_ascii=False, indent=2))
    print("top labels:", label_counter.most_common(25))


def run_batch(driver, query, rows, tag):
    for attempt in range(5):
        try:
            with driver.session() as s:
                s.execute_write(lambda tx: tx.run(query, rows=rows).consume())
            return
        except Exception as ex:
            if attempt == 4:
                raise
            print(f"  retry {attempt+1} on {tag} after {type(ex).__name__}: {str(ex)[:100]}", flush=True)
            time.sleep(2 * (attempt + 1))


FOLDER_Q = """UNWIND $rows AS r
MERGE (f:Folder {path: r.path})
SET f = r.props
%s"""

SUBFOLDER_Q = """UNWIND $rows AS r
MATCH (c:Folder {path: r.child}), (p:Folder {path: r.parent})
MERGE (c)-[:SUBFOLDER_OF]->(p)"""

CONTAINS_Q = """UNWIND $rows AS r
MATCH (f:Folder {path: r.folder}), (n:Note {path: r.note})
MERGE (f)-[:CONTAINS]->(n)"""

# 标签不能参数化，按标签组合分组后拼静态 SET 子句
NODE_Q = """UNWIND $rows AS r
MERGE (n:Note {path: r.path})
SET n = r.props
%s"""

LINK_Q = """UNWIND $rows AS r
MATCH (a:Note {path: r.src}), (b:Note {path: r.dst})
MERGE (a)-[e:LINKS_TO {raw: r.raw}]->(b)"""


def do_import(driver, db):
    t0 = time.time()
    constraints = [
        "CREATE CONSTRAINT note_path_unique IF NOT EXISTS FOR (n:Note) REQUIRE n.path IS UNIQUE",
        "CREATE CONSTRAINT folder_path_unique IF NOT EXISTS FOR (f:Folder) REQUIRE f.path IS UNIQUE",
    ]
    with driver.session(database=db) as s:
        for c in constraints:
            s.run(c).consume()
    print("constraints ready", flush=True)

    # 1. Folders
    folder_rows = [{"path": x["path"], "props": {"path": x["path"], "name": x["name"], "level": x["level"]},
                    "labels": x["labels"]} for x in iter_jsonl(os.path.join(SNAP, "folders.jsonl"))]
    groups = collections.defaultdict(list)
    for x in folder_rows:
        groups[tuple(x["labels"])].append(x)
    for lbs, rows in groups.items():
        set_clause = "".join("SET f:`%s`\n" % lb.replace("`", "``") for lb in lbs)
        q = FOLDER_Q % set_clause
        run_batch(driver, q, rows, "folders")
    print("folders:", len(folder_rows), f"({time.time()-t0:.1f}s)", flush=True)

    # 2. Notes（按标签组合分组，静态 SET 标签）
    nodes = list(iter_jsonl(os.path.join(SNAP, "nodes.jsonl")))
    groups = collections.defaultdict(list)
    for x in nodes:
        p = dict(x["props"])
        groups[tuple(x["labels"])].append({"path": p["path"], "props": p})
    n_written = 0
    for lbs, rows in groups.items():
        set_clause = "".join("SET n:`%s`\n" % lb.replace("`", "``") for lb in lbs)
        q = NODE_Q % set_clause
        for batch in chunks(rows, 20, 300_000):
            run_batch(driver, q, batch, "notes")
            n_written += len(batch)
        print(f"  notes labels {lbs[:3]}: {len(rows)}", flush=True)
    print("notes:", n_written, f"({time.time()-t0:.1f}s)", flush=True)

    # 3. SUBFOLDER_OF + CONTAINS
    subs = list(iter_jsonl(os.path.join(SNAP, "subfolders.jsonl")))
    for b in chunks(subs, 500):
        run_batch(driver, SUBFOLDER_Q, b, "subfolders")
    print("subfolders:", len(subs), f"({time.time()-t0:.1f}s)", flush=True)

    contains = list(iter_jsonl(os.path.join(SNAP, "contains.jsonl")))
    for b in chunks(contains, 500):
        run_batch(driver, CONTAINS_Q, b, "contains")
    print("contains:", len(contains), f"({time.time()-t0:.1f}s)", flush=True)

    # 4. LINKS_TO
    t1 = time.time()
    links = list(iter_jsonl(os.path.join(SNAP, "links.jsonl")))
    done = 0
    for b in chunks(links, 1500):
        run_batch(driver, LINK_Q, b, "links")
        done += len(b)
        if done % 30000 < 1500:
            print(f"  links: {done}/{len(links)} ({time.time()-t1:.1f}s)", flush=True)
    print("links:", done, f"({time.time()-t1:.1f}s)", flush=True)
    print("IMPORT DONE", f"{time.time()-t0:.1f}s", flush=True)


def do_verify(driver, db):
    exp = json.load(open(os.path.join(SNAP, "report.json"), encoding="utf-8"))
    with driver.session(database=db) as s:
        n = s.run("MATCH (n:Note) RETURN count(n) AS c").single()["c"]
        f = s.run("MATCH (x:Folder) RETURN count(x) AS c").single()["c"]
        c = s.run("MATCH ()-[r:CONTAINS]->() RETURN count(r) AS c").single()["c"]
        sf = s.run("MATCH ()-[r:SUBFOLDER_OF]->() RETURN count(r) AS c").single()["c"]
        lk = s.run("MATCH ()-[r:LINKS_TO]->() RETURN count(r) AS c").single()["c"]
    print("counts expected:", exp["md_files"], exp["folders"], exp["contains"], exp["subfolders"], exp["links_unique"])
    print("counts in db    :", n, f, c, sf, lk)
    ok = (n, f, c, sf, lk) == (exp["md_files"], exp["folders"], exp["contains"],
                               exp["subfolders"], exp["links_unique"])
    # 全量逐字校验 raw / content / fm_raw（与 Obsidian 原文件完全一致）
    expected = {x["props"]["path"]: x["props"] for x in iter_jsonl(os.path.join(SNAP, "nodes.jsonl"))}
    mismatches = []
    checked = 0
    q = """UNWIND $paths AS p
MATCH (n:Note {path: p})
RETURN n.path AS path, n.raw AS raw, n.content AS content, n.fm_raw AS fm_raw"""
    with driver.session(database=db) as s:
        for batch in chunks(list(expected.keys()), 100):
            got = {r["path"]: r for r in s.run(q, paths=batch)}
            for p in batch:
                want = expected[p]
                r = got.get(p)
                if r is None:
                    mismatches.append((p, "missing"))
                elif (r["raw"], r["content"], r["fm_raw"]) != (want["raw"], want["content"], want["fm_raw"]):
                    mismatches.append((p, "text_diff"))
                checked += 1
            if checked % 1000 == 0:
                print("  verified raw:", checked, flush=True)
    print("raw fidelity:", checked - len(mismatches), "/", checked, "mismatches:", mismatches[:10])
    print("VERIFY_OK" if ok and not mismatches else "VERIFY_MISMATCH")


if __name__ == "__main__":
    op = sys.argv[1] if len(sys.argv) > 1 else "all"
    if op in ("build", "all"):
        build()
    if op in ("import", "all", "verify"):
        cred = parse_cred(CRED)
        drv, used = connect(cred)
        print("connected via", used, flush=True)
        try:
            db = cred.get("NEO4J_DATABASE") or "neo4j"
            if op in ("import", "all"):
                do_import(drv, db)
            if op in ("verify", "all"):
                do_verify(drv, db)
        finally:
            drv.close()
