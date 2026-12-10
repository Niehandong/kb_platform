"""认证服务的启动入口。

    python main.py                                  直接启动
    uvicorn main:app --host 127.0.0.1 --port 端口    由 uvicorn 启动（manage.sh、容器用这种方式）

应用本身在 auth_app/application.py 里组装。
"""

from auth_app.application import app

__all__ = ["app"]

if __name__ == "__main__":
    import uvicorn

    from auth_app.config import get_settings

    settings = get_settings()
    uvicorn.run(app, host=settings.API_HOST, port=settings.AUTH_PORT)
