from fastapi import FastAPI, APIRouter, HTTPException
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
import random
import string
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from typing import List, Optional
import uuid
from datetime import datetime, timezone, timedelta
import re

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# OTP storage (in-memory for simplicity, expires after 10 minutes)
otp_storage = {}

def generate_otp():
    return ''.join(random.choices(string.digits, k=6))

def validate_indian_phone(phone: str) -> bool:
    # Remove spaces and dashes
    cleaned = re.sub(r'[\s\-]', '', phone)
    # Check for Indian phone number patterns
    # +91XXXXXXXXXX or 91XXXXXXXXXX or XXXXXXXXXX
    pattern = r'^(\+91|91)?[6-9]\d{9}$'
    return bool(re.match(pattern, cleaned))

# Define Models
class StatusCheck(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    client_name: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class StatusCheckCreate(BaseModel):
    client_name: str

class OTPRequest(BaseModel):
    email: EmailStr

class OTPVerify(BaseModel):
    email: EmailStr
    otp: str

class LeadCreate(BaseModel):
    first_name: str
    last_name: str
    company_name: str
    website: str
    work_email: EmailStr
    phone_number: str
    query: Optional[str] = ""
    opt_in: bool = False
    email_verified: bool = False

class Lead(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    first_name: str
    last_name: str
    company_name: str
    website: str
    work_email: str
    phone_number: str
    query: str
    opt_in: bool
    email_verified: bool
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source: str = "Hyderabad Landing Page"

class OTPResponse(BaseModel):
    success: bool
    message: str

# Routes
@api_router.get("/")
async def root():
    return {"message": "Bridgei2p VoIP Hyderabad API"}

@api_router.post("/status", response_model=StatusCheck)
async def create_status_check(input: StatusCheckCreate):
    status_dict = input.model_dump()
    status_obj = StatusCheck(**status_dict)
    doc = status_obj.model_dump()
    doc['timestamp'] = doc['timestamp'].isoformat()
    _ = await db.status_checks.insert_one(doc)
    return status_obj

@api_router.get("/status", response_model=List[StatusCheck])
async def get_status_checks():
    status_checks = await db.status_checks.find({}, {"_id": 0}).to_list(1000)
    for check in status_checks:
        if isinstance(check['timestamp'], str):
            check['timestamp'] = datetime.fromisoformat(check['timestamp'])
    return status_checks

# OTP Endpoints
@api_router.post("/send-otp", response_model=OTPResponse)
async def send_otp(request: OTPRequest):
    """Generate and store OTP for email verification"""
    otp = generate_otp()
    expiry = datetime.now(timezone.utc) + timedelta(minutes=10)
    
    otp_storage[request.email] = {
        "otp": otp,
        "expiry": expiry,
        "attempts": 0
    }
    
    # In production, send actual email here
    # For now, we'll simulate by storing and returning success
    # The OTP is logged for testing purposes
    logging.info(f"OTP for {request.email}: {otp}")
    
    return OTPResponse(
        success=True,
        message=f"OTP sent to {request.email}. Please check your email."
    )

@api_router.post("/verify-otp", response_model=OTPResponse)
async def verify_otp(request: OTPVerify):
    """Verify the OTP for email"""
    email_data = otp_storage.get(request.email)
    
    if not email_data:
        raise HTTPException(status_code=400, detail="No OTP found for this email. Please request a new one.")
    
    if email_data["attempts"] >= 3:
        del otp_storage[request.email]
        raise HTTPException(status_code=400, detail="Too many attempts. Please request a new OTP.")
    
    if datetime.now(timezone.utc) > email_data["expiry"]:
        del otp_storage[request.email]
        raise HTTPException(status_code=400, detail="OTP expired. Please request a new one.")
    
    if email_data["otp"] != request.otp:
        email_data["attempts"] += 1
        raise HTTPException(status_code=400, detail="Invalid OTP. Please try again.")
    
    # OTP verified successfully
    del otp_storage[request.email]
    return OTPResponse(success=True, message="Email verified successfully!")

# For testing/demo - get OTP directly
@api_router.get("/get-otp/{email}")
async def get_otp_for_testing(email: str):
    """Get OTP for testing purposes only"""
    email_data = otp_storage.get(email)
    if not email_data:
        raise HTTPException(status_code=404, detail="No OTP found")
    return {"otp": email_data["otp"]}

# Lead Endpoints
@api_router.post("/leads", response_model=Lead)
async def create_lead(lead_input: LeadCreate):
    """Create a new lead from the contact form"""
    
    # Validate phone number
    if not validate_indian_phone(lead_input.phone_number):
        raise HTTPException(
            status_code=400, 
            detail="Please enter a valid Indian phone number"
        )
    
    # Check if email was verified
    if not lead_input.email_verified:
        raise HTTPException(
            status_code=400,
            detail="Please verify your email before submitting"
        )
    
    lead_dict = lead_input.model_dump()
    lead_obj = Lead(**lead_dict)
    
    doc = lead_obj.model_dump()
    doc['created_at'] = doc['created_at'].isoformat()
    
    _ = await db.leads.insert_one(doc)
    
    return lead_obj

@api_router.get("/leads", response_model=List[Lead])
async def get_leads():
    """Get all leads (for admin purposes)"""
    leads = await db.leads.find({}, {"_id": 0}).to_list(1000)
    for lead in leads:
        if isinstance(lead['created_at'], str):
            lead['created_at'] = datetime.fromisoformat(lead['created_at'])
    return leads

# Include the router in the main app
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
