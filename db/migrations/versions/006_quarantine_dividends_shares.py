"""Phases 1-2 gabarits : quarantaine, dividendes, actions.

Revision ID: 006
Revises: 005
Create Date: 2026-12-16

Étape 82 : financial_metrics gagne quarantined +
quarantine_reason (identités de contrôle par état : un bilan
qui ne boucle pas est stocké marqué, jamais servi en
déterministe). Deux tables d'événements : dividend_events
(exercice d'origine ≠ année de paiement) et
shares_outstanding (nombre d'actions, dénominateur du BPA).
Additive seulement : les lignes existantes passent en
quarantined=false, le serving ne change pas pour elles.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "006"
down_revision: Union[str, None] = "005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "financial_metrics",
        sa.Column("quarantined", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
    )
    op.add_column(
        "financial_metrics",
        sa.Column("quarantine_reason", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_metrics_quarantined",
        "financial_metrics",
        ["quarantined"],
    )

    op.create_table(
        "dividend_events",
        sa.Column("id", sa.Integer(), primary_key=True,
                  autoincrement=True),
        sa.Column("company_id", sa.Integer(),
                  sa.ForeignKey("companies.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("dps_mad", sa.Numeric(12, 4), nullable=True),
        sa.Column("total_mad", sa.Numeric(20, 2), nullable=True),
        sa.Column("payment_date", sa.Date(), nullable=True),
        sa.Column("detachment_date", sa.Date(), nullable=True),
        sa.Column("source_kind", sa.String(20), nullable=False),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("report_id", sa.Integer(),
                  sa.ForeignKey("reports.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False,
                  server_default="0.5"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("company_id", "fiscal_year", "source_kind",
                            name="uq_dividend_event"),
    )
    op.create_index(
        "ix_dividend_company_year",
        "dividend_events",
        ["company_id", "fiscal_year"],
    )

    op.create_table(
        "shares_outstanding",
        sa.Column("company_id", sa.Integer(),
                  sa.ForeignKey("companies.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("year", sa.Integer(), primary_key=True),
        sa.Column("shares_end", sa.BigInteger(), nullable=True),
        sa.Column("shares_weighted_avg", sa.BigInteger(),
                  nullable=True),
        sa.Column("treasury_shares", sa.BigInteger(), nullable=True),
        sa.Column("nominal_mad", sa.Numeric(12, 4), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("report_id", sa.Integer(),
                  sa.ForeignKey("reports.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False,
                  server_default="0.5"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("shares_outstanding")
    op.drop_index("ix_dividend_company_year",
                  table_name="dividend_events")
    op.drop_table("dividend_events")
    op.drop_index("ix_metrics_quarantined",
                  table_name="financial_metrics")
    op.drop_column("financial_metrics", "quarantine_reason")
    op.drop_column("financial_metrics", "quarantined")
