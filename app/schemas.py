from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import AlertType, MovementType, Role


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Auth ----------


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8)
    role: Role = Role.VIEWER

    @field_validator("password")
    @classmethod
    def password_fits_bcrypt(cls, v: str) -> str:
        if len(v.encode()) > 72:
            raise ValueError("password must be at most 72 bytes")
        return v


class UserOut(ORMModel):
    id: int
    email: EmailStr
    full_name: str
    role: Role
    is_active: bool


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


# ---------- Medicines ----------


class MedicineBase(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    generic_name: str | None = Field(default=None, max_length=200)
    form: str = Field(min_length=1, max_length=50, examples=["tablet"])
    strength: str = Field(min_length=1, max_length=50, examples=["500 mg"])
    unit: str = Field(default="unit", max_length=30)
    reorder_level: int = Field(default=0, ge=0)


class MedicineCreate(MedicineBase):
    pass


class MedicineUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    generic_name: str | None = Field(default=None, max_length=200)
    form: str | None = Field(default=None, min_length=1, max_length=50)
    strength: str | None = Field(default=None, min_length=1, max_length=50)
    unit: str | None = Field(default=None, max_length=30)
    reorder_level: int | None = Field(default=None, ge=0)


class MedicineOut(ORMModel, MedicineBase):
    id: int
    is_active: bool
    on_hand: int = 0
    is_low_stock: bool = False


# ---------- Batches & stock ----------


class BatchCreate(BaseModel):
    batch_number: str = Field(min_length=1, max_length=100)
    expiry_date: date
    quantity: int = Field(gt=0)
    unit_cost_cents: int = Field(default=0, ge=0)
    supplier: str | None = Field(default=None, max_length=200)


class BatchOut(ORMModel):
    id: int
    medicine_id: int
    batch_number: str
    expiry_date: date
    quantity: int
    initial_quantity: int
    unit_cost_cents: int
    supplier: str | None
    is_disposed: bool
    received_at: datetime


class AdjustRequest(BaseModel):
    quantity_change: int = Field(description="Signed change, e.g. -2 after a stock count")
    reason: str = Field(min_length=3)

    @field_validator("quantity_change")
    @classmethod
    def non_zero(cls, v: int) -> int:
        if v == 0:
            raise ValueError("quantity_change must not be zero")
        return v


class DisposeRequest(BaseModel):
    reason: str = Field(min_length=3, examples=["Expired - sent for destruction"])


class MovementOut(ORMModel):
    id: int
    batch_id: int
    movement_type: MovementType
    quantity_change: int
    reason: str | None
    user_id: int | None
    created_at: datetime


class DispenseRequest(BaseModel):
    medicine_id: int
    quantity: int = Field(gt=0)
    reason: str | None = Field(default=None, examples=["Prescription #12345"])


class Allocation(BaseModel):
    batch_id: int
    batch_number: str
    expiry_date: date
    quantity: int


class DispenseResult(BaseModel):
    medicine_id: int
    quantity: int
    allocations: list[Allocation]
    remaining_on_hand: int


# ---------- Alerts ----------


class AlertOut(ORMModel):
    id: int
    alert_type: AlertType
    medicine_id: int
    batch_id: int | None
    message: str
    created_at: datetime
    resolved_at: datetime | None


class ScanResult(BaseModel):
    new_alerts: list[AlertOut]


# ---------- Reports ----------


class ExpiringItem(BaseModel):
    batch_id: int
    batch_number: str
    medicine_id: int
    medicine_name: str
    expiry_date: date
    days_left: int
    quantity: int
    value_cents: int


class StockItem(BaseModel):
    medicine_id: int
    name: str
    strength: str
    form: str
    on_hand: int
    reorder_level: int
    status: str  # ok | low | out


class WastageReport(BaseModel):
    start: date
    end: date
    units_disposed: int
    value_lost_cents: int
    by_medicine: list[dict]
