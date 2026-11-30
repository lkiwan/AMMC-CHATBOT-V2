"""Le réglage d'Alembic — le pont entre models.py et PostgreSQL.

Une migration = un fichier numéroté qui décrit un changement de
structure (créer des tables, ajouter une colonne). Alembic les
applique dans l'ordre et note où il en est, dans la base même.

Ce fichier dit à Alembic : l'adresse de la base vient de
config.py (DATABASE_URL, donc du .env — jamais écrite ici), et
la structure cible est celle de db/models.py (Base.metadata).
Les migrations vivent dans db/migrations/versions/ :
001 le schéma initial, 002 les comptes, 003 la colonne
password_cipher."""
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# Load app config to get DATABASE_URL
import sys
from pathlib import Path
# Ce fichier vit dans db/migrations/ : la racine du projet est
# deux dossiers plus haut (migrations -> db -> racine)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from config import DATABASE_URL
from db.models import Base

config = context.config
config.set_main_option("sqlalchemy.url", DATABASE_URL)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
