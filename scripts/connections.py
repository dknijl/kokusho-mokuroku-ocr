"""PostgreSQL database names or connection strings for catalog matching."""
import os


def catalog_db():
    return os.getenv("DATABASE_URL") or os.getenv("PGDATABASE") or "kokusho"


def work_db():
    return os.getenv("WORK_DATABASE_URL") or "kokusho_work"
