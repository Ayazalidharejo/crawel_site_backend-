
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

from app.core.config import settings
from app.db.base import Base

# Import all models so Alembic can detect their database tables.
import app.models
# Load the Alembic configuration.
config = context.config

# Configure logging from alembic.ini when available.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Load the database URL from the project's .env configuration.
# Escaping percent signs prevents ConfigParser interpolation errors.
config.set_main_option(
    "sqlalchemy.url",
    settings.DATABASE_URL.replace("%", "%%"),
)

# Provide SQLAlchemy metadata for automatic migration detection.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """
    Run migrations without creating a live database connection.
    """
    url = config.get_main_option("sqlalchemy.url")

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """
    Run migrations using a live PostgreSQL connection.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()

    connectable.dispose()


# Select the migration mode based on Alembic configuration.
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
