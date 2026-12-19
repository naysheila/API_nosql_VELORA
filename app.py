import os
from datetime import datetime, timezone
from typing import List, Optional, Literal

from bson import ObjectId
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field
from pymongo import MongoClient

# Load konfigurasi dari file .env milikmu
load_dotenv()

MONGODB_CONNECTION = os.getenv("MONGODB_CONNECTION")
DATABASE_NAME = os.getenv("DATABASE_NAME")

if not MONGODB_CONNECTION or not DATABASE_NAME:
    raise ValueError("MONGODB_CONNECTION atau DATABASE_NAME belum diatur di file .env")

client = MongoClient(MONGODB_CONNECTION)
db = client[DATABASE_NAME]

# 5 Collection (hybrid: goals_savings di-embed ke dalam goals)
users_col = db["users"]
categories_col = db["categories"]
goals_col = db["goals"]
transactions_col = db["transactions"]
budgets_col = db["budget_allocations"]

app = FastAPI(title="API Manajemen Keuangan (MongoDB)", version="1.0.0")


# ---------- Helper ----------
def parse_object_id(id_str: str) -> ObjectId:
    if not ObjectId.is_valid(id_str):
        raise HTTPException(status_code=400, detail=f"Format ObjectId tidak valid: {id_str}")
    return ObjectId(id_str)


def serialize_doc(doc: dict) -> dict:
    """Konversi ObjectId ke string agar bisa di-return sebagai JSON."""
    if not doc:
        return doc
    doc["_id"] = str(doc["_id"])
    for key, value in doc.items():
        if isinstance(value, ObjectId):
            doc[key] = str(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    for k, v in item.items():
                        if isinstance(v, ObjectId):
                            item[k] = str(v)
    return doc


# ---------- Aturan Data (pydantic punya) ----------
class UserCreate(BaseModel):
    name: str
    email: str
    password_hash: str

class UserUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    password_hash: Optional[str] = None


class CategoryCreate(BaseModel):
    user_id: str
    name: str
    type: Literal["income", "expense"]

class CategoryUpdate(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None


class GoalSavingCreate(BaseModel):
    amount: float = Field(gt=0)
    note: Optional[str] = ""


class GoalCreate(BaseModel):
    user_id: str
    title: str
    target_amount: float = Field(gt=0)
    deadline: Optional[str] = None
    status: Literal["active", "completed", "cancelled"] = "active"

class GoalUpdate(BaseModel):
    title: Optional[str] = None
    target_amount: Optional[float] = Field(default=None, gt=0)
    deadline: Optional[str] = None
    status: Optional[Literal["active", "completed", "cancelled"]] = None

class GoalSavingUpdate(BaseModel):
    amount: Optional[float] = Field(default=None, gt=0)
    note: Optional[str] = None


class TransactionCreate(BaseModel):
    user_id: str
    category_id: str
    type: Literal["income", "expense"]
    amount: float = Field(gt=0)
    description: Optional[str] = ""
    date: str  # contoh: "2026-12-18"

class TransactionUpdate(BaseModel):
    category_id: Optional[str] = None
    type: Optional[str] = None
    amount: Optional[float] = Field(default=None, gt=0)
    description: Optional[str] = None
    date: Optional[str] = None


class BudgetAllocationCreate(BaseModel):
    user_id: str
    category_id: str
    month: str  # contoh: "2026-12"
    limit_amount: float = Field(gt=0)
    spent_amount: float = Field(default=0, ge=0)

class BudgetUpdate(BaseModel):
    category_id: Optional[str] = None
    month: Optional[str] = None
    limit_amount: Optional[float] = Field(default=None, gt=0)
    spent_amount: Optional[float] = Field(default=None, ge=0)


# ---------- Health Check ----------
@app.get("/check")
def check_health():
    try:
        client.admin.command("ping")
        return {
            "message": "MongoDB connection is healthy.",
            "database": DATABASE_NAME,
            "collections": db.list_collection_names(),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"MongoDB connection error: {e}")


# ---------- USERS ----------
@app.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreate):
    doc = payload.model_dump()
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    result = users_col.insert_one(doc)
    return {"message": "User created", "id": str(result.inserted_id)}


@app.get("/users")
def list_users():
    return [serialize_doc(d) for d in users_col.find().sort("_id", -1)]

@app.delete("/users/{user_id}")
def delete_user(user_id: str):
    oid = parse_object_id(user_id)
    user = users_col.find_one({"_id": oid})
    if not user:
        raise HTTPException(status_code=404, detail="User tidak ditemukan")

    # Cascade delete semua data yang berelasi dengan user_id
    categories_col.delete_many({"user_id": oid})
    goals_col.delete_many({"user_id": oid})
    transactions_col.delete_many({"user_id": oid})
    budgets_col.delete_many({"user_id": oid})

    users_col.delete_one({"_id": oid})
    return {"message": "User dan seluruh data terkait berhasil dihapus."}

@app.put("/users/{user_id}")
def update_user(user_id: str, payload: UserUpdate):
    oid = parse_object_id(user_id)
    update_data = payload.model_dump(exclude_none=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Tidak ada data yang diubah")

    result = users_col.update_one({"_id": oid}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="User tidak ditemukan")
    return {"message": "User berhasil diperbarui"}


# ---------- CATEGORIES ----------
@app.post("/categories", status_code=status.HTTP_201_CREATED)
def create_category(payload: CategoryCreate):
    doc = payload.model_dump()
    doc["user_id"] = parse_object_id(payload.user_id)
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    result = categories_col.insert_one(doc)
    return {"message": "Category created", "id": str(result.inserted_id)}


@app.get("/categories")
def list_categories(user_id: Optional[str] = None):
    query = {"user_id": parse_object_id(user_id)} if user_id else {}
    return [serialize_doc(d) for d in categories_col.find(query).sort("_id", -1)]

@app.put("/categories/{category_id}")
def update_category(category_id: str, payload: CategoryUpdate):
    oid = parse_object_id(category_id)
    update_data = payload.model_dump(exclude_none=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Tidak ada data yang diubah")

    result = categories_col.update_one({"_id": oid}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Kategori tidak ditemukan")
    return {"message": "Kategori berhasil diperbarui"}

@app.delete("/categories/{category_id}")
def delete_category(category_id: str):
    oid = parse_object_id(category_id)
    if not categories_col.find_one({"_id": oid}):
        raise HTTPException(status_code=404, detail="Kategori tidak ditemukan")

    # Cek apakah kategori masih digunakan
    used_in_tx = transactions_col.find_one({"category_id": oid})
    used_in_budget = budgets_col.find_one({"category_id": oid})
    if used_in_tx or used_in_budget:
        raise HTTPException(
            status_code=400,
            detail="Kategori tidak bisa dihapus karena masih digunakan di transaksi atau budget"
        )

    categories_col.delete_one({"_id": oid})
    return {"message": "Kategori berhasil dihapus"}


# ---------- GOALS (Hybrid: goals_savings di-embed) ----------
@app.post("/goals", status_code=status.HTTP_201_CREATED)
def create_goal(payload: GoalCreate):
    doc = payload.model_dump()
    doc["user_id"] = parse_object_id(payload.user_id)
    doc["current_amount"] = 0.0
    doc["savings_history"] = []  # Array embedded pengganti tabel goals_savings
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    result = goals_col.insert_one(doc)
    return {"message": "Goal created", "id": str(result.inserted_id)}


@app.get("/goals")
def list_goals(user_id: Optional[str] = None):
    query = {"user_id": parse_object_id(user_id)} if user_id else {}
    return [serialize_doc(d) for d in goals_col.find(query).sort("_id", -1)]


@app.post("/goals/{goal_id}/savings", status_code=status.HTTP_201_CREATED)
def add_goal_saving(goal_id: str, payload: GoalSavingCreate):
    oid = parse_object_id(goal_id)
    saving_entry = {
        "saving_id": ObjectId(),
        "amount": payload.amount,
        "note": payload.note,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    # Atomik: tambah riwayat ke array + tambahkan nominal ke current_amount
    result = goals_col.update_one(
        {"_id": oid},
        {
            "$push": {"savings_history": saving_entry},
            "$inc": {"current_amount": payload.amount},
        },
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Goal tidak ditemukan")
    return {
        "message": "Goal saving added (embedded)",
        "saving_id": str(saving_entry["saving_id"]),
    }


@app.delete("/goals/{goal_id}")
def delete_goal(goal_id: str):
    result = goals_col.delete_one({"_id": parse_object_id(goal_id)})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Goal tidak ditemukan")
    return {"message": "Goal deleted"}

@app.put("/goals/{goal_id}")
def update_goal(goal_id: str, payload: GoalUpdate):
    oid = parse_object_id(goal_id)
    update_data = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not update_data:
        raise HTTPException(status_code=400, detail="Tidak ada data yang dikirim untuk di-update")

    result = goals_col.update_one({"_id": oid}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Goal tidak ditemukan")
    return {"message": "Goal updated"}


@app.delete("/goals/{goal_id}/savings/{saving_id}")
def delete_goal_saving(goal_id: str, saving_id: str):
    goal_oid = parse_object_id(goal_id)
    saving_oid = parse_object_id(saving_id)

    # 1. Cari setoran yang mau dihapus supaya tahu nominal amount-nya
    goal = goals_col.find_one(
        {"_id": goal_oid, "savings_history.saving_id": saving_oid},
        {"savings_history.$": 1},
    )
    if not goal or not goal.get("savings_history"):
        raise HTTPException(status_code=404, detail="Goal atau saving_id tidak ditemukan")

    deleted_amount = goal["savings_history"][0]["amount"]

    # 2. Hapus dari array ($pull) sekaligus kurangi current_amount ($inc negatif)
    goals_col.update_one(
        {"_id": goal_oid},
        {
            "$pull": {"savings_history": {"saving_id": saving_oid}},
            "$inc": {"current_amount": -deleted_amount},
        },
    )
    return {
        "message": "Goal saving deleted",
        "reduced_amount": deleted_amount,
    }

@app.put("/goals/{goal_id}/savings/{saving_id}")
def update_goal_saving(goal_id: str, saving_id: str, payload: GoalSavingUpdate):
    g_oid = parse_object_id(goal_id)
    goal = goals_col.find_one({"_id": g_oid})
    if not goal:
        raise HTTPException(status_code=404, detail="Goal tidak ditemukan")

    # Cari item saving lama di dalam array savings_history
    target_saving = next(
        (s for s in goal.get("savings_history", []) if s.get("saving_id") == saving_id),
        None
    )
    if not target_saving:
        raise HTTPException(status_code=404, detail="Riwayat setoran tidak ditemukan")

    update_fields = {}
    inc_fields = {}

    if payload.amount is not None:
        diff = payload.amount - target_saving["amount"]
        update_fields["savings_history.$.amount"] = payload.amount
        inc_fields["current_amount"] = diff

    if payload.note is not None:
        update_fields["savings_history.$.note"] = payload.note

    if not update_fields:
        raise HTTPException(status_code=400, detail="Tidak ada data yang diubah")

    mongo_update = {"$set": update_fields}
    if inc_fields:
        mongo_update["$inc"] = inc_fields

    goals_col.update_one(
        {"_id": g_oid, "savings_history.saving_id": saving_id},
        mongo_update
    )
    return {"message": "Riwayat setoran berhasil diperbarui"}


# ---------- TRANSACTIONS ----------
@app.post("/transactions", status_code=status.HTTP_201_CREATED)
def create_transaction(payload: TransactionCreate):
    doc = payload.model_dump()
    doc["user_id"] = parse_object_id(payload.user_id)
    doc["category_id"] = parse_object_id(payload.category_id)
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    result = transactions_col.insert_one(doc)
    return {"message": "Transaction created", "id": str(result.inserted_id)}


@app.get("/transactions")
def list_transactions(user_id: Optional[str] = None):
    query = {"user_id": parse_object_id(user_id)} if user_id else {}
    return [serialize_doc(d) for d in transactions_col.find(query).sort("_id", -1)]


@app.delete("/transactions/{transaction_id}")
def delete_transaction(transaction_id: str):
    result = transactions_col.delete_one({"_id": parse_object_id(transaction_id)})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Transaction tidak ditemukan")
    return {"message": "Transaction deleted"}

@app.put("/transactions/{transaction_id}")
def update_transaction(transaction_id: str, payload: TransactionUpdate):
    oid = parse_object_id(transaction_id)
    update_data = payload.model_dump(exclude_none=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Tidak ada data yang diubah")

    if "category_id" in update_data:
        update_data["category_id"] = parse_object_id(update_data["category_id"])

    result = transactions_col.update_one({"_id": oid}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Transaksi tidak ditemukan")
    return {"message": "Transaksi berhasil diperbarui"}


# ---------- BUDGET ALLOCATIONS ----------
@app.post("/budgets", status_code=status.HTTP_201_CREATED)
def create_budget(payload: BudgetAllocationCreate):
    doc = payload.model_dump()
    doc["user_id"] = parse_object_id(payload.user_id)
    doc["category_id"] = parse_object_id(payload.category_id)
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    result = budgets_col.insert_one(doc)
    return {"message": "Budget allocation created", "id": str(result.inserted_id)}


@app.get("/budgets")
def list_budgets(user_id: Optional[str] = None, month: Optional[str] = None):
    query = {}
    if user_id:
        query["user_id"] = parse_object_id(user_id)
    if month:
        query["month"] = month
    return [serialize_doc(d) for d in budgets_col.find(query).sort("_id", -1)]

@app.put("/budgets/{budget_id}")
def update_budget(budget_id: str, payload: BudgetUpdate):
    oid = parse_object_id(budget_id)
    update_data = payload.model_dump(exclude_none=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Tidak ada data yang diubah")

    if "category_id" in update_data:
        update_data["category_id"] = parse_object_id(update_data["category_id"])

    result = budgets_col.update_one({"_id": oid}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Budget tidak ditemukan")
    return {"message": "Budget berhasil diperbarui"}


@app.delete("/budgets/{budget_id}")
def delete_budget(budget_id: str):
    oid = parse_object_id(budget_id)
    result = budgets_col.delete_one({"_id": oid})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Budget tidak ditemukan")
    return {"message": "Budget berhasil dihapus"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=5001, reload=True)