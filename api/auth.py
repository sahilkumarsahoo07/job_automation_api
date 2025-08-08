# ======================================================================
# File: api/auth.py (UPDATED with full RBAC and Logout)
# ======================================================================

from datetime import datetime, timedelta
from typing import Optional
from enum import Enum

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr, Field  # <-- Import Field
from pymongo import MongoClient

# This import might seem odd, but it's to access the PyObjectId type you defined.
# For larger apps, this could be moved to a shared models.py file.
from .models import PyObjectId

# --- Configuration ---
SECRET_KEY = "YOUR_SUPER_SECRET_KEY_CHANGE_IT_NOW"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60

# --- Database Connection ---
MONGO_URI = "mongodb+srv://ssahoo:oZaJBts4kZBrWW4U@cluster0.7myzfeh.mongodb.net/?retryWrites=true&w=majority&appName=Cluster0"
client = MongoClient(MONGO_URI)
db = client["job_automation"]
user_collection = db["users"]
user_collection.create_index("email", unique=True)

token_blocklist_collection = db["token_blocklist"]
token_blocklist_collection.create_index("expire_at", expireAfterSeconds=0)

# --- Password Hashing ---
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# --- Bearer Scheme ---
bearer_scheme = HTTPBearer()

# --- Define User Roles ---
class UserRole(str, Enum):
    admin = "admin"
    manager = "manager"
    user = "user"

# --- Pydantic Models for Auth (Updated) ---
# --- MODIFICATION START ---
class UserInDB(BaseModel):
    id: PyObjectId = Field(alias="_id")
    name: str
    email: EmailStr
    role: UserRole
    is_active: bool
    hashed_password: str
    login_count: int = 0
    last_login: Optional[datetime] = None

    class Config:
        populate_by_name = True
        arbitrary_types_allowed = True

# --- MODIFICATION END ---

class TokenData(BaseModel):
    email: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None

# --- Helper Functions (No changes needed below this line in this file) ---
def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)

def create_access_token(user: dict) -> str:
    to_encode = {
        "sub": user["email"],
        "role": user["role"],
        "is_active": user["is_active"]
    }
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)) -> UserInDB:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = credentials.credentials

    if token_blocklist_collection.find_one({"token": token}):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked (user logged out)",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str = payload.get("sub")
        role: str = payload.get("role")
        is_active: bool = payload.get("is_active")
        
        if email is None or role is None or is_active is None:
            raise credentials_exception
        
        if not is_active:
            raise HTTPException(status_code=403, detail="User account is banned.")

    except JWTError:
        raise credentials_exception
        
    user = user_collection.find_one({"email": email})
    if user is None or not user.get("is_active"):
        raise credentials_exception
        
    return UserInDB(**user)

async def require_manager(current_user: UserInDB = Depends(get_current_user)):
    if current_user.role not in [UserRole.admin, UserRole.manager]:
        raise HTTPException(status_code=403, detail="Manager or Admin role required.")
    return current_user

async def require_admin(current_user: UserInDB = Depends(get_current_user)):
    if current_user.role != UserRole.admin:
        raise HTTPException(status_code=403, detail="Admin role required.")
    return current_user