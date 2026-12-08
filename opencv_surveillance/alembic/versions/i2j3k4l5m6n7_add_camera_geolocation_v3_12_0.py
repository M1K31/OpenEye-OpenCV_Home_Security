"""Add camera geolocation fields for God's Eye View export

Revision ID: i2j3k4l5m6n7
Revises: c3d4e5f6a7b8
Create Date: 2026-12-06 00:00:00.000000

Adds optional map-location columns to the cameras table (latitude, longitude,
heading, field of view). These are null for every existing camera and are read
only by the opt-in God's Eye View catalog export; nothing else depends on them.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from backend.database.migration_guards import add_column_if_missing


# revision identifiers, used by Alembic.
revision: str = 'i2j3k4l5m6n7'
down_revision: Union[str, Sequence[str], None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    add_column_if_missing('cameras', sa.Column('latitude', sa.Float(), nullable=True))
    add_column_if_missing('cameras', sa.Column('longitude', sa.Float(), nullable=True))
    add_column_if_missing('cameras', sa.Column('heading_deg', sa.Float(), nullable=True))
    add_column_if_missing('cameras', sa.Column('fov_deg', sa.Float(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('cameras', schema=None) as batch_op:
        batch_op.drop_column('fov_deg')
        batch_op.drop_column('heading_deg')
        batch_op.drop_column('longitude')
        batch_op.drop_column('latitude')
