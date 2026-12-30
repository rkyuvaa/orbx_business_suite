import React, { useState, useEffect } from 'react';
import { useForm } from 'react-hook-form';
import { yupResolver } from '@hookform/resolvers/yup';
import * as yup from 'yup';
import { Button, Box, Alert, Typography, Chip } from '@mui/material';
import { Add as AddIcon, Delete as DeleteIcon } from '@mui/icons-material';
import { useSelector } from 'react-redux';

import apiClient from '../../api/client';
import CommonTable from '../../components/CommonTable';
import CommonModal from '../../components/CommonModal';
import FormInput from '../../components/FormInput';

const uomSchema = yup.object().shape({
  code: yup
    .string()
    .trim()
    .required('UoM code is required')
    .max(20, 'Code must be 20 characters or fewer'),
  name: yup
    .string()
    .trim()
    .required('UoM name is required')
    .max(100, 'Name must be 100 characters or fewer'),
  description: yup.string().nullable().max(255, 'Description must be 255 characters or fewer'),
});

const UnitsOfMeasure = () => {
  const [uoms, setUoms] = useState([]);
  const [openModal, setOpenModal] = useState(false);
  const [selectedUom, setSelectedUom] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  const { user } = useSelector((state) => state.auth);
  const isSuperAdmin = user?.role_name === 'Super Admin';

  const { control, handleSubmit, reset } = useForm({
    resolver: yupResolver(uomSchema),
  });

  const loadData = async () => {
    setLoading(true);
    try {
      const res = await apiClient.get('/products/uoms', {
        params: { include_inactive: true },
      });
      setUoms(res.data);
    } catch (err) {
      setError('Failed to load Units of Measure.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const handleOpenAdd = () => {
    setSelectedUom(null);
    reset({
      code: '',
      name: '',
      description: '',
    });
    setOpenModal(true);
  };

  const handleOpenEdit = (uom) => {
    setSelectedUom(uom);
    reset({
      code: uom.code,
      name: uom.name,
      description: uom.description || '',
    });
    setOpenModal(true);
  };

  const handleDeactivate = async (uom) => {
    if (window.confirm(`Are you sure you want to deactivate Unit of Measure '${uom.code}'?`)) {
      try {
        await apiClient.put(`/products/uoms/${uom.id}`, { is_active: false });
        loadData();
      } catch (err) {
        setError(err.response?.data?.detail || 'Failed to deactivate Unit of Measure.');
      }
    }
  };

  const handleActivate = async (uom) => {
    try {
      await apiClient.put(`/products/uoms/${uom.id}`, { is_active: true });
      loadData();
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to activate Unit of Measure.');
    }
  };

  const handleDelete = async (uom) => {
    if (window.confirm(`WARNING: Are you sure you want to PERMANENTLY delete Unit of Measure '${uom.code}'?`)) {
      try {
        await apiClient.delete(`/products/uoms/${uom.id}`);
        loadData();
      } catch (err) {
        setError(err.response?.data?.detail || 'Failed to delete Unit of Measure.');
      }
    }
  };

  const onSubmit = async (data) => {
    try {
      const payload = {
        ...data,
        code: data.code.trim().toUpperCase(),
        name: data.name.trim(),
      };
      if (selectedUom) {
        await apiClient.put(`/products/uoms/${selectedUom.id}`, payload);
      } else {
        await apiClient.post('/products/uoms', payload);
      }
      setOpenModal(false);
      loadData();
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to save Unit of Measure.');
    }
  };

  const columns = [
    {
      id: 'code',
      label: 'Code',
      render: (row) => (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <Typography variant="body2" sx={{ fontWeight: 700 }}>
            {row.code}
          </Typography>
          {row.is_system && (
            <Chip label="System" size="small" variant="outlined" sx={{ height: 20, fontSize: '0.68rem' }} />
          )}
        </Box>
      ),
    },
    { id: 'name', label: 'Unit Name' },
    { id: 'description', label: 'Description' },
    {
      id: 'is_active',
      label: 'Status',
      render: (row) => (
        <Typography
          variant="caption"
          sx={{
            px: 1,
            py: 0.5,
            borderRadius: '4px',
            fontWeight: 600,
            backgroundColor: row.is_active ? 'rgba(45, 106, 79, 0.1)' : 'rgba(217, 4, 41, 0.1)',
            color: row.is_active ? '#2d6a4f' : '#d90429',
          }}
        >
          {row.is_active ? 'Active' : 'Inactive'}
        </Typography>
      ),
    },
  ];

  const actions = [
    { type: 'edit', label: 'Edit UoM', onClick: handleOpenEdit },
    {
      type: 'deactivate',
      label: 'Deactivate',
      condition: (row) => row.is_active,
      onClick: handleDeactivate,
      color: 'error',
    },
    {
      type: 'activate',
      label: 'Activate',
      condition: (row) => !row.is_active,
      onClick: handleActivate,
      color: 'success',
    },
    ...(isSuperAdmin
      ? [
          {
            type: 'delete',
            label: 'Delete UoM',
            icon: <DeleteIcon />,
            condition: (row) => !row.is_system,
            onClick: handleDelete,
            color: 'error',
          },
        ]
      : []),
  ];

  return (
    <Box>
      {error && (
        <Alert severity="error" onClose={() => setError(null)} sx={{ mb: 3 }}>
          {error}
        </Alert>
      )}

      <CommonTable
        columns={columns}
        rows={uoms}
        loading={loading}
        actions={actions}
        searchKey="name"
        tableActions={
          <Button variant="contained" startIcon={<AddIcon />} onClick={handleOpenAdd}>
            Add UoM
          </Button>
        }
      />

      <CommonModal
        open={openModal}
        onClose={() => setOpenModal(false)}
        title={selectedUom ? 'Edit Unit of Measure' : 'Add New Unit of Measure'}
      >
        <form onSubmit={handleSubmit(onSubmit)}>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <FormInput
              name="code"
              control={control}
              label="UoM Code (e.g. PCS, MTR, NOS)"
              disabled={Boolean(selectedUom?.is_system)}
            />
            <FormInput name="name" control={control} label="Unit Name (e.g. Meters)" />
            <FormInput name="description" control={control} label="Description" type="textarea" rows={2} />
          </Box>
          <Box sx={{ display: 'flex', justifyContent: 'flex-end', gap: 1, mt: 3 }}>
            <Button onClick={() => setOpenModal(false)} variant="outlined">
              Cancel
            </Button>
            <Button type="submit" variant="contained">
              Save
            </Button>
          </Box>
        </form>
      </CommonModal>
    </Box>
  );
};

export default UnitsOfMeasure;
