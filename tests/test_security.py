"""块 7 鉴权单测：只测 token 的签发/校验，不碰数据库、不起服务"""
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.core.config import settings
from app.core.errors import Unauthorized
from app.core.security import (
    ALGORITHM,
    CurrentUser,
    create_access_token,
    decode_token,
    get_current_user,
)


def test_token_roundtrip_carries_dept():
    user = CurrentUser(username="zhangsan", dept="D001", level=1)
    token, expires_in = create_access_token(user)
    assert expires_in == settings.jwt_expire_minutes * 60
    got = decode_token(token)
    assert got == user


def test_tampered_token_rejected():
    """改一个字符就验签失败 —— 客户端改不出别的部门"""
    user = CurrentUser(username="zhangsan", dept="D001", level=1)
    token, _ = create_access_token(user)
    body, _, sign = token.rpartition(".")
    forged = f"{body}.{sign[:-1]}{'A' if sign[-1] != 'A' else 'B'}"
    with pytest.raises(Unauthorized):
        decode_token(forged)


def test_expired_token_rejected():
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    token = jwt.encode(
        {"sub": "zhangsan", "dept": "D001", "lvl": 1, "iat": past, "exp": past},
        settings.jwt_secret,
        algorithm=ALGORITHM,
    )
    with pytest.raises(Unauthorized):
        decode_token(token)


def test_alg_none_forgery_rejected():
    """经典洞：不指定 algorithms 就可能接受 alg=none 的裸 token"""
    token = jwt.encode({"sub": "hacker", "dept": "D900", "exp": 10 ** 10},
                       key="", algorithm="none")
    with pytest.raises(Unauthorized):
        decode_token(token)


def test_missing_header_is_401():
    with pytest.raises(Unauthorized) as exc:
        get_current_user(None)
    assert exc.value.http_status == 401
    assert exc.value.headers["WWW-Authenticate"] == "Bearer"


def test_bad_scheme_rejected():
    with pytest.raises(Unauthorized):
        get_current_user("Basic abc123")
