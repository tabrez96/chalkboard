"""owner account and email invites

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "teachers",
        sa.Column("is_owner", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.execute(
        "UPDATE teachers SET is_owner = true WHERE id = (SELECT min(id) FROM teachers)"
    )
    op.create_index(
        "uq_teachers_owner",
        "teachers",
        ["is_owner"],
        unique=True,
        postgresql_where=sa.text("is_owner"),
    )
    op.create_table(
        "invites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("invited_by_id", sa.Integer(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_invites"),
        sa.ForeignKeyConstraint(
            ["invited_by_id"],
            ["teachers.id"],
            name="fk_invites_invited_by_id_teachers",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("token_hash", name="uq_invites_token_hash"),
    )
    op.create_index(
        "uq_invites_open_email",
        "invites",
        ["email"],
        unique=True,
        postgresql_where=sa.text("accepted_at IS NULL AND cancelled_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("invites")
    op.drop_index("uq_teachers_owner", table_name="teachers")
    op.drop_column("teachers", "is_owner")
