import re
from datetime import datetime, date
from typing import List, Optional
from uuid import UUID, uuid4
from fastapi import HTTPException, status
from sqlalchemy import or_, and_, delete as sql_delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.models.auth import User
from app.models.business import Customer, Supplier, Branch, Company
from app.models.product import Product
from app.models.purchase import PurchaseOrder, PurchaseOrderItem, GRN, GRNItem, PurchaseEntry, DebitNote, DebitNoteItem
from app.models.inventory import StockTransaction, CurrentStock, StockTransfer, StockTransferItem
from app.models.sales import SalesOrder, SalesOrderItem, Invoice, InvoiceItem, CreditNote, CreditNoteItem
from app.models.finance import Payment, PaymentReceipt, VendorPayment
from app.schemas.transaction import (
    PurchaseOrderCreate, GRNCreate, PurchaseEntryCreate,
    StockTransactionCreate, SalesOrderCreate, InvoiceCreate,
    PaymentCreate, PaymentUpdate, StockTransferCreate, VendorPaymentCreate,
    CreditNoteCreate, DebitNoteCreate
)


class TxServices:
    # ==========================================
    # AUTOMATED DOCUMENT SEQUENCE SERVICES
    # ==========================================
    @staticmethod
    async def get_next_sequence_number(
        db: AsyncSession,
        branch: Branch,
        doc_type: str
    ) -> int:
        """
        Calculates the next available sequence number for a document type in a branch.
        Scans existing document numbers for that branch matching prefix & suffix,
        identifies gaps created by deleted documents, and automatically returns the next
        available sequence number without altering previous entries.
        """
        prefix = getattr(branch, f"{doc_type}_prefix", "") or ""
        suffix = getattr(branch, f"{doc_type}_suffix", "") or ""
        configured_next = getattr(branch, f"{doc_type}_next_number", 1) or 1

        doc_numbers: List[str] = []

        if doc_type == "so":
            stmt = select(SalesOrder.so_number).filter(
                SalesOrder.branch_id == branch.id,
                SalesOrder.so_number.isnot(None)
            )
            res = await db.execute(stmt)
            doc_numbers = [r for r in res.scalars().all() if r]

        elif doc_type == "invoice":
            stmt = select(Invoice.invoice_number).filter(
                Invoice.branch_id == branch.id,
                Invoice.invoice_number.isnot(None)
            )
            res = await db.execute(stmt)
            doc_numbers = [r for r in res.scalars().all() if r]

        elif doc_type == "po":
            stmt = select(PurchaseOrder.po_number).filter(
                PurchaseOrder.branch_id == branch.id,
                PurchaseOrder.po_number.isnot(None)
            )
            res = await db.execute(stmt)
            doc_numbers = [r for r in res.scalars().all() if r]

        elif doc_type == "grn":
            stmt = select(GRN.grn_number).filter(
                GRN.branch_id == branch.id,
                GRN.grn_number.isnot(None)
            )
            res = await db.execute(stmt)
            doc_numbers = [r for r in res.scalars().all() if r]

        elif doc_type == "challan":
            stmt = select(StockTransfer.challan_number).filter(
                StockTransfer.source_branch_id == branch.id,
                StockTransfer.challan_number.isnot(None)
            )
            res = await db.execute(stmt)
            doc_numbers = [r for r in res.scalars().all() if r]

        elif doc_type == "cn":
            stmt = select(CreditNote.credit_note_number).filter(
                CreditNote.branch_id == branch.id,
                CreditNote.credit_note_number.isnot(None)
            )
            res = await db.execute(stmt)
            doc_numbers = [r for r in res.scalars().all() if r]

        elif doc_type == "dn":
            stmt = select(DebitNote.debit_note_number).filter(
                DebitNote.branch_id == branch.id,
                DebitNote.debit_note_number.isnot(None)
            )
            res = await db.execute(stmt)
            doc_numbers = [r for r in res.scalars().all() if r]

        elif doc_type == "receipt":
            stmt = (
                select(PaymentReceipt.receipt_number)
                .join(Payment, PaymentReceipt.payment_id == Payment.id)
                .outerjoin(Invoice, Payment.invoice_id == Invoice.id)
                .outerjoin(Customer, Payment.customer_id == Customer.id)
                .filter(
                    or_(
                        Invoice.branch_id == branch.id,
                        and_(Payment.invoice_id.is_(None), Customer.branch_id == branch.id),
                        PaymentReceipt.receipt_number.like(f"{prefix}%") if prefix else False
                    ),
                    PaymentReceipt.receipt_number.isnot(None)
                )
            )
            res = await db.execute(stmt)
            doc_numbers = [r for r in res.scalars().all() if r]

        pattern = rf"^{re.escape(prefix)}(\d+){re.escape(suffix)}$"
        used_numbers: set[int] = set()
        for num_str in doc_numbers:
            match = re.match(pattern, num_str.strip())
            if match:
                try:
                    used_numbers.add(int(match.group(1)))
                except ValueError:
                    pass

        if not used_numbers:
            return max(configured_next, 1)

        min_used = min(used_numbers)
        if min_used < 50:
            base = 1
        else:
            base = min(min_used, configured_next) if configured_next > 0 else min_used

        cand = base
        while cand in used_numbers:
            cand += 1
        return cand

    @staticmethod
    async def sync_branch_sequence(
        db: AsyncSession,
        branch_id: UUID,
        doc_type: str
    ) -> int:
        """
        Synchronizes the branch's next_number field for a specific doc_type
        to match the next available sequence number.
        """
        q_br = await db.execute(select(Branch).filter(Branch.id == branch_id))
        branch = q_br.scalar_one_or_none()
        if not branch:
            return 1
        
        next_seq = await TxServices.get_next_sequence_number(db, branch, doc_type)
        field_name = f"{doc_type}_next_number"
        if getattr(branch, field_name) != next_seq:
            setattr(branch, field_name, next_seq)
            db.add(branch)
            await db.flush()
        return next_seq

    @staticmethod
    async def sync_all_sequences_for_branch(
        db: AsyncSession,
        branch: Branch
    ) -> bool:
        """
        Synchronizes all 8 document sequences for a branch.
        Returns True if any sequence number was updated.
        """
        doc_types = ["so", "invoice", "challan", "po", "grn", "receipt", "cn", "dn"]
        changed = False
        for doc_type in doc_types:
            next_seq = await TxServices.get_next_sequence_number(db, branch, doc_type)
            field_name = f"{doc_type}_next_number"
            if getattr(branch, field_name) != next_seq:
                setattr(branch, field_name, next_seq)
                changed = True
        if changed:
            db.add(branch)
        return changed

    # ==========================================
    # CORE ACCOUNTING HELPERS
    # ==========================================
    @staticmethod
    def _resolve_payment_mode_ledger(payment_mode: Optional[str]) -> UUID:
        """Map payment mode to Cash in Hand or Bank Account ledger."""
        from app.core.account_constants import DEFAULT_CASH_LEDGER_ID, DEFAULT_BANK_LEDGER_ID
        if (payment_mode or "").strip().lower() == "cash":
            return DEFAULT_CASH_LEDGER_ID
        return DEFAULT_BANK_LEDGER_ID

    @staticmethod
    async def _reverse_linked_journal(
        db: AsyncSession,
        journal_entry_id: Optional[UUID],
        user_id: UUID
    ) -> None:
        """Reverse a linked journal entry if it exists and has not already been reversed."""
        if not journal_entry_id:
            return
        from app.models.accounts import JournalEntry
        from app.services.account_services import AccountServices

        q_je = await db.execute(select(JournalEntry).filter(JournalEntry.id == journal_entry_id))
        je = q_je.scalar_one_or_none()
        if je and not je.is_reversed:
            await AccountServices.reverse_journal_entry(db, je.id, user_id)

    # ==========================================
    # CORE STOCK HELPER METHODS
    # ==========================================
    @staticmethod
    async def update_stock(
        db: AsyncSession,
        product_id: UUID,
        branch_id: UUID,
        qty_change: float,  # Positive for addition, negative for deduction
        tx_type: str,       # In, Out, Adjustment
        ref_type: str,      # GRN, Sales Delivery, Manual Stock In, etc.
        ref_id: Optional[UUID] = None,
        reason: Optional[str] = None
    ) -> None:
        """Update live CurrentStock and log in StockTransaction log."""
        # 1. Fetch or initialize CurrentStock record
        q_stock = await db.execute(
            select(CurrentStock).filter(
                CurrentStock.product_id == product_id,
                CurrentStock.branch_id == branch_id
            )
        )
        stock = q_stock.scalar_one_or_none()
        if not stock:
            stock = CurrentStock(
                product_id=product_id,
                branch_id=branch_id,
                qty=0.0
            )
            db.add(stock)

        stock.qty += qty_change
        
        if stock.qty < 0:
            # We can log a warning or support negative inventory based on configs,
            # but let's keep a floor of 0 or allow it for flexibility.
            pass
            
        db.add(stock)

        # 2. Write StockTransaction log
        tx = StockTransaction(
            product_id=product_id,
            branch_id=branch_id,
            qty=qty_change,
            transaction_type=tx_type,
            reference_type=ref_type,
            reference_id=ref_id,
            reason=reason,
            date=datetime.utcnow()
        )
        db.add(tx)
        await db.flush()

    # ==========================================
    # PURCHASE SERVICES
    # ==========================================
    @staticmethod
    async def create_purchase_order(db: AsyncSession, po_data: PurchaseOrderCreate) -> PurchaseOrder:
        """Create a Purchase Order and calculate dynamic taxes/totals."""
        q_br = await db.execute(select(Branch).filter(Branch.id == po_data.branch_id))
        branch = q_br.scalar_one_or_none()
        if not branch:
            raise HTTPException(status_code=400, detail="Branch not found.")
            
        po_seq = await TxServices.get_next_sequence_number(db, branch, "po")
        po_no = f"{branch.po_prefix}{po_seq:05d}{branch.po_suffix}"

        po = PurchaseOrder(
            supplier_id=po_data.supplier_id,
            branch_id=po_data.branch_id,
            po_number=po_no,
            expected_delivery=po_data.expected_delivery,
            status="Draft",
            total_amount=0.0,
            tax_amount=0.0,
            grand_total=0.0
        )
        if po_data.date:
            po.date = po_data.date
        db.add(po)
        await db.flush() # Yield PO ID

        total_amount = 0.0
        tax_amount = 0.0

        for item in po_data.items:
            # Fetch product details for validation
            q_p = await db.execute(select(Product).filter(Product.id == item.product_id))
            product = q_p.scalar_one_or_none()
            if not product:
                raise HTTPException(status_code=400, detail="Invalid product ID.")

            item_amount = item.qty * item.rate
            item_tax = item_amount * (item.tax_rate / 100)
            
            total_amount += item_amount
            tax_amount += item_tax

            po_item = PurchaseOrderItem(
                purchase_order_id=po.id,
                product_id=item.product_id,
                qty=item.qty,
                rate=item.rate,
                tax_rate=item.tax_rate,
                tax_amount=item_tax,
                amount=item_amount
            )
            db.add(po_item)

        po.total_amount = total_amount
        po.tax_amount = tax_amount
        po.grand_total = total_amount + tax_amount
        
        db.add(po)
        await TxServices.sync_branch_sequence(db, branch.id, "po")
        await db.commit()

        # Re-fetch
        q_final = await db.execute(
            select(PurchaseOrder)
            .filter(PurchaseOrder.id == po.id)
            .options(
                selectinload(PurchaseOrder.supplier),
                selectinload(PurchaseOrder.items).selectinload(PurchaseOrderItem.product)
            )
        )
        o = q_final.scalar_one()
        o.supplier_name = o.supplier.name if o.supplier else "Unknown"
        for item in o.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
        return o

    @staticmethod
    async def list_purchase_orders(db: AsyncSession, branch_id: Optional[UUID] = None) -> List[PurchaseOrder]:
        """Fetch all purchase orders."""
        stmt = (
            select(PurchaseOrder)
            .options(
                selectinload(PurchaseOrder.supplier),
                selectinload(PurchaseOrder.items).selectinload(PurchaseOrderItem.product),
                selectinload(PurchaseOrder.grns).selectinload(GRN.purchase_entries)
            )
            .order_by(PurchaseOrder.created_at.desc())
        )
        if branch_id:
            stmt = stmt.filter(PurchaseOrder.branch_id == branch_id)
        query = await db.execute(stmt)
        orders = list(query.scalars().all())
        for o in orders:
            o.supplier_name = o.supplier.name if o.supplier else "Unknown"
            
            inv_nos = []
            for grn in o.grns:
                for pe in grn.purchase_entries:
                    if pe.invoice_number:
                        inv_nos.append(pe.invoice_number)
            o.supplier_invoice_no = ", ".join(inv_nos) if inv_nos else None

            for item in o.items:
                item.product_name = item.product.name if item.product else "Unknown"
                item.sku = item.product.sku if item.product else ""
        return orders

    @staticmethod
    async def update_purchase_order(db: AsyncSession, po_id: UUID, po_data: PurchaseOrderCreate) -> PurchaseOrder:
        """Update a Purchase Order, clear old items, and recalculate totals."""
        q_po = await db.execute(select(PurchaseOrder).filter(PurchaseOrder.id == po_id))
        po = q_po.scalar_one_or_none()
        if not po:
            raise HTTPException(status_code=404, detail="Purchase Order not found.")
        
        # Allow editing non-Draft purchase orders too
        # if po.status != "Draft":
        #     raise HTTPException(status_code=400, detail="Only Draft Purchase Orders can be edited.")
        
        po.supplier_id = po_data.supplier_id
        po.branch_id = po_data.branch_id
        po.expected_delivery = po_data.expected_delivery

        from sqlalchemy import delete
        await db.execute(delete(PurchaseOrderItem).filter(PurchaseOrderItem.purchase_order_id == po_id))
        
        total_amount = 0.0
        tax_amount = 0.0

        for item in po_data.items:
            q_p = await db.execute(select(Product).filter(Product.id == item.product_id))
            product = q_p.scalar_one_or_none()
            if not product:
                raise HTTPException(status_code=400, detail="Invalid product ID.")

            item_amount = item.qty * item.rate
            item_tax = item_amount * (item.tax_rate / 100)
            
            total_amount += item_amount
            tax_amount += item_tax

            po_item = PurchaseOrderItem(
                purchase_order_id=po.id,
                product_id=item.product_id,
                qty=item.qty,
                rate=item.rate,
                tax_rate=item.tax_rate,
                tax_amount=item_tax,
                amount=item_amount
            )
            db.add(po_item)

        po.total_amount = total_amount
        po.tax_amount = tax_amount
        po.grand_total = total_amount + tax_amount
        
        db.add(po)
        await db.commit()

        q_final = await db.execute(
            select(PurchaseOrder)
            .filter(PurchaseOrder.id == po.id)
            .options(
                selectinload(PurchaseOrder.supplier),
                selectinload(PurchaseOrder.items).selectinload(PurchaseOrderItem.product)
            )
        )
        o = q_final.scalar_one()
        o.supplier_name = o.supplier.name if o.supplier else "Unknown"
        for item in o.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
        return o

    @staticmethod
    async def create_grn(db: AsyncSession, grn_data: GRNCreate, received_by_id: UUID) -> GRN:
        """Create a GRN, verify linked PO, increment live inventory, and write transaction logs."""
        # Verify PO exists
        q_po = await db.execute(select(PurchaseOrder).filter(PurchaseOrder.id == grn_data.purchase_order_id))
        po = q_po.scalar_one_or_none()
        if not po:
            raise HTTPException(status_code=404, detail="Purchase Order not found.")

        q_br = await db.execute(select(Branch).filter(Branch.id == grn_data.branch_id))
        branch = q_br.scalar_one_or_none()
        if not branch:
            raise HTTPException(status_code=400, detail="Branch not found.")
            
        grn_seq = await TxServices.get_next_sequence_number(db, branch, "grn")
        grn_no = f"{branch.grn_prefix}{grn_seq:05d}{branch.grn_suffix}"

        grn = GRN(
            purchase_order_id=grn_data.purchase_order_id,
            branch_id=grn_data.branch_id,
            grn_number=grn_no,
            received_by_id=received_by_id,
            status="Received"
        )
        if grn_data.date:
            grn.date = grn_data.date
        db.add(grn)
        await db.flush()

        for item in grn_data.items:
            grn_item = GRNItem(
                grn_id=grn.id,
                product_id=item.product_id,
                po_item_id=item.po_item_id,
                qty_ordered=item.qty_ordered,
                qty_received=item.qty_received,
                warehouse_location=item.warehouse_location
            )
            db.add(grn_item)

            # Update inventory real-time!
            await TxServices.update_stock(
                db=db,
                product_id=item.product_id,
                branch_id=grn_data.branch_id,
                qty_change=item.qty_received,
                tx_type="In",
                ref_type="GRN",
                ref_id=grn.id,
                reason=f"Procurement GRN Item. PO Ref: {po.id}"
            )

        # Update PO Status to Confirmed/Received
        po.status = "Received"
        db.add(po)
        await TxServices.sync_branch_sequence(db, branch.id, "grn")
        await db.commit()
        
        q_final = await db.execute(
            select(GRN)
            .filter(GRN.id == grn.id)
            .options(
                selectinload(GRN.items),
                selectinload(GRN.purchase_order).selectinload(PurchaseOrder.supplier)
            )
        )
        return q_final.scalar_one()

    @staticmethod
    async def list_grns(db: AsyncSession, branch_id: Optional[UUID] = None) -> List[GRN]:
        """List GRNs."""
        stmt = select(GRN).options(
            selectinload(GRN.items),
            selectinload(GRN.purchase_order).selectinload(PurchaseOrder.supplier)
        ).order_by(GRN.created_at.desc())
        if branch_id:
            stmt = stmt.filter(GRN.branch_id == branch_id)
        query = await db.execute(stmt)
        return list(query.scalars().all())

    @staticmethod
    async def create_purchase_entry(db: AsyncSession, entry_data: PurchaseEntryCreate, user_id: UUID) -> PurchaseEntry:
        """Create a supplier invoice record and post a double-entry journal entry."""
        import logging
        from decimal import Decimal
        from app.core.account_constants import (
            DEFAULT_SUNDRY_CREDITORS_LEDGER_ID,
            DEFAULT_PURCHASE_LEDGER_ID,
            DEFAULT_GST_INPUT_LEDGER_ID
        )
        from app.services.account_services import AccountServices
        from app.schemas.accounts import JournalEntryLine

        logger = logging.getLogger(__name__)

        try:
            # Check if a purchase bill already exists for this GRN
            if entry_data.grn_id:
                q_existing = await db.execute(
                    select(PurchaseEntry).filter(
                        PurchaseEntry.grn_id == entry_data.grn_id,
                        PurchaseEntry.status != "Cancelled"
                    )
                )
                existing = q_existing.scalars().first()
                if existing:
                    raise HTTPException(status_code=400, detail="A purchase bill already exists for this GRN.")

            # Fetch supplier to determine default payable ledger
            q_supplier = await db.execute(select(Supplier).filter(Supplier.id == entry_data.supplier_id))
            supplier = q_supplier.scalar_one_or_none()
            if not supplier:
                raise HTTPException(status_code=400, detail="Supplier not found.")

            # Determine payable_ledger_id
            payable_ledger_id = entry_data.payable_ledger_id
            if not payable_ledger_id:
                if supplier.default_payable_ledger_id:
                    payable_ledger_id = supplier.default_payable_ledger_id
                else:
                    logger.warning(
                        f"Supplier '{supplier.name}' ({supplier.id}) has no default payable ledger. Using global fallback."
                    )
                    payable_ledger_id = DEFAULT_SUNDRY_CREDITORS_LEDGER_ID

            # Determine purchase_account_id and tax_ledger_id
            purchase_account_id = entry_data.purchase_account_id or DEFAULT_PURCHASE_LEDGER_ID
            tax_ledger_id = entry_data.tax_ledger_id or DEFAULT_GST_INPUT_LEDGER_ID

            # Resolve interstate status and GST split
            q_branch = await db.execute(select(Branch).filter(Branch.id == entry_data.branch_id))
            branch = q_branch.scalar_one_or_none()
            if not branch:
                raise HTTPException(status_code=400, detail="Branch not found.")
            
            q_company = await db.execute(select(Company).filter(Company.id == branch.company_id))
            company = q_company.scalar_one_or_none()
            
            branch_state_code = None
            if company:
                branch_state_code = (company.gstin[:2] if company.gstin else company.state_code)
            
            supplier_state_code = supplier.gstin[:2] if (supplier.gstin and len(supplier.gstin) >= 2) else None
            
            if not supplier_state_code or not branch_state_code:
                logger.warning(
                    "State code missing for supplier '%s' (%s) or branch '%s' (%s). Defaulting to intrastate.",
                    supplier.name, supplier.id, branch.branch_name, branch.id
                )
                is_interstate = False
            else:
                is_interstate = supplier_state_code != branch_state_code

            tax_val = Decimal(str(entry_data.tax_amount))
            if is_interstate:
                igst_amount = tax_val
                cgst_amount = Decimal("0.00")
                sgst_amount = Decimal("0.00")
            else:
                igst_amount = Decimal("0.00")
                cgst_amount = tax_val / Decimal("2.00")
                sgst_amount = tax_val / Decimal("2.00")

            # Create PurchaseEntry instance
            entry_dict = entry_data.model_dump(exclude_none=True)
            entry_dict["payable_ledger_id"] = payable_ledger_id
            entry_dict["purchase_account_id"] = purchase_account_id
            entry_dict["tax_ledger_id"] = tax_ledger_id
            entry_dict["cgst_amount"] = cgst_amount
            entry_dict["sgst_amount"] = sgst_amount
            entry_dict["igst_amount"] = igst_amount
            entry_dict["status"] = "Unpaid"

            entry = PurchaseEntry(**entry_dict)
            db.add(entry)
            await db.flush()  # Obtain entry.id and fill billing_date default if not supplied

            # Prepare balanced journal entry lines (with CGST/SGST/IGST & TDS splits)
            from app.core.account_constants import (
                DEFAULT_TDS_PAYABLE_LEDGER_ID,
                DEFAULT_CGST_INPUT_LEDGER_ID,
                DEFAULT_SGST_INPUT_LEDGER_ID,
                DEFAULT_IGST_INPUT_LEDGER_ID,
            )

            subtotal_dec = Decimal(str(round(entry.subtotal, 2))) if entry.subtotal > 0 else Decimal("0.00")
            tax_dec = Decimal(str(round(entry.tax_amount, 2))) if entry.tax_amount > 0 else Decimal("0.00")
            cgst_dec = Decimal(str(round(float(entry.cgst_amount or 0), 2)))
            sgst_dec = Decimal(str(round(float(entry.sgst_amount or 0), 2)))
            igst_dec = Decimal(str(round(float(entry.igst_amount or 0), 2)))
            tds_dec = Decimal(str(round(float(entry.tds_amount or 0), 2))) if (entry.tds_amount or 0) > 0 else Decimal("0.00")
            total_dec = Decimal(str(round(entry.total_amount, 2))) if entry.total_amount > 0 else Decimal("0.00")

            split_tax_sum = cgst_dec + sgst_dec + igst_dec
            effective_tax_dec = split_tax_sum if split_tax_sum > 0 else tax_dec
            dr_sum = subtotal_dec + effective_tax_dec
            if dr_sum > 0 and (total_dec == Decimal("0.00") or abs(total_dec - dr_sum) <= Decimal("1.00")):
                total_dec = dr_sum

            if tds_dec > total_dec:
                raise HTTPException(status_code=400, detail="TDS amount cannot exceed total bill amount.")
            net_payable_dec = total_dec - tds_dec

            journal_lines = []
            
            # Purchase Expense Debit
            if subtotal_dec > 0:
                journal_lines.append(
                    JournalEntryLine(
                        ledger_id=purchase_account_id,
                        dr_cr="Dr",
                        amount=subtotal_dec,
                        narration=f"Purchase expense for bill {entry.invoice_number}"
                    )
                )

            # GST Input Tax Debit (CGST/SGST/IGST split when available)
            if split_tax_sum > 0:
                if cgst_dec > 0:
                    journal_lines.append(
                        JournalEntryLine(
                            ledger_id=DEFAULT_CGST_INPUT_LEDGER_ID,
                            dr_cr="Dr",
                            amount=cgst_dec,
                            narration=f"CGST input tax on purchase {entry.invoice_number}"
                        )
                    )
                if sgst_dec > 0:
                    journal_lines.append(
                        JournalEntryLine(
                            ledger_id=DEFAULT_SGST_INPUT_LEDGER_ID,
                            dr_cr="Dr",
                            amount=sgst_dec,
                            narration=f"SGST input tax on purchase {entry.invoice_number}"
                        )
                    )
                if igst_dec > 0:
                    journal_lines.append(
                        JournalEntryLine(
                            ledger_id=DEFAULT_IGST_INPUT_LEDGER_ID,
                            dr_cr="Dr",
                            amount=igst_dec,
                            narration=f"IGST input tax on purchase {entry.invoice_number}"
                        )
                    )
            elif tax_dec > 0:
                journal_lines.append(
                    JournalEntryLine(
                        ledger_id=tax_ledger_id,
                        dr_cr="Dr",
                        amount=tax_dec,
                        narration=f"GST input tax on purchase {entry.invoice_number}"
                    )
                )

            # TDS Payable Credit
            if tds_dec > 0:
                journal_lines.append(
                    JournalEntryLine(
                        ledger_id=DEFAULT_TDS_PAYABLE_LEDGER_ID,
                        dr_cr="Cr",
                        amount=tds_dec,
                        narration=f"TDS ({entry.tds_section or 'N/A'}) deducted on bill {entry.invoice_number}"
                    )
                )

            # Supplier Payable Credit (net of TDS)
            if net_payable_dec > 0:
                journal_lines.append(
                    JournalEntryLine(
                        ledger_id=payable_ledger_id,
                        dr_cr="Cr",
                        amount=net_payable_dec,
                        narration=f"Accounts payable to supplier for bill {entry.invoice_number}"
                    )
                )

            # Post the journal entry
            billing_date = entry.billing_date.date() if isinstance(entry.billing_date, datetime) else entry.billing_date
            if not billing_date:
                billing_date = date.today()
            
            if journal_lines:
                journal = await AccountServices.post_journal_entry(
                    db=db,
                    voucher_type_name="Purchase",
                    reference_id=entry.id,
                    reference_type="PurchaseEntry",
                    entry_date=billing_date,
                    lines=journal_lines,
                    user_id=user_id,
                    narration=f"Journal entry for purchase invoice {entry.invoice_number}",
                    branch_id=entry.branch_id
                )
                entry.journal_entry_id = journal.id

            await db.commit()

        except HTTPException:
            await db.rollback()
            raise
        except ValueError as e:
            await db.rollback()
            logger.warning("Validation error creating purchase entry: %s", e)
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            await db.rollback()
            logger.exception("Error creating purchase entry: %s", e)
            raise HTTPException(status_code=500, detail=f"Failed to create purchase entry: {str(e)}")

        # Re-fetch with relationship
        q = await db.execute(
            select(PurchaseEntry)
            .filter(PurchaseEntry.id == entry.id)
            .options(
                selectinload(PurchaseEntry.supplier),
                selectinload(PurchaseEntry.payments),
                selectinload(PurchaseEntry.payable_ledger),
                selectinload(PurchaseEntry.purchase_account),
                selectinload(PurchaseEntry.tax_ledger),
                selectinload(PurchaseEntry.journal_entry)
            )
        )
        o = q.scalar_one()
        o.outstanding_amount = o.total_amount
        o.supplier_name = o.supplier.name if o.supplier else "Unknown"
        return o

    @staticmethod
    async def list_purchase_entries(db: AsyncSession, branch_id: Optional[UUID] = None) -> List[PurchaseEntry]:
        """List purchase entries."""
        stmt = select(PurchaseEntry).options(selectinload(PurchaseEntry.supplier), selectinload(PurchaseEntry.payments)).order_by(PurchaseEntry.created_at.desc())
        if branch_id:
            stmt = stmt.filter(PurchaseEntry.branch_id == branch_id)
        query = await db.execute(stmt)
        entries = list(query.scalars().all())
        for e in entries:
            total_paid = sum([p.amount_paid for p in e.payments])
            e.outstanding_amount = max(0.0, e.total_amount - total_paid)
            e.supplier_name = e.supplier.name if e.supplier else "Unknown"
        return entries

    # ==========================================
    # INVENTORY SERVICES
    # ==========================================
    @staticmethod
    async def get_current_stock(db: AsyncSession, branch_id: Optional[UUID] = None) -> List[CurrentStock]:
        """List current stock positions per product, per branch."""
        stmt = select(CurrentStock).options(selectinload(CurrentStock.product))
        if branch_id:
            stmt = stmt.filter(CurrentStock.branch_id == branch_id)
        query = await db.execute(stmt)
        return list(query.scalars().all())

    @staticmethod
    async def get_stock_movement(db: AsyncSession, product_id: Optional[UUID] = None) -> List[StockTransaction]:
        """Fetch stock ledger history."""
        stmt = select(StockTransaction).options(selectinload(StockTransaction.product)).order_by(StockTransaction.date.desc())
        if product_id:
            stmt = stmt.filter(StockTransaction.product_id == product_id)
        query = await db.execute(stmt)
        return list(query.scalars().all())

    @staticmethod
    async def manual_stock_transaction(db: AsyncSession, tx_data: StockTransactionCreate) -> CurrentStock:
        """Execute a manual inventory addition, reduction, or adjustment."""
        # 1. Fetch current stock
        q_stock = await db.execute(
            select(CurrentStock).filter(
                CurrentStock.product_id == tx_data.product_id,
                CurrentStock.branch_id == tx_data.branch_id
            )
        )
        stock = q_stock.scalar_one_or_none()

        if tx_data.transaction_type == "Adjustment":
            # Target count correction
            current_qty = stock.qty if stock else 0.0
            qty_variance = tx_data.qty - current_qty
            await TxServices.update_stock(
                db=db,
                product_id=tx_data.product_id,
                branch_id=tx_data.branch_id,
                qty_change=qty_variance,
                tx_type="Adjustment",
                ref_type="Manual Adjustment",
                reason=tx_data.reason or f"Inventory stock adjustment correction."
            )
        else:
            # Standard In/Out
            await TxServices.update_stock(
                db=db,
                product_id=tx_data.product_id,
                branch_id=tx_data.branch_id,
                qty_change=tx_data.qty if tx_data.transaction_type == "In" else -tx_data.qty,
                tx_type=tx_data.transaction_type,
                ref_type="Manual Transaction",
                reason=tx_data.reason or f"Manual Stock {tx_data.transaction_type}"
            )

        await db.commit()

        # Re-fetch stock
        q_stock = await db.execute(
            select(CurrentStock)
            .filter(
                CurrentStock.product_id == tx_data.product_id,
                CurrentStock.branch_id == tx_data.branch_id
            )
            .options(selectinload(CurrentStock.product))
        )
        return q_stock.scalar_one()

    # ==========================================
    # SALES SERVICES
    # ==========================================
    @staticmethod
    async def create_sales_order(db: AsyncSession, so_data: SalesOrderCreate) -> SalesOrder:
        """Create a Sales Order with tax/discount sums."""
        q_br = await db.execute(select(Branch).filter(Branch.id == so_data.branch_id))
        branch = q_br.scalar_one_or_none()
        if not branch:
            raise HTTPException(status_code=400, detail="Branch not found.")
            
        so_seq = await TxServices.get_next_sequence_number(db, branch, "so")
        expected_so_no = f"{branch.so_prefix}{so_seq:05d}{branch.so_suffix}"
        legacy_expected = f"{branch.so_prefix}{branch.so_next_number:05d}{branch.so_suffix}"
        if not so_data.so_number or so_data.so_number in (expected_so_no, legacy_expected):
            so_no = expected_so_no
        else:
            so_no = so_data.so_number

        so = SalesOrder(
            customer_id=so_data.customer_id,
            branch_id=so_data.branch_id,
            so_number=so_no,
            status="Draft",
            total_amount=0.0,
            tax_amount=0.0,
            discount_amount=0.0,
            grand_total=0.0
        )
        if so_data.date:
            so.date = so_data.date
        db.add(so)
        await db.flush()

        total_amount = 0.0
        tax_amount = 0.0
        discount_amount = 0.0

        for item in so_data.items:
            q_p = await db.execute(select(Product).filter(Product.id == item.product_id))
            product = q_p.scalar_one_or_none()
            if not product:
                raise HTTPException(status_code=400, detail="Invalid product ID.")

            item_amount = item.qty * item.rate
            item_tax = (item_amount - item.discount_amount) * (item.tax_rate / 100)
            
            total_amount += item_amount
            tax_amount += item_tax
            discount_amount += item.discount_amount

            so_item = SalesOrderItem(
                sales_order_id=so.id,
                product_id=item.product_id,
                qty=item.qty,
                rate=item.rate,
                discount_amount=item.discount_amount,
                tax_rate=item.tax_rate,
                tax_amount=item_tax,
                amount=item_amount - item.discount_amount
            )
            db.add(so_item)

        so.total_amount = total_amount
        so.tax_amount = tax_amount
        so.discount_amount = discount_amount
        so.grand_total = total_amount - discount_amount + tax_amount

        db.add(so)
        await TxServices.sync_branch_sequence(db, branch.id, "so")
        await db.commit()

        # Re-fetch
        q_final = await db.execute(
            select(SalesOrder)
            .filter(SalesOrder.id == so.id)
            .options(
                selectinload(SalesOrder.customer),
                selectinload(SalesOrder.items).selectinload(SalesOrderItem.product)
            )
        )
        o = q_final.scalar_one()
        o.customer_name = o.customer.name if o.customer else "Unknown"
        o.customer_gstin = o.customer.gstin if o.customer else None
        o.customer_billing_address = o.customer.billing_address if o.customer else None
        o.customer_shipping_address = o.customer.shipping_address if o.customer else None
        for item in o.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
            item.hsn_code = item.product.hsn_code if item.product else ""
        return o

    @staticmethod
    async def list_sales_orders(db: AsyncSession, branch_id: Optional[UUID] = None) -> List[SalesOrder]:
        """Fetch all sales orders."""
        stmt = (
            select(SalesOrder)
            .options(
                selectinload(SalesOrder.customer),
                selectinload(SalesOrder.items).selectinload(SalesOrderItem.product)
            )
            .order_by(SalesOrder.created_at.desc())
        )
        if branch_id:
            stmt = stmt.filter(SalesOrder.branch_id == branch_id)
        query = await db.execute(stmt)
        orders = list(query.scalars().all())
        for o in orders:
            o.customer_name = o.customer.name if o.customer else "Unknown"
            o.customer_gstin = o.customer.gstin if o.customer else None
            o.customer_billing_address = o.customer.billing_address if o.customer else None
            o.customer_shipping_address = o.customer.shipping_address if o.customer else None
            for item in o.items:
                item.product_name = item.product.name if item.product else "Unknown"
                item.sku = item.product.sku if item.product else ""
                item.hsn_code = item.product.hsn_code if item.product else ""
        return orders

    @staticmethod
    async def update_sales_order(db: AsyncSession, so_id: UUID, so_data: SalesOrderCreate) -> SalesOrder:
        """Update a Sales Order, clear old items, and recalculate totals."""
        q_so = await db.execute(select(SalesOrder).filter(SalesOrder.id == so_id))
        so = q_so.scalar_one_or_none()
        if not so:
            raise HTTPException(status_code=404, detail="Sales Order not found.")
        
        # Allow editing non-Draft sales orders too (e.g. to fix sales order number typos)
        # if so.status != "Draft":
        #     raise HTTPException(status_code=400, detail="Only Draft Sales Orders can be edited.")
        
        so.customer_id = so_data.customer_id
        so.branch_id = so_data.branch_id
        if so_data.so_number:
            so.so_number = so_data.so_number

        from sqlalchemy import delete
        await db.execute(delete(SalesOrderItem).filter(SalesOrderItem.sales_order_id == so_id))
        
        total_amount = 0.0
        tax_amount = 0.0
        discount_amount = 0.0

        for item in so_data.items:
            q_p = await db.execute(select(Product).filter(Product.id == item.product_id))
            product = q_p.scalar_one_or_none()
            if not product:
                raise HTTPException(status_code=400, detail="Invalid product ID.")

            item_amount = item.qty * item.rate
            item_tax = (item_amount - item.discount_amount) * (item.tax_rate / 100)
            
            total_amount += item_amount
            tax_amount += item_tax
            discount_amount += item.discount_amount

            so_item = SalesOrderItem(
                sales_order_id=so.id,
                product_id=item.product_id,
                qty=item.qty,
                rate=item.rate,
                discount_amount=item.discount_amount,
                tax_rate=item.tax_rate,
                tax_amount=item_tax,
                amount=item_amount - item.discount_amount
            )
            db.add(so_item)

        so.total_amount = total_amount
        so.tax_amount = tax_amount
        so.discount_amount = discount_amount
        so.grand_total = total_amount - discount_amount + tax_amount
        
        db.add(so)
        await db.commit()

        q_final = await db.execute(
            select(SalesOrder)
            .filter(SalesOrder.id == so.id)
            .options(
                selectinload(SalesOrder.customer),
                selectinload(SalesOrder.items).selectinload(SalesOrderItem.product)
            )
        )
        o = q_final.scalar_one()
        o.customer_name = o.customer.name if o.customer else "Unknown"
        o.customer_gstin = o.customer.gstin if o.customer else None
        o.customer_billing_address = o.customer.billing_address if o.customer else None
        o.customer_shipping_address = o.customer.shipping_address if o.customer else None
        for item in o.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
            item.hsn_code = item.product.hsn_code if item.product else ""
        return o

    @staticmethod
    async def create_invoice(db: AsyncSession, inv_data: InvoiceCreate, user_id: UUID) -> Invoice:
        """
        Create a Tax Invoice from a Sales Order.
        Auto-generates sequential invoice numbers and calculates GST breakup (CGST+SGST or IGST).
        """
        # Fetch Sales Order
        q_so = await db.execute(
            select(SalesOrder)
            .filter(SalesOrder.id == inv_data.sales_order_id)
            .options(selectinload(SalesOrder.items))
        )
        so = q_so.scalar_one_or_none()
        if not so:
            raise HTTPException(status_code=404, detail="Sales Order not found.")

        # Check if we should decrement inventory stock levels (only if not already invoiced/delivered)
        should_decrement_stock = so.status not in ["Delivered", "Invoiced"]
        if inv_data.delivery_challan_id:
            should_decrement_stock = False

        # Fetch Branch to get Invoice Config and update sequences
        q_br = await db.execute(select(Branch).filter(Branch.id == so.branch_id))
        branch = q_br.scalar_one_or_none()
        if not branch:
            raise HTTPException(status_code=400, detail="Branch not found.")

        # Fetch Customer and Company for state code matching in GST
        q_cust = await db.execute(select(Customer).filter(Customer.id == so.customer_id))
        customer = q_cust.scalar_one_or_none()

        q_comp = await db.execute(select(Company).filter(Company.id == branch.company_id))
        company = q_comp.scalar_one_or_none()

        invoice_seq = await TxServices.get_next_sequence_number(db, branch, "invoice")
        expected_invoice_no = f"{branch.invoice_prefix}{invoice_seq:05d}{branch.invoice_suffix}"
        legacy_expected = f"{branch.invoice_prefix}{branch.invoice_next_number:05d}{branch.invoice_suffix}"
        if not inv_data.invoice_number or inv_data.invoice_number in (expected_invoice_no, legacy_expected):
            invoice_no = expected_invoice_no
        else:
            invoice_no = inv_data.invoice_number

        # ---------------------------------------------
        # GST BREAKUP CALCULATION
        # Match company GSTIN state code (first 2 digits)
        # with customer GSTIN state code.
        # ---------------------------------------------
        cgst = 0.0
        sgst = 0.0
        igst = 0.0

        company_state = company.gstin[:2] if (company and company.gstin) else (company.state_code if company and company.state_code else "22")
        customer_state = customer.gstin[:2] if customer and customer.gstin else "22"

        if company_state == customer_state:
            # Intra-state sales -> CGST (9%) + SGST (9%)
            cgst = so.tax_amount / 2
            sgst = so.tax_amount / 2
        else:
            # Inter-state sales -> IGST (18%)
            igst = so.tax_amount

        gst_breakup = {"cgst": cgst, "sgst": sgst, "igst": igst}

        # Create Invoice record
        invoice = Invoice(
            sales_order_id=so.id,
            delivery_challan_id=inv_data.delivery_challan_id,
            branch_id=so.branch_id,
            invoice_number=invoice_no,
            date=inv_data.date or datetime.utcnow(),
            due_date=inv_data.due_date,
            gst_breakup=gst_breakup,
            subtotal=so.total_amount,
            tax_amount=so.tax_amount,
            discount_amount=so.discount_amount,
            total_amount=so.grand_total,
            status="Unpaid",
            reference_note=inv_data.reference_note,
            reference_date=inv_data.reference_date
        )
        db.add(invoice)
        await db.flush()

        # Decrement stock directly referencing this invoice if not already processed
        if should_decrement_stock:
            for item in so.items:
                await TxServices.update_stock(
                    db=db,
                    product_id=item.product_id,
                    branch_id=so.branch_id,
                    qty_change=-item.qty,  # Subtract
                    tx_type="Out",
                    ref_type="Invoice",
                    ref_id=invoice.id,
                    reason=f"Stock decrement for Tax Invoice: {invoice_no}"
                )

        # Transition Sales Order status to Invoiced
        so.status = "Invoiced"
        db.add(so)

        # Clone items from Sales Order to Invoice Items
        for item in so.items:
            inv_item = InvoiceItem(
                invoice_id=invoice.id,
                product_id=item.product_id,
                qty=item.qty,
                rate=item.rate,
                discount_amount=item.discount_amount,
                tax_rate=item.tax_rate,
                tax_amount=item.tax_amount,
                amount=item.amount
            )
            db.add(inv_item)
        await TxServices.sync_branch_sequence(db, branch.id, "invoice")

        # Auto-post balanced Sales Journal Entry (with CGST/SGST/IGST split)
        from decimal import Decimal
        from app.core.account_constants import (
            DEFAULT_SUNDRY_DEBTORS_LEDGER_ID,
            DEFAULT_SALES_LEDGER_ID,
            DEFAULT_GST_OUTPUT_LEDGER_ID,
            DEFAULT_CGST_OUTPUT_LEDGER_ID,
            DEFAULT_SGST_OUTPUT_LEDGER_ID,
            DEFAULT_IGST_OUTPUT_LEDGER_ID,
        )
        from app.services.account_services import AccountServices
        from app.schemas.accounts import JournalEntryLine

        net_sales_dec = Decimal(str(round(max(0.0, invoice.subtotal - invoice.discount_amount), 2)))
        tax_dec = Decimal(str(round(invoice.tax_amount, 2))) if invoice.tax_amount > 0 else Decimal("0.00")
        inv_cgst_dec = Decimal(str(round(float(cgst or 0), 2)))
        inv_sgst_dec = Decimal(str(round(float(sgst or 0), 2)))
        inv_igst_dec = Decimal(str(round(float(igst or 0), 2)))
        inv_split_sum = inv_cgst_dec + inv_sgst_dec + inv_igst_dec
        effective_inv_tax = inv_split_sum if inv_split_sum > 0 else tax_dec

        total_dec = Decimal(str(round(invoice.total_amount, 2))) if invoice.total_amount > 0 else Decimal("0.00")
        cr_sum = net_sales_dec + effective_inv_tax
        if cr_sum > 0 and (total_dec == Decimal("0.00") or abs(total_dec - cr_sum) <= Decimal("1.00")):
            total_dec = cr_sum

        journal_lines = []
        if total_dec > 0:
            journal_lines.append(
                JournalEntryLine(
                    ledger_id=DEFAULT_SUNDRY_DEBTORS_LEDGER_ID,
                    dr_cr="Dr",
                    amount=total_dec,
                    narration=f"Accounts receivable for invoice {invoice_no}"
                )
            )
        if net_sales_dec > 0:
            journal_lines.append(
                JournalEntryLine(
                    ledger_id=DEFAULT_SALES_LEDGER_ID,
                    dr_cr="Cr",
                    amount=net_sales_dec,
                    narration=f"Sales revenue for invoice {invoice_no}"
                )
            )
        if inv_split_sum > 0:
            if inv_cgst_dec > 0:
                journal_lines.append(
                    JournalEntryLine(
                        ledger_id=DEFAULT_CGST_OUTPUT_LEDGER_ID,
                        dr_cr="Cr",
                        amount=inv_cgst_dec,
                        narration=f"CGST output tax on invoice {invoice_no}"
                    )
                )
            if inv_sgst_dec > 0:
                journal_lines.append(
                    JournalEntryLine(
                        ledger_id=DEFAULT_SGST_OUTPUT_LEDGER_ID,
                        dr_cr="Cr",
                        amount=inv_sgst_dec,
                        narration=f"SGST output tax on invoice {invoice_no}"
                    )
                )
            if inv_igst_dec > 0:
                journal_lines.append(
                    JournalEntryLine(
                        ledger_id=DEFAULT_IGST_OUTPUT_LEDGER_ID,
                        dr_cr="Cr",
                        amount=inv_igst_dec,
                        narration=f"IGST output tax on invoice {invoice_no}"
                    )
                )
        elif tax_dec > 0:
            journal_lines.append(
                JournalEntryLine(
                    ledger_id=DEFAULT_GST_OUTPUT_LEDGER_ID,
                    dr_cr="Cr",
                    amount=tax_dec,
                    narration=f"GST output tax on invoice {invoice_no}"
                )
            )

        if journal_lines:
            inv_date = invoice.date.date() if isinstance(invoice.date, datetime) else (invoice.date or date.today())
            journal = await AccountServices.post_journal_entry(
                db=db,
                voucher_type_name="Sales",
                reference_id=invoice.id,
                reference_type="Invoice",
                entry_date=inv_date,
                lines=journal_lines,
                user_id=user_id,
                narration=f"Journal entry for sales invoice {invoice_no}",
                branch_id=invoice.branch_id
            )
            invoice.journal_entry_id = journal.id
            db.add(invoice)

        await db.commit()

        # Re-fetch
        q_final = await db.execute(
            select(Invoice)
            .filter(Invoice.id == invoice.id)
            .options(
                selectinload(Invoice.items).selectinload(InvoiceItem.product),
                selectinload(Invoice.sales_order).selectinload(SalesOrder.customer),
                selectinload(Invoice.payments),
                selectinload(Invoice.delivery_challan)
            )
        )
        inv = q_final.scalar_one()
        inv.outstanding_amount = inv.total_amount
        inv.delivery_challan_number = inv.delivery_challan.challan_number if inv.delivery_challan else None
        inv.sales_order_number = inv.sales_order.so_number if inv.sales_order else None
        if inv.sales_order and inv.sales_order.customer:
            inv.customer_name = inv.sales_order.customer.name
            inv.customer_id = inv.sales_order.customer.id
            inv.customer_gstin = inv.sales_order.customer.gstin
            inv.customer_email = inv.sales_order.customer.email
            inv.customer_billing_address = inv.sales_order.customer.billing_address
            inv.customer_shipping_address = inv.sales_order.customer.shipping_address
        for item in inv.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
            item.hsn_code = item.product.hsn_code if item.product else ""
        return inv

    @staticmethod
    async def list_invoices(db: AsyncSession, branch_id: Optional[UUID] = None) -> List[Invoice]:
        """Fetch all invoices."""
        stmt = (
            select(Invoice)
            .options(
                selectinload(Invoice.items).selectinload(InvoiceItem.product),
                selectinload(Invoice.sales_order).selectinload(SalesOrder.customer),
                selectinload(Invoice.payments),
                selectinload(Invoice.delivery_challan)
            )
            .order_by(Invoice.created_at.desc())
        )
        if branch_id:
            stmt = stmt.filter(Invoice.branch_id == branch_id)
        query = await db.execute(stmt)
        invoices = list(query.scalars().all())
        for inv in invoices:
            total_paid = sum([p.amount_paid for p in inv.payments])
            inv.outstanding_amount = max(0.0, inv.total_amount - total_paid)
            inv.delivery_challan_number = inv.delivery_challan.challan_number if inv.delivery_challan else None
            inv.sales_order_number = inv.sales_order.so_number if inv.sales_order else None
            if inv.sales_order and inv.sales_order.customer:
                inv.customer_name = inv.sales_order.customer.name
                inv.customer_id = inv.sales_order.customer.id
                inv.customer_gstin = inv.sales_order.customer.gstin
                inv.customer_email = inv.sales_order.customer.email
                inv.customer_billing_address = inv.sales_order.customer.billing_address
                inv.customer_shipping_address = inv.sales_order.customer.shipping_address
            else:
                inv.customer_name = "Unknown"
                inv.customer_id = None
                inv.customer_gstin = None
                inv.customer_email = None
                inv.customer_billing_address = None
                inv.customer_shipping_address = None
            for item in inv.items:
                item.product_name = item.product.name if item.product else "Unknown"
                item.sku = item.product.sku if item.product else ""
                item.hsn_code = item.product.hsn_code if item.product else ""
        return invoices

    # ==========================================
    # PAYMENTS & RECEIPT SERVICES
    # ==========================================
    @staticmethod
    async def list_outstanding_invoices(db: AsyncSession, customer_id: Optional[UUID] = None) -> List[Invoice]:
        """Fetch unpaid or partially paid invoices."""
        stmt = (
            select(Invoice)
            .filter(Invoice.status.in_(["Unpaid", "PartiallyPaid"]))
            .options(
                selectinload(Invoice.items).selectinload(InvoiceItem.product),
                selectinload(Invoice.sales_order).selectinload(SalesOrder.customer),
                selectinload(Invoice.payments),
                selectinload(Invoice.delivery_challan)
            )
            .order_by(Invoice.created_at.desc())
        )
        if customer_id:
            stmt = stmt.join(SalesOrder).filter(SalesOrder.customer_id == customer_id)
        query = await db.execute(stmt)
        invoices = list(query.scalars().all())
        for inv in invoices:
            total_paid = sum([p.amount_paid for p in inv.payments])
            inv.outstanding_amount = max(0.0, inv.total_amount - total_paid)
            inv.delivery_challan_number = inv.delivery_challan.challan_number if inv.delivery_challan else None
            inv.sales_order_number = inv.sales_order.so_number if inv.sales_order else None
            if inv.sales_order and inv.sales_order.customer:
                inv.customer_name = inv.sales_order.customer.name
                inv.customer_id = inv.sales_order.customer.id
                inv.customer_gstin = inv.sales_order.customer.gstin
                inv.customer_billing_address = inv.sales_order.customer.billing_address
                inv.customer_shipping_address = inv.sales_order.customer.shipping_address
            else:
                inv.customer_name = "Unknown"
                inv.customer_id = None
                inv.customer_gstin = None
                inv.customer_billing_address = None
                inv.customer_shipping_address = None
            for item in inv.items:
                item.product_name = item.product.name if item.product else "Unknown"
                item.sku = item.product.sku if item.product else ""
                item.hsn_code = item.product.hsn_code if item.product else ""
        return invoices

    @staticmethod
    async def create_payment(db: AsyncSession, pay_data: PaymentCreate, user_id: UUID) -> Payment:
        """
        Record a customer payment against an invoice.
        Creates a Payment log, updates invoice status (Paid/PartiallyPaid), and auto-generates a receipt.
        """
        invoice = None
        if pay_data.invoice_id:
            q_inv = await db.execute(
                select(Invoice)
                .filter(Invoice.id == pay_data.invoice_id)
                .options(selectinload(Invoice.payments))
            )
            invoice = q_inv.scalar_one_or_none()
            if not invoice:
                raise HTTPException(status_code=404, detail="Invoice not found.")

        # Create Payment record
        payment = Payment(**pay_data.model_dump())
        db.add(payment)
        await db.flush()

        # Update Invoice Status
        if invoice:
            total_paid = sum([p.amount_paid for p in invoice.payments]) + pay_data.amount_paid
            if total_paid >= invoice.total_amount:
                invoice.status = "Paid"
            elif total_paid > 0:
                invoice.status = "PartiallyPaid"
            db.add(invoice)

        # Configurable receipt number
        branch_id = None
        if invoice:
            branch_id = invoice.branch_id
        else:
            q_cust = await db.execute(select(Customer).filter(Customer.id == pay_data.customer_id))
            customer = q_cust.scalar_one_or_none()
            if customer:
                branch_id = customer.branch_id
        
        if not branch_id:
            q_br = await db.execute(select(Branch))
            branch = q_br.scalars().first()
        else:
            q_br = await db.execute(select(Branch).filter(Branch.id == branch_id))
            branch = q_br.scalar_one_or_none()

        if branch:
            receipt_seq = await TxServices.get_next_sequence_number(db, branch, "receipt")
            rcpt_no = f"{branch.receipt_prefix}{receipt_seq:05d}{branch.receipt_suffix}"
        else:
            receipt_seq = 1
            while True:
                rcpt_no = f"RCPT-{receipt_seq:05d}"
                q_exist = await db.execute(select(PaymentReceipt).filter(PaymentReceipt.receipt_number == rcpt_no))
                if not q_exist.scalars().first():
                    break
                receipt_seq += 1

        # Create Receipt record
        receipt = PaymentReceipt(
            payment_id=payment.id,
            receipt_number=rcpt_no,
            printed_at=datetime.utcnow()
        )
        db.add(receipt)

        if branch:
            await TxServices.sync_branch_sequence(db, branch.id, "receipt")

        # Auto-post balanced Receipt Journal Entry (Dr Cash/Bank -> Cr Sundry Debtors)
        from decimal import Decimal
        from app.core.account_constants import DEFAULT_SUNDRY_DEBTORS_LEDGER_ID
        from app.services.account_services import AccountServices
        from app.schemas.accounts import JournalEntryLine

        amt_dec = Decimal(str(round(payment.amount_paid, 2)))
        if amt_dec > 0:
            cash_bank_ledger_id = TxServices._resolve_payment_mode_ledger(payment.payment_mode)
            pay_date = payment.payment_date.date() if isinstance(payment.payment_date, datetime) else (payment.payment_date or date.today())
            journal = await AccountServices.post_journal_entry(
                db=db,
                voucher_type_name="Receipt",
                reference_id=payment.id,
                reference_type="Payment",
                entry_date=pay_date,
                lines=[
                    JournalEntryLine(
                        ledger_id=cash_bank_ledger_id,
                        dr_cr="Dr",
                        amount=amt_dec,
                        narration=f"Customer receipt {rcpt_no} ({payment.payment_mode})"
                    ),
                    JournalEntryLine(
                        ledger_id=DEFAULT_SUNDRY_DEBTORS_LEDGER_ID,
                        dr_cr="Cr",
                        amount=amt_dec,
                        narration=f"Settlement from customer for receipt {rcpt_no}"
                    ),
                ],
                user_id=user_id,
                narration=f"Journal entry for customer receipt {rcpt_no}",
                branch_id=branch.id if branch else None
            )
            payment.journal_entry_id = journal.id
            db.add(payment)

        await db.commit()
        await db.refresh(payment)
        return payment

    @staticmethod
    async def get_receipt(db: AsyncSession, payment_id: UUID) -> PaymentReceipt:
        """Fetch receipt by payment ID."""
        query = await db.execute(
            select(PaymentReceipt)
            .filter(PaymentReceipt.payment_id == payment_id)
            .options(selectinload(PaymentReceipt.payment))
        )
        receipt = query.scalar_one_or_none()
        if not receipt:
            raise HTTPException(status_code=404, detail="Receipt not found.")
        return receipt

    @staticmethod
    async def update_payment(db: AsyncSession, payment_id: UUID, pay_data: PaymentUpdate, user_id: UUID) -> Payment:
        """Update a customer payment record and recalculate the linked invoice status."""
        q_pay = await db.execute(
            select(Payment)
            .filter(Payment.id == payment_id)
            .options(
                selectinload(Payment.invoice),
                selectinload(Payment.customer),
                selectinload(Payment.receipts),
            )
        )
        payment = q_pay.scalar_one_or_none()
        if not payment:
            raise HTTPException(status_code=404, detail="Payment collection record not found.")

        old_amount = payment.amount_paid
        old_mode = payment.payment_mode

        updates = pay_data.model_dump(exclude_unset=True)
        if "amount_paid" in updates and updates["amount_paid"] is not None:
            if updates["amount_paid"] <= 0:
                raise HTTPException(status_code=400, detail="Amount paid must be greater than zero.")
            payment.amount_paid = updates["amount_paid"]

        if "payment_date" in updates and updates["payment_date"] is not None:
            payment.payment_date = updates["payment_date"]
        if "payment_mode" in updates and updates["payment_mode"]:
            payment.payment_mode = updates["payment_mode"]
        if "reference_number" in updates:
            payment.reference_number = updates["reference_number"] or None
        if "notes" in updates:
            payment.notes = updates["notes"] or None

        db.add(payment)
        await db.flush()

        # Re-post Receipt JE if amount or payment mode changed
        if payment.amount_paid != old_amount or payment.payment_mode != old_mode:
            from decimal import Decimal
            from app.core.account_constants import DEFAULT_SUNDRY_DEBTORS_LEDGER_ID
            from app.services.account_services import AccountServices
            from app.schemas.accounts import JournalEntryLine

            await TxServices._reverse_linked_journal(db, payment.journal_entry_id, user_id)
            amt_dec = Decimal(str(round(payment.amount_paid, 2)))
            if amt_dec > 0:
                rcpt_no = payment.receipts[0].receipt_number if payment.receipts else str(payment.id)
                cash_bank_ledger_id = TxServices._resolve_payment_mode_ledger(payment.payment_mode)
                pay_date = payment.payment_date.date() if isinstance(payment.payment_date, datetime) else (payment.payment_date or date.today())
                new_je = await AccountServices.post_journal_entry(
                    db=db,
                    voucher_type_name="Receipt",
                    reference_id=payment.id,
                    reference_type="Payment",
                    entry_date=pay_date,
                    lines=[
                        JournalEntryLine(
                            ledger_id=cash_bank_ledger_id,
                            dr_cr="Dr",
                            amount=amt_dec,
                            narration=f"Updated customer receipt {rcpt_no} ({payment.payment_mode})"
                        ),
                        JournalEntryLine(
                            ledger_id=DEFAULT_SUNDRY_DEBTORS_LEDGER_ID,
                            dr_cr="Cr",
                            amount=amt_dec,
                            narration=f"Settlement from customer for receipt {rcpt_no}"
                        ),
                    ],
                    user_id=user_id,
                    narration=f"Updated journal entry for customer receipt {rcpt_no}",
                    branch_id=payment.invoice.branch_id if payment.invoice else (payment.customer.branch_id if payment.customer else None)
                )
                payment.journal_entry_id = new_je.id
                db.add(payment)

        if payment.invoice:
            invoice = payment.invoice
            q_rem = await db.execute(select(Payment).filter(Payment.invoice_id == invoice.id))
            all_payments = q_rem.scalars().all()
            total_paid = sum(p.amount_paid for p in all_payments)
            if total_paid >= invoice.total_amount:
                invoice.status = "Paid"
            elif total_paid > 0:
                invoice.status = "PartiallyPaid"
            else:
                invoice.status = "Unpaid"
            db.add(invoice)

        await db.commit()
        await db.refresh(payment)

        payment.customer_name = payment.customer.name if payment.customer else "Unknown"
        payment.invoice_number = payment.invoice.invoice_number if payment.invoice else None
        payment.receipt_number = payment.receipts[0].receipt_number if payment.receipts else None
        return payment

    @staticmethod
    async def list_payments(db: AsyncSession, customer_id: Optional[UUID] = None) -> List[Payment]:
        """List all customer payments with nested relationships resolved."""
        query = (
            select(Payment)
            .options(
                selectinload(Payment.customer),
                selectinload(Payment.invoice),
                selectinload(Payment.receipts)
            )
        )
        if customer_id:
            query = query.filter(Payment.customer_id == customer_id)
        
        query = query.order_by(Payment.payment_date.desc())
        
        result = await db.execute(query)
        payments = list(result.scalars().all())
        
        for p in payments:
            p.customer_name = p.customer.name if p.customer else "Unknown"
            p.invoice_number = p.invoice.invoice_number if p.invoice else None
            p.receipt_number = p.receipts[0].receipt_number if p.receipts else None
            
        return payments

    @staticmethod
    async def get_sales_order(db: AsyncSession, so_id: UUID) -> SalesOrder:
        """Fetch a single Sales Order with all relationships and dynamic properties populated."""
        stmt = (
            select(SalesOrder)
            .filter(SalesOrder.id == so_id)
            .options(
                selectinload(SalesOrder.customer),
                selectinload(SalesOrder.items).selectinload(SalesOrderItem.product)
            )
        )
        q = await db.execute(stmt)
        so = q.scalar_one_or_none()
        if not so:
            raise HTTPException(status_code=404, detail="Sales Order not found.")
        so.customer_name = so.customer.name if so.customer else "Unknown"
        so.customer_gstin = so.customer.gstin if so.customer else None
        so.customer_billing_address = so.customer.billing_address if so.customer else None
        so.customer_shipping_address = so.customer.shipping_address if so.customer else None
        for item in so.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
            item.hsn_code = item.product.hsn_code if item.product else ""
        return so

    @staticmethod
    async def get_invoice(db: AsyncSession, invoice_id: UUID) -> Invoice:
        """Fetch a single Invoice with all relationships and dynamic properties populated."""
        stmt = (
            select(Invoice)
            .filter(Invoice.id == invoice_id)
            .options(
                selectinload(Invoice.items).selectinload(InvoiceItem.product),
                selectinload(Invoice.sales_order).selectinload(SalesOrder.customer),
                selectinload(Invoice.payments),
                selectinload(Invoice.delivery_challan)
            )
        )
        q = await db.execute(stmt)
        inv = q.scalar_one_or_none()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found.")
        total_paid = sum([p.amount_paid for p in inv.payments]) if inv.payments else 0.0
        inv.outstanding_amount = max(0.0, inv.total_amount - total_paid)
        inv.delivery_challan_number = inv.delivery_challan.challan_number if inv.delivery_challan else None
        inv.sales_order_number = inv.sales_order.so_number if inv.sales_order else None
        if inv.sales_order and inv.sales_order.customer:
            inv.customer_name = inv.sales_order.customer.name
            inv.customer_id = inv.sales_order.customer.id
            inv.customer_gstin = inv.sales_order.customer.gstin
            inv.customer_email = inv.sales_order.customer.email
            inv.customer_billing_address = inv.sales_order.customer.billing_address
            inv.customer_shipping_address = inv.sales_order.customer.shipping_address
        else:
            inv.customer_name = "Unknown"
            inv.customer_id = None
            inv.customer_gstin = None
            inv.customer_email = None
            inv.customer_billing_address = None
            inv.customer_shipping_address = None
        for item in inv.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
            item.hsn_code = item.product.hsn_code if item.product else ""
        return inv

    @staticmethod
    async def get_purchase_order(db: AsyncSession, po_id: UUID) -> PurchaseOrder:
        """Fetch a single Purchase Order with all relationships and dynamic properties populated."""
        stmt = (
            select(PurchaseOrder)
            .filter(PurchaseOrder.id == po_id)
            .options(
                selectinload(PurchaseOrder.supplier),
                selectinload(PurchaseOrder.items).selectinload(PurchaseOrderItem.product),
                selectinload(PurchaseOrder.grns).selectinload(GRN.purchase_entries)
            )
        )
        q = await db.execute(stmt)
        o = q.scalar_one_or_none()
        if not o:
            raise HTTPException(status_code=404, detail="Purchase Order not found.")
        o.supplier_name = o.supplier.name if o.supplier else "Unknown"
        inv_nos = []
        for grn in o.grns:
            for pe in grn.purchase_entries:
                if pe.invoice_number:
                    inv_nos.append(pe.invoice_number)
        o.supplier_invoice_no = ", ".join(inv_nos) if inv_nos else None
        for item in o.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
            item.hsn_code = item.product.hsn_code if item.product else ""
        return o

    @staticmethod
    async def get_grn(db: AsyncSession, grn_id: UUID) -> GRN:
        """Fetch a single GRN with items and purchase order supplier populated."""
        stmt = (
            select(GRN)
            .filter(GRN.id == grn_id)
            .options(
                selectinload(GRN.items),
                selectinload(GRN.purchase_order).selectinload(PurchaseOrder.supplier)
            )
        )
        q = await db.execute(stmt)
        grn = q.scalar_one_or_none()
        if not grn:
            raise HTTPException(status_code=404, detail="GRN not found.")
        return grn

    @staticmethod
    async def get_purchase_entry(db: AsyncSession, bill_id: UUID) -> PurchaseEntry:
        """Fetch a single Purchase Entry Bill with all relationships populated."""
        stmt = (
            select(PurchaseEntry)
            .filter(PurchaseEntry.id == bill_id)
            .options(
                selectinload(PurchaseEntry.supplier),
                selectinload(PurchaseEntry.payments),
                selectinload(PurchaseEntry.payable_ledger),
                selectinload(PurchaseEntry.purchase_account),
                selectinload(PurchaseEntry.tax_ledger),
                selectinload(PurchaseEntry.journal_entry)
            )
        )
        q = await db.execute(stmt)
        o = q.scalar_one_or_none()
        if not o:
            raise HTTPException(status_code=404, detail="Purchase Entry bill not found.")
        total_paid = sum([p.amount_paid for p in o.payments]) if o.payments else 0.0
        o.outstanding_amount = max(0.0, o.total_amount - total_paid)
        o.supplier_name = o.supplier.name if o.supplier else "Unknown"
        return o

    @staticmethod
    async def cancel_sales_order(db: AsyncSession, so_id: UUID) -> SalesOrder:
        """Cancel a Sales Order if it has no active Tax Invoices."""
        q_so = await db.execute(
            select(SalesOrder)
            .filter(SalesOrder.id == so_id)
            .options(selectinload(SalesOrder.invoices))
        )
        so = q_so.scalar_one_or_none()
        if not so:
            raise HTTPException(status_code=404, detail="Sales Order not found.")
        
        # Check if invoices exist (excluding Cancelled ones)
        active_invoices = [inv for inv in so.invoices if inv.status != "Cancelled"]
        if active_invoices:
            raise HTTPException(status_code=400, detail="Cannot cancel Sales Order that has active Tax Invoices. Cancel the Invoices first.")
            
        so.status = "Cancelled"
        db.add(so)
        await db.commit()
        return await TxServices.get_sales_order(db, so.id)

    @staticmethod
    async def cancel_invoice(db: AsyncSession, invoice_id: UUID, user_id: UUID) -> Invoice:
        """Cancel a Tax Invoice, restore linked Sales Order to Draft, reverse stock changes, and reverse its JE."""
        q_inv = await db.execute(
            select(Invoice)
            .filter(Invoice.id == invoice_id)
            .options(selectinload(Invoice.payments))
        )
        inv = q_inv.scalar_one_or_none()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found.")
            
        if inv.payments:
            raise HTTPException(status_code=400, detail="Cannot cancel Invoice with recorded payments. Cancel/delete the payments first.")

        if inv.status == "Cancelled":
            return await TxServices.get_invoice(db, inv.id)
            
        inv.status = "Cancelled"
        db.add(inv)
        await TxServices._reverse_linked_journal(db, inv.journal_entry_id, user_id)
        
        # Reset linked sales order status to Draft so it can be re-invoiced
        if inv.sales_order_id:
            q_so = await db.execute(select(SalesOrder).filter(SalesOrder.id == inv.sales_order_id))
            so = q_so.scalar_one_or_none()
            if so:
                so.status = "Draft"
                db.add(so)
                
        # Reverse stock changes
        q_stock = await db.execute(
            select(StockTransaction).filter(
                StockTransaction.reference_type == "Invoice",
                StockTransaction.reference_id == invoice_id
            )
        )
        stock_txs = q_stock.scalars().all()
        for st in stock_txs:
            await TxServices.update_stock(
                db=db,
                product_id=st.product_id,
                branch_id=st.branch_id,
                qty_change=-st.qty,
                tx_type="In",
                ref_type="InvoiceCancel",
                ref_id=invoice_id,
                reason=f"Stock reversal for Cancelled Invoice {inv.invoice_number}"
            )
            
        await db.commit()
        return await TxServices.get_invoice(db, inv.id)

    @staticmethod
    async def cancel_purchase_order(db: AsyncSession, po_id: UUID) -> PurchaseOrder:
        """Cancel a Purchase Order if it has no active GRNs."""
        q_po = await db.execute(
            select(PurchaseOrder)
            .filter(PurchaseOrder.id == po_id)
            .options(selectinload(PurchaseOrder.grns))
        )
        po = q_po.scalar_one_or_none()
        if not po:
            raise HTTPException(status_code=404, detail="Purchase Order not found.")
            
        active_grns = [g for g in po.grns if g.status != "Cancelled"]
        if active_grns:
            raise HTTPException(status_code=400, detail="Cannot cancel Purchase Order with linked active GRNs. Cancel the GRNs first.")
            
        po.status = "Cancelled"
        db.add(po)
        await db.commit()
        return await TxServices.get_purchase_order(db, po.id)

    @staticmethod
    async def cancel_grn(db: AsyncSession, grn_id: UUID) -> GRN:
        """Cancel a GRN, restore linked Purchase Order to Draft, and reverse stock changes."""
        q_grn = await db.execute(
            select(GRN)
            .filter(GRN.id == grn_id)
            .options(selectinload(GRN.purchase_entries), selectinload(GRN.purchase_order))
        )
        grn = q_grn.scalar_one_or_none()
        if not grn:
            raise HTTPException(status_code=404, detail="GRN not found.")
            
        active_entries = [pe for pe in grn.purchase_entries if pe.status != "Cancelled"]
        if active_entries:
            raise HTTPException(status_code=400, detail="Cannot cancel GRN with linked active purchase bills. Cancel the bills first.")
            
        grn.status = "Cancelled"
        db.add(grn)
        
        # Reset linked PO status back to Draft
        if grn.purchase_order_id:
            q_po = await db.execute(select(PurchaseOrder).filter(PurchaseOrder.id == grn.purchase_order_id))
            po = q_po.scalar_one_or_none()
            if po:
                po.status = "Draft"
                db.add(po)
                
        # Reverse stock changes
        q_stock = await db.execute(
            select(StockTransaction).filter(
                StockTransaction.reference_type == "GRN",
                StockTransaction.reference_id == grn_id
            )
        )
        stock_txs = q_stock.scalars().all()
        for st in stock_txs:
            await TxServices.update_stock(
                db=db,
                product_id=st.product_id,
                branch_id=st.branch_id,
                qty_change=-st.qty,
                tx_type="Out",
                ref_type="GRNCancel",
                ref_id=grn_id,
                reason=f"Stock reversal for Cancelled GRN"
            )
            
        await db.commit()
        return await TxServices.get_grn(db, grn.id)

    @staticmethod
    async def cancel_purchase_entry(db: AsyncSession, bill_id: UUID, user_id: UUID) -> PurchaseEntry:
        """Cancel a Supplier Purchase Bill and reverse its linked Journal Entry."""
        q_bill = await db.execute(select(PurchaseEntry).filter(PurchaseEntry.id == bill_id))
        bill = q_bill.scalar_one_or_none()
        if not bill:
            raise HTTPException(status_code=404, detail="Purchase Entry bill not found.")

        if bill.status == "Cancelled":
            return await TxServices.get_purchase_entry(db, bill.id)
            
        bill.status = "Cancelled"
        db.add(bill)
        await TxServices._reverse_linked_journal(db, bill.journal_entry_id, user_id)
        await db.commit()
        return await TxServices.get_purchase_entry(db, bill.id)

    @staticmethod
    async def cancel_payment(db: AsyncSession, payment_id: UUID, user_id: UUID) -> None:
        """Cancel a Customer Payment collection and restore invoice status back to Unpaid/Partially Paid."""
        q_pay = await db.execute(
            select(Payment)
            .filter(Payment.id == payment_id)
            .options(selectinload(Payment.invoice))
        )
        payment = q_pay.scalar_one_or_none()
        if not payment:
            raise HTTPException(status_code=404, detail="Payment collection record not found.")
            
        invoice = payment.invoice
        branch_id = None
        if invoice and invoice.branch_id:
            branch_id = invoice.branch_id
        elif payment.customer_id:
            q_c = await db.execute(select(Customer).filter(Customer.id == payment.customer_id))
            customer = q_c.scalar_one_or_none()
            if customer:
                branch_id = customer.branch_id
        if not branch_id:
            q_br = await db.execute(select(Branch))
            first_br = q_br.scalars().first()
            if first_br:
                branch_id = first_br.id

        await TxServices._reverse_linked_journal(db, payment.journal_entry_id, user_id)
        await db.delete(payment)
        await db.flush()

        if branch_id:
            await TxServices.sync_branch_sequence(db, branch_id, "receipt")
        
        if invoice:
            # Recalculate remaining payments
            q_rem = await db.execute(select(Payment).filter(Payment.invoice_id == invoice.id))
            remaining = q_rem.scalars().all()
            total_paid = sum([p.amount_paid for p in remaining])
            
            if total_paid >= invoice.total_amount:
                invoice.status = "Paid"
            elif total_paid > 0:
                invoice.status = "PartiallyPaid"
            else:
                invoice.status = "Unpaid"
            db.add(invoice)
            
        await db.commit()

    @staticmethod
    async def list_outstanding_purchase_entries(db: AsyncSession) -> List[PurchaseEntry]:
        """Fetch all purchase entries/bills with outstanding balances (Unpaid/PartiallyPaid)."""
        stmt = (
            select(PurchaseEntry)
            .filter(PurchaseEntry.status.in_(["Unpaid", "PartiallyPaid"]))
            .options(selectinload(PurchaseEntry.supplier), selectinload(PurchaseEntry.payments))
        )
        query = await db.execute(stmt)
        entries = list(query.scalars().all())
        for pe in entries:
            total_paid = sum([p.amount_paid for p in pe.payments])
            pe.outstanding_amount = max(0.0, pe.total_amount - total_paid)
            pe.supplier_name = pe.supplier.name if pe.supplier else "Unknown"
        return entries

    @staticmethod
    async def record_vendor_payment(db: AsyncSession, payment_data: VendorPaymentCreate, user_id: UUID) -> VendorPayment:
        """Record a payment to a supplier and update the corresponding purchase entry/bill status."""
        bill = None
        if payment_data.purchase_entry_id:
            q_bill = await db.execute(
                select(PurchaseEntry)
                .filter(PurchaseEntry.id == payment_data.purchase_entry_id)
                .options(selectinload(PurchaseEntry.payments))
            )
            bill = q_bill.scalar_one_or_none()
            if not bill:
                raise HTTPException(status_code=404, detail="Purchase Entry bill not found.")

        # Create payment record
        payment = VendorPayment(
            id=uuid4(),
            supplier_id=payment_data.supplier_id,
            purchase_entry_id=payment_data.purchase_entry_id,
            payment_mode=payment_data.payment_mode,
            reference_number=payment_data.reference_number,
            amount_paid=payment_data.amount_paid,
            notes=payment_data.notes
        )
        if payment_data.payment_date:
            payment.payment_date = payment_data.payment_date
        db.add(payment)
        await db.flush()

        if bill:
            # Re-fetch payments to recalculate status
            q_rem = await db.execute(select(VendorPayment).filter(VendorPayment.purchase_entry_id == bill.id))
            remaining = q_rem.scalars().all()
            total_paid = sum([p.amount_paid for p in remaining])

            if total_paid >= bill.total_amount:
                bill.status = "Paid"
            elif total_paid > 0:
                bill.status = "PartiallyPaid"
            else:
                bill.status = "Unpaid"
            db.add(bill)

        # Auto-post balanced Payment Journal Entry (Dr Sundry Creditors -> Cr Cash/Bank)
        from decimal import Decimal
        from app.core.account_constants import DEFAULT_SUNDRY_CREDITORS_LEDGER_ID
        from app.services.account_services import AccountServices
        from app.schemas.accounts import JournalEntryLine

        amt_dec = Decimal(str(round(payment.amount_paid, 2)))
        if amt_dec > 0:
            payable_ledger_id = DEFAULT_SUNDRY_CREDITORS_LEDGER_ID
            q_sup = await db.execute(select(Supplier).filter(Supplier.id == payment.supplier_id))
            supplier = q_sup.scalar_one_or_none()
            if supplier and supplier.default_payable_ledger_id:
                payable_ledger_id = supplier.default_payable_ledger_id
            cash_bank_ledger_id = TxServices._resolve_payment_mode_ledger(payment.payment_mode)
            pay_date = payment.payment_date.date() if isinstance(payment.payment_date, datetime) else (payment.payment_date or date.today())
            bill_ref = f"bill {bill.invoice_number}" if bill else f"supplier {supplier.name if supplier else payment.supplier_id}"
            journal = await AccountServices.post_journal_entry(
                db=db,
                voucher_type_name="Payment",
                reference_id=payment.id,
                reference_type="VendorPayment",
                entry_date=pay_date,
                lines=[
                    JournalEntryLine(
                        ledger_id=payable_ledger_id,
                        dr_cr="Dr",
                        amount=amt_dec,
                        narration=f"Vendor payment for {bill_ref}"
                    ),
                    JournalEntryLine(
                        ledger_id=cash_bank_ledger_id,
                        dr_cr="Cr",
                        amount=amt_dec,
                        narration=f"Paid via {payment.payment_mode} for {bill_ref}"
                    ),
                ],
                user_id=user_id,
                narration=f"Journal entry for vendor payment ({bill_ref})",
                branch_id=bill.branch_id if bill else (supplier.branch_id if supplier else None)
            )
            payment.journal_entry_id = journal.id
            db.add(payment)

        await db.commit()

        # Re-fetch with relationships for serialization
        q_final = await db.execute(
            select(VendorPayment)
            .filter(VendorPayment.id == payment.id)
            .options(selectinload(VendorPayment.supplier), selectinload(VendorPayment.purchase_entry))
        )
        o = q_final.scalar_one()
        o.supplier_name = o.supplier.name if o.supplier else "Unknown"
        o.purchase_entry_number = o.purchase_entry.invoice_number if o.purchase_entry else None
        return o

    @staticmethod
    async def list_vendor_payments(db: AsyncSession, supplier_id: Optional[UUID] = None) -> List[VendorPayment]:
        """List recorded vendor payments."""
        stmt = select(VendorPayment).options(selectinload(VendorPayment.supplier), selectinload(VendorPayment.purchase_entry)).order_by(VendorPayment.created_at.desc())
        if supplier_id:
            stmt = stmt.filter(VendorPayment.supplier_id == supplier_id)
        query = await db.execute(stmt)
        payments = list(query.scalars().all())
        for p in payments:
            p.supplier_name = p.supplier.name if p.supplier else "Unknown"
            p.purchase_entry_number = p.purchase_entry.invoice_number if p.purchase_entry else None
        return payments

    @staticmethod
    async def cancel_vendor_payment(db: AsyncSession, payment_id: UUID, user_id: UUID) -> None:
        """Cancel a recorded vendor payment, reverse its JE, and restore purchase entry bill status."""
        q_pay = await db.execute(
            select(VendorPayment)
            .filter(VendorPayment.id == payment_id)
            .options(selectinload(VendorPayment.purchase_entry))
        )
        payment = q_pay.scalar_one_or_none()
        if not payment:
            raise HTTPException(status_code=404, detail="Vendor payment record not found.")

        bill = payment.purchase_entry
        await TxServices._reverse_linked_journal(db, payment.journal_entry_id, user_id)
        await db.delete(payment)
        await db.flush()

        if bill:
            q_rem = await db.execute(select(VendorPayment).filter(VendorPayment.purchase_entry_id == bill.id))
            remaining = q_rem.scalars().all()
            total_paid = sum([p.amount_paid for p in remaining])

            if total_paid >= bill.total_amount:
                bill.status = "Paid"
            elif total_paid > 0:
                bill.status = "PartiallyPaid"
            else:
                bill.status = "Unpaid"
            db.add(bill)

        # Auto-post balanced Payment Journal Entry (Dr Sundry Creditors -> Cr Cash/Bank)
        from decimal import Decimal
        from app.core.account_constants import DEFAULT_SUNDRY_CREDITORS_LEDGER_ID
        from app.services.account_services import AccountServices
        from app.schemas.accounts import JournalEntryLine

        amt_dec = Decimal(str(round(payment.amount_paid, 2)))
        if amt_dec > 0:
            payable_ledger_id = DEFAULT_SUNDRY_CREDITORS_LEDGER_ID
            q_sup = await db.execute(select(Supplier).filter(Supplier.id == payment.supplier_id))
            supplier = q_sup.scalar_one_or_none()
            if supplier and supplier.default_payable_ledger_id:
                payable_ledger_id = supplier.default_payable_ledger_id
            cash_bank_ledger_id = TxServices._resolve_payment_mode_ledger(payment.payment_mode)
            pay_date = payment.payment_date.date() if isinstance(payment.payment_date, datetime) else (payment.payment_date or date.today())
            bill_ref = f"bill {bill.invoice_number}" if bill else f"supplier {supplier.name if supplier else payment.supplier_id}"
            journal = await AccountServices.post_journal_entry(
                db=db,
                voucher_type_name="Payment",
                reference_id=payment.id,
                reference_type="VendorPayment",
                entry_date=pay_date,
                lines=[
                    JournalEntryLine(
                        ledger_id=payable_ledger_id,
                        dr_cr="Dr",
                        amount=amt_dec,
                        narration=f"Vendor payment for {bill_ref}"
                    ),
                    JournalEntryLine(
                        ledger_id=cash_bank_ledger_id,
                        dr_cr="Cr",
                        amount=amt_dec,
                        narration=f"Paid via {payment.payment_mode} for {bill_ref}"
                    ),
                ],
                user_id=user_id,
                narration=f"Journal entry for vendor payment ({bill_ref})",
                branch_id=bill.branch_id if bill else (supplier.branch_id if supplier else None)
            )
            payment.journal_entry_id = journal.id
            db.add(payment)

        await db.commit()

    # ==========================================
    # STOCK TRANSFER & DELIVERY CHALLAN SERVICES
    # ==========================================
    @staticmethod
    async def create_stock_transfer(db: AsyncSession, transfer_data: StockTransferCreate) -> StockTransfer:
        """Create a new stock transfer or customer delivery challan in Draft state."""
        if not transfer_data.destination_branch_id and not transfer_data.customer_id:
            raise HTTPException(status_code=400, detail="Either destination branch or customer must be specified.")
        if transfer_data.destination_branch_id and transfer_data.customer_id:
            raise HTTPException(status_code=400, detail="Cannot specify both destination branch and customer.")
        if transfer_data.destination_branch_id == transfer_data.source_branch_id:
            raise HTTPException(status_code=400, detail="Source and destination branches cannot be the same.")
            
        # Configurable challan / delivery challan number
        q_br = await db.execute(select(Branch).filter(Branch.id == transfer_data.source_branch_id))
        branch = q_br.scalar_one_or_none()
        if not branch:
            raise HTTPException(status_code=400, detail="Source branch not found.")
            
        challan_seq = await TxServices.get_next_sequence_number(db, branch, "challan")
        challan_no = f"{branch.challan_prefix}{challan_seq:05d}{branch.challan_suffix}"
        
        transfer = StockTransfer(
            source_branch_id=transfer_data.source_branch_id,
            destination_branch_id=transfer_data.destination_branch_id,
            customer_id=transfer_data.customer_id,
            challan_number=challan_no,
            status="Draft",
            notes=transfer_data.notes,
            total_amount=0.0,
            tax_amount=0.0,
            discount_amount=0.0,
            grand_total=0.0,
            gst_breakup={}
        )
        if transfer_data.date:
            transfer.date = transfer_data.date
        db.add(transfer)
        await db.flush()
        
        total_amount = 0.0
        tax_amount = 0.0
        discount_amount = 0.0
        
        for item in transfer_data.items:
            # Check if product exists
            q_p = await db.execute(select(Product).filter(Product.id == item.product_id))
            product = q_p.scalar_one_or_none()
            if not product:
                raise HTTPException(status_code=400, detail="Invalid product ID.")
                
            item_amount = item.qty * item.rate
            item_tax = (item_amount - item.discount_amount) * (item.tax_rate / 100)
            
            total_amount += item_amount
            tax_amount += item_tax
            discount_amount += item.discount_amount
            
            transfer_item = StockTransferItem(
                transfer_id=transfer.id,
                product_id=item.product_id,
                qty=item.qty,
                rate=item.rate,
                discount_amount=item.discount_amount,
                tax_rate=item.tax_rate,
                tax_amount=item_tax,
                amount=item_amount - item.discount_amount
            )
            db.add(transfer_item)
            
        # Calculate GST Breakup (Intra-state vs Inter-state)
        cgst = 0.0
        sgst = 0.0
        igst = 0.0
        
        q_src_br = await db.execute(select(Branch).filter(Branch.id == transfer_data.source_branch_id))
        src_branch = q_src_br.scalar_one_or_none()
        
        company_state = "22"
        if src_branch:
            q_comp = await db.execute(select(Company).filter(Company.id == src_branch.company_id))
            company = q_comp.scalar_one_or_none()
            if company:
                company_state = company.gstin[:2] if company.gstin else (company.state_code if company.state_code else "22")
                
        recipient_state = company_state
        if transfer_data.customer_id:
            q_cust = await db.execute(select(Customer).filter(Customer.id == transfer_data.customer_id))
            customer = q_cust.scalar_one_or_none()
            if customer and customer.gstin:
                recipient_state = customer.gstin[:2]
        elif transfer_data.destination_branch_id:
            q_dest_br = await db.execute(select(Branch).filter(Branch.id == transfer_data.destination_branch_id))
            dest_branch = q_dest_br.scalar_one_or_none()
            if dest_branch:
                q_dest_comp = await db.execute(select(Company).filter(Company.id == dest_branch.company_id))
                dest_company = q_dest_comp.scalar_one_or_none()
                if dest_company:
                    recipient_state = dest_company.gstin[:2] if dest_company.gstin else (dest_company.state_code if dest_company.state_code else company_state)

        if company_state == recipient_state:
            cgst = tax_amount / 2
            sgst = tax_amount / 2
        else:
            igst = tax_amount
            
        transfer.total_amount = total_amount
        transfer.tax_amount = tax_amount
        transfer.discount_amount = discount_amount
        transfer.grand_total = total_amount - discount_amount + tax_amount
        transfer.gst_breakup = {"cgst": cgst, "sgst": sgst, "igst": igst}
        
        db.add(transfer)
        await TxServices.sync_branch_sequence(db, branch.id, "challan")
        await db.commit()
        return await TxServices.get_stock_transfer(db, transfer.id)

    @staticmethod
    async def get_stock_transfer(db: AsyncSession, transfer_id: UUID) -> StockTransfer:
        stmt = (
            select(StockTransfer)
            .filter(StockTransfer.id == transfer_id)
            .options(
                selectinload(StockTransfer.source_branch),
                selectinload(StockTransfer.destination_branch),
                selectinload(StockTransfer.customer),
                selectinload(StockTransfer.items).selectinload(StockTransferItem.product)
            )
        )
        q = await db.execute(stmt)
        t = q.scalar_one_or_none()
        if not t:
            raise HTTPException(status_code=404, detail="Stock Transfer / Delivery Challan not found.")
            
        t.source_branch_name = t.source_branch.branch_name if t.source_branch else "Unknown"
        t.destination_branch_name = t.destination_branch.branch_name if t.destination_branch else None
        t.customer_name = t.customer.name if t.customer else None
        for item in t.items:
            item.product_name = item.product.name if item.product else "Unknown"
            item.sku = item.product.sku if item.product else ""
        return t

    @staticmethod
    async def list_stock_transfers(db: AsyncSession, branch_id: Optional[UUID] = None, customer_id: Optional[UUID] = None) -> List[StockTransfer]:
        stmt = (
            select(StockTransfer)
            .options(
                selectinload(StockTransfer.source_branch),
                selectinload(StockTransfer.destination_branch),
                selectinload(StockTransfer.customer),
                selectinload(StockTransfer.items).selectinload(StockTransferItem.product)
            )
            .order_by(StockTransfer.created_at.desc())
        )
        if branch_id:
            stmt = stmt.filter(
                (StockTransfer.source_branch_id == branch_id) |
                (StockTransfer.destination_branch_id == branch_id)
            )
        if customer_id:
            stmt = stmt.filter(StockTransfer.customer_id == customer_id)
            
        q = await db.execute(stmt)
        transfers = list(q.scalars().all())
        for t in transfers:
            t.source_branch_name = t.source_branch.branch_name if t.source_branch else "Unknown"
            t.destination_branch_name = t.destination_branch.branch_name if t.destination_branch else None
            t.customer_name = t.customer.name if t.customer else None
            for item in t.items:
                item.product_name = item.product.name if item.product else "Unknown"
                item.sku = item.product.sku if item.product else ""
        return transfers

    @staticmethod
    async def dispatch_stock_transfer(db: AsyncSession, transfer_id: UUID) -> StockTransfer:
        t = await TxServices.get_stock_transfer(db, transfer_id)
        if t.status != "Draft":
            raise HTTPException(status_code=400, detail="Only Draft transfers can be dispatched.")
            
        t.status = "Transferred"
        db.add(t)
        
        # Execute stock changes
        for item in t.items:
            # Decrease at source branch
            await TxServices.update_stock(
                db=db,
                product_id=item.product_id,
                branch_id=t.source_branch_id,
                qty_change=-item.qty,
                tx_type="Out",
                ref_type="StockTransfer",
                ref_id=t.id,
                reason=f"Stock transfer outbound (Challan: {t.challan_number})"
            )
            if t.destination_branch_id:
                # Increase at destination branch (if it's a branch transfer)
                await TxServices.update_stock(
                    db=db,
                    product_id=item.product_id,
                    branch_id=t.destination_branch_id,
                    qty_change=item.qty,
                    tx_type="In",
                    ref_type="StockTransfer",
                    ref_id=t.id,
                    reason=f"Stock transfer inbound (Challan: {t.challan_number})"
                )
            
        await db.commit()
        return await TxServices.get_stock_transfer(db, t.id)

    @staticmethod
    async def cancel_stock_transfer(db: AsyncSession, transfer_id: UUID) -> StockTransfer:
        t = await TxServices.get_stock_transfer(db, transfer_id)
        if t.status == "Cancelled":
            raise HTTPException(status_code=400, detail="Transfer is already cancelled.")
            
        # Check if any invoices are linked to this delivery challan
        q_inv = await db.execute(select(Invoice).filter(Invoice.delivery_challan_id == transfer_id, Invoice.status != "Cancelled"))
        active_invoices = q_inv.scalars().all()
        if active_invoices:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot cancel Delivery Challan because it is linked to active invoice(s): {', '.join([i.invoice_number for i in active_invoices])}"
            )
            
        old_status = t.status
        t.status = "Cancelled"
        db.add(t)
        
        # If it was already transferred, reverse the stock adjustment
        if old_status == "Transferred":
            for item in t.items:
                # Add back to source
                await TxServices.update_stock(
                    db=db,
                    product_id=item.product_id,
                    branch_id=t.source_branch_id,
                    qty_change=item.qty,
                    tx_type="In",
                    ref_type="StockTransferCancel",
                    ref_id=t.id,
                    reason=f"Stock transfer reversal/cancellation (Challan: {t.challan_number})"
                )
                if t.destination_branch_id:
                    # Remove from destination (if it was a branch transfer)
                    await TxServices.update_stock(
                        db=db,
                        product_id=item.product_id,
                        branch_id=t.destination_branch_id,
                        qty_change=-item.qty,
                        tx_type="Out",
                        ref_type="StockTransferCancel",
                        ref_id=t.id,
                        reason=f"Stock transfer reversal/cancellation (Challan: {t.challan_number})"
                    )
                
        source_branch_id = t.source_branch_id
        await db.flush()
        if source_branch_id:
            await TxServices.sync_branch_sequence(db, source_branch_id, "challan")
        await db.commit()
        return await TxServices.get_stock_transfer(db, t.id)

    @staticmethod
    async def delete_stock_transfer(db: AsyncSession, transfer_id: UUID) -> None:
        """Delete a Stock Transfer / Delivery Challan, reverse stock, and auto-sync sequence."""
        t = await TxServices.get_stock_transfer(db, transfer_id)
        if not t:
            raise HTTPException(status_code=404, detail="Stock transfer not found.")
            
        q_inv = await db.execute(select(Invoice).filter(Invoice.delivery_challan_id == transfer_id, Invoice.status != "Cancelled"))
        active_invoices = q_inv.scalars().all()
        if active_invoices:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot delete Delivery Challan because it is linked to active invoice(s): {', '.join([i.invoice_number for i in active_invoices])}"
            )
            
        source_branch_id = t.source_branch_id
        
        # If it was transferred, reverse stock
        if t.status == "Transferred":
            for item in t.items:
                await TxServices.update_stock(
                    db=db,
                    product_id=item.product_id,
                    branch_id=t.source_branch_id,
                    qty_change=item.qty,
                    tx_type="In",
                    ref_type="StockTransferDelete",
                    ref_id=t.id,
                    reason=f"Stock transfer deleted (Challan: {t.challan_number})"
                )
                if t.destination_branch_id:
                    await TxServices.update_stock(
                        db=db,
                        product_id=item.product_id,
                        branch_id=t.destination_branch_id,
                        qty_change=-item.qty,
                        tx_type="Out",
                        ref_type="StockTransferDelete",
                        ref_id=t.id,
                        reason=f"Stock transfer deleted (Challan: {t.challan_number})"
                    )

        await db.execute(sql_delete(StockTransferItem).filter(StockTransferItem.transfer_id == transfer_id))
        await db.delete(t)
        await db.flush()
        if source_branch_id:
            await TxServices.sync_branch_sequence(db, source_branch_id, "challan")
        await db.commit()

    @staticmethod
    async def delete_purchase_order(db: AsyncSession, po_id: UUID) -> None:
        """Delete purchase order and items, and auto-sync sequence."""
        from app.models.purchase import PurchaseOrderItem
        from sqlalchemy import delete
        q_po = await db.execute(select(PurchaseOrder).filter(PurchaseOrder.id == po_id))
        po = q_po.scalar_one_or_none()
        if not po:
            raise HTTPException(status_code=404, detail="Purchase Order not found.")
        branch_id = po.branch_id
        try:
            await db.execute(delete(PurchaseOrderItem).filter(PurchaseOrderItem.purchase_order_id == po_id))
            await db.delete(po)
            await db.flush()
            if branch_id:
                await TxServices.sync_branch_sequence(db, branch_id, "po")
            await db.commit()
        except Exception:
            await db.rollback()
            raise HTTPException(
                status_code=400,
                detail="Cannot delete Purchase Order. It may be referenced by active GRNs."
            )

    @staticmethod
    async def delete_grn(db: AsyncSession, grn_id: UUID) -> None:
        """Delete GRN, reverse stock transactions, reset PO status, and auto-sync sequence."""
        from app.models.purchase import GRNItem
        from sqlalchemy import delete
        q_grn = await db.execute(
            select(GRN)
            .filter(GRN.id == grn_id)
            .options(selectinload(GRN.purchase_entries), selectinload(GRN.purchase_order), selectinload(GRN.items))
        )
        grn = q_grn.scalar_one_or_none()
        if not grn:
            raise HTTPException(status_code=404, detail="GRN not found.")
            
        active_entries = [pe for pe in grn.purchase_entries if pe.status != "Cancelled"]
        if active_entries:
            raise HTTPException(status_code=400, detail="Cannot delete GRN with linked active purchase bills. Delete the bills first.")
            
        branch_id = grn.branch_id

        # Reset linked PO status back to Draft
        if grn.purchase_order:
            grn.purchase_order.status = "Draft"
            db.add(grn.purchase_order)
            
        # Reverse stock changes
        q_stock = await db.execute(
            select(StockTransaction).filter(
                StockTransaction.reference_type == "GRN",
                StockTransaction.reference_id == grn_id
            )
        )
        stock_txs = q_stock.scalars().all()
        for st in stock_txs:
            # Update live stock positions
            await TxServices.update_stock(
                db=db,
                product_id=st.product_id,
                branch_id=st.branch_id,
                qty_change=-st.qty,
                tx_type="Out",
                ref_type="GRN Delete",
                ref_id=grn_id,
                reason="GRN deleted"
            )
            await db.delete(st)
            
        try:
            await db.execute(delete(GRNItem).filter(GRNItem.grn_id == grn_id))
            await db.delete(grn)
            await db.flush()
            if branch_id:
                await TxServices.sync_branch_sequence(db, branch_id, "grn")
            await db.commit()
        except Exception:
            await db.rollback()
            raise HTTPException(status_code=400, detail="Failed to delete GRN due to database constraints.")

    @staticmethod
    async def delete_purchase_entry(db: AsyncSession, bill_id: UUID) -> None:
        """Delete purchase entry and linked journal entry."""
        q_pe = await db.execute(
            select(PurchaseEntry)
            .filter(PurchaseEntry.id == bill_id)
            .options(selectinload(PurchaseEntry.payments))
        )
        pe = q_pe.scalar_one_or_none()
        if not pe:
            raise HTTPException(status_code=404, detail="Purchase Bill not found.")
            
        active_payments = [p for p in pe.payments if p.status != "Cancelled"]
        if active_payments:
            raise HTTPException(status_code=400, detail="Cannot delete Purchase Bill with linked active payments. Delete the payments first.")
            
        # Delete linked Journal Entry
        if pe.journal_entry_id:
            from app.models.accounts import JournalEntry, JournalLine
            q_je = await db.execute(
                select(JournalEntry)
                .filter(JournalEntry.id == pe.journal_entry_id)
                .options(selectinload(JournalEntry.lines))
            )
            je = q_je.scalar_one_or_none()
            if je:
                for line in je.lines:
                    await db.delete(line)
                await db.delete(je)
                
        await db.delete(pe)
        await db.commit()

    @staticmethod
    async def delete_sales_order(db: AsyncSession, so_id: UUID) -> None:
        """Delete sales order and its items, and auto-sync sequence."""
        from app.models.sales import SalesOrderItem
        from sqlalchemy import delete
        q_so = await db.execute(
            select(SalesOrder)
            .filter(SalesOrder.id == so_id)
            .options(selectinload(SalesOrder.invoices))
        )
        so = q_so.scalar_one_or_none()
        if not so:
            raise HTTPException(status_code=404, detail="Sales Order not found.")
            
        active_invoices = [inv for inv in so.invoices if inv.status != "Cancelled"]
        if active_invoices:
            raise HTTPException(status_code=400, detail="Cannot delete Sales Order with linked active invoices. Delete the invoices first.")
            
        branch_id = so.branch_id
        try:
            await db.execute(delete(SalesOrderItem).filter(SalesOrderItem.sales_order_id == so_id))
            await db.delete(so)
            await db.flush()
            if branch_id:
                await TxServices.sync_branch_sequence(db, branch_id, "so")
            await db.commit()
        except Exception:
            await db.rollback()
            raise HTTPException(status_code=400, detail="Cannot delete Sales Order due to database constraints.")

    @staticmethod
    async def delete_invoice(db: AsyncSession, invoice_id: UUID, user_id: UUID) -> None:
        """Delete invoice, reverse stock, reset sales order status, and auto-sync sequence."""
        from app.models.sales import InvoiceItem
        from sqlalchemy import delete
        q_inv = await db.execute(
            select(Invoice)
            .filter(Invoice.id == invoice_id)
            .options(selectinload(Invoice.payments), selectinload(Invoice.items))
        )
        inv = q_inv.scalar_one_or_none()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found.")
            
        if inv.payments:
            raise HTTPException(status_code=400, detail="Cannot delete Invoice with recorded payments. Delete the payments first.")
            
        branch_id = inv.branch_id

        # Reset linked sales order status to Draft so it can be re-invoiced
        if inv.sales_order_id:
            q_so = await db.execute(select(SalesOrder).filter(SalesOrder.id == inv.sales_order_id))
            so = q_so.scalar_one_or_none()
            if so:
                so.status = "Draft"
                db.add(so)
                
        # Reverse stock changes
        q_stock = await db.execute(
            select(StockTransaction).filter(
                StockTransaction.reference_type == "Invoice",
                StockTransaction.reference_id == invoice_id
            )
        )
        stock_txs = q_stock.scalars().all()
        for st in stock_txs:
            await TxServices.update_stock(
                db=db,
                product_id=st.product_id,
                branch_id=st.branch_id,
                qty_change=-st.qty,
                tx_type="In",
                ref_type="Invoice Delete",
                ref_id=invoice_id,
                reason="Invoice deleted"
            )
            await db.delete(st)
            
        await TxServices._reverse_linked_journal(db, inv.journal_entry_id, user_id)
        try:
            await db.execute(delete(InvoiceItem).filter(InvoiceItem.invoice_id == invoice_id))
            await db.delete(inv)
            await db.flush()
            if branch_id:
                await TxServices.sync_branch_sequence(db, branch_id, "invoice")
            await db.commit()
        except Exception:
            await db.rollback()
            raise HTTPException(status_code=400, detail="Failed to delete Invoice due to database constraints.")

    # ==========================================
    # CREDIT NOTE SERVICES (Sales Returns)
    # ==========================================
    @staticmethod
    async def create_credit_note(db: AsyncSession, cn_data: CreditNoteCreate, user_id: UUID) -> CreditNote:
        """Create a Credit Note against a Tax Invoice. Restores stock and reduces invoice outstanding."""
        # 1. Get branch for auto-number
        q_br = await db.execute(select(Branch).filter(Branch.id == cn_data.branch_id))
        branch = q_br.scalar_one_or_none()
        if not branch:
            raise HTTPException(status_code=400, detail="Branch not found.")

        cn_seq = await TxServices.get_next_sequence_number(db, branch, "cn")
        cn_no = f"{branch.cn_prefix}{cn_seq:05d}{branch.cn_suffix}"

        # 2. Optionally fetch linked invoice
        invoice = None
        if cn_data.invoice_id:
            q_inv = await db.execute(
                select(Invoice)
                .filter(Invoice.id == cn_data.invoice_id)
                .options(selectinload(Invoice.items).selectinload(InvoiceItem.product))
            )
            invoice = q_inv.scalar_one_or_none()
            if not invoice:
                raise HTTPException(status_code=404, detail="Linked Invoice not found.")

        # 3. Create CreditNote header
        cn = CreditNote(
            invoice_id=cn_data.invoice_id,
            branch_id=cn_data.branch_id,
            credit_note_number=cn_no,
            reason=cn_data.reason,
            subtotal=0.0,
            tax_amount=0.0,
            total_amount=0.0,
            status="Issued"
        )
        if cn_data.date:
            cn.date = cn_data.date
        db.add(cn)
        await db.flush()

        subtotal = 0.0
        tax_amount = 0.0

        # 4. Create line items and restore stock
        for item in cn_data.items:
            q_p = await db.execute(select(Product).filter(Product.id == item.product_id))
            product = q_p.scalar_one_or_none()
            if not product:
                raise HTTPException(status_code=400, detail=f"Product {item.product_id} not found.")

            item_amount = item.qty * item.rate
            item_tax = item_amount * (item.tax_rate / 100)
            subtotal += item_amount
            tax_amount += item_tax

            cn_item = CreditNoteItem(
                credit_note_id=cn.id,
                product_id=item.product_id,
                qty=item.qty,
                rate=item.rate,
                tax_rate=item.tax_rate,
                tax_amount=item_tax,
                amount=item_amount
            )
            db.add(cn_item)

            # Restore stock (goods returned from customer)
            await TxServices.update_stock(
                db=db,
                product_id=item.product_id,
                branch_id=cn_data.branch_id,
                qty_change=item.qty,
                tx_type="In",
                ref_type="Credit Note",
                ref_id=cn.id,
                reason=cn_data.reason or "Customer return"
            )

        cn.subtotal = subtotal
        cn.tax_amount = tax_amount
        cn.total_amount = subtotal + tax_amount
        db.add(cn)

        # 5. Reduce linked invoice outstanding
        if invoice:
            invoice.total_amount = max(0.0, invoice.total_amount - cn.total_amount)
            # Recompute status
            paid_q = await db.execute(
                select(Payment).filter(Payment.invoice_id == invoice.id)
            )
            payments = paid_q.scalars().all()
            total_paid = sum(p.amount_paid for p in payments)
            if total_paid >= invoice.total_amount:
                invoice.status = "Paid"
            elif total_paid > 0:
                invoice.status = "PartiallyPaid"
            else:
                invoice.status = "Unpaid"
            db.add(invoice)

        await TxServices.sync_branch_sequence(db, branch.id, "cn")

        # Auto-post balanced Credit Note Journal Entry (Dr Sales + GST Output split -> Cr Sundry Debtors)
        from decimal import Decimal
        from app.core.account_constants import (
            DEFAULT_SUNDRY_DEBTORS_LEDGER_ID,
            DEFAULT_SALES_LEDGER_ID,
            DEFAULT_GST_OUTPUT_LEDGER_ID,
            DEFAULT_CGST_OUTPUT_LEDGER_ID,
            DEFAULT_SGST_OUTPUT_LEDGER_ID,
            DEFAULT_IGST_OUTPUT_LEDGER_ID,
        )
        from app.services.account_services import AccountServices
        from app.schemas.accounts import JournalEntryLine

        subtotal_dec = Decimal(str(round(cn.subtotal, 2))) if cn.subtotal > 0 else Decimal("0.00")
        tax_dec = Decimal(str(round(cn.tax_amount, 2))) if cn.tax_amount > 0 else Decimal("0.00")
        total_dec = Decimal(str(round(cn.total_amount, 2))) if cn.total_amount > 0 else Decimal("0.00")
        dr_sum = subtotal_dec + tax_dec
        if dr_sum > 0 and (total_dec == Decimal("0.00") or abs(total_dec - dr_sum) <= Decimal("1.00")):
            total_dec = dr_sum

        cn_interstate = False
        if invoice and isinstance(invoice.gst_breakup, dict):
            cn_interstate = float(invoice.gst_breakup.get("igst") or 0) > 0

        cn_lines = []
        if subtotal_dec > 0:
            cn_lines.append(
                JournalEntryLine(
                    ledger_id=DEFAULT_SALES_LEDGER_ID,
                    dr_cr="Dr",
                    amount=subtotal_dec,
                    narration=f"Sales return for credit note {cn_no}"
                )
            )
        if tax_dec > 0:
            if cn_interstate:
                cn_lines.append(
                    JournalEntryLine(
                        ledger_id=DEFAULT_IGST_OUTPUT_LEDGER_ID,
                        dr_cr="Dr",
                        amount=tax_dec,
                        narration=f"IGST output reversal for credit note {cn_no}"
                    )
                )
            else:
                half_tax = (tax_dec / Decimal("2")).quantize(Decimal("0.01"))
                other_half = tax_dec - half_tax
                if half_tax > 0:
                    cn_lines.append(
                        JournalEntryLine(
                            ledger_id=DEFAULT_CGST_OUTPUT_LEDGER_ID,
                            dr_cr="Dr",
                            amount=half_tax,
                            narration=f"CGST output reversal for credit note {cn_no}"
                        )
                    )
                if other_half > 0:
                    cn_lines.append(
                        JournalEntryLine(
                            ledger_id=DEFAULT_SGST_OUTPUT_LEDGER_ID,
                            dr_cr="Dr",
                            amount=other_half,
                            narration=f"SGST output reversal for credit note {cn_no}"
                        )
                    )
        if total_dec > 0:
            cn_lines.append(
                JournalEntryLine(
                    ledger_id=DEFAULT_SUNDRY_DEBTORS_LEDGER_ID,
                    dr_cr="Cr",
                    amount=total_dec,
                    narration=f"Customer credit for credit note {cn_no}"
                )
            )

        if cn_lines:
            cn_date = cn.date.date() if isinstance(cn.date, datetime) else (cn.date or date.today())
            journal = await AccountServices.post_journal_entry(
                db=db,
                voucher_type_name="Credit Note",
                reference_id=cn.id,
                reference_type="CreditNote",
                entry_date=cn_date,
                lines=cn_lines,
                user_id=user_id,
                narration=f"Journal entry for credit note {cn_no}",
                branch_id=cn.branch_id
            )
            cn.journal_entry_id = journal.id
            db.add(cn)

        await db.commit()

        # 6. Re-fetch with full relationships
        q_final = await db.execute(
            select(CreditNote)
            .filter(CreditNote.id == cn.id)
            .options(
                selectinload(CreditNote.invoice).selectinload(Invoice.sales_order).selectinload(SalesOrder.customer),
                selectinload(CreditNote.items).selectinload(CreditNoteItem.product)
            )
        )
        result = q_final.scalar_one()
        # Populate computed fields
        if result.invoice:
            result.invoice_number = result.invoice.invoice_number
            if result.invoice.sales_order and result.invoice.sales_order.customer:
                result.customer_name = result.invoice.sales_order.customer.name
                result.customer_id = result.invoice.sales_order.customer.id
                result.customer_gstin = result.invoice.sales_order.customer.gstin
                result.customer_billing_address = result.invoice.sales_order.customer.billing_address
                result.customer_shipping_address = result.invoice.sales_order.customer.shipping_address
        for it in result.items:
            it.product_name = it.product.name if it.product else "Unknown"
            it.sku = it.product.sku if it.product else ""
        return result

    @staticmethod
    async def list_credit_notes(db: AsyncSession, branch_id: Optional[UUID] = None) -> list:
        """List all Credit Notes with invoice and item details."""
        q = select(CreditNote).options(
            selectinload(CreditNote.invoice).selectinload(Invoice.sales_order).selectinload(SalesOrder.customer),
            selectinload(CreditNote.invoice).selectinload(Invoice.delivery_challan).selectinload(StockTransfer.customer),
            selectinload(CreditNote.items).selectinload(CreditNoteItem.product)
        )
        if branch_id:
            q = q.filter(CreditNote.branch_id == branch_id)
        q = q.order_by(CreditNote.date.desc())
        result = await db.execute(q)
        cns = result.scalars().all()
        for cn in cns:
            cn.invoice_number = None
            cn.customer_name = "Walk-in Customer"
            cn.customer_id = None
            cn.customer_gstin = None
            cn.customer_billing_address = None
            cn.customer_shipping_address = None
            if cn.invoice:
                cn.invoice_number = cn.invoice.invoice_number
                cust = None
                if cn.invoice.sales_order and cn.invoice.sales_order.customer:
                    cust = cn.invoice.sales_order.customer
                elif cn.invoice.delivery_challan and cn.invoice.delivery_challan.customer:
                    cust = cn.invoice.delivery_challan.customer
                if cust:
                    cn.customer_name = cust.name
                    cn.customer_id = cust.id
                    cn.customer_gstin = cust.gstin
                    cn.customer_billing_address = cust.billing_address
                    cn.customer_shipping_address = cust.shipping_address
            for it in cn.items:
                it.product_name = it.product.name if it.product else "Unknown"
                it.sku = it.product.sku if it.product else ""
        return cns

    @staticmethod
    async def delete_credit_note(db: AsyncSession, cn_id: UUID, user_id: UUID) -> None:
        """Cancel/delete a Credit Note, reversing stock and invoice adjustments."""
        from sqlalchemy import delete as sql_delete
        q = await db.execute(
            select(CreditNote)
            .filter(CreditNote.id == cn_id)
            .options(selectinload(CreditNote.items), selectinload(CreditNote.invoice))
        )
        cn = q.scalar_one_or_none()
        if not cn:
            raise HTTPException(status_code=404, detail="Credit Note not found.")

        # Reverse stock
        for item in cn.items:
            await TxServices.update_stock(
                db=db,
                product_id=item.product_id,
                branch_id=cn.branch_id,
                qty_change=-item.qty,
                tx_type="Out",
                ref_type="Credit Note Cancel",
                ref_id=cn_id,
                reason="Credit Note cancelled"
            )

        # Restore invoice total
        if cn.invoice:
            cn.invoice.total_amount += cn.total_amount
            cn.invoice.status = "Unpaid"
            db.add(cn.invoice)

        branch_id = cn.branch_id
        await TxServices._reverse_linked_journal(db, cn.journal_entry_id, user_id)
        await db.execute(sql_delete(CreditNoteItem).filter(CreditNoteItem.credit_note_id == cn_id))
        await db.delete(cn)
        await db.flush()
        if branch_id:
            await TxServices.sync_branch_sequence(db, branch_id, "cn")
        await db.commit()

    # ==========================================
    # DEBIT NOTE SERVICES (Purchase Returns)
    # ==========================================
    @staticmethod
    async def create_debit_note(db: AsyncSession, dn_data: DebitNoteCreate, user_id: UUID) -> DebitNote:
        """Create a Debit Note against a Purchase Bill. Removes stock and reduces bill outstanding."""
        # 1. Get branch for auto-number
        q_br = await db.execute(select(Branch).filter(Branch.id == dn_data.branch_id))
        branch = q_br.scalar_one_or_none()
        if not branch:
            raise HTTPException(status_code=400, detail="Branch not found.")

        dn_seq = await TxServices.get_next_sequence_number(db, branch, "dn")
        dn_no = f"{branch.dn_prefix}{dn_seq:05d}{branch.dn_suffix}"

        # 2. Optionally fetch linked purchase entry
        purchase_entry = None
        if dn_data.purchase_entry_id:
            q_pe = await db.execute(
                select(PurchaseEntry).filter(PurchaseEntry.id == dn_data.purchase_entry_id)
            )
            purchase_entry = q_pe.scalar_one_or_none()
            if not purchase_entry:
                raise HTTPException(status_code=404, detail="Linked Purchase Bill not found.")

        # 3. Create DebitNote header
        dn = DebitNote(
            purchase_entry_id=dn_data.purchase_entry_id,
            supplier_id=dn_data.supplier_id,
            branch_id=dn_data.branch_id,
            debit_note_number=dn_no,
            reason=dn_data.reason,
            subtotal=0.0,
            tax_amount=0.0,
            total_amount=0.0,
            status="Issued"
        )
        if dn_data.date:
            dn.date = dn_data.date
        db.add(dn)
        await db.flush()

        subtotal = 0.0
        tax_amount = 0.0

        # 4. Create line items and remove stock
        for item in dn_data.items:
            q_p = await db.execute(select(Product).filter(Product.id == item.product_id))
            product = q_p.scalar_one_or_none()
            if not product:
                raise HTTPException(status_code=400, detail=f"Product {item.product_id} not found.")

            item_amount = item.qty * item.rate
            item_tax = item_amount * (item.tax_rate / 100)
            subtotal += item_amount
            tax_amount += item_tax

            dn_item = DebitNoteItem(
                debit_note_id=dn.id,
                product_id=item.product_id,
                qty=item.qty,
                rate=item.rate,
                tax_rate=item.tax_rate,
                tax_amount=item_tax,
                amount=item_amount
            )
            db.add(dn_item)

            # Remove stock (goods going back to supplier)
            await TxServices.update_stock(
                db=db,
                product_id=item.product_id,
                branch_id=dn_data.branch_id,
                qty_change=-item.qty,
                tx_type="Out",
                ref_type="Debit Note",
                ref_id=dn.id,
                reason=dn_data.reason or "Supplier return"
            )

        dn.subtotal = subtotal
        dn.tax_amount = tax_amount
        dn.total_amount = subtotal + tax_amount
        db.add(dn)

        # 5. Reduce linked purchase entry outstanding
        if purchase_entry:
            purchase_entry.total_amount = max(0.0, purchase_entry.total_amount - dn.total_amount)
            # Recompute status
            paid_q = await db.execute(
                select(VendorPayment).filter(VendorPayment.purchase_entry_id == purchase_entry.id)
            )
            payments = paid_q.scalars().all()
            total_paid = sum(p.amount_paid for p in payments)
            if total_paid >= purchase_entry.total_amount:
                purchase_entry.status = "Paid"
            elif total_paid > 0:
                purchase_entry.status = "PartiallyPaid"
            else:
                purchase_entry.status = "Unpaid"
            db.add(purchase_entry)

        await TxServices.sync_branch_sequence(db, branch.id, "dn")

        # Auto-post balanced Debit Note Journal Entry (Dr Sundry Creditors -> Cr Purchase + GST Input split)
        from decimal import Decimal
        from app.core.account_constants import (
            DEFAULT_SUNDRY_CREDITORS_LEDGER_ID,
            DEFAULT_PURCHASE_LEDGER_ID,
            DEFAULT_GST_INPUT_LEDGER_ID,
            DEFAULT_CGST_INPUT_LEDGER_ID,
            DEFAULT_SGST_INPUT_LEDGER_ID,
            DEFAULT_IGST_INPUT_LEDGER_ID,
        )
        from app.services.account_services import AccountServices
        from app.schemas.accounts import JournalEntryLine

        payable_ledger_id = DEFAULT_SUNDRY_CREDITORS_LEDGER_ID
        q_sup = await db.execute(select(Supplier).filter(Supplier.id == dn.supplier_id))
        supplier = q_sup.scalar_one_or_none()
        if supplier and supplier.default_payable_ledger_id:
            payable_ledger_id = supplier.default_payable_ledger_id

        dn_interstate = False
        if purchase_entry and (purchase_entry.igst_amount or 0) > 0:
            dn_interstate = True

        subtotal_dec = Decimal(str(round(dn.subtotal, 2))) if dn.subtotal > 0 else Decimal("0.00")
        tax_dec = Decimal(str(round(dn.tax_amount, 2))) if dn.tax_amount > 0 else Decimal("0.00")
        total_dec = Decimal(str(round(dn.total_amount, 2))) if dn.total_amount > 0 else Decimal("0.00")
        cr_sum = subtotal_dec + tax_dec
        if cr_sum > 0 and (total_dec == Decimal("0.00") or abs(total_dec - cr_sum) <= Decimal("1.00")):
            total_dec = cr_sum

        dn_lines = []
        if total_dec > 0:
            dn_lines.append(
                JournalEntryLine(
                    ledger_id=payable_ledger_id,
                    dr_cr="Dr",
                    amount=total_dec,
                    narration=f"Supplier debit for debit note {dn_no}"
                )
            )
        if subtotal_dec > 0:
            dn_lines.append(
                JournalEntryLine(
                    ledger_id=DEFAULT_PURCHASE_LEDGER_ID,
                    dr_cr="Cr",
                    amount=subtotal_dec,
                    narration=f"Purchase return for debit note {dn_no}"
                )
            )
        if tax_dec > 0:
            if dn_interstate:
                dn_lines.append(
                    JournalEntryLine(
                        ledger_id=DEFAULT_IGST_INPUT_LEDGER_ID,
                        dr_cr="Cr",
                        amount=tax_dec,
                        narration=f"IGST input reversal for debit note {dn_no}"
                    )
                )
            else:
                half_tax = (tax_dec / Decimal("2")).quantize(Decimal("0.01"))
                other_half = tax_dec - half_tax
                if half_tax > 0:
                    dn_lines.append(
                        JournalEntryLine(
                            ledger_id=DEFAULT_CGST_INPUT_LEDGER_ID,
                            dr_cr="Cr",
                            amount=half_tax,
                            narration=f"CGST input reversal for debit note {dn_no}"
                        )
                    )
                if other_half > 0:
                    dn_lines.append(
                        JournalEntryLine(
                            ledger_id=DEFAULT_SGST_INPUT_LEDGER_ID,
                            dr_cr="Cr",
                            amount=other_half,
                            narration=f"SGST input reversal for debit note {dn_no}"
                        )
                    )

        if dn_lines:
            dn_date = dn.date.date() if isinstance(dn.date, datetime) else (dn.date or date.today())
            journal = await AccountServices.post_journal_entry(
                db=db,
                voucher_type_name="Debit Note",
                reference_id=dn.id,
                reference_type="DebitNote",
                entry_date=dn_date,
                lines=dn_lines,
                user_id=user_id,
                narration=f"Journal entry for debit note {dn_no}",
                branch_id=dn.branch_id
            )
            dn.journal_entry_id = journal.id
            db.add(dn)

        await db.commit()

        # 6. Re-fetch with full relationships
        q_final = await db.execute(
            select(DebitNote)
            .filter(DebitNote.id == dn.id)
            .options(
                selectinload(DebitNote.supplier),
                selectinload(DebitNote.purchase_entry),
                selectinload(DebitNote.items).selectinload(DebitNoteItem.product)
            )
        )
        result = q_final.scalar_one()
        result.supplier_name = result.supplier.name if result.supplier else "Unknown"
        if result.supplier:
            result.supplier_gstin = result.supplier.gstin
            result.supplier_address = result.supplier.address
            result.supplier_phone = result.supplier.phone
        if result.purchase_entry:
            result.purchase_entry_number = result.purchase_entry.invoice_number
        for it in result.items:
            it.product_name = it.product.name if it.product else "Unknown"
            it.sku = it.product.sku if it.product else ""
        return result

    @staticmethod
    async def list_debit_notes(db: AsyncSession, supplier_id: Optional[UUID] = None) -> list:
        """List all Debit Notes with supplier and item details."""
        q = select(DebitNote).options(
            selectinload(DebitNote.supplier),
            selectinload(DebitNote.purchase_entry),
            selectinload(DebitNote.items).selectinload(DebitNoteItem.product)
        )
        if supplier_id:
            q = q.filter(DebitNote.supplier_id == supplier_id)
        q = q.order_by(DebitNote.date.desc())
        result = await db.execute(q)
        dns = result.scalars().all()
        for dn in dns:
            dn.supplier_name = dn.supplier.name if dn.supplier else "Unknown"
            if dn.supplier:
                dn.supplier_gstin = dn.supplier.gstin
                dn.supplier_address = dn.supplier.address
                dn.supplier_phone = dn.supplier.phone
            if dn.purchase_entry:
                dn.purchase_entry_number = dn.purchase_entry.invoice_number
            for it in dn.items:
                it.product_name = it.product.name if it.product else "Unknown"
                it.sku = it.product.sku if it.product else ""
        return dns

    @staticmethod
    async def delete_debit_note(db: AsyncSession, dn_id: UUID, user_id: UUID) -> None:
        """Cancel/delete a Debit Note, reversing stock and purchase bill adjustments."""
        from sqlalchemy import delete as sql_delete
        q = await db.execute(
            select(DebitNote)
            .filter(DebitNote.id == dn_id)
            .options(selectinload(DebitNote.items), selectinload(DebitNote.purchase_entry))
        )
        dn = q.scalar_one_or_none()
        if not dn:
            raise HTTPException(status_code=404, detail="Debit Note not found.")

        # Reverse stock removal
        for item in dn.items:
            await TxServices.update_stock(
                db=db,
                product_id=item.product_id,
                branch_id=dn.branch_id,
                qty_change=item.qty,
                tx_type="In",
                ref_type="Debit Note Cancel",
                ref_id=dn_id,
                reason="Debit Note cancelled"
            )

        # Restore purchase entry total
        if dn.purchase_entry:
            dn.purchase_entry.total_amount += dn.total_amount
            dn.purchase_entry.status = "Unpaid"
            db.add(dn.purchase_entry)

        branch_id = dn.branch_id
        await TxServices._reverse_linked_journal(db, dn.journal_entry_id, user_id)
        await db.execute(sql_delete(DebitNoteItem).filter(DebitNoteItem.debit_note_id == dn_id))
        await db.delete(dn)
        await db.flush()
        if branch_id:
            await TxServices.sync_branch_sequence(db, branch_id, "dn")
        await db.commit()
