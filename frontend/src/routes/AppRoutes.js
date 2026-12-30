import React from 'react';
import { Routes, Route, Navigate } from 'react-router-dom';

// Layouts
import AuthLayout from '../layouts/AuthLayout';
import AppLayout from '../layouts/AppLayout';
import ProtectedRoute from './ProtectedRoute';

// Pages
import Login from '../pages/Login';
import Dashboard from '../pages/Dashboard';

// Masters Module Pages
import Customers from '../pages/Masters/Customers';
import Suppliers from '../pages/Masters/Suppliers';
import Products from '../pages/Masters/Products';
import UnitsOfMeasure from '../pages/Masters/UnitsOfMeasure';

// Transactions Module Pages
import Purchase from '../pages/Transactions/Purchase';
import Inventory from '../pages/Transactions/Inventory';
import Sales from '../pages/Transactions/Sales';
import Payments from '../pages/Transactions/Payments';
import Receipts from '../pages/Transactions/Receipts';
import CustomerLedger from '../pages/Transactions/CustomerLedger';
import SupplierLedger from '../pages/Transactions/SupplierLedger';
import VendorPayments from '../pages/Transactions/VendorPayments';

// Reports Module Pages
import ReportsDashboard from '../pages/Reports/ReportsDashboard';
import SalesReport from '../pages/Reports/SalesReport';
import InventoryReport from '../pages/Reports/InventoryReport';
import PurchaseReport from '../pages/Reports/PurchaseReport';
import ExcelSalesSummary from '../pages/Reports/ExcelSalesSummary';

// Admin Module Pages
import CompanyConfig from '../pages/Admin/CompanyConfig';
import Branches from '../pages/Admin/Branches';
import UsersAndRoles from '../pages/Admin/UsersAndRoles';
import BackupRestore from '../pages/Admin/BackupRestore';

// Accounts Module Pages
import ChartOfAccounts from '../pages/Accounts/ChartOfAccounts';
import VoucherTypes from '../pages/Accounts/VoucherTypes';
import TrialBalance from '../pages/Accounts/TrialBalance';
import GeneralLedger from '../pages/Accounts/GeneralLedger';
import DayBook from '../pages/Accounts/DayBook';
import PurchaseRegister from '../pages/Accounts/PurchaseRegister';
import SalesRegister from '../pages/Accounts/SalesRegister';
import BalanceSheet from '../pages/Accounts/BalanceSheet';
import ProfitLoss from '../pages/Accounts/ProfitLoss';
import CashFlow from '../pages/Accounts/CashFlow';
import GstReturns from '../pages/Accounts/GstReturns';
import TdsPayable from '../pages/Accounts/TdsPayable';
import AuditTrail from '../pages/Accounts/AuditTrail';
import CashBankBooks from '../pages/Accounts/CashBankBooks';
import JournalRegister from '../pages/Accounts/JournalRegister';

const AppRoutes = () => {
  return (
    <Routes>
      {/* Public Auth Routes */}
      <Route element={<AuthLayout />}>
        <Route path="/login" element={<Login />} />
      </Route>

      {/* Protected ERP Modules Routes */}
      <Route
        element={
          <ProtectedRoute>
            <AppLayout />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<Dashboard />} />

        {/* Masters Namespace */}
        <Route path="/masters">
          <Route path="customers" element={<Customers />} />
          <Route path="suppliers" element={<Suppliers />} />
          <Route path="products" element={<Products />} />
          <Route path="uoms" element={<UnitsOfMeasure />} />
          <Route path="*" element={<Navigate to="customers" replace />} />
        </Route>

        {/* Transactions Namespace */}
        <Route path="/transactions">
          <Route path="purchase" element={<Purchase />} />
          <Route path="inventory" element={<Inventory />} />
          <Route path="transfers" element={<Inventory />} />
          <Route path="sales" element={<Sales />} />
          <Route path="payments" element={<Payments />} />
          <Route path="receipts" element={<Receipts />} />
          <Route path="customer-ledger" element={<CustomerLedger />} />
          <Route path="supplier-ledger" element={<SupplierLedger />} />
          <Route path="vendor-payments" element={<VendorPayments />} />
          <Route path="*" element={<Navigate to="purchase" replace />} />
        </Route>

        {/* Reports Namespace */}
        <Route path="/reports">
          <Route path="dashboard" element={<ReportsDashboard />} />
          <Route path="sales" element={<SalesReport />} />
          <Route path="inventory" element={<InventoryReport />} />
          <Route path="purchase" element={<PurchaseReport />} />
          <Route path="sales-summary" element={<ExcelSalesSummary />} />
          <Route path="*" element={<Navigate to="dashboard" replace />} />
        </Route>

        {/* Accounts Namespace */}
        <Route path="/accounts">
          <Route path="chart-of-accounts" element={<ChartOfAccounts />} />
          <Route path="voucher-types" element={<VoucherTypes />} />
          <Route path="trial-balance" element={<TrialBalance />} />
          <Route path="general-ledger" element={<GeneralLedger />} />
          <Route path="day-book" element={<DayBook />} />
          <Route path="purchase-register" element={<PurchaseRegister />} />
          <Route path="sales-register" element={<SalesRegister />} />
          <Route path="balance-sheet" element={<BalanceSheet />} />
          <Route path="profit-loss" element={<ProfitLoss />} />
          <Route path="cash-flow" element={<CashFlow />} />
          <Route path="gst-returns" element={<GstReturns />} />
          <Route path="tds-payable" element={<TdsPayable />} />
          <Route path="audit-trail" element={<AuditTrail />} />
          <Route path="cash-bank-books" element={<CashBankBooks />} />
          <Route path="journal-register" element={<JournalRegister />} />
          <Route path="*" element={<Navigate to="chart-of-accounts" replace />} />
        </Route>

        {/* Admin Namespace */}
        <Route path="/admin">
          <Route path="company" element={<CompanyConfig />} />
          <Route path="branches" element={<Branches />} />
          <Route path="users" element={<UsersAndRoles />} />
          <Route path="backup" element={<BackupRestore />} />
          <Route path="*" element={<Navigate to="company" replace />} />
        </Route>
      </Route>

      {/* Catch-all Fallback */}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
};

export default AppRoutes;
