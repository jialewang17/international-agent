"""Story workflow gate IDs. Historical exports and the legacy composer keep their own schema."""
from types import MappingProxyType

GATE_SCHEMA_VERSION = 2
GATE_IDS = MappingProxyType({
    "evidence_sufficiency": "A",
    "joint_confirmation": "B",
    "final_approval": "C",
})
EVIDENCE_GATE = GATE_IDS["evidence_sufficiency"]
JOINT_GATE = GATE_IDS["joint_confirmation"]
APPROVAL_GATE = GATE_IDS["final_approval"]
