from typing import AsyncGenerator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from backend.app.core.config import settings


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy models in ORDURA."""
    pass


# Async engine configured for PostgreSQL asyncpg connection
is_testing = settings.ENVIRONMENT == "testing"
engine = create_async_engine(
    settings.async_database_url,
    echo=settings.DEBUG and not is_testing,
    poolclass=NullPool if is_testing else None,
    pool_pre_ping=True,
    **({} if is_testing else {"pool_size": 10, "max_overflow": 20}),
)

# Async session factory
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Dependency provider yielding an asynchronous SQLAlchemy session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def check_db_connection() -> tuple[bool, str]:
    """
    Safely tests database connectivity with a lightweight SELECT 1 query.
    Returns (True, 'ok') on success or (False, error_message) on failure.
    """
    try:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            row = result.scalar()
            if row == 1:
                return True, "connected"
            return False, "unexpected response from database"
    except Exception as exc:
        return False, str(exc)
