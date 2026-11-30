import datetime
import hashlib
import hmac
import os
import secrets
from calendar import monthrange
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func
from sqlalchemy.orm import Session

import models
import schemas
from database import Base, SessionLocal, engine, get_db

STATIC_DIR = Path(__file__).parent / "static"

DEFAULT_CATEGORIES = [
    ("Food", "expense"),
    ("Transportation", "expense"),
    ("Rent", "expense"),
    ("Bills", "expense"),
    ("Entertainment", "expense"),
    ("Other", "expense"),
    ("Salary", "income"),
    ("Other Income", "income"),
]

Base.metadata.create_all(bind=engine)


def seed_categories():
    """Add the default categories the first time the app runs."""
    db = SessionLocal()
    try:
        if db.query(models.Category).count() == 0:
            db.add_all([models.Category(name=n, type=t) for n, t in DEFAULT_CATEGORIES])
            db.commit()
    finally:
        db.close()


seed_categories()

app = FastAPI(title="Expense Tracker")
bearer = HTTPBearer()


# ---------- password helpers ----------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 100_000)
    return salt.hex() + ":" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    salt_hex, digest_hex = stored.split(":")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 100_000)
    return hmac.compare_digest(digest.hex(), digest_hex)


# ---------- who is logged in? ----------
def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(bearer),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter(models.User.token == creds.credentials).first()
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or missing token")
    return user


def month_range(month: str):
    """'2026-11' -> (date(2026, 11, 1), date(2026, 11, 30))"""
    try:
        year, mon = map(int, month.split("-"))
        return datetime.date(year, mon, 1), datetime.date(year, mon, monthrange(year, mon)[1])
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="month must look like 2026-11")


def current_month() -> str:
    return datetime.date.today().strftime("%Y-%m")


# ---------- pages ----------
@app.get("/", include_in_schema=False)
def login_page():
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/dashboard", include_in_schema=False)
def dashboard_page():
    return FileResponse(STATIC_DIR / "dashboard.html")


# ---------- auth ----------
@app.post("/register", response_model=schemas.UserOut, status_code=201)
def register(data: schemas.UserCreate, db: Session = Depends(get_db)):
    if db.query(models.User).filter(models.User.email == data.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    user = models.User(name=data.name, email=data.email, password_hash=hash_password(data.password))
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@app.post("/login", response_model=schemas.TokenOut)
def login(data: schemas.LoginRequest, db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.email == data.email).first()
    if user is None or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Wrong email or password")
    user.token = secrets.token_hex(32)
    db.commit()
    return {"access_token": user.token}


@app.get("/me", response_model=schemas.UserOut)
def me(current_user: models.User = Depends(get_current_user)):
    return current_user


# ---------- categories ----------
@app.get("/categories", response_model=List[schemas.CategoryOut])
def list_categories(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return db.query(models.Category).all()


# ---------- transactions ----------
def tx_to_dict(tx: models.Transaction):
    return {
        "id": tx.id,
        "description": tx.description,
        "amount": tx.amount,
        "type": tx.type,
        "date": tx.date,
        "category_id": tx.category_id,
        "category_name": tx.category.name,
    }


@app.post("/transactions", response_model=schemas.TransactionOut, status_code=201)
def add_transaction(
    data: schemas.TransactionCreate,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    category = db.get(models.Category, data.category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Category not found")
    if category.type != data.type:
        raise HTTPException(status_code=400, detail="Category does not match the transaction type")
    tx = models.Transaction(user_id=user.id, **data.model_dump())
    db.add(tx)
    db.commit()
    db.refresh(tx)
    return tx_to_dict(tx)


@app.get("/transactions", response_model=List[schemas.TransactionOut])
def list_transactions(
    month: Optional[str] = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    start, end = month_range(month or current_month())
    rows = (
        db.query(models.Transaction)
        .filter(
            models.Transaction.user_id == user.id,
            models.Transaction.date >= start,
            models.Transaction.date <= end,
        )
        .order_by(models.Transaction.date.desc(), models.Transaction.id.desc())
        .all()
    )
    return [tx_to_dict(tx) for tx in rows]


@app.delete("/transactions/{tx_id}", status_code=204)
def delete_transaction(
    tx_id: int,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    tx = db.get(models.Transaction, tx_id)
    if tx is None or tx.user_id != user.id:
        raise HTTPException(status_code=404, detail="Transaction not found")
    db.delete(tx)
    db.commit()


# ---------- budget ----------
@app.put("/budget")
def set_budget(
    data: schemas.BudgetSet,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Set (or change) the overall budget for one month."""
    budget = (
        db.query(models.Budget)
        .filter(
            models.Budget.user_id == user.id,
            models.Budget.month == data.month,
            models.Budget.category_id.is_(None),
        )
        .first()
    )
    if budget:
        budget.amount = data.amount
    else:
        db.add(models.Budget(user_id=user.id, month=data.month, amount=data.amount))
    db.commit()
    return {"month": data.month, "amount": data.amount}


# ---------- summary ----------
@app.get("/summary")
def summary(
    month: Optional[str] = None,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    month = month or current_month()
    start, end = month_range(month)

    rows = (
        db.query(models.Transaction.type, func.sum(models.Transaction.amount))
        .filter(
            models.Transaction.user_id == user.id,
            models.Transaction.date >= start,
            models.Transaction.date <= end,
        )
        .group_by(models.Transaction.type)
        .all()
    )
    totals = {t: float(total) for t, total in rows}
    income = totals.get("income", 0.0)
    spent = totals.get("expense", 0.0)

    budget_row = (
        db.query(models.Budget)
        .filter(
            models.Budget.user_id == user.id,
            models.Budget.month == month,
            models.Budget.category_id.is_(None),
        )
        .first()
    )
    budget = budget_row.amount if budget_row else None

    return {
        "month": month,
        "income": round(income, 2),
        "spent": round(spent, 2),
        "balance": round(income - spent, 2),
        "budget": budget,
        "budget_remaining": round(budget - spent, 2) if budget is not None else None,
        "percent_used": round(spent / budget * 100, 1) if budget else None,
    }
