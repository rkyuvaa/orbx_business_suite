from typing import List, Optional
from uuid import UUID
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import deps
from app.schemas.master import (
    ProductOut, ProductCreate, ProductUpdate,
    ProductCategoryOut, ProductCategoryCreate,
    UomOut, UomCreate, UomUpdate
)
from app.services.master_services import MasterServices

router = APIRouter()


# ==========================================
# UNIT OF MEASURE (UoM) ENDPOINTS
# ==========================================
@router.get("/uoms", response_model=List[UomOut])
async def list_uoms(
    include_inactive: bool = Query(False, description="Include inactive Units of Measure"),
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "view"))
):
    """List all Units of Measure."""
    return await MasterServices.list_uoms(db, include_inactive=include_inactive)


@router.post("/uoms", response_model=UomOut, status_code=status.HTTP_201_CREATED)
async def create_uom(
    uom_data: UomCreate,
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "create"))
):
    """Create a new Unit of Measure."""
    return await MasterServices.create_uom(db, uom_data)


@router.put("/uoms/{uom_id}", response_model=UomOut)
async def update_uom(
    uom_id: UUID,
    uom_data: UomUpdate,
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "edit"))
):
    """Update an existing Unit of Measure."""
    return await MasterServices.update_uom(db, uom_id, uom_data)


@router.delete("/uoms/{uom_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_uom(
    uom_id: UUID,
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "delete"))
):
    """Delete a non-system Unit of Measure not in use by any product."""
    await MasterServices.delete_uom(db, uom_id)
    return None


# ==========================================
# PRODUCT CATEGORY ENDPOINTS
# ==========================================
@router.get("/categories", response_model=List[ProductCategoryOut])
async def list_categories(
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "view"))
):
    """List all product categories."""
    return await MasterServices.list_categories(db)


@router.post("/categories", response_model=ProductCategoryOut, status_code=status.HTTP_201_CREATED)
async def create_category(
    category_data: ProductCategoryCreate,
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "create"))
):
    """Create a new product category."""
    return await MasterServices.create_category(db, category_data)


@router.put("/categories/{category_id}", response_model=ProductCategoryOut)
async def update_category(
    category_id: UUID,
    category_data: ProductCategoryCreate,
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "edit"))
):
    """Update an existing category's details."""
    return await MasterServices.update_category(db, category_id, category_data)


# ==========================================
# PRODUCT MASTER ENDPOINTS
# ==========================================
@router.get("/", response_model=List[ProductOut])
async def list_products(
    search: Optional[str] = Query(None, description="Search term for product name or SKU"),
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "view"))
):
    """Retrieve lists of catalog products and price configs."""
    return await MasterServices.list_products(db, search)


@router.post("/", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
async def create_product(
    product_data: ProductCreate,
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "create"))
):
    """Create a new product master record."""
    return await MasterServices.create_product(db, product_data)


@router.put("/{product_id}", response_model=ProductOut)
async def update_product(
    product_id: UUID,
    product_data: ProductUpdate,
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "edit"))
):
    """Update product SKU parameters or pricing overrides."""
    return await MasterServices.update_product(db, product_id, product_data)


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product(
    product_id: UUID,
    db: AsyncSession = Depends(deps.get_db),
    current_user = Depends(deps.PermissionChecker("masters", "delete"))
):
    """Delete product master record."""
    await MasterServices.delete_product(db, product_id)
    return None
