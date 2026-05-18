from fastapi import FastAPI, APIRouter, HTTPException
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import asyncio
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from typing import List, Optional
import uuid
from datetime import datetime, timezone
import resend


ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# Configure logging early so it's available throughout the module
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# MongoDB connection (Safe & Optional Setup)
mongo_url = os.environ.get('MONGO_URL', '')
db = None
if mongo_url and not any(placeholder in mongo_url for placeholder in ["<username>", "<password>", "xxxxxx"]):
    try:
        # Set a short server selection timeout to avoid hanging if the database is down
        client = AsyncIOMotorClient(mongo_url, serverSelectionTimeoutMS=2000)
        db = client[os.environ.get('DB_NAME', 'marcarise')]
        logger.info("MongoDB initialized successfully.")
    except Exception as e:
        logger.warning("Could not initialize MongoDB client: %s. Continuing with database bypassed.", e)
else:
    logger.info("MongoDB is not configured or using placeholders. Database logging is bypassed.")

# Resend setup
resend.api_key = os.environ.get("RESEND_API_KEY", "")
RESEND_FROM_EMAIL = os.environ.get('RESEND_FROM_EMAIL', 'onboarding@resend.dev')
RESEND_TO_EMAIL = os.environ.get('RESEND_TO_EMAIL', 'sam.marcarise@gmail.com')

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")


# Define Models
class StatusCheck(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    client_name: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class StatusCheckCreate(BaseModel):
    client_name: str


class ContactSubmission(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    phone: str = Field(..., min_length=6, max_length=40)
    services: List[str] = Field(..., min_length=1)
    website_url: Optional[str] = Field(default="", max_length=300)
    message: str = Field(..., min_length=5, max_length=4000)


def _build_email_html(payload: ContactSubmission) -> str:
    services_html = "".join(
        f"<li style='margin:4px 0;'>{s}</li>" for s in payload.services
    ) or "<li style='color:#94a3b8;'>None selected</li>"
    website = payload.website_url or "<span style='color:#94a3b8;'>—</span>"
    phone = payload.phone or "<span style='color:#94a3b8;'>—</span>"
    safe_msg = payload.message.replace("\n", "<br/>")
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: Inter, Arial, sans-serif; background:#f6f9ff; padding:32px 0;">
      <tr><td align="center">
        <table width="600" cellpadding="0" cellspacing="0" style="background:#ffffff; border-radius:24px; padding:40px; box-shadow:0 12px 48px rgba(37,99,235,0.08);">
          <tr><td>
            <p style="letter-spacing:0.3em; font-size:11px; font-weight:800; color:#2563eb; margin:0 0 12px 0;">NEW INQUIRY · MARCA RISE</p>
            <h1 style="font-family:Poppins,Arial,sans-serif; font-size:28px; font-weight:900; color:#0f172a; margin:0 0 24px 0;">{payload.full_name}</h1>
            <table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">
              <tr><td style="padding:10px 0; color:#64748b; font-size:13px;">Email</td><td style="padding:10px 0; color:#0f172a; font-weight:600; text-align:right;">{payload.email}</td></tr>
              <tr><td style="padding:10px 0; color:#64748b; font-size:13px; border-top:1px solid #eef2ff;">Phone</td><td style="padding:10px 0; color:#0f172a; font-weight:600; text-align:right; border-top:1px solid #eef2ff;">{phone}</td></tr>
              <tr><td style="padding:10px 0; color:#64748b; font-size:13px; border-top:1px solid #eef2ff;">Website</td><td style="padding:10px 0; color:#0f172a; font-weight:600; text-align:right; border-top:1px solid #eef2ff;">{website}</td></tr>
            </table>
            <p style="font-size:11px; letter-spacing:0.25em; font-weight:800; color:#2563eb; margin:32px 0 8px 0;">SERVICES INTERESTED</p>
            <ul style="padding-left:18px; margin:0 0 24px 0; color:#0f172a; font-size:15px;">{services_html}</ul>
            <p style="font-size:11px; letter-spacing:0.25em; font-weight:800; color:#2563eb; margin:24px 0 8px 0;">MESSAGE</p>
            <div style="background:#f8fbff; border:1px solid #e0ecff; border-radius:16px; padding:20px; color:#0f172a; font-size:15px; line-height:1.6;">{safe_msg}</div>
            <p style="margin-top:32px; color:#94a3b8; font-size:12px;">Sent automatically from marcarise.in contact form.</p>
          </td></tr>
        </table>
      </td></tr>
    </table>
    """


@api_router.get("/")
async def root():
    return {"message": "Marca Rise API"}


@api_router.post("/contact")
async def submit_contact(payload: ContactSubmission):
    record = {
        "id": str(uuid.uuid4()),
        "full_name": payload.full_name,
        "email": payload.email,
        "phone": payload.phone or "",
        "services": payload.services,
        "website_url": payload.website_url or "",
        "message": payload.message,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "email_status": "pending",
        "email_id": None,
    }

    if not resend.api_key:
        record["email_status"] = "skipped_no_api_key"
        if db is not None:
            try:
                await asyncio.wait_for(db.contact_submissions.insert_one(dict(record)), timeout=2.0)
            except Exception as db_exc:
                logger.warning("Failed to save to MongoDB: %s", db_exc)
        raise HTTPException(status_code=400, detail="Email service is not configured.")

    subject = f"New inquiry · {payload.full_name}"
    html = _build_email_html(payload)

    try:
        params = {
            "from": RESEND_FROM_EMAIL,
            "to": [RESEND_TO_EMAIL],
            "reply_to": payload.email,
            "subject": subject,
            "html": html,
        }
        result = await asyncio.to_thread(resend.Emails.send, params)
        record["email_status"] = "sent"
        record["email_id"] = result.get("id") if isinstance(result, dict) else None
        
        if db is not None:
            try:
                await asyncio.wait_for(db.contact_submissions.insert_one(dict(record)), timeout=2.0)
            except Exception as db_exc:
                logger.warning("Failed to save to MongoDB: %s", db_exc)
                
        return {"status": "success", "id": record["id"]}
    except Exception as exc:
        logger.exception("Resend send failed: %s", exc)
        record["email_status"] = "failed"
        record["email_error"] = str(exc)
        
        if db is not None:
            try:
                await asyncio.wait_for(db.contact_submissions.insert_one(dict(record)), timeout=2.0)
            except Exception as db_exc:
                logger.warning("Failed to save to MongoDB: %s", db_exc)
                
        raise HTTPException(status_code=400, detail="Could not deliver your message. Please try again shortly.")


@api_router.post("/status", response_model=StatusCheck)
async def create_status_check(input: StatusCheckCreate):
    status_obj = StatusCheck(**input.model_dump())
    doc = status_obj.model_dump()
    doc['timestamp'] = doc['timestamp'].isoformat()
    if db is not None:
        try:
            await asyncio.wait_for(db.status_checks.insert_one(doc), timeout=2.0)
        except Exception as db_exc:
            logger.warning("Failed to save status check to MongoDB: %s", db_exc)
    return status_obj


@api_router.get("/status", response_model=List[StatusCheck])
async def get_status_checks():
    if db is None:
        return []
    try:
        status_checks = await asyncio.wait_for(
            db.status_checks.find({}, {"_id": 0}).to_list(1000), 
            timeout=2.0
        )
        for check in status_checks:
            if isinstance(check['timestamp'], str):
                check['timestamp'] = datetime.fromisoformat(check['timestamp'])
        return status_checks
    except Exception as db_exc:
        logger.warning("Failed to fetch status checks from MongoDB: %s", db_exc)
        return []


# Include the router in the main app
app.include_router(api_router)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
