"""positions: name, accrued income, current value

Revision ID: b7d1f3a9c2e4
Revises: 114467b146ff
Create Date: 2026-12-06 15:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7d1f3a9c2e4'
down_revision: Union[str, None] = '114467b146ff'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('positions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('name', sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column('accrued_income', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('current_value', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('positions', schema=None) as batch_op:
        batch_op.drop_column('current_value')
        batch_op.drop_column('accrued_income')
        batch_op.drop_column('name')
