# ======================================================================
# File: api/auth_routes.py (UPDATED with Logout Endpoint)
# Description: Public authentication endpoints (signup, login, logout, and first admin setup).
# ======================================================================

from datetime import datetime
from fastapi import APIRouter, HTTPException, status, Depends
from fastapi.security import HTTPAuthorizationCredentials
from pymongo.errors import DuplicateKeyError
from jose import jwt, JWTError


from .auth import (
    create_access_token, get_password_hash, verify_password, user_collection,
    UserRole, bearer_scheme, token_blocklist_collection, SECRET_KEY, ALGORITHM
)
from pydantic import BaseModel, EmailStr

router = APIRouter()

# --- Pydantic Models ---
class UserCreate(BaseModel):
    name: str
    email: EmailStr
    password: str

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class Token(BaseModel):
    access_token: str
    token_type: str

class LoginResponse(BaseModel):
    name: str
    email: EmailStr
    role: UserRole
    token: Token

# --- Endpoints ---

@router.post("/create-first-admin", status_code=status.HTTP_201_CREATED, tags=["Authentication - Initial Setup"])
async def create_first_admin(user_data: UserCreate):
    """
    Creates the very first Admin account.
    **IMPORTANT:** This endpoint will only work if there are NO other admin accounts in the database.
    It is intended for one-time initial setup.
    """
    # Check if an admin already exists
    if user_collection.find_one({"role": UserRole.admin}):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An admin account already exists. This endpoint is for initial setup only."
        )

    hashed_password = get_password_hash(user_data.password)
    user_object = {
        "name": user_data.name,
        "email": user_data.email,
        "hashed_password": hashed_password,
        "role": UserRole.admin,  # Assign the admin role
        "is_active": True,
        "login_count": 0,
        "last_login": None
    }
    try:
        user_collection.insert_one(user_object)
    except DuplicateKeyError:
        # This can happen if the email exists but with a different role
        raise HTTPException(status_code=409, detail=f"User with email '{user_data.email}' already exists.")
    
    return {"message": "First admin account created successfully. You can now log in and create other users."}


@router.post("/signup", status_code=status.HTTP_201_CREATED, tags=["Authentication"])
async def signup(user_data: UserCreate):
    """Public registration. Creates a standard user account."""
    hashed_password = get_password_hash(user_data.password)
    user_object = {
        "name": user_data.name, "email": user_data.email, "hashed_password": hashed_password,
        "role": UserRole.user,
        "is_active": True,
        "login_count": 0, "last_login": None
    }
    try:
        user_collection.insert_one(user_object)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="User with this email already exists.")
    return {"message": "User created successfully. You can now log in."}


@router.post("/login", response_model=LoginResponse, tags=["Authentication"])
async def login(login_data: LoginRequest):
    """Logs in a user, returning their details, role, and token."""
    user = user_collection.find_one({"email": login_data.email})
    
    if not user or not verify_password(login_data.password, user["hashed_password"]):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
        
    if not user.get("is_active", False):
        raise HTTPException(status_code=403, detail="This user account has been banned.")

    user_collection.find_one_and_update(
        {"email": user["email"]},
        {"$set": {"last_login": datetime.utcnow()}, "$inc": {"login_count": 1}}
    )

    access_token = create_access_token(user)

    return LoginResponse(
        name=user["name"], email=user["email"], role=user["role"],
        token=Token(access_token=access_token, token_type="bearer")
    )


@router.post("/logout", status_code=status.HTTP_200_OK, tags=["Authentication"])
async def logout(credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)):
    """
    Logs out the current user by invalidating their token.
    The token is added to a blocklist until it naturally expires.
    """
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        # Add the token to the blocklist collection with its expiration time
        token_blocklist_collection.insert_one({
            "token": token,
            "expire_at": datetime.fromtimestamp(payload['exp'])
        })
    except JWTError:
        # This case is unlikely if the user is already authenticated but is good practice
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token for logout",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    return {"message": "Successfully logged out"}