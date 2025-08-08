# ======================================================================
# File: main.py
# Description: Main application entrypoint.
# ======================================================================
from fastapi import FastAPI
from api.routes import router as api_router
from api.auth_routes import router as auth_router
from api.admin_routes import router as admin_router
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="Automation API with RBAC",
    version="1.1.0",
    description="Resume parsing, job scraping, and matching with advanced Role-Based Access Control."
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Include Routers ---
app.include_router(auth_router, prefix="/auth")
app.include_router(admin_router, prefix="/admin")
app.include_router(api_router)


@app.get("/")
def root():
    return {"message": "Job Automation API with RBAC is running"}