"""外部组件的连接：Redis。进程内单例，首次使用时创建。"""

from functools import lru_cache

from redis import Redis

from portal_app.config import get_settings


@lru_cache
def get_redis() -> Redis:
    s = get_settings()
    return Redis(
        host=s.REDIS_HOST,
        port=s.REDIS_PORT,
        password=s.REDIS_PASSWORD or None,
        db=s.REDIS_DB,
        socket_connect_timeout=5,
    )
