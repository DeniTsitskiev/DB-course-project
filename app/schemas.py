import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator


MAX_ID = 2**63 - 1
EntityId = Annotated[int, Field(gt=0, le=MAX_ID)]
Coordinate = Annotated[int, Field(strict=True, ge=-(2**31), lt=2**31)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Email = Annotated[str, StringConstraints(
    strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
)]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Capacity = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]
OrderStatus = Literal["placed", "awaiting_courier", "courier_assigned", "out_for_delivery", "delivered", "cancelled"]


def normalize_phone(value):
    if isinstance(value, str):
        return re.sub(r"[\s().-]", "", value)
    return value


Phone = Annotated[
    str,
    BeforeValidator(normalize_phone),
    StringConstraints(pattern=r"^\+[1-9][0-9]{6,14}$"),
]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Address(Payload):
    address_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    x_m: Coordinate
    y_m: Coordinate


class SavedAddress(Address):
    label: Name | None = None


class AddressLabel(Payload):
    label: Name | None


class CustomerCreate(Payload):
    first_name: Name
    last_name: Name
    phone: Phone
    email: Email | None = None


class CustomerPatch(Payload):
    first_name: Name | None = None
    last_name: Name | None = None
    phone: Phone | None = None
    email: Email | None = None


class EstablishmentCreate(Payload):
    name: Name
    phone: Phone
    address: Address


class EstablishmentPatch(Payload):
    name: Name | None = None
    phone: Phone | None = None
    address: Address | None = None


class ProductCreate(Payload):
    establishment_id: EntityId
    name: Name
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    current_price: Money


class ProductPatch(Payload):
    name: Name | None = None
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    current_price: Money | None = None


class CourierCreate(Payload):
    sector_id: EntityId
    vehicle_id: EntityId | None = None
    first_name: Name
    last_name: Name
    phone: Phone


class CourierPatch(Payload):
    sector_id: EntityId | None = None
    vehicle_id: EntityId | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    phone: Phone | None = None


class VehicleCreate(Payload):
    plate_number: Name
    model: Name
    load_capacity_kg: Capacity


class VehiclePatch(Payload):
    plate_number: Name | None = None
    model: Name | None = None
    load_capacity_kg: Capacity | None = None


class Availability(Payload):
    on_shift: bool
    x_m: Coordinate | None = None
    y_m: Coordinate | None = None

    @model_validator(mode="after")
    def coordinates_together(self):
        if (self.x_m is None) != (self.y_m is None):
            raise ValueError("Supply both coordinates together.")
        return self


class OrderItem(Payload):
    product_id: EntityId
    quantity: Annotated[int, Field(strict=True, ge=1, lt=2**31)]


class OrderCreate(Payload):
    customer_id: EntityId
    establishment_id: EntityId
    delivery_address_id: EntityId
    items: Annotated[list[OrderItem], Field(min_length=1)]


class CancelOrder(Payload):
    customer_id: EntityId


class DeliveryEvent(Payload):
    courier_id: EntityId


class PageQuery(Payload):
    limit: Annotated[int, Field(ge=1, le=200)] = 50
    offset: Annotated[int, Field(ge=0, le=MAX_ID)] = 0
    sort: str | None = None
    direction: Literal["asc", "desc"] = "asc"


class SearchQuery(PageQuery):
    q: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None


class ArchiveQuery(SearchQuery):
    archived: bool | None = False


class ProductQuery(ArchiveQuery):
    establishment_id: EntityId | None = None


class CourierQuery(ArchiveQuery):
    sector_id: EntityId | None = None


class OrderQuery(PageQuery):
    direction: Literal["asc", "desc"] = "desc"
    status: OrderStatus | None = None
    customer_id: EntityId | None = None
    establishment_id: EntityId | None = None
    courier_id: EntityId | None = None
    sector_id: EntityId | None = None
    paid: bool | None = None
