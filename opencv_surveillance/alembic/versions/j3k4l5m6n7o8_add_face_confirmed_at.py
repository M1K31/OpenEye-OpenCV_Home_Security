"""Remember which faces a person has confirmed

Confirming a face in the cluster window reported success and stored nothing.

Revision ID: j3k4l5m6n7o8
Revises: i2j3k4l5m6n7
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from backend.database.migration_guards import add_column_if_missing


revision: str = 'j3k4l5m6n7o8'
down_revision: Union[str, Sequence[str], None] = 'i2j3k4l5m6n7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    add_column_if_missing(
        'face_detection_events', sa.Column('confirmed_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('face_detection_events', schema=None) as batch_op:
        batch_op.drop_column('confirmed_at')
