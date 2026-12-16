"""Add per-location general notes and rich-text description support.

Revision ID: e1b5c3d7f429
Revises: d9a4b2c5e318
Create Date: 2026-12-16

"""
from alembic import op
import sqlalchemy as sa


revision = 'e1b5c3d7f429'
down_revision = 'd9a4b2c5e318'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('location', sa.Column('general_notes', sa.Text(), nullable=True))
    with op.batch_alter_table('location') as batch_op:
        batch_op.alter_column(
            'description',
            existing_type=sa.String(length=1000),
            type_=sa.Text(),
            existing_nullable=True,
        )

    if op.get_bind().dialect.name == 'postgresql':
        op.execute('GRANT UPDATE(general_notes) ON public.location TO dnd_map_app_runtime')


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('REVOKE UPDATE(general_notes) ON public.location FROM dnd_map_app_runtime')

    with op.batch_alter_table('location') as batch_op:
        batch_op.alter_column(
            'description',
            existing_type=sa.Text(),
            type_=sa.String(length=1000),
            existing_nullable=True,
        )
        batch_op.drop_column('general_notes')
