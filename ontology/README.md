# 非遗知识图谱（Neo4j / OWL / SHACL）

本目录存放由 Obsidian「非遗事实库」构建的最新版知识图谱资产。图谱用于非遗事实问答、证据溯源与多跳推理；原始笔记正文在 Neo4j 保真层中原样保留，语义层从笔记与双链中抽取实体和主谓宾（SPO）断言，并通过来源证据片段回链。

## 数据源与规模

- Obsidian 知识库：`../obsidian-vault/`，共 6,114 个文件；与本地最新版「非遗事实库」逐文件一致。
- Neo4j 保真层：6,090 个 Note、197 个 Folder、187,508 条关系。
- Neo4j 语义层：24,030 个 SemEntity、145,892 条 SPO 断言、6,090 条 SEMANTIC_ANCHOR。
- Neo4j 总计：30,317 个节点、339,490 条关系、20 种关系类型。
- 证据片段：62,599 / 62,599 为源文件原文子串。
- SHACL 校验：`CONFORMS: True`（含 OWL RL 推理）。

## 文件说明

| 文件 | 内容 |
| --- | --- |
| `ich_ontology.ttl` | OWL 类层次与对象/数据属性，含 domain/range、subClassOf、inverseOf、transitive 等约束 |
| `ich_shacl.ttl` | SHACL 节点约束 |
| `ich_instances.ttl` | 语义层 RDF 实例（约 23 万三元组） |
| `ich_complete.ttl` | ontology + SHACL + instances 的合并 TTL |
| `sem_nodes.jsonl` | 语义实体导出 |
| `sem_edges.jsonl` | SPO 关系与证据片段导出 |
| `extract_report.json` | 抽取统计报告 |
| `query_verification.txt` | 事实问答、证据溯源、多跳推理查询验证结果 |
| `shacl_report.txt` | SHACL 校验结果 |

## 构建与复现

在工作区根目录运行（Python 3.10+，需安装 `neo4j`、`rdflib`、`pyshacl`、`python-dotenv`、`pyyaml`）：

```bash
python import_ich_vault.py all
python build_ich_semantic_layer.py
python validate_shacl.py
python import_semantic_to_neo4j.py
python verify_queries.py
```

Neo4j 连接通过环境变量或本地 `.env` 提供：`NEO4J_URI`、`NEO4J_USERNAME`、`NEO4J_PASSWORD`、`NEO4J_DATABASE`。**凭据不写入本仓库**，`.env` 已在 `.gitignore` 中。

## 在线应用

智能体前端与只读 API 位于仓库根目录，线上分享链接：

https://ich-kg-agent.app.workbuddy.host/?sharecode=4UHRQV3YG6

图谱接口：`GET /api/kg/status?probe=true`、`GET /api/kg/all?limit=1000`、`POST /api/kg/preview`。
