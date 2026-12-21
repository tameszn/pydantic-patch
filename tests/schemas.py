from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class User(BaseModel):
    name : str =Field(min_length=2)
    age: int= Field(ge=0,le=120)
    role : Literal["admin","editor","viewer"]

class Item(BaseModel) :
    label: str= Field(min_length=1)
    qty: int=Field(ge=1)   


class Record(BaseModel):
    title: str=Field(min_length=1)
    start_date: date
    end_date: date 

    items: list[Item] = Field(min_length=1)
    @model_validator(mode="after")
    def check_dates(self) -> "Record":
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")
        return self

def valid_user() -> dict[str, Any]:
    return {"name": "Sam", "age": 28, "role": "editor"}


def valid_record() -> dict[str, Any]:
    return {
        "title": "Sample",
        "start_date": "2026-01-01",
        "end_date": "2026-01-10",
        "items": [{"label": "A", "qty": 2}],
    }