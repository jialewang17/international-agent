"""集中管理 ContentVersion 的最小内存版本链。"""
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import uuid4

from api.schemas import ContentVersion


class VersioningError(ValueError):
    pass


def same_version_snapshot(actual: ContentVersion, expected: ContentVersion) -> bool:
    """Compare the stored fields without treating True, 1 and 1.0 as identical."""
    def same(a, b):
        if type(a) is not type(b):
            return False
        if isinstance(a, dict):
            return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
        if isinstance(a, (list, tuple)):
            return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
        return a == b

    return type(actual) is type(expected) and same(vars(actual), vars(expected))


class ContentVersionStore:
    def __init__(self):
        self._versions: Dict[str, ContentVersion] = {}

    def create_initial_version(
        self, task_id: str, content: str, *, evidence_pack_id: Optional[str] = None,
        claim_ids: Optional[List[str]] = None, content_role: str = "legacy",
        language: Optional[str] = None, master_ref: Optional[str] = None,
        plan_revision: Optional[int] = None, genre: Optional[str] = None,
        format: Optional[str] = None, genre_output: Optional[dict] = None,
        evidence_map: Optional[list] = None,
        research_gaps: Optional[List[str]] = None,
        revision_of_evaluation_id: Optional[str] = None,
        revision_metadata: Optional[dict] = None,
    ) -> ContentVersion:
        version = ContentVersion(
            content_version_id=str(uuid4()), task_id=task_id, content=content,
            evidence_pack_id=evidence_pack_id, claim_ids=list(claim_ids or []),
            parent_version_id=None, created_at=datetime.now(timezone.utc),
            content_role=content_role, language=language, master_ref=master_ref,
            plan_revision=plan_revision, genre=genre, format=format,
            genre_output=genre_output, evidence_map=evidence_map,
            research_gaps=list(research_gaps or []),
            revision_of_evaluation_id=revision_of_evaluation_id,
            revision_metadata=revision_metadata,
        )
        self._versions[version.content_version_id] = version
        return version

    def create_revision(
        self, parent_version_id: str, content: str, *, task_id: Optional[str] = None,
        evidence_pack_id: Optional[str] = None, claim_ids: Optional[List[str]] = None,
        content_role: Optional[str] = None, language: Optional[str] = None,
        master_ref: Optional[str] = None, plan_revision: Optional[int] = None,
        genre: Optional[str] = None, format: Optional[str] = None,
        genre_output: Optional[dict] = None, evidence_map: Optional[list] = None,
        research_gaps: Optional[List[str]] = None,
        revision_of_evaluation_id: Optional[str] = None,
        revision_metadata: Optional[dict] = None,
        _created: Optional[Dict[str, ContentVersion]] = None,
    ) -> ContentVersion:
        parent = self.get_version(parent_version_id)
        if task_id is not None and task_id != parent.task_id:
            raise VersioningError("revision task_id does not match parent task_id")
        version = ContentVersion(
            content_version_id=str(uuid4()), task_id=parent.task_id, content=content,
            parent_version_id=parent.content_version_id,
            # None means inherit; P0.4 intentionally has no explicit clear sentinel.
            evidence_pack_id=parent.evidence_pack_id if evidence_pack_id is None else evidence_pack_id,
            claim_ids=list(parent.claim_ids if claim_ids is None else claim_ids),
            created_at=datetime.now(timezone.utc),
            content_role=parent.content_role if content_role is None else content_role,
            language=parent.language if language is None else language,
            master_ref=parent.master_ref if master_ref is None else master_ref,
            plan_revision=parent.plan_revision if plan_revision is None else plan_revision,
            genre=parent.genre if genre is None else genre,
            format=parent.format if format is None else format,
            genre_output=parent.genre_output if genre_output is None else genre_output,
            evidence_map=parent.evidence_map if evidence_map is None else evidence_map,
            research_gaps=parent.research_gaps if research_gaps is None else research_gaps,
            revision_of_evaluation_id=revision_of_evaluation_id,
            revision_metadata=revision_metadata,
        )
        vid = version.content_version_id
        if vid in self._versions:
            raise VersioningError("revision version identity collision")
        # Register at insertion, even if a wrapper raises before returning to the caller.
        if _created is not None:
            _created[vid] = version
        self._versions[vid] = version
        return version

    def rollback_revision(self, revision_id: str, task_id: str) -> None:
        """Find even writes whose caller never got a return value. Hold FORMAL_COMMIT_LOCK."""
        owned = [vid for vid, v in list(self._versions.items())
                 if v.task_id == task_id
                 and (v.revision_metadata or {}).get("revision_id") == revision_id]
        self.rollback_created_versions(owned)

    def referenced_claim_keys(self) -> set[tuple[str, str]]:
        return {(v.evidence_pack_id, cid) for v in list(self._versions.values())
                if v.evidence_pack_id for cid in v.claim_ids}

    def rollback_created_versions(self, content_version_ids: List[str]) -> None:
        """Internal compensation for a failed formal pair write (new IDs only)."""
        for version_id in content_version_ids:
            self._versions.pop(version_id, None)

    def get_version(self, content_version_id: str) -> ContentVersion:
        try:
            return self._versions[content_version_id]
        except KeyError as exc:
            raise VersioningError(f"version not found: {content_version_id}") from exc

    def get_history(self, task_id: str) -> List[ContentVersion]:
        """Return all versions for a task in chronological creation order."""
        return sorted(
            (v for v in self._versions.values() if v.task_id == task_id),
            key=lambda v: v.created_at or datetime.min.replace(tzinfo=timezone.utc),
        )

    def get_lineage(self, content_version_id: str) -> List[ContentVersion]:
        """Return the actual root-to-target parent chain, including branches safely."""
        chain: List[ContentVersion] = []
        current_id: Optional[str] = content_version_id
        seen = set()
        while current_id is not None:
            if current_id in seen:
                raise VersioningError(f"cycle in version lineage: {current_id}")
            seen.add(current_id)
            current = self.get_version(current_id)
            chain.append(current)
            current_id = current.parent_version_id
        chain.reverse()
        return chain
