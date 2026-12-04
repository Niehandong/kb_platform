"""认证模块：账号、分组、登录、密钥、资源授权、账号能力。总是启用。"""

from app.auth import api_accounts, api_auth, api_groups, api_open
from app.registry import Module

MODULE = Module(
    name="auth",
    title="认证",
    routers=[
        (api_auth.router, "/api/v1"),
        (api_accounts.router, "/api/v1"),
        (api_groups.router, "/api/v1"),
        (api_open.router, "/open/v1"),
    ],
)
