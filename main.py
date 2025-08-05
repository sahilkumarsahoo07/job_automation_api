from fastapi import FastAPI
from api.routes import router as api_router

app = FastAPI(
    title="Job Automation API",
    version="1.0.0",
    description="Resume parsing, job scraping, and matching with MongoDB"
)

app.include_router(api_router)

@app.get("/")
def root():
    return {"message": "Job Automation API is running"}
