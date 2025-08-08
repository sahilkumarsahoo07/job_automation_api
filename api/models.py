# ======================================================================
# File: api/models.py
# Description: Shared Pydantic models to prevent circular imports.
# ======================================================================

from pydantic import BaseModel, Field, EmailStr
from pydantic_core import core_schema
from typing import List, Optional, Any
from datetime import datetime
from bson import ObjectId

# ... (keep your PyObjectId class)
class PyObjectId(str):
    @classmethod
    def __get_pydantic_core_schema__(cls, s, h) -> core_schema.CoreSchema:
        def v(v):
            if not ObjectId.is_valid(v): raise ValueError('Invalid ObjectId')
            return ObjectId(v)
        s = core_schema.chain_schema([core_schema.str_schema(), core_schema.no_info_plain_validator_function(v)])
        return core_schema.union_schema([core_schema.is_instance_schema(ObjectId), s], serialization=core_schema.plain_serializer_function_ser_schema(str))
    @classmethod
    def __get_pydantic_json_schema__(cls, c, h) -> dict[str, Any]:
        return {"type": "string", "pattern": r"^[0-9a-fA-F]{24}$"}
# ...

class ResumeModel(BaseModel):
    id: PyObjectId = Field(alias="_id")
    name: str
    email: str
    phone: str
    skills: List[str]
    uploaded_at: datetime
    uploaded_by_email: Optional[EmailStr] = None
    class Config: populate_by_name = True; arbitrary_types_allowed = True

# --- MODIFICATION IS HERE ---
class JobModel(BaseModel):
    title: str
    company: str
    location: str
    link: str
    source: str
    description: Optional[str] = None
    # Add fields for the new structured data
    pay: Optional[str] = None
    job_type: Optional[str] = None
    schedule: Optional[str] = None
# --- END MODIFICATION ---

class JobInDBModel(JobModel):
    id: PyObjectId = Field(alias="_id")
    scraped_at: datetime
    scraped_by_user_id: PyObjectId
    class Config: populate_by_name = True; arbitrary_types_allowed = True
    
class RankedJobModel(JobModel):
    score: float
    matched_skills: List[str]

class UserScrapingStats(BaseModel):
    user_id: PyObjectId
    name: str
    email: EmailStr
    total_scrape_sessions: int
    total_jobs_added: int