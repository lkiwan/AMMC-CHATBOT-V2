"""Compte sans quota quotidien : users.quota_unlimited.

Revision ID: 007
Revises: 006
Create Date: 2026-12-17

Étape 91 : certains comptes (ex. l'encadrant, créé à la main
en base) peuvent poser des questions sans limite quotidienne,
sans être admin. Additive seulement : les comptes existants
passent en quota_unlimited=false, leur quota de 5 messages
par jour ne change pas.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "007"
down_revision: Union[str, None] = "006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("quota_unlimited", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("users", "quota_unlimited")
