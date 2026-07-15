from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.database import get_db
from app.config import get_settings

router = APIRouter(tags=["System"])
settings = get_settings()


@router.get("/health")
def health():
    return {"status": "ok", "service": settings.app_name, "environment": settings.environment}


@router.get("/ready")
def readiness(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ready", "database": "connected"}
