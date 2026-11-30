from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


def sessions(database_url: str):
    kwargs = {"pool_pre_ping": True, "hide_parameters": True}
    if database_url in {"sqlite://", "sqlite:///:memory:"}:
        kwargs.update(poolclass=StaticPool, connect_args={"check_same_thread": False})
    engine = create_engine(database_url, **kwargs)
    return sessionmaker(bind=engine, expire_on_commit=False)
