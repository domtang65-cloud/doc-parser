"""演示：字符串拼接 vs 参数化，同一个恶意输入，结果完全不同"""
from sqlalchemy import text
from app.db.session import SessionLocal

BAD_INPUT = "D001' OR '1'='1"


def count_by_concat(db, dept: str) -> int:
    # ❌ 反面教材：把用户输入直接拼进 SQL
    sql = f"SELECT COUNT(*) FROM document_meta WHERE dept_code = '{dept}'"
    return db.execute(text(sql)).scalar_one()


def count_by_param(db, dept: str) -> int:
    # ✅ 参数化：输入永远只是“值”，不会变成 SQL 语法
    sql = text("SELECT COUNT(*) FROM document_meta WHERE dept_code = :dept")
    return db.execute(sql, {"dept": dept}).scalar_one()


if __name__ == "__main__":
    db = SessionLocal()
    try:
        print("正常输入 拼接:", count_by_concat(db, "D001"))
        print("正常输入 参数:", count_by_param(db, "D001"))
        print("恶意输入 拼接:", count_by_concat(db, BAD_INPUT))
        print("恶意输入 参数:", count_by_param(db, BAD_INPUT))
    finally:
        db.close()