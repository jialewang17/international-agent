"""S1-5B core unit tests: the adapted Fact Lock core (18 cases).

These are the reference package's core cases, re-pointed at ``api.fact_lock``.
The final scenario now requires uniqueness by version, including across evaluations. The lock store is in memory. No route, model or network is involved.
"""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256

import pytest

from api.fact_lock import (
    EvaluationIdentity,
    EvidenceRef,
    FactLockError,
    FactLockStore,
    Part1Approval,
    VerifiedFact,
    checked_lock,
)


def ident(v, e, **kw):
    return EvaluationIdentity("task", v, e, sha256(v.encode()).hexdigest(), "pack", 1, "master", **kw)


def approval(i, ids=("c1",), preserved=(), revision=False):
    state = "FULLY_PRESERVED" if revision else "NOT_APPLICABLE"
    return Part1Approval(i, "PASS", "APPLIED", state, state, (), ids, preserved)


def fact(cid):
    return VerifiedFact(cid, "verified statement", (EvidenceRef("e", "source", "excerpt", "span"),))


@pytest.fixture()
def env():
    a = ident("v1", "eval1")
    b = ident("v2", "eval2", parent_version_id="v1", source_evaluation_id="eval1")
    root = checked_lock(a, "v1", approval(a), (fact("c1"),))
    return a, b, root


def _child(b, root, **kw):
    a = approval(b, ("c2",), ("c1",), True)
    return checked_lock(b, "v2", replace(a, **kw), (fact("c2"),), root)


def test_initial(env):
    a, _b, root = env
    assert root.identity == a


def test_first_draft_blocked(env):
    a, _b, _root = env
    with pytest.raises(FactLockError):
        checked_lock(a, "v1", replace(approval(a), status="BLOCKED"), (fact("c1"),))


def test_unapplied(env):
    a, _b, _root = env
    with pytest.raises(FactLockError):
        checked_lock(a, "v1", replace(approval(a), semantic_status="NOT_APPLIED"), (fact("c1"),))


def test_wrong_identity(env):
    a, b, _root = env
    with pytest.raises(FactLockError):
        checked_lock(a, "v1", approval(b), (fact("c1"),))


def test_wrong_digest(env):
    a, _b, _root = env
    with pytest.raises(FactLockError):
        checked_lock(a, "other", approval(a), (fact("c1"),))


def test_missing_excerpt(env):
    a, _b, _root = env
    f = replace(fact("c1"), evidence=(EvidenceRef("e", "s", "", ""),))
    with pytest.raises(FactLockError):
        checked_lock(a, "v1", approval(a), (f,))


def test_missing_fact(env):
    a, _b, _root = env
    with pytest.raises(FactLockError):
        checked_lock(a, "v1", approval(a, ("c1", "c2")), (fact("c1"),))


def test_revision(env):
    _a, b, root = env
    child = _child(b, root)
    assert child.preserved_parent_claim_ids == ("c1",)


def test_revision_without_parent(env):
    _a, b, _root = env
    with pytest.raises(FactLockError):
        checked_lock(b, "v2", approval(b, ("c2",), ("c1",), True), (fact("c2"),))


def test_omission(env):
    _a, b, root = env
    with pytest.raises(FactLockError):
        _child(b, root, preservation_status="PARTIALLY_OMITTED")


def test_missing_check(env):
    _a, b, root = env
    with pytest.raises(FactLockError):
        _child(b, root, preserved_parent_claim_ids=())


def test_wrong_evaluation(env):
    _a, _b, root = env
    b = replace(env[1], source_evaluation_id="other")
    with pytest.raises(FactLockError):
        checked_lock(b, "v2", approval(b, ("c2",), ("c1",), True), (fact("c2"),), root)


def test_evidence_changed(env):
    _a, _b, root = env
    b = replace(env[1], evidence_pack_id="new")
    with pytest.raises(FactLockError):
        checked_lock(b, "v2", approval(b, ("c2",), ("c1",), True), (fact("c2"),), root)


def test_store_undo_preserves_parent(env):
    _a, b, root = env
    store = FactLockStore()
    store.put_tracked(root)
    child = _child(b, root)
    undo = store.put_tracked(child)
    assert store.get(*child.key) == child
    undo()
    assert store.get(*child.key) is None
    assert store.get(*root.key) == root


def test_repeat_exact(env):
    _a, _b, root = env
    store = FactLockStore()
    store.put_tracked(root)
    store.put_tracked(root)()
    assert store.get(*root.key) == root


def test_conflict(env):
    _a, _b, root = env
    store = FactLockStore()
    store.put_tracked(root)
    with pytest.raises(FactLockError):
        store.put_tracked(replace(root, facts=(fact("other"),)))


def test_two_rounds(env):
    _a, _b, root = env
    store = FactLockStore()
    child = _child(env[1], root)
    store.put_tracked(root)
    store.put_tracked(child)
    d = ident("v3", "eval3", parent_version_id="v2", source_evaluation_id="eval2")
    last = checked_lock(d, "v3", approval(d, ("c3",), ("c2",), True), (fact("c3"),), child)
    store.put_tracked(last)
    assert store.get(*last.key) == last


def test_repeat_first_draft_distinct_eval(env):
    """Different evaluation IDs cannot create competing locks on the same version."""
    a, _b, root = env
    store = FactLockStore()
    store.put_tracked(root)
    i = replace(a, evaluation_id="eval-other")
    other = checked_lock(i, "v1", approval(i), (fact("c1"),))
    with pytest.raises(FactLockError):
        store.put_tracked(other)
    assert store.get(*root.key) is root
    assert store.get(*other.key) is None
    assert store.for_version("v1") is root
    assert len(store) == 1
