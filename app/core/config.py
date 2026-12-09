"""配置加载层：只做一件事 —— 把 config.yaml 读成 Python 对象，并允许环境变量覆盖"""
import os
from pathlib import Path

import yaml
from pydantic import BaseModel

# 项目根目录 = 本文件往上两级（core -> app -> 根）
BASE_DIR = Path(__file__).resolve().parents[2]


class DemoUser(BaseModel):
    """演示账号：块 7 只做最小鉴权闭环，不接用户表、不做密码哈希。

    字段故意留一个 level（可见密级上限）：token 里带一个数字，检索时
    才有"谁能看到内部文件"这条可讲的线；生产换成数据库里的用户记录。
    """
    password: str
    dept: str
    level: int = 1


class AppConfig(BaseModel):
    name: str = "doc-parser"
    version: str = "0.1.0"
    debug: bool = True
    log_dir: str = "logs"
    log_level: str = "INFO"
    max_file_size_mb: int = 50
    allowed_extensions: list[str] = [".pdf", ".docx", ".txt", ".xlsx"]
    max_pdf_pages: int = 200
    database_url: str = (
        "mysql+pymysql://docapp:docapp123@127.0.0.1:3306/docmeta?charset=utf8mb4"
    )
    # 鉴权：密钥与有效期放配置，演示账号写死在配置里并标注"演示用"
    jwt_secret: str = "dev-only-change-me-at-least-32-bytes"
    jwt_expire_minutes: int = 120
    demo_users: dict[str, DemoUser] = {
        "zhangsan": DemoUser(password="demo123", dept="D001", level=1),
        "lisi": DemoUser(password="demo123", dept="D002", level=1),
        "wangwu": DemoUser(password="demo123", dept="D900", level=2),
    }


def _load_yaml(path: Path) -> dict:
    """配置文件不存在也不崩，用默认值跑 —— 这是健壮性，不是偷懒"""
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


settings = AppConfig(**_load_yaml(BASE_DIR / "config" / "config.yaml"))

# 环境变量覆盖：客户现场不方便改文件时，用 APP_LOG_LEVEL=DEBUG 临时调高日志
if os.getenv("APP_LOG_LEVEL"):
    settings.log_level = os.getenv("APP_LOG_LEVEL")
if os.getenv("APP_DEBUG"):
    settings.debug = os.getenv("APP_DEBUG") == "1"
# 容器部署必填：容器里的 127.0.0.1 指容器自己，数据库在别处时必须覆盖。
# 例：APP_DATABASE_URL=mysql+pymysql://user:pass@db:3306/docmeta?charset=utf8mb4
# 必须在 session.py 的 create_engine 之前设置 —— 模块导入顺序保证了这一点。
if os.getenv("APP_DATABASE_URL"):
    settings.database_url = os.getenv("APP_DATABASE_URL")
# 容器/客户现场必须换掉演示密钥：APP_JWT_SECRET=xxx
if os.getenv("APP_JWT_SECRET"):
    settings.jwt_secret = os.getenv("APP_JWT_SECRET")
