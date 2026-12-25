"""Schemas the console can ingest, plus the three presets."""

import json
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from api.remap import Rule


class Customer(BaseModel):
    id: int
    name: str
    email: str


class Line(BaseModel):
    sku: str
    qty: int = Field(gt=0)
    price: float = Field(gt=0)


class Order(BaseModel):
    order_id: str
    status: Literal["pending", "paid", "shipped"]
    customer: Customer
    items: list[Line] = Field(min_length=1)


class Payment(BaseModel):
    payment_id: str
    amount: float = Field(gt=0)
    account_id: str
    paid_on: date


CATALOG: dict[str, type[BaseModel]] = {"Order": Order, "Payment": Payment}

RULES: dict[str, tuple[Rule, ...]] = {
    "Order": (
        Rule("order_id", ("orderRef",)),
        Rule("customer", ("client",)),
        Rule("customer.name", ("customer.first_name", "customer.last_name")),
    ),
}

_FULL = json.dumps(
    {
        "order_id": "ORD-7001",
        "status": "PAID",
        "customer": {"id": 42, "name": "Asha Rao", "email": "asha@example.com"},
        "items": [
            {"sku": "KB-1", "qty": 2, "price": 1499.0},
            {"sku": "MS-4", "qty": 1, "price": 799.0},
            {"sku": "HD-9", "qty": 3, "price": 2250.0},
        ],
    },
    indent=1,
)
_CUT = _FULL.index('"HD-9"') + len('"HD-9",\n   "qty": 3')

PRESETS = [
    {
        "key": "truncated",
        "label": "a) Cut-off stream",
        "schema_name": "Order",
        "payload": _FULL[:_CUT],
        "continuation": _FULL[_CUT:],
    },
    {
        "key": "drift",
        "label": "b) Legacy webhook drift",
        "schema_name": "Order",
        "payload": json.dumps(
            {
                "orderRef": "ORD-7002",
                "status": "Shipped",
                "client": {
                    "cust_no": 77,
                    "first_name": "Ravi",
                    "last_name": "Kumar",
                    "mail": "ravi@example.com",
                },
                "items": [{"sku": "KB-1", "qty": "two", "price": "1,499"}],
            },
            indent=1,
        ),
    },
    {
        "key": "dlq",
        "label": "c) Missing fact -> 422",
        "schema_name": "Payment",
        "payload": json.dumps(
            {"payment_id": "PAY-9", "amount": 5200, "paid_on": "2026-12-20"}, indent=1
        ),
    },
]

_SHAPE = json.dumps({"order_id": "string", "total": "number", "email": "string"}, indent=1)

# What the console offers. Each one runs through the same API as your own input.
EXAMPLES = [
    {"label": "Broken JSON", "schema_text": "", "payload":
        "Sure! Here is the data:\n```json\n{'name': 'Asha', 'tags': ['a', 'b',], 'active': True}\n```"},
    {"label": "Cut-off stream", "schema_text": "",
     "payload": '{"topic": "RAG", "findings": ["faster", "cheaper", "more acc',
     "continuation": 'urate"]}'},
    {"label": "Renamed keys", "schema_text": _SHAPE,
     "payload": '{"orderID": "A-7", "Total": "1499", "Email": "a@example.com"}'},
    {"label": "Missing fact -> 422", "schema_text": _SHAPE,
     "payload": '{"order_id": "A-8", "total": 20}'},
]
