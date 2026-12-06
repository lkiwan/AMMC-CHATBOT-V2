"""Conversations: chat_history.conversation_id + thread.

Revision ID: 004
Revises: 003
Create Date: 2026-12-06

Étape Conversations : l'historique devient de vraies
conversations. Chaque ligne porte l'identifiant de sa
conversation (généré par le client) et le fil complet des
échanges ; un nouvel échange MET À JOUR la ligne au lieu
d'en empiler une nouvelle. Les anciennes lignes gardent
les deux champs vides : chacune reste une conversation
d'un seul échange, rien n'est perdu.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "chat_history",
        sa.Column("conversation_id", sa.String(64), nullable=True),
    )
    op.add_column(
        "chat_history",
        sa.Column("thread", sa.JSON(), nullable=True),
    )
    op.create_index(
        "ix_chat_history_conversation",
        "chat_history",
        ["user_id", "conversation_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_chat_history_conversation", table_name="chat_history")
    op.drop_column("chat_history", "thread")
    op.drop_column("chat_history", "conversation_id")
