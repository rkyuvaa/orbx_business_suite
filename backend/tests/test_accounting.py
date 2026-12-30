"""
Unit tests for ORBX Business Suite core accounting invariants.
Run with: cd backend; pytest tests/test_accounting.py -v
"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.core.account_constants import (
    SYSTEM_LEDGER_IDS,
    DEFAULT_CASH_LEDGER_ID,
    DEFAULT_BANK_LEDGER_ID,
    DEFAULT_TDS_PAYABLE_LEDGER_ID,
    DEFAULT_CGST_INPUT_LEDGER_ID,
    DEFAULT_SGST_INPUT_LEDGER_ID,
    DEFAULT_IGST_INPUT_LEDGER_ID,
    DEFAULT_CGST_OUTPUT_LEDGER_ID,
    DEFAULT_SGST_OUTPUT_LEDGER_ID,
    DEFAULT_IGST_OUTPUT_LEDGER_ID,
)
from app.schemas.accounts import JournalEntryCreate, JournalEntryLine
from app.services.tx_services import TxServices


def test_system_ledger_ids_include_all_defaults():
    expected = {
        DEFAULT_CASH_LEDGER_ID,
        DEFAULT_BANK_LEDGER_ID,
        DEFAULT_TDS_PAYABLE_LEDGER_ID,
        DEFAULT_CGST_INPUT_LEDGER_ID,
        DEFAULT_SGST_INPUT_LEDGER_ID,
        DEFAULT_IGST_INPUT_LEDGER_ID,
        DEFAULT_CGST_OUTPUT_LEDGER_ID,
        DEFAULT_SGST_OUTPUT_LEDGER_ID,
        DEFAULT_IGST_OUTPUT_LEDGER_ID,
    }
    assert expected.issubset(SYSTEM_LEDGER_IDS)
    assert len(SYSTEM_LEDGER_IDS) == 15


def test_resolve_payment_mode_ledger():
    assert TxServices._resolve_payment_mode_ledger("cash") == DEFAULT_CASH_LEDGER_ID
    assert TxServices._resolve_payment_mode_ledger("  CASH ") == DEFAULT_CASH_LEDGER_ID
    assert TxServices._resolve_payment_mode_ledger("bank") == DEFAULT_BANK_LEDGER_ID
    assert TxServices._resolve_payment_mode_ledger("UPI") == DEFAULT_BANK_LEDGER_ID
    assert TxServices._resolve_payment_mode_ledger("cheque") == DEFAULT_BANK_LEDGER_ID
    assert TxServices._resolve_payment_mode_ledger(None) == DEFAULT_BANK_LEDGER_ID


def test_journal_entry_create_schema_supports_branch_id():
    branch_id = uuid4()
    entry = JournalEntryCreate(
        voucher_type_name="Contra",
        date=date(2026, 12, 30),
        branch_id=branch_id,
        narration="Cash deposit to bank",
        lines=[
            JournalEntryLine(ledger_id=DEFAULT_BANK_LEDGER_ID, dr_cr="Dr", amount=Decimal("5000.00")),
            JournalEntryLine(ledger_id=DEFAULT_CASH_LEDGER_ID, dr_cr="Cr", amount=Decimal("5000.00")),
        ],
    )
    assert entry.branch_id == branch_id
    dr_sum = sum(l.amount for l in entry.lines if l.dr_cr == "Dr")
    cr_sum = sum(l.amount for l in entry.lines if l.dr_cr == "Cr")
    assert dr_sum == cr_sum == Decimal("5000.00")


def test_reversal_lines_net_to_zero():
    original = [
        ("Dr", Decimal("1000.00")),
        ("Dr", Decimal("90.00")),
        ("Dr", Decimal("90.00")),
        ("Cr", Decimal("1180.00")),
    ]
    mirror = [("Cr" if dc == "Dr" else "Dr", amt) for dc, amt in original]
    combined = original + mirror
    net_dr = sum(amt for dc, amt in combined if dc == "Dr")
    net_cr = sum(amt for dc, amt in combined if dc == "Cr")
    assert net_dr == net_cr == Decimal("2360.00")
    # Signed balance (Dr - Cr) for combined entries must be 0.00
    assert (net_dr - net_cr) == Decimal("0.00")


def test_tds_and_gst_split_balances():
    subtotal = Decimal("10000.00")
    cgst = Decimal("900.00")
    sgst = Decimal("900.00")
    total = subtotal + cgst + sgst
    tds = Decimal("200.00")
    net_payable = total - tds

    dr_total = subtotal + cgst + sgst
    cr_total = tds + net_payable
    assert dr_total == cr_total == Decimal("11800.00")
