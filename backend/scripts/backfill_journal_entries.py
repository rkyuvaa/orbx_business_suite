"""
Idempotent historical backfill script for ORBX Business Suite accounting ledgers.

Generates balanced Journal Entries for active pre-0023 transactions whose
`journal_entry_id IS NULL`:
  - Invoices
  - Customer Payments (Receipts)
  - Vendor Payments
  - Credit Notes
  - Debit Notes

Usage:
  cd backend
  python -m scripts.backfill_journal_entries --dry-run   # default, no DB writes
  python -m scripts.backfill_journal_entries --commit    # writes Journal Entries
"""
import argparse
import asyncio
from datetime import datetime, date
from decimal import Decimal
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.core.account_constants import (
    DEFAULT_SUNDRY_DEBTORS_LEDGER_ID,
    DEFAULT_SUNDRY_CREDITORS_LEDGER_ID,
    DEFAULT_SALES_LEDGER_ID,
    DEFAULT_PURCHASE_LEDGER_ID,
    DEFAULT_GST_OUTPUT_LEDGER_ID,
    DEFAULT_GST_INPUT_LEDGER_ID,
    DEFAULT_CGST_OUTPUT_LEDGER_ID,
    DEFAULT_SGST_OUTPUT_LEDGER_ID,
    DEFAULT_IGST_OUTPUT_LEDGER_ID,
    DEFAULT_CGST_INPUT_LEDGER_ID,
    DEFAULT_SGST_INPUT_LEDGER_ID,
    DEFAULT_IGST_INPUT_LEDGER_ID,
)
from app.db.session import SessionLocal
from app.models.auth import User
from app.models.business import Supplier
from app.models.sales import Invoice, CreditNote
from app.models.finance import Payment, VendorPayment
from app.models.purchase import DebitNote, PurchaseEntry
from app.schemas.accounts import JournalEntryLine
from app.services.account_services import AccountServices
from app.services.tx_services import TxServices


def _to_date(val) -> date:
    if isinstance(val, datetime):
        return val.date()
    return val or date.today()


async def run_backfill(commit: bool = False) -> None:
    counts = {
        "invoices": 0,
        "payments": 0,
        "vendor_payments": 0,
        "credit_notes": 0,
        "debit_notes": 0,
    }

    async with SessionLocal() as db:
        q_user = await db.execute(select(User).order_by(User.created_at.asc()))
        actor = q_user.scalars().first()
        if not actor:
            print("ERROR: No users found in database to attribute backfilled entries.")
            return

        # 1. Invoices
        q_inv = await db.execute(
            select(Invoice).filter(
                Invoice.journal_entry_id.is_(None),
                Invoice.status != "Cancelled",
            )
        )
        for inv in q_inv.scalars().all():
            net_sales = Decimal(str(round(max(0.0, inv.subtotal - inv.discount_amount), 2)))
            breakup = inv.gst_breakup if isinstance(inv.gst_breakup, dict) else {}
            cgst = Decimal(str(round(float(breakup.get("cgst") or 0), 2)))
            sgst = Decimal(str(round(float(breakup.get("sgst") or 0), 2)))
            igst = Decimal(str(round(float(breakup.get("igst") or 0), 2)))
            tax = Decimal(str(round(inv.tax_amount or 0, 2)))
            split_sum = cgst + sgst + igst
            total = net_sales + (split_sum if split_sum > 0 else tax)
            if total <= 0:
                continue

            lines = [
                JournalEntryLine(
                    ledger_id=DEFAULT_SUNDRY_DEBTORS_LEDGER_ID,
                    dr_cr="Dr",
                    amount=total,
                    narration=f"[Backfill] Receivable for invoice {inv.invoice_number}",
                )
            ]
            if net_sales > 0:
                lines.append(
                    JournalEntryLine(
                        ledger_id=DEFAULT_SALES_LEDGER_ID,
                        dr_cr="Cr",
                        amount=net_sales,
                        narration=f"[Backfill] Sales for invoice {inv.invoice_number}",
                    )
                )
            if split_sum > 0:
                if cgst > 0:
                    lines.append(JournalEntryLine(ledger_id=DEFAULT_CGST_OUTPUT_LEDGER_ID, dr_cr="Cr", amount=cgst))
                if sgst > 0:
                    lines.append(JournalEntryLine(ledger_id=DEFAULT_SGST_OUTPUT_LEDGER_ID, dr_cr="Cr", amount=sgst))
                if igst > 0:
                    lines.append(JournalEntryLine(ledger_id=DEFAULT_IGST_OUTPUT_LEDGER_ID, dr_cr="Cr", amount=igst))
            elif tax > 0:
                lines.append(JournalEntryLine(ledger_id=DEFAULT_GST_OUTPUT_LEDGER_ID, dr_cr="Cr", amount=tax))

            if commit:
                je = await AccountServices.post_journal_entry(
                    db=db,
                    voucher_type_name="Sales",
                    reference_id=inv.id,
                    reference_type="Invoice",
                    entry_date=_to_date(inv.date),
                    lines=lines,
                    user_id=actor.id,
                    narration=f"[Backfill] Sales invoice {inv.invoice_number}",
                    branch_id=inv.branch_id,
                )
                inv.journal_entry_id = je.id
                db.add(inv)
            counts["invoices"] += 1

        # 2. Customer Payments (Receipts)
        q_pay = await db.execute(
            select(Payment)
            .filter(Payment.journal_entry_id.is_(None))
            .options(selectinload(Payment.invoice), selectinload(Payment.customer))
        )
        for pay in q_pay.scalars().all():
            amt = Decimal(str(round(pay.amount_paid or 0, 2)))
            if amt <= 0:
                continue
            cash_bank = TxServices._resolve_payment_mode_ledger(pay.payment_mode)
            branch_id = pay.invoice.branch_id if pay.invoice else (pay.customer.branch_id if pay.customer else None)
            if commit:
                je = await AccountServices.post_journal_entry(
                    db=db,
                    voucher_type_name="Receipt",
                    reference_id=pay.id,
                    reference_type="Payment",
                    entry_date=_to_date(pay.payment_date),
                    lines=[
                        JournalEntryLine(ledger_id=cash_bank, dr_cr="Dr", amount=amt),
                        JournalEntryLine(ledger_id=DEFAULT_SUNDRY_DEBTORS_LEDGER_ID, dr_cr="Cr", amount=amt),
                    ],
                    user_id=actor.id,
                    narration=f"[Backfill] Customer receipt ({pay.payment_mode})",
                    branch_id=branch_id,
                )
                pay.journal_entry_id = je.id
                db.add(pay)
            counts["payments"] += 1

        # 3. Vendor Payments
        q_vp = await db.execute(
            select(VendorPayment)
            .filter(VendorPayment.journal_entry_id.is_(None))
            .options(selectinload(VendorPayment.supplier), selectinload(VendorPayment.purchase_entry))
        )
        for vp in q_vp.scalars().all():
            amt = Decimal(str(round(vp.amount_paid or 0, 2)))
            if amt <= 0:
                continue
            payable_id = (
                vp.supplier.default_payable_ledger_id
                if (vp.supplier and vp.supplier.default_payable_ledger_id)
                else DEFAULT_SUNDRY_CREDITORS_LEDGER_ID
            )
            cash_bank = TxServices._resolve_payment_mode_ledger(vp.payment_mode)
            branch_id = vp.purchase_entry.branch_id if vp.purchase_entry else (vp.supplier.branch_id if vp.supplier else None)
            if commit:
                je = await AccountServices.post_journal_entry(
                    db=db,
                    voucher_type_name="Payment",
                    reference_id=vp.id,
                    reference_type="VendorPayment",
                    entry_date=_to_date(vp.payment_date),
                    lines=[
                        JournalEntryLine(ledger_id=payable_id, dr_cr="Dr", amount=amt),
                        JournalEntryLine(ledger_id=cash_bank, dr_cr="Cr", amount=amt),
                    ],
                    user_id=actor.id,
                    narration=f"[Backfill] Vendor payment ({vp.payment_mode})",
                    branch_id=branch_id,
                )
                vp.journal_entry_id = je.id
                db.add(vp)
            counts["vendor_payments"] += 1

        # 4. Credit Notes
        q_cn = await db.execute(
            select(CreditNote).filter(
                CreditNote.journal_entry_id.is_(None),
                CreditNote.status != "Cancelled",
            )
        )
        for cn in q_cn.scalars().all():
            sub = Decimal(str(round(cn.subtotal or 0, 2)))
            tax = Decimal(str(round(cn.tax_amount or 0, 2)))
            total = sub + tax
            if total <= 0:
                continue
            lines = []
            if sub > 0:
                lines.append(JournalEntryLine(ledger_id=DEFAULT_SALES_LEDGER_ID, dr_cr="Dr", amount=sub))
            if tax > 0:
                lines.append(JournalEntryLine(ledger_id=DEFAULT_GST_OUTPUT_LEDGER_ID, dr_cr="Dr", amount=tax))
            lines.append(JournalEntryLine(ledger_id=DEFAULT_SUNDRY_DEBTORS_LEDGER_ID, dr_cr="Cr", amount=total))
            if commit:
                je = await AccountServices.post_journal_entry(
                    db=db,
                    voucher_type_name="Credit Note",
                    reference_id=cn.id,
                    reference_type="CreditNote",
                    entry_date=_to_date(cn.date),
                    lines=lines,
                    user_id=actor.id,
                    narration=f"[Backfill] Credit note {cn.credit_note_number}",
                    branch_id=cn.branch_id,
                )
                cn.journal_entry_id = je.id
                db.add(cn)
            counts["credit_notes"] += 1

        # 5. Debit Notes
        q_dn = await db.execute(
            select(DebitNote)
            .filter(DebitNote.journal_entry_id.is_(None), DebitNote.status != "Cancelled")
            .options(selectinload(DebitNote.supplier))
        )
        for dn in q_dn.scalars().all():
            sub = Decimal(str(round(dn.subtotal or 0, 2)))
            tax = Decimal(str(round(dn.tax_amount or 0, 2)))
            total = sub + tax
            if total <= 0:
                continue
            payable_id = (
                dn.supplier.default_payable_ledger_id
                if (dn.supplier and dn.supplier.default_payable_ledger_id)
                else DEFAULT_SUNDRY_CREDITORS_LEDGER_ID
            )
            lines = [JournalEntryLine(ledger_id=payable_id, dr_cr="Dr", amount=total)]
            if sub > 0:
                lines.append(JournalEntryLine(ledger_id=DEFAULT_PURCHASE_LEDGER_ID, dr_cr="Cr", amount=sub))
            if tax > 0:
                lines.append(JournalEntryLine(ledger_id=DEFAULT_GST_INPUT_LEDGER_ID, dr_cr="Cr", amount=tax))
            if commit:
                je = await AccountServices.post_journal_entry(
                    db=db,
                    voucher_type_name="Debit Note",
                    reference_id=dn.id,
                    reference_type="DebitNote",
                    entry_date=_to_date(dn.date),
                    lines=lines,
                    user_id=actor.id,
                    narration=f"[Backfill] Debit note {dn.debit_note_number}",
                    branch_id=dn.branch_id,
                )
                dn.journal_entry_id = je.id
                db.add(dn)
            counts["debit_notes"] += 1

        if commit:
            await db.commit()
            print(f"COMMITTED backfill counts: {counts}")
        else:
            await db.rollback()
            print(f"DRY-RUN (no changes written) counts: {counts}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill missing journal entries for historical transactions.")
    parser.add_argument("--dry-run", action="store_true", help="Preview counts without writing changes (default).")
    parser.add_argument("--commit", action="store_true", help="Commit changes to the database.")
    args = parser.parse_args()
    asyncio.run(run_backfill(commit=args.commit))


if __name__ == "__main__":
    main()
