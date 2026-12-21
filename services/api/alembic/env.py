"""Migration environment. Uses the application's own settings and models."""

from sqlalchemy import create_engine

from alembic import context
from app.config import get_settings
from app.db.models import Base

# Tables created by LangGraph's checkpointer are managed by LangGraph.
IGNORED = {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}


def include_object(obj, name, type_, reflected, compare_to):
    return not (type_ == "table" and name in IGNORED) and not (
        type_ == "index" and getattr(obj, "table", None) is not None and obj.table.name in IGNORED
    )


def run() -> None:
    url = context.get_x_argument(as_dictionary=True).get("url") or get_settings().sqlalchemy_url
    if context.is_offline_mode():
        context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, include_object=include_object)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
