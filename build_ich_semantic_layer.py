# -*- coding: utf-8 -*-
"""从最新 Obsidian 非遗事实库抽取 OWL 本体实例与 SPO 三元组。

只使用 C:\\Users\\He\\CodeBuddy\\20260917103314\\非遗事实库（排除 .archive/.obsidian），
不读取任何旧图谱备份。产出：
  ontology/ich_instances.ttl       RDF/Turtle（本体 + 实例 SPO）
  ontology/sem_nodes.jsonl         Neo4j 语义节点
  ontology/sem_edges.jsonl         Neo4j 语义关系（含 evidence_note 锚点）
  ontology/extract_report.json     抽取统计
  ontology/shacl_report.txt        pyshacl 校验报告
"""
import collections
import hashlib
import json
import os
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"C:\Users\He\WorkBuddy\2026-12-30-16-20-30")
import import_ich_vault as iv

ONTO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ontology")
BASE = "https://ich-kb.local/data/"
PRED = {
    "belongsToCategory": "BELONGS_TO_CATEGORY",
    "declaredInBatch": "DECLARED_IN_BATCH",
    "declaredByRegion": "DECLARED_BY_REGION",
    "protectedByUnit": "PROTECTED_BY_UNIT",
    "hasInheritor": "HAS_INHERITOR",
    "inheritorDeclaredByRegion": "INHERITOR_DECLARED_BY_REGION",
    "inheritorRecognizedInBatch": "INHERITOR_RECOGNIZED_IN_BATCH",
    "listedInUnesco": "LISTED_IN_UNESCO",
    "appliesToCategory": "APPLIES_TO_CATEGORY",
    "citesSource": "CITES_SOURCE",
    "documents": "DOCUMENTS",
    "subitemOf": "SUBITEM_OF",
    "relatedCategory": "RELATED_CATEGORY",
    "relatedBatch": "RELATED_BATCH",
    "relatedRegion": "RELATED_REGION",
    "relatedProtectionUnit": "RELATED_PROTECTION_UNIT",
    "relatedInheritor": "RELATED_INHERITOR",
    "relatedUnescoListing": "RELATED_UNESCO_LISTING",
}

# 项目级谓词 -> 非项目类文化事项的广义谓词（避免 OWL domain 误判）
GENERIC_OF = {
    "belongsToCategory": "relatedCategory",
    "declaredInBatch": "relatedBatch",
    "declaredByRegion": "relatedRegion",
    "protectedByUnit": "relatedProtectionUnit",
    "hasInheritor": "relatedInheritor",
    "listedInUnesco": "relatedUnescoListing",
}

TYPE_MAP = {
    "heritage_project": ["HeritageProject", "NationalHeritageProject"],
    "project": ["HeritageProject"],
    "policy": ["LawOrPolicy"],
    "category_moc": ["Category"],
    "portal_item": ["PortalItem"],
    "extension_item": ["ExtensionItem"],
    "topic_entry": ["TopicEntry"],
    "aggregation": ["CulturalItem"],
    "mtag": ["CulturalItem"],
    "etag": ["CulturalItem"],
    "theme_moc": ["CulturalItem"],
}

BATCH_YEAR = {"一": "2006", "二": "2008", "三": "2011", "四": "2014", "五": "2021"}
BATCH_RE = re.compile(r"第([一二三四五])批")
YEAR_RE = re.compile(r"(19|20)\d{2}")
URL_RE = re.compile(r"https?://[^\s\)\]\|>\"'，。；]+")
LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\)]+)\)")


def sha(s):
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:16]


def uri(kind, key):
    return BASE + kind + "/" + sha(kind + ":" + key)


def clean(v):
    if v is None:
        return ""
    if isinstance(v, list):
        return [clean(x) for x in v]
    if not isinstance(v, str):
        return str(v)
    v = v.strip()
    if v.lower() in ("null", "none", "待补证", "-"):
        return ""
    return v


def as_list(v):
    if v is None or v == "":
        return []
    if isinstance(v, list):
        return [clean(x) for x in v if clean(x)]
    x = clean(v)
    return [x] if x else []


def norm_category(s):
    s = clean(s).replace("（门类）", "").strip()
    return s


def norm_batch(s):
    s = clean(s)
    m = BATCH_RE.search(s)
    if not m:
        return ""
    cn = m.group(1)
    y = YEAR_RE.search(s)
    year = y.group(0) if y else BATCH_YEAR.get(cn, "")
    return f"第{cn}批（{year}）" if year else f"第{cn}批"


def norm_region(s):
    s = clean(s)
    s = re.sub(r"（共\s*\d+\s*个）", "", s).strip()
    return s


def split_sections(body):
    secs = []
    cur, buf = "", []
    for line in body.splitlines():
        if line.startswith("## "):
            if cur or buf:
                secs.append((cur, buf))
            cur, buf = line[3:].strip(), []
        else:
            buf.append(line)
    if cur or buf:
        secs.append((cur, buf))
    return secs


def parse_md_table(lines):
    for i, l in enumerate(lines):
        if l.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:\-|]+\|$", lines[i + 1]):
            def cells(row):
                return [c.strip() for c in row.strip().strip("|").split("|")]
            header = cells(l)
            rows = []
            for r in lines[i + 2:]:
                if not r.startswith("|"):
                    break
                c = cells(r)
                if len(c) == len(header):
                    rows.append(dict(zip(header, c)))
            return header, rows
    return None, []


def tsv(s):
    s = clean(s).replace("\t", " ").replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()


class KB:
    def __init__(self):
        self.entities = {}
        self.facts = {}   # (subj, pred, obj) -> meta
        self.note_entity = collections.defaultdict(set)
        self.raw_by_note = {}  # note path -> 逐字原文，用于证据摘录回溯核验

    def verbatim(self, note, excerpt):
        """保证 evidence_excerpt 是原笔记 raw 中真实存在的逐字片段，否则留空。"""
        raw = self.raw_by_note.get(note)
        ex = tsv(excerpt)[:300]
        if not raw or not ex:
            return ""
        if ex in raw:
            return ex
        value = ex.rsplit(":", 1)[-1].strip().strip('"').strip("'")
        if value:
            for line in raw.splitlines():
                if value in line:
                    return line.strip()[:300]
        return ""

    def ent(self, kind, key, name=None, classes=None, props=None, note=None):
        u = uri(kind, key)
        e = self.entities.setdefault(u, {
            "uri": u, "kind": kind, "key": key, "name": "",
            "classes": set(), "props": {}, "evidence_notes": set(),
        })
        if name:
            e["name"] = clean(name)
        for c in (classes or []):
            e["classes"].add(c)
        for k, v in (props or {}).items():
            v = clean(v)
            if v and k not in e["props"]:
                e["props"][k] = v
        if note:
            e["evidence_notes"].add(note)
            self.note_entity[note].add(u)
        return u

    def fact(self, subj, pred, obj, note, section="", excerpt=""):
        if not subj or not obj or pred not in PRED:
            return
        k = (subj, pred, obj)
        if k not in self.facts:
            self.facts[k] = {
                "subj": subj, "pred": pred, "obj": obj,
                "evidence_note": note, "evidence_section": section,
                "evidence_excerpt": self.verbatim(note, excerpt),
            }
        if note:
            self.entities[subj]["evidence_notes"].add(note)
            if obj in self.entities:
                self.entities[obj]["evidence_notes"].add(note)
            self.note_entity[note].add(subj)
            if obj in self.entities:
                self.note_entity[note].add(obj)


def main():
    t0 = time.time()
    os.makedirs(ONTO_DIR, exist_ok=True)
    kb = KB()
    files = []
    for root, dirs, fs in os.walk(iv.VAULT):
        dirs[:] = [d for d in dirs if d not in iv.SKIP_DIRS]
        for fn in fs:
            if fn.endswith(".md"):
                p = os.path.join(root, fn)
                rel = os.path.relpath(p, iv.VAULT).replace("\\", "/")
                files.append((p, rel))
    files.sort(key=lambda x: x[1])

    # 预建 Category 主卡别名（名称 -> 主卡名）
    cat_alias = {}
    for p, rel in files:
        raw = open(p, encoding="utf-8", newline="").read()
        m = iv.FM_RE.match(raw)
        props, _ = iv.parse_fm(m.group(1)) if m else ({}, [])
        if props.get("type") == "category_moc":
            nm = clean(props.get("name"))
            if nm:
                cat_alias[norm_category(nm)] = norm_category(nm)
                if props.get("category"):
                    cat_alias[norm_category(props["category"])] = norm_category(nm)

    def cat_u(s):
        s = norm_category(s)
        if not s:
            return None
        s = cat_alias.get(s, s)
        return kb.ent("category", s, s, ["Category"], {"officialCode": ""}, None)

    def batch_u(s):
        s = norm_batch(s)
        return kb.ent("batch", s, s, ["Batch"], {}, None) if s else None

    def region_u(s):
        s = norm_region(s)
        return kb.ent("region", s, s, ["Region"], {}, None) if s else None

    def unit_u(s):
        s = clean(s)
        return kb.ent("unit", s, s, ["ProtectionUnit"], {}, None) if s else None

    def source_u(s):
        s = clean(s)
        return kb.ent("source", s, s, ["Source"], {}, None) if s else None

    def unesco_u(s):
        s = clean(s)
        return kb.ent("unesco", s, s, ["UnescoListing"], {}, None) if s else None

    def law_u(s):
        s = clean(s)
        return kb.ent("law", s, s, ["LawOrPolicy"], {}, None) if s else None

    def inheritor_u(name, region=""):
        name = clean(name)
        if not name:
            return None
        return kb.ent("inheritor", name + "|" + norm_region(region), name, ["Inheritor"], {}, None)

    project_by_num = {}  # officialNumber -> 项目主实体 URI
    subj_cats = collections.defaultdict(set)  # 主体 -> 门类 URI（frontmatter 阶段）

    stats = collections.Counter()
    for p, rel in files:
        raw = open(p, encoding="utf-8", newline="").read()
        m = iv.FM_RE.match(raw)
        props, _ = iv.parse_fm(m.group(1)) if m else ({}, [])
        body = raw[m.end():] if m else raw
        note = rel
        kb.raw_by_note[rel] = raw
        t = clean(props.get("type"))
        name = clean(props.get("name")) or os.path.splitext(os.path.basename(rel))[0]
        note_u = kb.ent("note", rel, name, ["EvidenceNote"], {
            "notePath": rel,
            "rawSha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            "evidenceLevel": clean(props.get("evidence_level")),
            "factsAsOf": clean(props.get("facts_as_of", props.get("updated_at"))),
        }, note)
        stats["notes"] += 1
        kb.entities[note_u]["props"]["rawSha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()

        # 本笔记对应的语义实体
        subj = None
        if t in TYPE_MAP:
            classes = list(TYPE_MAP[t])
            extra = {}
            if t in ("heritage_project", "project"):
                key = name + "|" + clean(props.get("num", props.get("official_num"))) + "|" + clean(props.get("province"))
                subj = kb.ent("project", key, name, classes, {}, note)
                offnum = clean(props.get("official_num", props.get("num")))
                if offnum:
                    extra["officialNumber"] = offnum
                if clean(props.get("level")):
                    extra["level"] = clean(props["level"])
                if clean(props.get("official_detail", props.get("official_url"))):
                    extra["officialUrl"] = clean(props.get("official_detail", props.get("official_url")))
                if extra:
                    kb.ent("project", key, name, [], extra, note)
                if t == "project" and clean(props.get("official_num")):
                    project_by_num[offnum] = subj
                if t == "heritage_project" and offnum and offnum in project_by_num:
                    kb.fact(subj, "subitemOf", project_by_num[offnum], note)
            elif t == "policy":
                subj = kb.ent("law", name, name, classes, {
                    "year": clean(props.get("year")), "level": clean(props.get("level")),
                }, note)
            elif t == "category_moc":
                subj = cat_u(name)
                kb.entities[subj]["evidence_notes"].add(note)
                kb.entities[subj]["classes"].add("Category")
                if clean(props.get("official_code")):
                    kb.entities[subj]["props"]["officialCode"] = clean(props["official_code"])
            else:
                subj = kb.ent(t, name, name, classes, {}, note)
            stats["typed_notes"] += 1

        # frontmatter -> SPO（按主体类别选择项目级谓词或广义谓词）
        if subj:
            is_project = "HeritageProject" in kb.entities[subj]["classes"]

            def rel(strict):
                return strict if is_project else GENERIC_OF[strict]

            for k in ("category", "category_name", "category_card"):
                for v in as_list(props.get(k)):
                    cu = cat_u(v)
                    if cu and cu != subj:
                        kb.fact(subj, rel("belongsToCategory"), cu, note, "frontmatter", k + ": " + v)
                        subj_cats[subj].add(cu)
            for k in ("batch", "official_batches"):
                for v in as_list(props.get(k)):
                    bu = batch_u(v)
                    if bu:
                        kb.fact(subj, rel("declaredInBatch"), bu, note, "frontmatter", k + ": " + v)
            for k in ("province", "region"):
                for v in as_list(props.get(k)):
                    if v.startswith("《"):
                        continue
                    ru = region_u(v)
                    if ru:
                        kb.fact(subj, rel("declaredByRegion"), ru, note, "frontmatter", k + ": " + v)
            for k in ("unesco_status", "unesco_members"):
                for v in as_list(props.get(k)):
                    if v and v != "null":
                        uu = unesco_u(v)
                        kb.fact(subj, rel("listedInUnesco"), uu, note, "frontmatter", k + ": " + v)
            for k in ("inheritor_cards", "inheritor_merged"):
                for v in as_list(props.get(k)):
                    iu = inheritor_u(v)
                    if iu:
                        kb.fact(subj, rel("hasInheritor"), iu, note, "frontmatter", k + ": " + v)

        if t == "policy" and subj:
            for k in ("applicable_categories", "focus_categories"):
                for v in as_list(props.get(k)):
                    cu = cat_u(v)
                    if cu:
                        kb.fact(subj, "appliesToCategory", cu, note, "frontmatter", k + ": " + v)

        for k in ("src", "portal_source_sites", "source_site", "portal_site"):
            for v in as_list(props.get(k)):
                su = source_u(v)
                kb.fact(note_u, "citesSource", su, note, "frontmatter", k + ": " + v)

        # 正文表格抽取
        for sec, lines in split_sections(body):
            header, rows = parse_md_table(lines)
            if not rows:
                continue
            hdr = "|".join(header)
            if sec == "传承人与手艺人" and "姓名" in header and "申报地区或单位" in header:
                for r in rows:
                    nm = clean(r.get("姓名"))
                    if not nm or nm == "姓名":
                        continue
                    reg = norm_region(r.get("申报地区或单位", ""))
                    bat = norm_batch(r.get("认定批次", ""))
                    iu = inheritor_u(nm, reg)
                    iprops = {}
                    if r.get("性别") in ("男", "女"):
                        iprops["gender"] = r["性别"]
                    if clean(r.get("民族")):
                        iprops["ethnicity"] = clean(r["民族"])
                    kb.ent("inheritor", nm + "|" + reg, nm, ["Inheritor"], iprops, note)
                    if reg:
                        kb.fact(iu, "inheritorDeclaredByRegion", region_u(reg), note, sec, " | ".join(f"{k}:{v}" for k, v in r.items())[:200])
                    if bat:
                        kb.fact(iu, "inheritorRecognizedInBatch", batch_u(bat), note, sec, "认定批次: " + bat)
                    if subj:
                        kb.fact(subj, "hasInheritor", iu, note, sec, "姓名: " + nm)
                    stats["inheritor_rows"] += 1
            elif sec == "官网扩展子项" and "官网子项名称" in header and "保护单位" in header:
                for r in rows:
                    sname = clean(r.get("官网子项名称"))
                    if not sname or sname == "官网子项名称":
                        continue
                    reg = norm_region(r.get("申报地区或单位", ""))
                    unit = clean(r.get("保护单位"))
                    bat = norm_batch(r.get("公布批次", ""))
                    subj_is_project = bool(subj and "HeritageProject" in kb.entities[subj]["classes"])
                    if reg and subj:
                        kb.fact(subj, "declaredByRegion" if subj_is_project else "relatedRegion",
                                region_u(reg), note, sec, "申报地区或单位: " + reg)
                    if unit and subj:
                        kb.fact(subj, "protectedByUnit" if subj_is_project else "relatedProtectionUnit",
                                unit_u(unit), note, sec, "保护单位: " + unit)
                    if bat and subj:
                        kb.fact(subj, "declaredInBatch" if subj_is_project else "relatedBatch",
                                batch_u(bat), note, sec, "公布批次: " + bat)
                    for txt, url in MD_LINK_RE.findall(r.get("官网详情页", "")):
                        if subj:
                            kb.entities[subj]["props"].setdefault("officialUrl", url)
                            kb.entities[subj]["evidence_notes"].add(note)
                        kb.fact(note_u, "citesSource", source_u(txt), note, sec, url)
                    stats["subitem_rows"] += 1
            elif sec == "政策法规" and "政策法规" in header:
                for r in rows:
                    v = r.get("政策法规", "")
                    for lk in LINK_RE.findall(v):
                        lu = law_u(norm_category(lk.split("|")[0]))
                        # 当前笔记所属门类 -> 受该政策支持
                        for cu in subj_cats.get(subj, ()):
                            kb.fact(lu, "appliesToCategory", cu, note, sec, v[:120])
                    stats["policy_rows"] += 1
            elif sec == "五官网资料对应" and "机构" in header:
                for r in rows:
                    org = clean(r.get("机构"))
                    if org and org != "机构":
                        kb.fact(note_u, "citesSource", source_u(org), note, sec, org)
                        stats["source_rows"] += 1

    # 补齐 EvidenceNote -> documents（笔记支撑的实体）
    for note_path, ents in kb.note_entity.items():
        nu = uri("note", note_path)
        for eu in ents:
            if eu != nu:
                kb.fact(nu, "documents", eu, "", "derived", "从笔记抽取或引用的实体")

    # 若 HeritageProject 缺少 belongsToCategory，按目录路径补齐（不臆造：仅目录确为门类时）
    for eu, e in kb.entities.items():
        if "HeritageProject" in e["classes"]:
            if not any(k[0] == eu and k[1] == "belongsToCategory" for k in kb.facts):
                for note in e["evidence_notes"]:
                    parts = note.split("/")
                    if len(parts) >= 3 and parts[0] == "01 门类":
                        cu = cat_u(parts[1].split(" ", 1)[1] if " " in parts[1] else parts[1])
                        if cu:
                            kb.fact(eu, "belongsToCategory", cu, note, "folder", "目录归位: " + note)
                            break

    # ---------- 导出 Neo4j JSONL ----------
    node_file = os.path.join(ONTO_DIR, "sem_nodes.jsonl")
    edge_file = os.path.join(ONTO_DIR, "sem_edges.jsonl")
    with open(node_file, "w", encoding="utf-8", newline="\n") as f:
        for u, e in kb.entities.items():
            props = {"uri": u, "name": e["name"], "kind": e["kind"]}
            props.update(e["props"])
            if e["evidence_notes"] and "EvidenceNote" not in e["classes"]:
                props["evidence_notes"] = sorted(e["evidence_notes"])[:50]
            f.write(json.dumps({"uri": u, "labels": sorted(e["classes"]), "props": props},
                               ensure_ascii=False) + "\n")
    with open(edge_file, "w", encoding="utf-8", newline="\n") as f:
        for k, meta in kb.facts.items():
            f.write(json.dumps({
                "src": meta["subj"], "type": PRED[meta["pred"]], "dst": meta["obj"],
                "predicate": "ich:" + meta["pred"],
                "evidence_note": meta["evidence_note"],
                "evidence_section": meta["evidence_section"],
                "evidence_excerpt": meta["evidence_excerpt"],
            }, ensure_ascii=False) + "\n")

    # ---------- 导出 RDF/Turtle ----------
    def qname(s):
        return s.replace(" ", "_").replace("/", "_").replace("|", "_").replace("(", "_").replace(")", "_")

    def lit(s):
        return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'

    ttl = os.path.join(ONTO_DIR, "ich_instances.ttl")
    with open(ttl, "w", encoding="utf-8", newline="\n") as f:
        f.write('@prefix ich: <https://ich-kb.local/ontology#> .\n')
        f.write('@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .\n')
        f.write('@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n')
        f.write('@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n\n')
        for u, e in kb.entities.items():
            if e["classes"]:
                f.write(f'<{u}> a ' + ', '.join('ich:' + c for c in sorted(e["classes"])) + ' ;\n')
            else:
                f.write(f'<{u}> ')
            lines = ['    ich:name ' + lit(e["name"])]
            for k, v in e["props"].items():
                if k in ("name", "uri", "kind"):
                    continue
                if isinstance(v, list):
                    for x in v:
                        lines.append(f'    ich:{k} {lit(x)}')
                elif v:
                    lines.append(f'    ich:{k} {lit(v)}')
            f.write(" ;\n".join(lines) + " .\n")
        f.write("\n")
        for k, meta in kb.facts.items():
            f.write(f'<{meta["subj"]}> ich:{meta["pred"]} <{meta["obj"]}> .\n')

    report = {
        "source_vault": iv.VAULT,
        "entities": len(kb.entities),
        "entities_by_class": dict(collections.Counter(
            c for e in kb.entities.values() for c in e["classes"]).most_common()),
        "facts": len(kb.facts),
        "facts_by_predicate": dict(collections.Counter(
            PRED[m["pred"]] for m in kb.facts.values()).most_common()),
        "stats": dict(stats),
        "ttl_bytes": os.path.getsize(ttl),
        "elapsed_sec": round(time.time() - t0, 1),
    }
    with open(os.path.join(ONTO_DIR, "extract_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
