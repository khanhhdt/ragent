from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


def sessions(database_url: str, *, pool_size: int = 20, max_overflow: int = 30):
    kwargs: dict = {"pool_pre_ping": True, "hide_parameters": True}
    if database_url in {"sqlite://", "sqlite:///:memory:"}:
        kwargs.update(poolclass=StaticPool, connect_args={"check_same_thread": False})
    elif not database_url.startswith("sqlite"):
        kwargs.update(pool_size=pool_size, max_overflow=max_overflow)
    engine = create_engine(database_url, **kwargs)
    return sessionmaker(bind=engine, expire_on_commit=False)
