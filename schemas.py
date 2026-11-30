import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class UserCreate(BaseModel):
    name: str
    email: str
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenOut(BaseModel):
    access_token: str


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    type: str


class TransactionCreate(BaseModel):
    category_id: int
    description: str = ""
    amount: float = Field(gt=0)
    type: Literal["income", "expense"]
    date: datetime.date


class TransactionOut(BaseModel):
    id: int
    description: Optional[str]
    amount: float
    type: str
    date: datetime.date
    category_id: int
    category_name: str


class BudgetSet(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    amount: float = Field(gt=0)
