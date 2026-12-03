"""Add PDF marker positions and map configuration state.

Revision ID: 78f8c3d94b21
Revises: 260fd32d8e03
Create Date: 2026-12-03

"""
from alembic import op
import sqlalchemy as sa


revision = '78f8c3d94b21'
down_revision = '260fd32d8e03'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('map') as batch_op:
        batch_op.drop_column('marker_pattern')
    op.add_column(
        'map',
        sa.Column('markers_configured', sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column('location', sa.Column('x', sa.Float(), nullable=True))
    op.add_column('location', sa.Column('y', sa.Float(), nullable=True))


def downgrade():
    op.drop_column('location', 'y')
    op.drop_column('location', 'x')
    op.drop_column('map', 'markers_configured')
    with op.batch_alter_table('map') as batch_op:
        batch_op.add_column(
            sa.Column('marker_pattern', sa.String(length=100), nullable=False, server_default='^V\\d+$'),
        )