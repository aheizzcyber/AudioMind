"""跨 MySQL/Milvus 的补偿式导入批次记录，不宣称分布式事务。"""
from __future__ import annotations
from dataclasses import dataclass, field
from uuid import uuid4

@dataclass
class ImportRun:
    import_run_id: str = field(default_factory=lambda: str(uuid4()))
    status: str = "planned"
    document_ids: list[str] = field(default_factory=list)
    version_ids: list[str] = field(default_factory=list)
    parent_chunk_ids: list[str] = field(default_factory=list)
    child_chunk_ids: list[str] = field(default_factory=list)
    transitions = {
        "planned": {"mysql_staged", "compensating"},
        "mysql_staged": {"vectors_generated", "compensating"},
        "vectors_generated": {"milvus_written", "compensating"},
        "milvus_written": {"verified", "compensating"},
        "verified": {"candidate_active", "compensating"},
        "candidate_active": set(), "compensating": {"rolled_back", "rollback_failed"},
        "rolled_back": set(), "rollback_failed": set(),
    }
    def transition(self, target: str):
        if target not in self.transitions.get(self.status, set()):
            raise ValueError(f"非法批次状态转换: {self.status}->{target}")
        self.status = target
    def complete(self): self.transition("candidate_active")
    def fail(self): self.transition("compensating")
    def cleanup_plan(self) -> dict: return {"import_run_id": self.import_run_id, "parent_chunk_ids": list(self.parent_chunk_ids), "child_chunk_ids": list(self.child_chunk_ids), "version_ids": list(self.version_ids)}

def estimate_storage(documents: int, parents: int, children: int, text_bytes: int, metadata_bytes_per_child: int = 512) -> dict:
    dense = children * 1024 * 4
    sparse_estimate = children * 2048
    metadata = children * metadata_bytes_per_child
    return {"documents":documents,"parents":parents,"children":children,"dense_bytes":dense,"sparse_bytes_estimate":sparse_estimate,"metadata_bytes":metadata,"total_bytes_estimate":dense+sparse_estimate+metadata}
