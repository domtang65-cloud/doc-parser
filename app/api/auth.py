"""登录接口：唯一一个不需要 token 的业务接口。

账号是演示用的（写在 config.yaml，标了"演示用"），真实项目这里是
查用户表 + 密码哈希（bcrypt 等）+ 可能的 MFA，接口形状不变。
"""
import logging

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.core.security import authenticate, create_access_token

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=32)
    password: str = Field(..., min_length=1, max_length=64)


@router.post("/login", summary="登录换取 access_token（演示账号见 config.yaml）")
def login(body: LoginRequest):
    user = authenticate(body.username, body.password)
    token, expires_in = create_access_token(user)
    logger.info("登录成功 %s dept=%s", user.username, user.dept)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "dept": user.dept,
        "level": user.level,
    }
