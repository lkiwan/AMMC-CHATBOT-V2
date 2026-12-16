"""Phase 0 gabarits : provenance scope/cadre/valeur MAD.

Revision ID: 005
Revises: 004
Create Date: 2026-12-16

Étape 81 : financial_metrics gagne les colonnes de
provenance que les gabarits par catégorie exigent —
scope (consolide/social/inconnu), framework, value_mad
(convertie une fois à l'écriture), unit_source,
is_restated, parent_field, segment. Additive seulement :
les lignes existantes passent en scope='inconnu' et le
serving les traite comme avant ; la première
ré-extraction gabarits les remplacera (procédure établie :
on régénère la donnée, on ne la migre pas).

L'unicité devient (report, champ, année, scope, segment) :
un même champ consolidé ET social dans le même rapport ne
collisionne plus. segment NULL = total société, d'où
l'index unique sur coalesce(segment, '').

Plus les miroirs field_registry et company_aliases (le
code reste la source : extraction/registry.py et
api/company_aliases.py).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "005"
down_revision: Union[str, None] = "004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "financial_metrics",
        sa.Column("scope", sa.String(12), nullable=False,
                  server_default="inconnu"),
    )
    op.add_column(
        "financial_metrics",
        sa.Column("framework", sa.String(20), nullable=True),
    )
    op.add_column(
        "financial_metrics",
        sa.Column("value_mad", sa.Numeric(24, 4), nullable=True),
    )
    op.add_column(
        "financial_metrics",
        sa.Column("unit_source", sa.String(12), nullable=True),
    )
    op.add_column(
        "financial_metrics",
        sa.Column("is_restated", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
    )
    op.add_column(
        "financial_metrics",
        sa.Column("parent_field", sa.String(80), nullable=True),
    )
    op.add_column(
        "financial_metrics",
        sa.Column("segment", sa.String(120), nullable=True),
    )

    # Backfill value_mad pour les lignes héritées dont
    # l'unité est monétaire connue — mêmes facteurs que
    # extraction.vocabulary.UNIT_TO_MAD. Unité absente ou
    # non monétaire : NULL, jamais deviné.
    op.execute(
        """
        UPDATE financial_metrics SET value_mad = value * CASE upper(unit)
            WHEN 'MAD' THEN 1
            WHEN 'KMAD' THEN 1000
            WHEN 'MMAD' THEN 1000000
            WHEN 'BMMAD' THEN 1000000000
        END
        WHERE value IS NOT NULL
          AND upper(coalesce(unit, '')) IN ('MAD','KMAD','MMAD','BMMAD')
        """
    )

    # Déduplication avant la nouvelle unicité : l'ancienne
    # clé portait statement_type, la nouvelle non — un même
    # (rapport, champ, année) peut exister en deux
    # statement_type. On garde la ligne la plus confiante
    # (à égalité, la plus récente), comme l'arbitrage du
    # serving.
    op.execute(
        """
        DELETE FROM financial_metrics a
        USING financial_metrics b
        WHERE a.report_id = b.report_id
          AND a.normalized_metric_name = b.normalized_metric_name
          AND a.year = b.year
          AND a.scope = b.scope
          AND coalesce(a.segment, '') = coalesce(b.segment, '')
          AND (a.confidence < b.confidence
               OR (a.confidence = b.confidence AND a.id < b.id))
        """
    )
    op.drop_constraint(
        "uq_metric_report_name_year", "financial_metrics", type_="unique"
    )
    op.create_index(
        "uq_metric_v2",
        "financial_metrics",
        ["report_id", "normalized_metric_name", "year", "scope",
         sa.text("coalesce(segment, '')")],
        unique=True,
    )
    op.create_index(
        "ix_metrics_serve",
        "financial_metrics",
        ["company_id", "normalized_metric_name", "year", "scope"],
    )

    op.create_table(
        "field_registry",
        sa.Column("name", sa.String(80), primary_key=True),
        sa.Column("label_fr", sa.String(200), nullable=False),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("statement", sa.String(50), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False,
                  server_default="detail"),
        sa.Column("frameworks", sa.JSON(), nullable=True),
        sa.Column("aliases_question", sa.JSON(), nullable=True),
        sa.Column("structurally_positive", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.Column("unit_family", sa.String(20), nullable=False,
                  server_default="monnaie"),
        sa.Column("source", sa.String(20), nullable=False,
                  server_default="etat"),
        sa.Column("version", sa.Integer(), nullable=False,
                  server_default="1"),
    )
    op.create_table(
        "company_aliases",
        sa.Column("alias_folded", sa.String(160), primary_key=True),
        sa.Column("company_id", sa.Integer(),
                  sa.ForeignKey("companies.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("note_fr", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("company_aliases")
    op.drop_table("field_registry")
    op.drop_index("ix_metrics_serve", table_name="financial_metrics")
    op.drop_index("uq_metric_v2", table_name="financial_metrics")
    op.create_unique_constraint(
        "uq_metric_report_name_year",
        "financial_metrics",
        ["report_id", "normalized_metric_name", "year", "statement_type"],
    )
    for col in ("segment", "parent_field", "is_restated", "unit_source",
                "value_mad", "framework", "scope"):
        op.drop_column("financial_metrics", col)
