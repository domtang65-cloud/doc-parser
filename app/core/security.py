"""鉴权层：签 token、验 token、给业务接口一个"当前用户"依赖。

一句话要能讲清的分界：
    dept 从 token 里解出来 → 叫鉴权（调用方改不动，改了就验签失败）
    dept 从请求参数/请求体里读 → 叫过滤（攻击者把 dept=D001 改成 D002 就越权了）

所以块 7 的验收标准不是"能返回数据"，而是"接口签名里已经没有 dept 这个输入了"。
"""
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Header

from app.core.config import settings
from app.core.errors import Unauthorized

ALGORITHM = "HS256"


@dataclass(frozen=True)
class CurrentUser:
    username: str
    dept: str
    level: int


def authenticate(username: str, password: str) -> CurrentUser:
    """校验演示账号。密码用 compare_digest 比，别用 ==（避免时序侧信道）。"""
    record = settings.demo_users.get(username)
    if record is None:
        # 用户不存在也走一次比较，避免"响应快慢不同"暴露账号是否存在
        hmac.compare_digest(password, "x" * len(password))
        raise Unauthorized("用户名或密码错误")
    if not hmac.compare_digest(password, record.password):
        raise Unauthorized("用户名或密码错误")
    return CurrentUser(username=username, dept=record.dept, level=record.level)


def create_access_token(user: CurrentUser) -> tuple[str, int]:
    """返回 (token, 有效期秒数)。claims 里只放服务端需要的东西，别塞手机号之类的隐私。"""
    now = datetime.now(timezone.utc)
    expires_in = settings.jwt_expire_minutes * 60
    payload: dict[str, Any] = {
        "sub": user.username,
        "dept": user.dept,
        "lvl": user.level,
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)
    return token, expires_in


def decode_token(token: str) -> CurrentUser:
    try:
        # 必须显式写 algorithms：不校验算法等于允许 alg=none 伪造（经典洞）
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]}
        )
    except jwt.ExpiredSignatureError:
        raise Unauthorized("token 已过期，请重新登录")
    except jwt.PyJWTError:
        # 签名错、格式错、缺 exp —— 一律同一个对外口径，不告诉攻击者差在哪
        raise Unauthorized("token 无效，请重新登录")

    dept = payload.get("dept")
    if not dept:
        raise Unauthorized("token 缺少部门信息，请重新登录")
    return CurrentUser(username=str(payload["sub"]), dept=str(dept), level=int(payload.get("lvl", 1)))


def get_current_user(authorization: str | None = Header(default=None)) -> CurrentUser:
    """FastAPI 依赖：任何业务接口挂上它，就拿到"服务端认定的用户"。

    不用 HTTPBearer(auto_error=True)：它缺 token 时抛 403，而我们要 401
    （403=认出来了但没权限，401=根本没认证，语义不能混）。
    """
    if not authorization:
        raise Unauthorized("缺少 Authorization 请求头", {"hint": "Authorization: Bearer <token>"})
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise Unauthorized("认证头格式应为 Bearer <token>")
    return decode_token(parts[1])
