"""Add user token_version for server-side JWT revocation.

Revision ID: 8c4e1b29f0a1
Revises: 7b3d9a41e6c2
Create Date: 2026-12-16

"""
from alembic import op
import sqlalchemy as sa


revision = '8c4e1b29f0a1'
down_revision = '7b3d9a41e6c2'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'user',
        sa.Column('token_version', sa.Integer(), server_default='1', nullable=False),
    )

    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute("""
        CREATE POLICY user_update_self ON public."user" FOR UPDATE
        USING (id = public.app_current_user_id())
        WITH CHECK (id = public.app_current_user_id())
    """)


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('DROP POLICY IF EXISTS user_update_self ON public."user"')

    op.drop_column('user', 'token_version')
