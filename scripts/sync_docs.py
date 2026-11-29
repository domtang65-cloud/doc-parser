"""把 data/inbox 下的文件登记进 document_meta：幂等 + 水位 + 断点续传"""
import hashlib
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.db.session import Base, SessionLocal, engine
from app.models.meta import DocumentMeta, SyncState

INBOX = Path("data/inbox")
DEPT = "D001"          # 学习阶段先固定部门；真实项目按目录/配置映射
BATCH = 200            # 每批提交一次：断了只丢最后一批，不丢全部


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def get_state(db) -> SyncState:
    st = db.get(SyncState, 1)
    if st is None:
        st = SyncState(id=1, last_mtime=0.0, total_files=0)
        db.add(st)
        db.commit()
    return st


def sync_once() -> tuple[int, int, int]:
    Base.metadata.create_all(engine)
    db = SessionLocal()
    inserted = updated = skipped = 0
    try:
        state = get_state(db)
        files = sorted(
            (p for p in INBOX.rglob("*") if p.is_file()),
            key=lambda p: p.stat().st_mtime,   # 必须按 mtime 排序：水位才能单调推进
        )
        todo = [p for p in files if p.stat().st_mtime > state.last_mtime]

        print(f"共 {len(files)} 个文件，水位之后待处理 {len(todo)} 个")

        for idx, path in enumerate(todo, start=1):
            rel = path.relative_to(INBOX).as_posix()
            content_hash = sha256_of(path)

            existing = db.scalar(
                select(DocumentMeta).where(DocumentMeta.doc_key == rel)
            )
            if existing is None:
                db.add(DocumentMeta(
                    doc_key=rel,
                    content_hash=content_hash,
                    filename=path.name,
                    dept_code=DEPT,
                    status="pending",
                    file_size=path.stat().st_size,
                ))
                inserted += 1
            elif existing.content_hash != content_hash:
                existing.content_hash = content_hash
                existing.file_size = path.stat().st_size
                existing.status = "pending"      # 内容变了，需要重新解析
                updated += 1
            else:
                skipped += 1

            if idx % BATCH == 0:
                state.last_mtime = path.stat().st_mtime
                db.commit()
                print(f"  已处理 {idx}/{len(todo)}，提交一次（断点：{state.last_mtime}）")

        # 收尾：水位推进到本次最大 mtime
        if todo:
            state.last_mtime = max(p.stat().st_mtime for p in todo)
        state.last_run_at = datetime.now()
        state.total_files = len(files)
        db.commit()
    except KeyboardInterrupt:
        db.rollback()
        print("\n收到 Ctrl+C：回滚未提交的批次，已提交的批次保留（下次从这里继续）")
        raise
    finally:
        db.close()
    return inserted, updated, skipped


if __name__ == "__main__":
    t0 = time.perf_counter()
    ins, upd, skip = sync_once()
    print(f"完成：新增 {ins}，更新 {upd}，跳过 {skip}，耗时 {time.perf_counter() - t0:.2f}s")