"""Add revoked_token table for per-session JWT revocation.

Revision ID: 9d5f2c3a1b04
Revises: 8c4e1b29f0a1
Create Date: 2026-12-16

"""
from alembic import op
import sqlalchemy as sa


revision = '9d5f2c3a1b04'
down_revision = '8c4e1b29f0a1'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'revoked_token',
        sa.Column('jti', sa.String(length=64), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['user.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('jti'),
    )
    op.create_index('ix_revoked_token_user_id', 'revoked_token', ['user_id'])

    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute('GRANT SELECT, INSERT, DELETE ON public.revoked_token TO dnd_map_app_runtime')
    op.execute('ALTER TABLE public.revoked_token ENABLE ROW LEVEL SECURITY')
    op.execute("""
        CREATE POLICY revoked_token_select_self ON public.revoked_token FOR SELECT
        USING (user_id = public.app_current_user_id())
    """)
    op.execute("""
        CREATE POLICY revoked_token_insert_self ON public.revoked_token FOR INSERT
        WITH CHECK (user_id = public.app_current_user_id())
    """)
    op.execute("""
        CREATE POLICY revoked_token_delete_self ON public.revoked_token FOR DELETE
        USING (user_id = public.app_current_user_id())
    """)
    op.execute("""
        CREATE POLICY revoked_token_delete_expired ON public.revoked_token FOR DELETE
        USING (expires_at <= now())
    """)


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('DROP POLICY IF EXISTS revoked_token_delete_expired ON public.revoked_token')
        op.execute('DROP POLICY IF EXISTS revoked_token_delete_self ON public.revoked_token')
        op.execute('DROP POLICY IF EXISTS revoked_token_insert_self ON public.revoked_token')
        op.execute('DROP POLICY IF EXISTS revoked_token_select_self ON public.revoked_token')
        op.execute('REVOKE ALL ON public.revoked_token FROM dnd_map_app_runtime')

    op.drop_index('ix_revoked_token_user_id', table_name='revoked_token')
    op.drop_table('revoked_token')
