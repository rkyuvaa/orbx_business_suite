"""add_sales_payment_accounting

Revision ID: 0023_add_sales_payment_accounting
Revises: 0022_add_uom_master
Create Date: 2026-12-30 22:01:00.000000

"""
from typing import Sequence, Union
from datetime import datetime

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0023_add_sales_payment_accounting'
down_revision: Union[str, None] = '0022_add_uom_master'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add nullable journal_entry_id FK columns (+ indexes)
    for table, fk_name in [
        ('invoices', 'fk_invoices_journal_entry'),
        ('payments', 'fk_payments_journal_entry'),
        ('vendor_payments', 'fk_vendor_payments_journal_entry'),
        ('credit_notes', 'fk_credit_notes_journal_entry'),
        ('debit_notes', 'fk_debit_notes_journal_entry'),
    ]:
        op.add_column(table, sa.Column('journal_entry_id', sa.UUID(), nullable=True))
        op.create_foreign_key(fk_name, table, 'journal_entries', ['journal_entry_id'], ['id'], ondelete='SET NULL')
        op.create_index(op.f(f'ix_{table}_journal_entry_id'), table, ['journal_entry_id'], unique=False)

    conn = op.get_bind()
    now_dt = datetime.utcnow()

    # 2. Seed missing default system ledgers (idempotent)
    ledgers = [
        (
            '12210000-0000-0000-0000-000000000001',
            'SYS-12201',
            'Default Sundry Debtors',
            '12200000-0000-0000-0000-000000000001',
            'Dr',
            'Debtor',
        ),
        (
            '41100000-0000-0000-0000-000000000004',
            'SYS-41001',
            'Sales Account',
            '41000000-0000-0000-0000-000000000004',
            'Cr',
            None,
        ),
        (
            '12310000-0000-0000-0000-000000000001',
            'SYS-12301',
            'Cash in Hand',
            '12300000-0000-0000-0000-000000000001',
            'Dr',
            None,
        ),
        (
            '12320000-0000-0000-0000-000000000001',
            'SYS-12302',
            'Bank Account',
            '12300000-0000-0000-0000-000000000001',
            'Dr',
            None,
        ),
        (
            '23100000-0000-0000-0000-000000000002',
            'SYS-23101',
            'GST Output Tax',
            '22000000-0000-0000-0000-000000000002',
            'Cr',
            None,
        ),
    ]
    for lid, code, name, group_id, bal_type, sundry_type in ledgers:
        conn.execute(
            sa.text(
                "INSERT INTO ledger_accounts (id, code, name, group_id, opening_bal, opening_bal_type, currency, is_closing_stock, sundry_type, partnership_type, is_system, is_active, created_at, updated_at) "
                "VALUES (:id, :code, :name, :group_id, 0.00, :bal_type, 'INR', false, :sundry_type, NULL, true, true, :now_dt, :now_dt) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {
                "id": lid,
                "code": code,
                "name": name,
                "group_id": group_id,
                "bal_type": bal_type,
                "sundry_type": sundry_type,
                "now_dt": now_dt,
            },
        )

    # 3. Seed Credit Note and Debit Note voucher types (idempotent)
    vouchers = [
        ("91000000-0000-0000-0000-000000000007", "Credit Note", "CN", "Automatic"),
        ("91000000-0000-0000-0000-000000000008", "Debit Note", "DN", "Automatic"),
    ]
    for vid, vname, vprefix, vmethod in vouchers:
        conn.execute(
            sa.text(
                "INSERT INTO voucher_types (id, name, prefix, numbering_method, is_system, created_at, updated_at, is_active) "
                "VALUES (:id, :name, :prefix, :method, true, :now_dt, :now_dt, true) "
                "ON CONFLICT (name) DO NOTHING"
            ),
            {"id": vid, "name": vname, "prefix": vprefix, "method": vmethod, "now_dt": now_dt},
        )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "DELETE FROM voucher_types WHERE id IN ('91000000-0000-0000-0000-000000000007', '91000000-0000-0000-0000-000000000008')"
        )
    )
    conn.execute(
        sa.text(
            "DELETE FROM ledger_accounts WHERE id IN ("
            "'12210000-0000-0000-0000-000000000001', "
            "'41100000-0000-0000-0000-000000000004', "
            "'12310000-0000-0000-0000-000000000001', "
            "'12320000-0000-0000-0000-000000000001', "
            "'23100000-0000-0000-0000-000000000002')"
        )
    )

    for table, fk_name in [
        ('debit_notes', 'fk_debit_notes_journal_entry'),
        ('credit_notes', 'fk_credit_notes_journal_entry'),
        ('vendor_payments', 'fk_vendor_payments_journal_entry'),
        ('payments', 'fk_payments_journal_entry'),
        ('invoices', 'fk_invoices_journal_entry'),
    ]:
        op.drop_index(op.f(f'ix_{table}_journal_entry_id'), table_name=table)
        op.drop_constraint(fk_name, table, type_='foreignkey')
        op.drop_column(table, 'journal_entry_id')
