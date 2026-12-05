from collections.abc import Callable

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings


def resolve_database_url(settings: Settings) -> str:
    url = make_url(settings.database_url)
    if url.get_backend_name() == "postgresql" and url.password is None and settings.postgres_password is not None:
        url = url.set(password=settings.postgres_password.get_secret_value())
        return url.render_as_string(hide_password=False)
    return settings.database_url


def create_session_factory(database_url: str, settings: Settings | None = None) -> Callable[[], Session]:
    options = {}
    if settings is not None and database_url.startswith("postgresql"):
        options = dict(pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow,
                       pool_timeout=settings.db_pool_timeout)
        if settings.metrics_enabled:
            from app.infrastructure.observability import BookingMeasuredPool
            options["poolclass"] = BookingMeasuredPool
    engine = create_engine(database_url, pool_pre_ping=True, hide_parameters=True, **options)
    if settings is not None and settings.metrics_enabled:
        from app.infrastructure.observability import instrument_engine
        instrument_engine(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def build_session_factory(settings: Settings | None = None) -> Callable[[], Session]:
    configured_settings = settings or get_settings()
    return create_session_factory(resolve_database_url(configured_settings), configured_settings)


SessionLocal = build_session_factory()
