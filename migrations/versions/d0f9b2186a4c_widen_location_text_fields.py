"""Widen location name and notes to preserve SQLite text values.

Revision ID: d0f9b2186a4c
Revises: 78f8c3d94b21
Create Date: 2026-12-03

"""
from alembic import op
import sqlalchemy as sa


revision = 'd0f9b2186a4c'
down_revision = '78f8c3d94b21'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('location') as batch_op:
        batch_op.alter_column(
            'name',
            existing_type=sa.String(length=100),
            type_=sa.Text(),
            existing_nullable=False,
        )
        batch_op.alter_column(
            'notes',
            existing_type=sa.String(length=1000),
            type_=sa.Text(),
            existing_nullable=True,
        )


def downgrade():
    with op.batch_alter_table('location') as batch_op:
        batch_op.alter_column(
            'notes',
            existing_type=sa.Text(),
            type_=sa.String(length=1000),
            existing_nullable=True,
        )
        batch_op.alter_column(
            'name',
            existing_type=sa.Text(),
            type_=sa.String(length=100),
            existing_nullable=False,
        )