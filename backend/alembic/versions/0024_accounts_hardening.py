"""accounts_hardening

Revision ID: 0024_accounts_hardening
Revises: 0023_add_sales_payment_accounting
Create Date: 2026-12-30 22:05:00.000000

"""
from typing import Sequence, Union
from datetime import datetime

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0024_accounts_hardening'
down_revision: Union[str, None] = '0023_add_sales_payment_accounting'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add branch_id to journal_entries
    op.add_column('journal_entries', sa.Column('branch_id', sa.UUID(), nullable=True))
    op.create_foreign_key(
        'fk_journal_entries_branch',
        'journal_entries',
        'branches',
        ['branch_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_index(op.f('ix_journal_entries_branch_id'), 'journal_entries', ['branch_id'], unique=False)

    # 2. Add books_locked_until to companies
    op.add_column('companies', sa.Column('books_locked_until', sa.Date(), nullable=True))

    conn = op.get_bind()
    now_dt = datetime.utcnow()

    # 3. Seed TDS Payable + granular CGST/SGST/IGST Input & Output ledgers
    ledgers = [
        ('22310000-0000-0000-0000-000000000002', 'SYS-22301', 'TDS Payable', '22300000-0000-0000-0000-000000000002', 'Cr'),
        ('12410000-0000-0000-0000-000000000002', 'SYS-12402', 'CGST Input Tax', '12000000-0000-0000-0000-000000000001', 'Dr'),
        ('12410000-0000-0000-0000-000000000003', 'SYS-12403', 'SGST Input Tax', '12000000-0000-0000-0000-000000000001', 'Dr'),
        ('12410000-0000-0000-0000-000000000004', 'SYS-12404', 'IGST Input Tax', '12000000-0000-0000-0000-000000000001', 'Dr'),
        ('23100000-0000-0000-0000-000000000003', 'SYS-23102', 'CGST Output Tax', '22000000-0000-0000-0000-000000000002', 'Cr'),
        ('23100000-0000-0000-0000-000000000004', 'SYS-23103', 'SGST Output Tax', '22000000-0000-0000-0000-000000000002', 'Cr'),
        ('23100000-0000-0000-0000-000000000005', 'SYS-23104', 'IGST Output Tax', '22000000-0000-0000-0000-000000000002', 'Cr'),
    ]
    for lid, code, name, group_id, bal_type in ledgers:
        conn.execute(
            sa.text(
                "INSERT INTO ledger_accounts (id, code, name, group_id, opening_bal, opening_bal_type, currency, is_closing_stock, sundry_type, partnership_type, is_system, is_active, created_at, updated_at) "
                "VALUES (:id, :code, :name, :group_id, 0.00, :bal_type, 'INR', false, NULL, NULL, true, true, :now_dt, :now_dt) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"id": lid, "code": code, "name": name, "group_id": group_id, "bal_type": bal_type, "now_dt": now_dt},
        )

    # 4. Best-effort backfill of journal_entries.branch_id from linked documents
    conn.execute(sa.text("""
        UPDATE journal_entries je
        SET branch_id = pe.branch_id
        FROM purchase_entries pe
        WHERE je.branch_id IS NULL AND pe.journal_entry_id = je.id
    """))
    conn.execute(sa.text("""
        UPDATE journal_entries je
        SET branch_id = inv.branch_id
        FROM invoices inv
        WHERE je.branch_id IS NULL AND inv.journal_entry_id = je.id
    """))
    conn.execute(sa.text("""
        UPDATE journal_entries je
        SET branch_id = cn.branch_id
        FROM credit_notes cn
        WHERE je.branch_id IS NULL AND cn.journal_entry_id = je.id
    """))
    conn.execute(sa.text("""
        UPDATE journal_entries je
        SET branch_id = dn.branch_id
        FROM debit_notes dn
        WHERE je.branch_id IS NULL AND dn.journal_entry_id = je.id
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "DELETE FROM ledger_accounts WHERE id IN ("
            "'22310000-0000-0000-0000-000000000002', "
            "'12410000-0000-0000-0000-000000000002', "
            "'12410000-0000-0000-0000-000000000003', "
            "'12410000-0000-0000-0000-000000000004', "
            "'23100000-0000-0000-0000-000000000003', "
            "'23100000-0000-0000-0000-000000000004', "
            "'23100000-0000-0000-0000-000000000005')"
        )
    )
    op.drop_column('companies', 'books_locked_until')
    op.drop_index(op.f('ix_journal_entries_branch_id'), table_name='journal_entries')
    op.drop_constraint('fk_journal_entries_branch', 'journal_entries', type_='foreignkey')
    op.drop_column('journal_entries', 'branch_id')
