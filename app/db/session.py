
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings


# Stop startup if the database connection string is missing.
if not settings.DATABASE_URL:
    raise ValueError(
        "DATABASE_URL is missing. Please configure it in your .env file."
    )


# Create the SQLAlchemy engine.
# pool_pre_ping checks connections before reusing them.
engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    echo=settings.DEBUG,
)


# Create a reusable database session factory.
# Each request can get its own session.
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


def get_db():
    """
    Provide a database session to API endpoints.

    The session is always closed after the request,
    even if an error occurs.
    """
    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()
