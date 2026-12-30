import React, { useState, useEffect } from 'react';
import {
  Box, Button, Alert, Typography, Grid, TextField, Paper,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TablePagination,
  CircularProgress, Chip, IconButton, Tooltip, Dialog, DialogTitle, DialogContent,
  DialogActions, FormControl, InputLabel, Select, MenuItem, Divider
} from '@mui/material';
import {
  FileDownload as ExportIcon,
  Add as AddIcon,
  Undo as ReverseIcon,
  Delete as DeleteIcon,
} from '@mui/icons-material';
import { useSelector } from 'react-redux';

import apiClient from '../../api/client';
import PageHeader from '../../components/PageHeader';

const createEmptyLine = (drCr = 'Dr') => ({
  ledger_id: '',
  dr_cr: drCr,
  amount: '',
  narration: '',
});

const JournalRegister = () => {
  const { activeBranchId } = useSelector((state) => state.branch);
  const [records, setRecords] = useState([]);
  const [total, setTotal] = useState(0);
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [page, setPage] = useState(0);
  const [rowsPerPage, setRowsPerPage] = useState(25);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [success, setSuccess] = useState(null);

  // Manual Journal / Contra modal state
  const [openModal, setOpenModal] = useState(false);
  const [ledgers, setLedgers] = useState([]);
  const [voucherTypes, setVoucherTypes] = useState([]);
  const [voucherTypeName, setVoucherTypeName] = useState('Journal');
  const [entryDate, setEntryDate] = useState('');
  const [narration, setNarration] = useState('');
  const [lines, setLines] = useState([createEmptyLine('Dr'), createEmptyLine('Cr')]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const today = new Date();
    const currentYear = today.getFullYear();
    const currentMonth = today.getMonth() + 1;
    let startYear, endYear;

    if (currentMonth >= 4) {
      startYear = currentYear;
      endYear = currentYear + 1;
    } else {
      startYear = currentYear - 1;
      endYear = currentYear;
    }

    setStartDate(`${startYear}-04-01`);
    setEndDate(`${endYear}-03-31`);
    setEntryDate(today.toISOString().split('T')[0]);
  }, []);

  const loadMetadata = async () => {
    try {
      const [ledRes, vtRes] = await Promise.all([
        apiClient.get('/accounts/ledgers', { params: { limit: 500 } }),
        apiClient.get('/accounts/vouchers/types'),
      ]);
      setLedgers(ledRes.data || []);
      setVoucherTypes(vtRes.data || []);
    } catch (err) {
      setError('Failed to load ledgers or voucher types.');
    }
  };

  const loadReport = async () => {
    if (!startDate || !endDate) return;
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get('/reports/journal-register', {
        params: {
          start_date: startDate,
          end_date: endDate,
          skip: page * rowsPerPage,
          limit: rowsPerPage,
        },
      });
      setRecords(res.data.records);
      setTotal(res.data.total);
    } catch (err) {
      setError('Failed to fetch Journal Register.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (startDate && endDate) {
      loadReport();
    }
  }, [startDate, endDate, page, rowsPerPage]);

  const handleOpenNewEntry = () => {
    if (ledgers.length === 0 || voucherTypes.length === 0) {
      loadMetadata();
    }
    setVoucherTypeName('Journal');
    setEntryDate(new Date().toISOString().split('T')[0]);
    setNarration('');
    setLines([createEmptyLine('Dr'), createEmptyLine('Cr')]);
    setError(null);
    setOpenModal(true);
  };

  const handleLineChange = (idx, field, value) => {
    setLines((prev) => prev.map((l, i) => (i === idx ? { ...l, [field]: value } : l)));
  };

  const handleAddLine = () => {
    setLines((prev) => [...prev, createEmptyLine('Dr')]);
  };

  const handleRemoveLine = (idx) => {
    if (lines.length <= 2) return;
    setLines((prev) => prev.filter((_, i) => i !== idx));
  };

  const totalDr = lines.reduce(
    (sum, l) => (l.dr_cr === 'Dr' ? sum + (parseFloat(l.amount) || 0) : sum),
    0
  );
  const totalCr = lines.reduce(
    (sum, l) => (l.dr_cr === 'Cr' ? sum + (parseFloat(l.amount) || 0) : sum),
    0
  );
  const diff = Math.abs(totalDr - totalCr);
  const isBalanced = totalDr > 0 && diff < 0.005 && lines.length >= 2 && lines.every((l) => l.ledger_id && parseFloat(l.amount) > 0);

  const handleSaveEntry = async () => {
    if (!isBalanced) return;
    setSaving(true);
    setError(null);
    try {
      await apiClient.post('/accounts/journal-entries', {
        voucher_type_name: voucherTypeName,
        date: entryDate,
        branch_id: activeBranchId || null,
        narration: narration || null,
        lines: lines.map((l) => ({
          ledger_id: l.ledger_id,
          dr_cr: l.dr_cr,
          amount: parseFloat(l.amount),
          narration: l.narration || null,
        })),
      });
      setOpenModal(false);
      setSuccess(`${voucherTypeName} entry posted successfully.`);
      loadReport();
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to post journal entry.');
    } finally {
      setSaving(false);
    }
  };

  const handleReverseEntry = async (entry) => {
    if (
      !window.confirm(
        `Reverse voucher ${entry.voucher_number}? A balanced mirror entry will be posted to cancel its effect.`
      )
    ) {
      return;
    }
    setError(null);
    try {
      await apiClient.post(`/accounts/journal-entries/${entry.id}/reverse`);
      setSuccess(`Voucher ${entry.voucher_number} reversed successfully.`);
      loadReport();
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to reverse journal entry.');
    }
  };

  const handleExportExcel = async () => {
    if (!startDate || !endDate) return;
    try {
      const response = await apiClient.get('/reports/journal-register', {
        params: {
          start_date: startDate,
          end_date: endDate,
          format: 'xlsx',
        },
        responseType: 'blob',
      });
      const url = window.URL.createObjectURL(new Blob([response.data]));
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', `Journal_Register_${startDate}_to_${endDate}.xlsx`);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    } catch (err) {
      setError('Failed to export Journal Register to Excel.');
    }
  };

  const formatCurrency = (val) => {
    return new Intl.NumberFormat('en-IN', {
      style: 'currency',
      currency: 'INR',
      minimumFractionDigits: 2,
    }).format(val || 0);
  };

  return (
    <Box>
      <PageHeader
        title="Journal Register"
        breadcrumbs={[
          { label: 'Dashboard', to: '/' },
          { label: 'Accounts', to: '/accounts/chart-of-accounts' },
          { label: 'Journal Register' },
        ]}
        actions={
          <Box sx={{ display: 'flex', gap: 1.5 }}>
            <Button
              variant="contained"
              startIcon={<AddIcon />}
              onClick={handleOpenNewEntry}
              sx={{
                backgroundColor: '#1b4332',
                '&:hover': { backgroundColor: '#133024' },
                borderRadius: '8px',
                textTransform: 'none',
                fontWeight: 600,
              }}
            >
              New Entry
            </Button>
            <Button
              variant="outlined"
              startIcon={<ExportIcon />}
              onClick={handleExportExcel}
              disabled={records.length === 0 || loading}
              sx={{
                borderColor: '#1b4332',
                color: '#1b4332',
                borderRadius: '8px',
                textTransform: 'none',
                fontWeight: 600,
              }}
            >
              Export to Excel
            </Button>
          </Box>
        }
      />

      {error && (
        <Alert severity="error" onClose={() => setError(null)} sx={{ mb: 3, borderRadius: '8px' }}>
          {error}
        </Alert>
      )}
      {success && (
        <Alert severity="success" onClose={() => setSuccess(null)} sx={{ mb: 3, borderRadius: '8px' }}>
          {success}
        </Alert>
      )}

      {/* Date Filters */}
      <Paper sx={{ p: 3, mb: 3, borderRadius: '12px', boxShadow: '0 4px 12px rgba(0,0,0,0.05)' }}>
        <Grid container spacing={3} alignItems="center">
          <Grid item xs={12} sm={4}>
            <TextField
              label="Start Date"
              type="date"
              fullWidth
              InputLabelProps={{ shrink: true }}
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
            />
          </Grid>
          <Grid item xs={12} sm={4}>
            <TextField
              label="End Date"
              type="date"
              fullWidth
              InputLabelProps={{ shrink: true }}
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
            />
          </Grid>
          <Grid item xs={12} sm={4}>
            <Button
              variant="outlined"
              fullWidth
              onClick={loadReport}
              disabled={loading}
              sx={{
                py: 1.5,
                borderColor: '#1b4332',
                color: '#1b4332',
                borderRadius: '8px',
                textTransform: 'none',
                fontWeight: 600,
                '&:hover': {
                  borderColor: '#133024',
                  backgroundColor: 'rgba(27, 67, 50, 0.04)',
                },
              }}
            >
              {loading ? <CircularProgress size={24} color="inherit" /> : 'Fetch Journal Register'}
            </Button>
          </Grid>
        </Grid>
      </Paper>

      {/* Tabular Preview */}
      <Paper sx={{ width: '100%', overflow: 'hidden', borderRadius: '12px', boxShadow: '0 4px 12px rgba(0,0,0,0.05)' }}>
        <TableContainer sx={{ maxHeight: 600 }}>
          <Table stickyHeader size="small">
            <TableHead>
              <TableRow>
                <TableCell sx={{ backgroundColor: '#1b4332', color: '#ffffff', fontWeight: 600, width: 120 }}>Date</TableCell>
                <TableCell sx={{ backgroundColor: '#1b4332', color: '#ffffff', fontWeight: 600, width: 150 }}>Voucher Details</TableCell>
                <TableCell sx={{ backgroundColor: '#1b4332', color: '#ffffff', fontWeight: 600 }}>Ledger / Particulars</TableCell>
                <TableCell align="right" sx={{ backgroundColor: '#1b4332', color: '#ffffff', fontWeight: 600, width: 150 }}>Debit (Dr)</TableCell>
                <TableCell align="right" sx={{ backgroundColor: '#1b4332', color: '#ffffff', fontWeight: 600, width: 150 }}>Credit (Cr)</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loading ? (
                <TableRow>
                  <TableCell colSpan={5} align="center" sx={{ py: 6 }}>
                    <CircularProgress size={36} sx={{ color: '#1b4332' }} />
                  </TableCell>
                </TableRow>
              ) : records.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={5} align="center" sx={{ py: 6 }}>
                    <Typography color="text.secondary">No journal records found for this period.</Typography>
                  </TableCell>
                </TableRow>
              ) : (
                records.map((entry) => (
                  <React.Fragment key={entry.id}>
                    <TableRow sx={{ backgroundColor: '#e2e8f0' }}>
                      <TableCell sx={{ fontWeight: 800 }}>{entry.date}</TableCell>
                      <TableCell sx={{ fontWeight: 800, fontFamily: 'monospace' }}>
                        {entry.voucher_number}
                      </TableCell>
                      <TableCell colSpan={2} sx={{ fontWeight: 800 }}>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                          <span>
                            Type: {entry.voucher_type} {entry.narration && `| Narration: ${entry.narration}`}
                          </span>
                          {entry.is_reversed && (
                            <Chip label="REVERSED" color="error" size="small" sx={{ height: 20, fontSize: '0.68rem', fontWeight: 700 }} />
                          )}
                        </Box>
                      </TableCell>
                      <TableCell align="right">
                        {!entry.is_reversed && (
                          <Tooltip title="Reverse Entry">
                            <IconButton size="small" color="error" onClick={() => handleReverseEntry(entry)}>
                              <ReverseIcon fontSize="small" />
                            </IconButton>
                          </Tooltip>
                        )}
                      </TableCell>
                    </TableRow>

                    {entry.lines.map((line, lidx) => (
                      <TableRow hover key={lidx} sx={{ backgroundColor: '#ffffff' }}>
                        <TableCell />
                        <TableCell sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>
                          [{line.ledger_code}]
                        </TableCell>
                        <TableCell sx={{ pl: line.dr_cr === 'Cr' ? 6 : 2 }}>
                          {line.dr_cr === 'Cr' ? 'To ' : ''}
                          <span style={{ fontWeight: 500 }}>{line.ledger_name}</span>
                          {line.narration && (
                            <Typography variant="caption" display="block" color="text.secondary" sx={{ fontStyle: 'italic' }}>
                              {line.narration}
                            </Typography>
                          )}
                        </TableCell>
                        <TableCell align="right" sx={{ fontWeight: line.dr_cr === 'Dr' ? 600 : 400 }}>
                          {line.dr_cr === 'Dr' ? formatCurrency(line.amount) : '-'}
                        </TableCell>
                        <TableCell align="right" sx={{ fontWeight: line.dr_cr === 'Cr' ? 600 : 400 }}>
                          {line.dr_cr === 'Cr' ? formatCurrency(line.amount) : '-'}
                        </TableCell>
                      </TableRow>
                    ))}
                  </React.Fragment>
                ))
              )}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div"
          count={total}
          page={page}
          onPageChange={(e, newPage) => setPage(newPage)}
          rowsPerPage={rowsPerPage}
          onRowsPerPageChange={(e) => {
            setRowsPerPage(parseInt(e.target.value, 10));
            setPage(0);
          }}
          rowsPerPageOptions={[10, 25, 50, 100]}
        />
      </Paper>

      {/* Manual Journal / Contra Entry Modal */}
      <Dialog open={openModal} onClose={() => setOpenModal(false)} maxWidth="md" fullWidth>
        <DialogTitle sx={{ fontWeight: 700, color: '#1b4332' }}>
          Post Manual Journal / Contra Entry
        </DialogTitle>
        <DialogContent dividers>
          <Grid container spacing={2} sx={{ mb: 2 }}>
            <Grid item xs={12} sm={4}>
              <FormControl fullWidth size="small">
                <InputLabel>Voucher Type</InputLabel>
                <Select
                  label="Voucher Type"
                  value={voucherTypeName}
                  onChange={(e) => setVoucherTypeName(e.target.value)}
                >
                  {voucherTypes.map((vt) => (
                    <MenuItem key={vt.id} value={vt.name}>
                      {vt.name} ({vt.prefix})
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Grid>
            <Grid item xs={12} sm={4}>
              <TextField
                label="Date"
                type="date"
                size="small"
                fullWidth
                InputLabelProps={{ shrink: true }}
                value={entryDate}
                onChange={(e) => setEntryDate(e.target.value)}
              />
            </Grid>
            <Grid item xs={12} sm={4}>
              <TextField
                label="Narration"
                size="small"
                fullWidth
                value={narration}
                onChange={(e) => setNarration(e.target.value)}
              />
            </Grid>
          </Grid>

          <Divider sx={{ my: 2 }} />

          {lines.map((line, idx) => (
            <Grid container spacing={1.5} key={idx} alignItems="center" sx={{ mb: 1.5 }}>
              <Grid item xs={12} sm={4}>
                <FormControl fullWidth size="small">
                  <InputLabel>Ledger</InputLabel>
                  <Select
                    label="Ledger"
                    value={line.ledger_id}
                    onChange={(e) => handleLineChange(idx, 'ledger_id', e.target.value)}
                  >
                    {ledgers.map((led) => (
                      <MenuItem key={led.id} value={led.id}>
                        [{led.code}] {led.name}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              </Grid>
              <Grid item xs={4} sm={2}>
                <FormControl fullWidth size="small">
                  <InputLabel>Dr/Cr</InputLabel>
                  <Select
                    label="Dr/Cr"
                    value={line.dr_cr}
                    onChange={(e) => handleLineChange(idx, 'dr_cr', e.target.value)}
                  >
                    <MenuItem value="Dr">Dr</MenuItem>
                    <MenuItem value="Cr">Cr</MenuItem>
                  </Select>
                </FormControl>
              </Grid>
              <Grid item xs={8} sm={2.5}>
                <TextField
                  label="Amount"
                  type="number"
                  size="small"
                  fullWidth
                  inputProps={{ min: 0.01, step: '0.01' }}
                  value={line.amount}
                  onChange={(e) => handleLineChange(idx, 'amount', e.target.value)}
                />
              </Grid>
              <Grid item xs={10} sm={2.5}>
                <TextField
                  label="Line Note"
                  size="small"
                  fullWidth
                  value={line.narration}
                  onChange={(e) => handleLineChange(idx, 'narration', e.target.value)}
                />
              </Grid>
              <Grid item xs={2} sm={1} sx={{ textAlign: 'right' }}>
                <IconButton
                  size="small"
                  color="error"
                  disabled={lines.length <= 2}
                  onClick={() => handleRemoveLine(idx)}
                >
                  <DeleteIcon fontSize="small" />
                </IconButton>
              </Grid>
            </Grid>
          ))}

          <Button size="small" startIcon={<AddIcon />} onClick={handleAddLine} sx={{ mt: 1 }}>
            Add Line
          </Button>

          <Box
            sx={{
              mt: 2,
              p: 2,
              borderRadius: '8px',
              backgroundColor: isBalanced ? 'rgba(45, 106, 79, 0.08)' : 'rgba(217, 4, 41, 0.06)',
              display: 'flex',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 2,
            }}
          >
            <Typography variant="body2" sx={{ fontWeight: 700 }}>
              Total Dr: {formatCurrency(totalDr)}
            </Typography>
            <Typography variant="body2" sx={{ fontWeight: 700 }}>
              Total Cr: {formatCurrency(totalCr)}
            </Typography>
            <Typography
              variant="body2"
              sx={{ fontWeight: 700, color: isBalanced ? '#2d6a4f' : '#d90429' }}
            >
              {isBalanced ? 'Balanced ✓' : `Difference: ${formatCurrency(diff)}`}
            </Typography>
          </Box>
        </DialogContent>
        <DialogActions sx={{ p: 2 }}>
          <Button onClick={() => setOpenModal(false)} variant="outlined">
            Cancel
          </Button>
          <Button
            onClick={handleSaveEntry}
            variant="contained"
            disabled={!isBalanced || saving}
            sx={{ backgroundColor: '#1b4332', '&:hover': { backgroundColor: '#133024' } }}
          >
            {saving ? 'Posting...' : 'Post Entry'}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default JournalRegister;
