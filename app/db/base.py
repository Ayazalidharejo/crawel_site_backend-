
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """
    Common base class for all Get Idea database models.

    Every SQLAlchemy model will inherit from this class.
    Alembic uses Base.metadata to detect database tables
    and generate migration files.
    """
    pass
