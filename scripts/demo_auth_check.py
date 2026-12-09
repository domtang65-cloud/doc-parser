"""块 7 鉴权闭环验收脚本：按用户角色逐个打接口，打印预期 vs 实际。

为什么用 Python 而不在 PowerShell 里手搓？Windows PowerShell 5.1 有两个坑：
  1) 没有 -SkipHttpErrorCheck（那是 PS7 才有），401 直接抛异常；
  2) 字符串 body 按 ANSI 发送、响应按 Latin-1 解码 → 中文变问号/乱码（不是服务端坏）。
httpx 全程 UTF-8，验收结果可以直接截图进文档。

用法：
    # 先起服务（另开一个窗口）
    python -m uvicorn app.main:app --port 8000
    # 再跑验收
    python scripts/demo_auth_check.py
    python scripts/demo_auth_check.py --base http://127.0.0.1:8011
"""
import argparse
import sys

import httpx


def show(tag: str, expect: str, actual: str, ok: bool | None = None) -> None:
    mark = "OK " if ok else ("NG " if ok is False else "·  ")
    print(f"[{mark}] {tag}\n       预期：{expect}\n       实际：{actual}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000/api/v1")
    args = ap.parse_args()

    c = httpx.Client(base_url=args.base, timeout=30.0)
    try:
        c.get("/meta/documents")
    except httpx.ConnectError:
        sys.exit(f"连不上 {args.base}：先另开窗口跑 python -m uvicorn app.main:app --port 8000")

    print(f"验收目标：{args.base}\n")

    # 1) 不带 token
    r = c.get("/meta/documents")
    show("1 不带 token 查文档", "401 UNAUTHORIZED", f"{r.status_code} {r.json().get('code')} {r.json().get('message')}",
         r.status_code == 401)
    print(f"       WWW-Authenticate = {r.headers.get('www-authenticate')}")

    r = c.post("/ask", json={"query": "成都工程款专户多久能付款"})
    show("2 不带 token 提问", "401 UNAUTHORIZED", f"{r.status_code} {r.json().get('code')}", r.status_code == 401)

    # 3) 密码错
    r = c.post("/login", json={"username": "zhangsan", "password": "wrong"})
    show("3 密码错", "401 用户名或密码错误", f"{r.status_code} {r.json().get('message')}", r.status_code == 401)

    # 登录两个部门
    t1 = c.post("/login", json={"username": "zhangsan", "password": "demo123"}).json()
    t2 = c.post("/login", json={"username": "lisi", "password": "demo123"}).json()
    h1 = {"Authorization": f"Bearer {t1['access_token']}"}
    h2 = {"Authorization": f"Bearer {t2['access_token']}"}
    print(f"\n登录：zhangsan → dept={t1['dept']} level={t1['level']} expires_in={t1['expires_in']}s"
          f" | lisi → dept={t2['dept']}\n")

    # 4) 自己部门能查到
    r = c.get("/meta/documents", headers=h1)
    items = r.json()["items"]
    depts = sorted({i["dept_code"] for i in items})
    show("4 D001 token 列文档", "只返回 D001", f"count={r.json()['count']} depts={depts}", depts == ["D001"])

    # 5) 跨部门：同一个编号，两个 token
    r1 = c.get("/meta/documents", headers=h1, params={"doc_no": "A34"})
    r2 = c.get("/meta/documents", headers=h2, params={"doc_no": "A34"})
    show("5 D001 token 查 A34（上海独有）", "0 条", f"count={r1.json()['count']}", r1.json()["count"] == 0)
    fn = r2.json()["items"][0]["filename"] if r2.json()["items"] else "-"
    show("6 D002 token 查 A34", "1 条", f"count={r2.json()['count']} {fn}", r2.json()["count"] == 1)

    # 7) 伪造参数被忽略
    r = c.get("/meta/documents", headers=h1, params={"dept": "D002"})
    items = r.json()["items"]
    depts = sorted({i["dept_code"] for i in items})
    show("7 D001 token 故意带 ?dept=D002", "仍只返回 D001（参数被忽略）",
         f"count={r.json()['count']} depts={depts}", depts == ["D001"])

    # 8/9) 问答：同一句，两个身份
    q = {"query": "上海分行房地产项目资本金监管账户怎么开立？", "top_k": 3}
    a1 = c.post("/ask", headers=h1, json=q).json()
    a2 = c.post("/ask", headers=h2, json=q).json()
    f1 = [x["filename"][:28] for x in a1["citations"]]
    f2 = [x["filename"][:28] for x in a2["citations"]]
    show("8 D001 token 问上海独有主题", "拿不到 A34（引用只能来自成都）",
         f"引用 {len(f1)} 条：{f1}", all("A34" not in x for x in f1))
    show("9 D002 token 问同一句", "命中 A34", f"引用 {len(f2)} 条：{f2}", any("A34" in x for x in f2))

    # 10) token 被篡改
    bad = t1["access_token"][:-3] + "AAA"
    r = c.get("/meta/documents", headers={"Authorization": f"Bearer {bad}"})
    show("10 篡改 token 末尾三位", "401 token 无效", f"{r.status_code} {r.json().get('message')}",
         r.status_code == 401)

    c.close()


if __name__ == "__main__":
    main()
