# ======================================================================
# File: api/admin_routes.py
# Description: Endpoints for Manager and Admin user management and statistics.
# ======================================================================

from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import EmailStr

# Local imports from your project structure
from .auth import (
    user_collection, get_password_hash, UserInDB, UserRole,
    require_manager, require_admin, db as auth_db  # Import the db connection from auth
)
from .auth_routes import UserCreate
from .models import UserScrapingStats  # Import the new model for stats

router = APIRouter()

# --- Database Collections ---
# Get the collection for the new statistics endpoint
scrape_logs_collection = auth_db["scrape_logs"]


# --- Pydantic Models ---
class PrivilegedUserCreate(UserCreate):
    role: UserRole = UserRole.user


# --- Endpoints ---

@router.post("/create-user", status_code=status.HTTP_201_CREATED, tags=["Admin & Manager Actions"])
async def create_user_by_admin(user_data: PrivilegedUserCreate, current_admin: UserInDB = Depends(require_admin)):
    """[ADMIN ONLY] Creates a new user with a specified role (admin, manager, or user)."""
    if user_data.role == UserRole.admin and current_admin.email == user_data.email:
         raise HTTPException(status_code=400, detail="Admin cannot create themselves.")
         
    hashed_password = get_password_hash(user_data.password)
    user_object = user_data.dict()
    user_object["hashed_password"] = hashed_password
    user_object["is_active"] = True
    user_object["login_count"] = 0
    user_object["last_login"] = None
    del user_object["password"]

    user_collection.insert_one(user_object)
    return {"message": f"User '{user_data.name}' created with role '{user_data.role.value}'."}


@router.delete("/delete-user/{email_to_delete}", status_code=status.HTTP_200_OK, tags=["Admin & Manager Actions"])
async def delete_user(email_to_delete: EmailStr, current_user: UserInDB = Depends(require_manager)):
    """[MANAGER/ADMIN ONLY] Deletes a user account. Admins cannot be deleted."""
    user_to_delete = user_collection.find_one({"email": email_to_delete})
    if not user_to_delete:
        raise HTTPException(status_code=404, detail="User not found.")
    if user_to_delete["role"] == UserRole.admin:
        raise HTTPException(status_code=403, detail="Admins cannot be deleted.")
    if current_user.email == email_to_delete:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")

    user_collection.delete_one({"email": email_to_delete})
    return {"message": f"User '{email_to_delete}' has been deleted."}


@router.put("/ban-user/{email_to_ban}", status_code=status.HTTP_200_OK, tags=["Admin & Manager Actions"])
async def ban_user(email_to_ban: EmailStr, current_admin: UserInDB = Depends(require_admin)):
    """[ADMIN ONLY] Bans a user by setting their 'is_active' status to False."""
    if current_admin.email == email_to_ban:
        raise HTTPException(status_code=400, detail="Admin cannot ban themselves.")
    result = user_collection.update_one({"email": email_to_ban}, {"$set": {"is_active": False}})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"message": f"User '{email_to_ban}' has been banned."}


@router.put("/unban-user/{email_to_unban}", status_code=status.HTTP_200_OK, tags=["Admin & Manager Actions"])
async def unban_user(email_to_unban: EmailStr, current_admin: UserInDB = Depends(require_admin)):
    """[ADMIN ONLY] Un-bans a user by setting their 'is_active' status to True."""
    result = user_collection.update_one({"email": email_to_unban}, {"$set": {"is_active": True}})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"message": f"User '{email_to_unban}' is now active."}


@router.get("/users", response_model=List[UserInDB], tags=["Admin & Manager Actions"])
async def get_all_users(current_admin: UserInDB = Depends(require_admin)):
    """[ADMIN ONLY] Retrieves a list of all users in the system."""
    users = list(user_collection.find())
    # We must explicitly convert each document to the Pydantic model
    return [UserInDB(**user) for user in users]


@router.get("/users/scraping-stats", response_model=List[UserScrapingStats], tags=["Admin & Manager Actions"])
async def get_user_scraping_stats(current_user: UserInDB = Depends(require_manager)):
    """
    [MANAGER/ADMIN ONLY] Retrieves statistics on job scraping activity for all users.
    Provides a count of how many times each user has run a scrape and the total
    number of jobs they have added to the database.
    """
    pipeline = [
        # Stage 1: Group log entries by user_id to sum up their activity.
        {
            "$group": {
                "_id": "$user_id",
                "total_scrape_sessions": {"$sum": 1},
                "total_jobs_added": {"$sum": "$new_jobs_added"}
            }
        },
        # Stage 2: Perform a left join with the 'users' collection to fetch user details.
        {
            "$lookup": {
                "from": "users",
                "localField": "_id",
                "foreignField": "_id",
                "as": "userDetails"
            }
        },
        # Stage 3: The $lookup stage creates an array; unwind it to deconstruct.
        # Use preserveNullAndEmptyArrays to keep users who may have logged but not scraped.
        {
            "$unwind": {
                "path": "$userDetails",
                "preserveNullAndEmptyArrays": True
            }
        },
        # Stage 4: Project (shape) the final output to match the Pydantic model.
        {
            "$project": {
                "_id": 0,
                "user_id": "$_id",
                "name": "$userDetails.name",
                "email": "$userDetails.email",
                "total_scrape_sessions": 1,
                "total_jobs_added": 1
            }
        },
        # Stage 5: Sort the results for easy viewing, most active users first.
        {
            "$sort": {"total_jobs_added": -1}
        }
    ]

    stats = list(scrape_logs_collection.aggregate(pipeline))

    # In the rare case a user was deleted but their logs remain, their name/email would be null.
    # This list comprehension filters them out to ensure clean data.
    return [stat for stat in stats if stat.get("email")]