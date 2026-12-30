"""add_uom_master

Revision ID: 0022_add_uom_master
Revises: 0021_add_is_active_to_notes
Create Date: 2026-12-30 22:00:00.000000

"""
from typing import Sequence, Union
from datetime import datetime

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0022_add_uom_master'
down_revision: Union[str, None] = '0021_add_is_active_to_notes'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'units_of_measure',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('description', sa.String(length=255), nullable=True),
        sa.Column('is_system', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_units_of_measure_code'), 'units_of_measure', ['code'], unique=True)
    op.create_index(op.f('ix_units_of_measure_is_active'), 'units_of_measure', ['is_active'], unique=False)

    # Seed only the 4 existing UoMs; users can create additional UoMs as needed
    conn = op.get_bind()
    now_dt = datetime.utcnow()
    seed_uoms = [
        {
            "id": "81000000-0000-0000-0000-000000000001",
            "code": "PCS",
            "name": "Pieces",
            "description": "Individual pieces / units",
        },
        {
            "id": "81000000-0000-0000-0000-000000000002",
            "code": "KG",
            "name": "Kilograms",
            "description": "Weight in kilograms",
        },
        {
            "id": "81000000-0000-0000-0000-000000000003",
            "code": "LTR",
            "name": "Liters",
            "description": "Volume in liters",
        },
        {
            "id": "81000000-0000-0000-0000-000000000004",
            "code": "BOX",
            "name": "Boxes",
            "description": "Packaged boxes",
        },
    ]
    for u in seed_uoms:
        conn.execute(
            sa.text(
                "INSERT INTO units_of_measure (id, code, name, description, is_system, is_active, created_at, updated_at) "
                "VALUES (:id, :code, :name, :description, true, true, :created_at, :updated_at) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {**u, "created_at": now_dt, "updated_at": now_dt},
        )


def downgrade() -> None:
    op.drop_index(op.f('ix_units_of_measure_is_active'), table_name='units_of_measure')
    op.drop_index(op.f('ix_units_of_measure_code'), table_name='units_of_measure')
    op.drop_table('units_of_measure')
