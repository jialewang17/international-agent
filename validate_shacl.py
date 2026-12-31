# -*- coding: utf-8 -*-
"""使用 pyshacl 对 OWL 本体 + 实例运行 SHACL 校验，输出报告。"""
import os
import sys
import time
from rdflib import Graph
from pyshacl import validate

sys.stdout.reconfigure(encoding="utf-8")
D = r"C:\Users\He\WorkBuddy\2026-12-30-16-20-30\ontology"
t0 = time.time()

data = Graph()
data.parse(os.path.join(D, "ich_ontology.ttl"), format="turtle")
data.parse(os.path.join(D, "ich_instances.ttl"), format="turtle")
shapes = Graph().parse(os.path.join(D, "ich_shacl.ttl"), format="turtle")
print("data triples:", len(data), "shape triples:", len(shapes), flush=True)

conforms, results_graph, results_text = validate(
    data, shacl_graph=shapes, inference="owlrl", abort_on_first=False,
    allow_infos=True, allow_warnings=True, meta_shacl=False, debug=False,
)
report = "CONFORMS: %s\n" % conforms + results_text
with open(os.path.join(D, "shacl_report.txt"), "w", encoding="utf-8") as f:
    f.write(report)
print("elapsed:", round(time.time() - t0, 1), "s")
print(report[:6000])
