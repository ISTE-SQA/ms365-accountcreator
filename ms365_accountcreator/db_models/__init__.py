"""Database setup and management commands."""

import click
from sqlalchemy import event

from .. import APP, APP_LOGGER, DB

STD_STRING_SIZE = 190  # Fits the existing email column and MySQL index size.

from . import registered_email_address, signup  # noqa: F401

with APP.app_context():
    if DB.engine.dialect.name == "sqlite":
        @event.listens_for(DB.engine, "connect")
        def set_sqlite_pragma(connection, _):
            if APP.config.get("SQLITE_FOREIGN_KEYS", True):
                cursor = connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()


@APP.cli.command("create_db")
def create_db():
    """Create missing tables without changing the existing registrations table."""
    DB.create_all()
    APP_LOGGER.info("Database tables ensured.")
    click.echo("Database tables ensured.")


@APP.cli.command("drop_db")
def drop_db():
    """Drop all application database tables."""
    DB.drop_all()
    click.echo("Database dropped.")
