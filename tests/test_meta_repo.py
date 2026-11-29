from datetime import date, datetime, timedelta

from app.models.meta import DocumentMeta
from app.repositories.meta_repo import list_documents


def make(doc_key, dept="D001", days_ago=0):
    return DocumentMeta(
        doc_key=doc_key, content_hash="h" * 64, filename=f"{doc_key}.pdf",
        dept_code=dept, status="parsed",
        updated_at=datetime.now() - timedelta(days=days_ago),
    )


def test_dept_filter(db):
    db.add_all([make("a.pdf", "D001"), make("b.pdf", "D002"), make("c.pdf", "D001")])
    db.commit()
    rows = list_documents(db, "D001")
    assert {r.doc_key for r in rows} == {"a.pdf", "c.pdf"}

def test_empty_dept_returns_empty(db):
    db.add(make("a.pdf", "D001"))
    db.commit()
    assert list_documents(db, "D999") == []


def test_since_filter(db):
    db.add_all([make("old.pdf", days_ago=90), make("new.pdf", days_ago=1)])
    db.commit()
    rows = list_documents(db, "D001", since=date.today() - timedelta(days=7))
    assert [r.doc_key for r in rows] == ["new.pdf"]


def test_limit(db):
    db.add_all([make(f"{i}.pdf", days_ago=i) for i in range(10)])
    db.commit()
    assert len(list_documents(db, "D001", limit=3)) == 3


def test_order_by_updated_desc(db):
    db.add_all([make("old.pdf", days_ago=10), make("new.pdf", days_ago=0)])
    db.commit()
    rows = list_documents(db, "D001")
    assert rows[0].doc_key == "new.pdf"
