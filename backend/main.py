import shutil
import os
import json
import random
import secrets
import re
import requests
import smtplib
import sqlite3
from email.message import EmailMessage
from typing import List, Optional
from datetime import datetime, timedelta
from uuid import uuid4
from math import radians, cos, sin, asin, sqrt
from fastapi import FastAPI, UploadFile, File, Form, Depends, HTTPException, Header, BackgroundTasks, Request
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
import jwt
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, or_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker, Session
from passlib.context import CryptContext
from pydantic import BaseModel
from google.oauth2 import id_token as google_id_token
from google.auth.transport import requests as google_requests
from models import Base, User, VerificationPin, FailedLoginAttempt, PasswordResetPinIssue, DuckType, UserDuck, DuckGive, DuckDrop, DropClaim, Trade, UserMilestone, Milestone, PhotoReaction, MarketListing, Favorite, SavedSearch, ListingReport, Notification, Meetup, MeetupRsvp, PlaceSearch, SosRequest, SosResponse, AdminAuditLog, Squad, SquadMember, SquadInvite, RigProfile
from schemas import UserProfileUpdate, UserProfileResponse, UserCreate, SquadCreate, SquadResponse, SquadDetailResponse, SquadMemberDetail, SquadUpdate, SquadTransfer, SquadInviteCreate, SquadInviteResponse, SquadFeedEvent, RigCreate, RigResponse
from meetup_parse import parse_meetup_note
import duck_ai
import profanity
import holiday_ducks
import jtapbot
import fcm_direct
from dotenv import load_dotenv

# Load backend/.env (SMTP, hCaptcha, secrets) when present. Without this,
# os.environ below reads only the process environment and .env is ignored,
# so SMTP/HCaptcha stay empty and email sending reports "not configured".
load_dotenv()

# Password hashing setup
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# --- File storage (configurable for hosted deploys) ---
# Set DATA_DIR to a persistent volume mount (e.g. /data on Railway/Render/Fly)
# so the SQLite DB and uploads survive restarts. Defaults to the current
# directory, preserving existing local behavior.
DATA_DIR = os.environ.get("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "jtap.db")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")

# --- Database Setup ---
SQLALCHEMY_DATABASE_URL = f"sqlite:///{DB_PATH}" 
engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)
duck_ai.SessionLocal = SessionLocal


def _ensure_duck_ai_columns():
    """Lightweight migration: add duck_types.lore and duck_drops.clue to older DBs."""
    conn = get_raw_db()
    try:
        duck_cols = [r["name"] for r in conn.execute("PRAGMA table_info(duck_types)")]
        if "lore" not in duck_cols:
            conn.execute("ALTER TABLE duck_types ADD COLUMN lore TEXT")
            print("Migration: added duck_types.lore column.")
        drop_cols = [r["name"] for r in conn.execute("PRAGMA table_info(duck_drops)")]
        if "clue" not in drop_cols:
            conn.execute("ALTER TABLE duck_drops ADD COLUMN clue TEXT")
            print("Migration: added duck_drops.clue column.")
        conn.commit()
    finally:
        conn.close()


def _ensure_is_admin_column():
    """Lightweight migration: add users.is_admin to DBs created before the column existed."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "is_admin" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_admin BOOLEAN DEFAULT 0")
            conn.commit()
            print("Migration: added users.is_admin column.")
    finally:
        conn.close()


def _ensure_is_banned_column():
    """Lightweight migration: add users.is_banned to DBs created before the column existed."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "is_banned" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_banned BOOLEAN DEFAULT 0")
            conn.commit()
            print("Migration: added users.is_banned column.")
    finally:
        conn.close()


def _ensure_duck_image_column():
    """Lightweight migration: add duck_types.image_url to DBs created before it existed."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(duck_types)")]
        if "image_url" not in cols:
            conn.execute("ALTER TABLE duck_types ADD COLUMN image_url TEXT")
            conn.commit()
            print("Migration: added duck_types.image_url column.")
    finally:
        conn.close()


def _ensure_push_token_column():
    """Lightweight migration: add users.push_token to DBs created before the column existed."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "push_token" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN push_token TEXT")
            conn.commit()
            print("Migration: added users.push_token column.")
    finally:
        conn.close()


def _ensure_fcm_token_column():
    """Lightweight migration: add users.fcm_token for direct FCM delivery."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "fcm_token" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN fcm_token TEXT")
            conn.commit()
            print("Migration: added users.fcm_token column.")
    finally:
        conn.close()


def _ensure_google_sub_column():
    """Lightweight migration: add users.google_sub to link Google sign-ins."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "google_sub" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub ON users(google_sub)")
            conn.commit()
            print("Migration: added users.google_sub column.")
    finally:
        conn.close()


def _ensure_facebook_id_column():
    """Lightweight migration: add users.facebook_id to link Facebook logins."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "facebook_id" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN facebook_id TEXT")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_facebook_id ON users(facebook_id)")
            conn.commit()
            print("Migration: added users.facebook_id column.")
    finally:
        conn.close()


def _ensure_x_id_column():
    """Lightweight migration: add users.x_id to link X sign-ins."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "x_id" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN x_id TEXT")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_x_id ON users(x_id)")
            conn.commit()
            print("Migration: added users.x_id column.")
    finally:
        conn.close()

def _ensure_user_created_at_column():
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "created_at" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN created_at DATETIME")
            conn.commit()
            print("Migration: added created_at column to users")
        conn.execute(
            "UPDATE users SET created_at = "
            "(SELECT MIN(created_at) FROM market_listings "
            "WHERE market_listings.user_id = users.id) "
            "WHERE created_at IS NULL")
        conn.commit()
    finally:
        conn.close()

def _ensure_favorite_price_snapshot_column():
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(favorites)")]
        if cols and "price_snapshot" not in cols:
            conn.execute("ALTER TABLE favorites ADD COLUMN price_snapshot FLOAT")
            conn.commit()
            print("Migration: added price_snapshot column to favorites")
    finally:
        conn.close()

def _ensure_listing_offer_columns():
    """Lightweight migration: add market_listings.is_obo /
    accepts_trades for Story 3.6."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(market_listings)")]
        if "is_obo" not in cols:
            conn.execute("ALTER TABLE market_listings ADD COLUMN is_obo BOOLEAN DEFAULT 0")
            print("Migration: added market_listings.is_obo column.")
        if "accepts_trades" not in cols:
            conn.execute("ALTER TABLE market_listings ADD COLUMN accepts_trades BOOLEAN DEFAULT 0")
            print("Migration: added market_listings.accepts_trades column.")
        conn.commit()
    finally:
        conn.close()

def _ensure_listing_condition_column():
    """Lightweight migration: add market_listings.condition for Story 3.5."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(market_listings)")]
        if "condition" not in cols:
            conn.execute("ALTER TABLE market_listings ADD COLUMN condition TEXT")
            conn.commit()
            print("Migration: added market_listings.condition column.")
    finally:
        conn.close()

def _ensure_listing_photos_column():
    """Lightweight migration: add market_listings.photo_urls to DBs created before it existed."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(market_listings)")]
        if "photo_urls" not in cols:
            conn.execute("ALTER TABLE market_listings ADD COLUMN photo_urls JSON")
            conn.commit()
            print("Migration: added market_listings.photo_urls column.")
    finally:
        conn.close()

def _ensure_email_verified_column():
    """Lightweight migration: add users.email_verified to DBs created before the column existed."""
    conn = get_raw_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
        if "email_verified" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN email_verified BOOLEAN DEFAULT 0")
            conn.commit()
            print("Migration: added users.email_verified column.")
    finally:
        conn.close()


def _install_duck_sprites():
    """Copy the bundled duck sprite library into the uploads dir.

    Copies files that are missing, and refreshes files whose bundled copy
    is newer (e.g. after the library's backgrounds were made transparent).
    """
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "duck_sprites")
    dst = os.path.join(UPLOAD_DIR, "ducks")
    if not os.path.isdir(src):
        return
    count = 0
    for theme in sorted(os.listdir(src)):
        tdir = os.path.join(src, theme)
        if not os.path.isdir(tdir):
            continue
        os.makedirs(os.path.join(dst, theme), exist_ok=True)
        for f in sorted(os.listdir(tdir)):
            if not f.endswith(".png"):
                continue
            src_file = os.path.join(tdir, f)
            target = os.path.join(dst, theme, f)
            if not os.path.exists(target) or os.path.getmtime(src_file) > os.path.getmtime(target):
                shutil.copyfile(src_file, target)
                count += 1
    if count:
        print(f"Installed {count} duck sprite(s) into uploads/ducks.")


def _admin_emails() -> set:
    """Emails granted admin via ADMIN_EMAILS (comma-separated) or the owner default."""
    return {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "glichxp@gmail.com").split(",") if e.strip()}


def _bootstrap_admins():
    """Grant admin to every address in ADMIN_EMAILS (comma-separated, defaults to the owner's email). Runs at startup."""
    emails = _admin_emails()
    if not emails:
        return
    db = SessionLocal()
    try:
        granted = 0
        for u in db.query(User).filter(User.email.in_(emails)).all():
            if not u.is_admin:
                u.is_admin = True
                granted += 1
        if granted:
            db.commit()
            print(f"Admin bootstrap: granted admin to {granted} user(s).")
    finally:
        db.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Raw SQLite helper for chat messages to seamlessly join with user settings
def get_raw_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# Run after get_raw_db exists: migrate old DBs, then grant admins.
_ensure_is_admin_column()
_ensure_is_banned_column()
_ensure_duck_ai_columns()
_ensure_duck_image_column()
_ensure_push_token_column()
_ensure_fcm_token_column()
_ensure_google_sub_column()
_ensure_facebook_id_column()
_ensure_x_id_column()
_ensure_user_created_at_column()
_ensure_favorite_price_snapshot_column()
_ensure_listing_offer_columns()
_ensure_listing_condition_column()
_ensure_listing_photos_column()
_ensure_email_verified_column()
_install_duck_sprites()
_bootstrap_admins()

# --- Helper Functions ---
def haversine(lat1, lon1, lat2, lon2):
    R = 6371000  # Radius of Earth in meters
    phi1 = radians(lat1)
    phi2 = radians(lat2)
    dphi = radians(lat2 - lat1)
    dlambda = radians(lon2 - lon1)
    a = sin(dphi / 2)**2 + cos(phi1) * cos(phi2) * sin(dlambda / 2)**2
    return 2 * R * asin(sqrt(a))

class LocationUpdate(BaseModel):
    lat: float
    lng: float

class ChatMessageCreate(BaseModel):
    user_id: int
    message: str
    channel: str = "global"

class ReactionCreate(BaseModel):
    emoji: str # 'duck', 'jeep', or 'wave'

PHOTO_REACTION_EMOJIS = {"like", "duck", "jeep", "wave"}

def _photo_slot_counts(db, owner_id):
    """{slot_str: {emoji: count}} across all of an owner's photo slots."""
    counts = {}
    for idx, emoji in db.query(PhotoReaction.photo_index, PhotoReaction.emoji).filter(
        PhotoReaction.photo_owner_id == owner_id
    ).all():
        slot = str(idx)
        counts.setdefault(slot, {})
        counts[slot][emoji] = counts[slot].get(emoji, 0) + 1
    return counts


# --- App Setup ---
app = FastAPI(title="Jtap Backend")

# Allow web clients / Expo web to call the API (native apps are unaffected by CORS)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

os.makedirs(UPLOAD_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
# Bundled bot assets (JtapBot profile photos) ship with the repo, not DATA_DIR.
app.mount("/bot-assets", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "bot_assets")), name="bot-assets")

# --- JWT Auth Setup ---
SECRET_KEY = os.environ.get("JTAP_SECRET_KEY", "jtap-dev-secret-change-me")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_DAYS = 30

# Google Sign-In: OAuth client IDs accepted as the audience when verifying
# Google ID tokens. The web ID is required; Android/iOS IDs are optional and
# only needed once those OAuth clients exist (tokens minted for them carry
# their own client ID as the audience).
GOOGLE_WEB_CLIENT_ID = os.environ.get("GOOGLE_WEB_CLIENT_ID", "").strip()
GOOGLE_ANDROID_CLIENT_ID = os.environ.get("GOOGLE_ANDROID_CLIENT_ID", "").strip()
GOOGLE_IOS_CLIENT_ID = os.environ.get("GOOGLE_IOS_CLIENT_ID", "").strip()


def google_allowed_audiences():
    return {
        c
        for c in (GOOGLE_WEB_CLIENT_ID, GOOGLE_ANDROID_CLIENT_ID, GOOGLE_IOS_CLIENT_ID)
        if c
    }

if SECRET_KEY == "jtap-dev-secret-change-me":
    print("WARNING: JTAP_SECRET_KEY not set - using insecure dev default. Set the env var in production.")


def create_access_token(user_id: int) -> str:
    expire = datetime.utcnow() + timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS)
    return jwt.encode({"sub": str(user_id), "exp": expire}, SECRET_KEY, algorithm=ALGORITHM)


def get_current_user(authorization: str = Header(default=None), db: Session = Depends(get_db)) -> User:
    """Validate the Bearer token and return the logged-in user. Used on protected routes."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid authorization header")
    token = authorization[len("Bearer "):]
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    if user_id is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    if getattr(user, "is_banned", False):
        raise HTTPException(status_code=403, detail="This account has been banned")
    return user


def require_self(user_id: int, current_user: User) -> User:
    """Ensure the logged-in user can only act on their own user id."""
    if current_user.id != user_id:
        raise HTTPException(status_code=403, detail="Not authorized for this user")
    return current_user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Restrict a route to admin users."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


class AuthResponse(UserProfileResponse):
    access_token: str
    token_type: str = "bearer"

class GoogleAuthRequest(BaseModel):
    id_token: str


class FacebookAuthRequest(BaseModel):
    access_token: str


class XAuthRequest(BaseModel):
    access_token: str


class LoginRequest(BaseModel):
    email: str
    password: str
    # hCaptcha token, only needed once the account/IP has tripped the
    # failed-login threshold (issue #101). Omitted otherwise.
    captcha_token: Optional[str] = None


class VerifyEmailCodeRequest(BaseModel):
    code: str


class PasswordResetRequest(BaseModel):
    email: str


class PasswordResetConfirmRequest(BaseModel):
    email: str
    code: str
    new_password: str


class PasswordResetVerifyCodeRequest(BaseModel):
    email: str
    code: str


# --- Email verification (SMTP) ---
# Verification codes are sent from a dedicated Gmail account via SMTP.
# All settings come from env vars; see backend/.env.example. Nothing is
# sent until SMTP_HOST/SMTP_USER/SMTP_PASS are set.
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
SMTP_PASS = os.environ.get("SMTP_PASS", os.environ.get("SMTP_PASSWORD", "")).strip()
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER or "").strip()


def _smtp_port() -> int:
    try:
        return int(os.environ.get("SMTP_PORT", "587"))
    except ValueError:
        return 587


SMTP_PORT = _smtp_port()


def _smtp_configured() -> bool:
    return bool(SMTP_HOST and SMTP_USER and SMTP_PASS)


def _send_email(to_email: str, subject: str, body: str) -> None:
    """Send one plain-text email via the configured SMTP server (STARTTLS).

    Raises HTTPException 500 when SMTP is not configured, 502 when the
    server rejects the send. Kept as a module-level function so tests can
    monkeypatch it without touching the network.
    """
    if not _smtp_configured():
        raise HTTPException(status_code=500, detail="Email sending is not configured on the server")
    msg = EmailMessage()
    msg["From"] = SMTP_FROM or SMTP_USER
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        print(f"[email] SMTP send failed: {exc}")
        raise HTTPException(status_code=502, detail="Could not send email. Please try again later.")


# Email verification PINs: 6 digits, bcrypt-hashed, 15-minute expiry,
# at most 5 verification attempts. One active PIN per user + purpose;
# re-requesting a code invalidates the previous one.
VERIFICATION_PIN_TTL_MINUTES = 15
VERIFICATION_PIN_MAX_ATTEMPTS = 5


def _generate_pin() -> str:
    """A 6-digit numeric code (leading zeros allowed)."""
    return f"{secrets.randbelow(1_000_000):06d}"


def _issue_verification_pin(db: Session, user: User, purpose: str) -> str:
    """Invalidate any live PIN for this user+purpose, then issue a fresh one.
    Returns the plain-text PIN (only the bcrypt hash is stored).

    The fresh PIN inherits the live PIN's attempt count: re-requesting a
    code must not hand out a fresh 5 guesses (reset-flow brute force).
    Only a live (unexpired) PIN's attempts carry over; an expired PIN's
    budget died with it, so a code re-requested after expiry starts at 0.
    """
    now = datetime.utcnow()
    live_pin = (
        db.query(VerificationPin)
        .filter(
            VerificationPin.user_id == user.id,
            VerificationPin.purpose == purpose,
            VerificationPin.used_at.is_(None),
            VerificationPin.expires_at >= now,
        )
        .order_by(VerificationPin.created_at.desc())
        .first()
    )
    carried_attempts = live_pin.attempts if live_pin else 0
    db.query(VerificationPin).filter(
        VerificationPin.user_id == user.id,
        VerificationPin.purpose == purpose,
        VerificationPin.used_at.is_(None),
    ).delete(synchronize_session=False)
    pin = _generate_pin()
    db.add(VerificationPin(
        user_id=user.id,
        purpose=purpose,
        pin_hash=pwd_context.hash(pin),
        expires_at=now + timedelta(minutes=VERIFICATION_PIN_TTL_MINUTES),
        attempts=carried_attempts,
    ))
    db.commit()
    return pin


# --- Login CAPTCHA (issue #101) ---
# After CAPTCHA_FAILED_ATTEMPT_THRESHOLD failed password logins for an
# account (email) or a client IP inside the recent window
# (CAPTCHA_FAILED_ATTEMPT_WINDOW_MINUTES), /login requires a valid
# hCaptcha token, verified server-side against hCaptcha's siteverify
# API. Failures older than the window no longer count. A successful
# login clears the failed-attempt counter for that email and IP.
# All settings come from env vars; see backend/.env.example.
HCAPTCHA_SITE_KEY = os.environ.get("HCAPTCHA_SITE_KEY", "").strip()
HCAPTCHA_SECRET_KEY = os.environ.get("HCAPTCHA_SECRET_KEY", "").strip()
CAPTCHA_FAILED_ATTEMPT_THRESHOLD = 5
# Failed logins only gate the login while they are recent: a single wrong
# password hours after earlier failures must not trigger the CAPTCHA.
# The window matches the verification-PIN lifetime (15 minutes).
CAPTCHA_FAILED_ATTEMPT_WINDOW_MINUTES = VERIFICATION_PIN_TTL_MINUTES
HCAPTCHA_VERIFY_URL = "https://hcaptcha.com/siteverify"


def _client_ip(request: Optional[Request]) -> str:
    """Best-effort client IP for the CAPTCHA gate.

    The app sits behind ngrok, so request.client is the tunnel itself;
    prefer X-Forwarded-For when present. Take the LAST hop (the peer
    closest to us), not the first: the first hop is client-controlled
    and trivially spoofed, while the last hop is the one our proxy saw.
    """
    if request is None:
        return "unknown"
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        last = forwarded.split(",")[-1].strip()
        if last:
            return last
    client = request.client
    return client.host if client else "unknown"


def _failed_login_count(db: Session, email: str, ip_address: str) -> int:
    """Failed password logins for this account or this IP inside the
    recent window, since the last successful login. Either side tripping
    the threshold gates the login. Failures older than
    CAPTCHA_FAILED_ATTEMPT_WINDOW_MINUTES no longer count, so one wrong
    password long after earlier failures does not trigger the CAPTCHA."""
    since = datetime.utcnow() - timedelta(minutes=CAPTCHA_FAILED_ATTEMPT_WINDOW_MINUTES)
    return (
        db.query(FailedLoginAttempt)
        .filter(
            or_(
                FailedLoginAttempt.email == email,
                FailedLoginAttempt.ip_address == ip_address,
            ),
            FailedLoginAttempt.attempted_at >= since,
        )
        .count()
    )


def _record_failed_login(db: Session, email: str, ip_address: str) -> None:
    db.add(FailedLoginAttempt(email=email, ip_address=ip_address))
    db.commit()


def _clear_failed_logins(db: Session, email: str, ip_address: str) -> None:
    """Reset the counter for an account and IP after a successful login."""
    db.query(FailedLoginAttempt).filter(
        or_(
            FailedLoginAttempt.email == email,
            FailedLoginAttempt.ip_address == ip_address,
        )
    ).delete(synchronize_session=False)
    db.commit()


def _clear_failed_logins_for_email(db: Session, email: str) -> None:
    """Clear the failed-login counter for an account after a successful
    password reset, so the user is not still CAPTCHA-gated afterwards.
    Email only: the reset proves ownership of the email, not of the IP."""
    db.query(FailedLoginAttempt).filter(
        FailedLoginAttempt.email == email
    ).delete(synchronize_session=False)
    db.commit()


def _captcha_configured() -> bool:
    return bool(HCAPTCHA_SECRET_KEY)


def _verify_hcaptcha(token: str, remote_ip: Optional[str]) -> bool:
    """Verify an hCaptcha token server-side. Fails closed: any transport
    error, non-200 response, or success=false counts as not verified.
    Kept as a module-level function so tests can monkeypatch it without
    touching the network.
    """
    if not token:
        return False
    try:
        resp = requests.post(
            HCAPTCHA_VERIFY_URL,
            data={
                "secret": HCAPTCHA_SECRET_KEY,
                "response": token,
                "remoteip": remote_ip or "",
            },
            timeout=10,
        )
    except requests.RequestException as exc:
        print(f"[auth/captcha] siteverify request failed: {exc}")
        return False
    if resp.status_code != 200:
        print(f"[auth/captcha] siteverify rejected: {resp.status_code} {resp.text[:200]}")
        return False
    return bool(resp.json().get("success"))


# --- Auth Endpoints ---
@app.post("/signup", response_model=AuthResponse)
def signup(user: UserCreate, db: Session = Depends(get_db)):
    normalized_email = user.email.strip().lower()
    
    db_user = db.query(User).filter(User.email == normalized_email).first()
    if db_user:
        raise HTTPException(status_code=400, detail="Email already registered")
    
    hashed_pw = pwd_context.hash(user.password)
    new_user = User(email=normalized_email, hashed_password=hashed_pw,
                    is_admin=normalized_email in _admin_emails())
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    # Starter ducks for the duck game (pre-existing users get them lazily on first pond/inventory fetch)
    _ensure_starter_ducks(db, new_user.id)
    _check_holiday_ducks(db, new_user)
    return AuthResponse(
        id=new_user.id,
        email=new_user.email,
        profile_picture_url=new_user.profile_picture_url,
        settings=new_user.settings,
        is_admin=new_user.is_admin,
        email_verified=new_user.email_verified,
        access_token=create_access_token(new_user.id),
    )

@app.post("/login", response_model=AuthResponse)
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """Password login, gated by hCaptcha after repeated failures (issue #101).

    After CAPTCHA_FAILED_ATTEMPT_THRESHOLD failed logins for this account
    or this client IP inside the recent window
    (CAPTCHA_FAILED_ATTEMPT_WINDOW_MINUTES), the login is rejected with
    captcha_required until a valid hCaptcha token is supplied (verified
    server-side). A successful login clears the failed-attempt counter
    for the account and the IP.
    """
    normalized_email = (body.email or "").strip().lower()
    ip_address = _client_ip(request)

    if _failed_login_count(db, normalized_email, ip_address) >= CAPTCHA_FAILED_ATTEMPT_THRESHOLD:
        token = (body.captcha_token or "").strip()
        if not token:
            raise HTTPException(
                status_code=403,
                detail={
                    "message": "Too many failed login attempts. Complete the CAPTCHA and try again.",
                    "captcha_required": True,
                },
            )
        if not _captcha_configured():
            raise HTTPException(status_code=500, detail="CAPTCHA verification is not configured on the server")
        if not _verify_hcaptcha(token, ip_address):
            raise HTTPException(
                status_code=403,
                detail={
                    "message": "CAPTCHA verification failed. Please try again.",
                    "captcha_required": True,
                },
            )

    user = db.query(User).filter(User.email == normalized_email).first()

    if not user or not pwd_context.verify(body.password, user.hashed_password):
        _record_failed_login(db, normalized_email, ip_address)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if getattr(user, "is_banned", False):
        raise HTTPException(status_code=403, detail="This account has been banned")

    _clear_failed_logins(db, normalized_email, ip_address)
    _check_holiday_ducks(db, user)

    return AuthResponse(
        id=user.id,
        email=user.email,
        profile_picture_url=user.profile_picture_url,
        settings=user.settings,
        is_admin=user.is_admin,
        email_verified=user.email_verified,
        access_token=create_access_token(user.id),
    )


@app.get("/auth/captcha/site-key")
def get_captcha_site_key():
    """The hCaptcha site key the mobile app needs to render the challenge
    widget. Null until HCAPTCHA_SITE_KEY is set (see backend/.env.example).
    The site key is public by design, so this endpoint is unauthenticated;
    the secret key is never served and is only used server-side."""
    return {"site_key": HCAPTCHA_SITE_KEY or None, "configured": bool(HCAPTCHA_SITE_KEY)}

@app.post("/auth/google", response_model=AuthResponse)
def auth_google(body: GoogleAuthRequest, db: Session = Depends(get_db)):
    """Sign in / sign up with a Google ID token verified against Google."""
    audiences = google_allowed_audiences()
    if not audiences:
        raise HTTPException(status_code=500, detail="Google sign-in is not configured on the server")
    try:
        info = google_id_token.verify_oauth2_token(body.id_token, google_requests.Request())
    except ValueError as exc:
        print(f"[auth/google] token signature/expiry check failed: {exc}")
        raise HTTPException(status_code=401, detail="Invalid Google token")
    aud = info.get("aud")
    if aud not in audiences:
        print(f"[auth/google] audience mismatch: token aud={aud!r} is not among the server's configured Google client IDs")
        raise HTTPException(status_code=401, detail="Invalid Google token")
    google_sub = info.get("sub")
    email = (info.get("email") or "").strip().lower()
    if not google_sub or not email:
        raise HTTPException(status_code=400, detail="Google account did not provide an email")

    user = db.query(User).filter(User.google_sub == google_sub).first()
    if not user:
        # Link Google sign-in to an existing email account, or create one.
        user = db.query(User).filter(User.email == email).first()
        if user:
            user.google_sub = google_sub
            db.commit()
            db.refresh(user)
        else:
            # Unusable random password hash: this account can only sign in via Google.
            new_user = User(
                email=email,
                hashed_password=pwd_context.hash(secrets.token_urlsafe(32)),
                google_sub=google_sub,
                profile_picture_url=info.get("picture"),
                is_admin=email in _admin_emails(),
            )
            db.add(new_user)
            db.commit()
            db.refresh(new_user)
            _ensure_starter_ducks(db, new_user.id)
            _check_holiday_ducks(db, new_user)
            user = new_user
    if getattr(user, "is_banned", False):
        raise HTTPException(status_code=403, detail="This account has been banned")

    return AuthResponse(
        id=user.id,
        email=user.email,
        profile_picture_url=user.profile_picture_url,
        settings=user.settings,
        is_admin=user.is_admin,
        email_verified=user.email_verified,
        access_token=create_access_token(user.id),
    )


@app.post("/auth/facebook", response_model=AuthResponse)
def auth_facebook(body: FacebookAuthRequest, db: Session = Depends(get_db)):
    """Sign in / sign up with a Facebook access token verified via the Graph API."""
    try:
        resp = requests.get(
            "https://graph.facebook.com/me",
            params={"fields": "id,name,email,picture.type(large)", "access_token": body.access_token},
            timeout=10,
        )
    except requests.RequestException as exc:
        print(f"[auth/facebook] Graph API request failed: {exc}")
        raise HTTPException(status_code=502, detail="Could not verify Facebook token")
    if resp.status_code != 200:
        print(f"[auth/facebook] Graph API rejected token: {resp.status_code} {resp.text[:200]}")
        raise HTTPException(status_code=401, detail="Invalid Facebook token")
    info = resp.json()
    facebook_id = info.get("id")
    email = (info.get("email") or "").strip().lower()
    if not facebook_id or not email:
        raise HTTPException(status_code=400, detail="Facebook account did not provide an email")

    user = db.query(User).filter(User.facebook_id == facebook_id).first()
    if not user:
        # Link Facebook login to an existing email account, or create one.
        user = db.query(User).filter(User.email == email).first()
        if user:
            user.facebook_id = facebook_id
            db.commit()
            db.refresh(user)
        else:
            # Unusable random password hash: this account can only sign in via Facebook.
            picture = (info.get("picture") or {}).get("data", {}).get("url")
            new_user = User(
                email=email,
                hashed_password=secrets.token_hex(32),
                facebook_id=facebook_id,
                profile_picture_url=picture,
                is_admin=email in _admin_emails(),
            )
            db.add(new_user)
            db.commit()
            db.refresh(new_user)
            _ensure_starter_ducks(db, new_user.id)
            _check_holiday_ducks(db, new_user)
            user = new_user
    if getattr(user, "is_banned", False):
        raise HTTPException(status_code=403, detail="This account has been banned")

    return AuthResponse(
        id=user.id,
        email=user.email,
        profile_picture_url=user.profile_picture_url,
        settings=user.settings,
        is_admin=user.is_admin,
        email_verified=user.email_verified,
        access_token=create_access_token(user.id),
    )

@app.post("/auth/x", response_model=AuthResponse)
def auth_x(body: XAuthRequest, db: Session = Depends(get_db)):
    """Sign in / sign up with an X access token verified via the X API v2."""
    try:
        resp = requests.get(
            "https://api.twitter.com/2/users/me",
            params={"user.fields": "profile_image_url"},
            headers={"Authorization": f"Bearer {body.access_token}"},
            timeout=10,
        )
    except requests.RequestException as exc:
        print(f"[auth/x] X API request failed: {exc}")
        raise HTTPException(status_code=502, detail="Could not verify X token")
    if resp.status_code != 200:
        print(f"[auth/x] X API rejected token: {resp.status_code} {resp.text[:200]}")
        raise HTTPException(status_code=401, detail="Invalid X token")
    data = resp.json().get("data") or {}
    x_id = data.get("id")
    if not x_id:
        raise HTTPException(status_code=400, detail="X account did not provide a user ID")

    # X does not provide an email for this scope; use a stable synthetic email
    # so the account stays unique and linkable. The user can set a real email
    # later from their profile.
    email = f"x_{x_id}@x.jtap"

    user = db.query(User).filter(User.x_id == x_id).first()
    if not user:
        user = db.query(User).filter(User.email == email).first()
        if user:
            user.x_id = x_id
            db.commit()
            db.refresh(user)
        else:
            # Unusable random password hash: this account can only sign in via X.
            new_user = User(
                email=email,
                hashed_password=secrets.token_hex(32),
                x_id=x_id,
                profile_picture_url=data.get("profile_image_url"),
                is_admin=email in _admin_emails(),
            )
            db.add(new_user)
            db.commit()
            db.refresh(new_user)
            _ensure_starter_ducks(db, new_user.id)
            _check_holiday_ducks(db, new_user)
            user = new_user
    if getattr(user, "is_banned", False):
        raise HTTPException(status_code=403, detail="This account has been banned")

    return AuthResponse(
        id=user.id,
        email=user.email,
        profile_picture_url=user.profile_picture_url,
        settings=user.settings,
        is_admin=user.is_admin,
        email_verified=user.email_verified,
        access_token=create_access_token(user.id),
    )


# --- Email Verification Endpoints ---
@app.post("/auth/email-verification/request")
def request_email_verification_code(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Email a 6-digit verification code to the logged-in user's email address.

    Re-requesting a code invalidates the previous one. The code expires
    after 15 minutes. Returns 400 when the email is already verified.
    """
    if getattr(current_user, "email_verified", False):
        raise HTTPException(status_code=400, detail="Email is already verified")
    if not _smtp_configured():
        raise HTTPException(status_code=500, detail="Email sending is not configured on the server")
    pin = _issue_verification_pin(db, current_user, purpose="verify")
    _send_email(
        current_user.email,
        "Your Jtap verification code",
        f"Your Jtap verification code is: {pin}\n\n"
        f"It expires in {VERIFICATION_PIN_TTL_MINUTES} minutes. "
        "If you didn't ask for this code, you can ignore this email.",
    )
    return {"detail": "Verification code sent", "expires_in_minutes": VERIFICATION_PIN_TTL_MINUTES}


@app.post("/auth/email-verification/verify")
def verify_email_verification_code(body: VerifyEmailCodeRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Check a verification code. On success the user's email is marked verified.

    A code issued for another purpose (e.g. a password-reset code) never
    verifies here. Wrong codes count toward 5 attempts; the 5th wrong
    attempt invalidates the code, and expired codes must be re-requested.
    """
    pin_row = (
        db.query(VerificationPin)
        .filter(
            VerificationPin.user_id == current_user.id,
            VerificationPin.purpose == "verify",
            VerificationPin.used_at.is_(None),
        )
        .order_by(VerificationPin.created_at.desc())
        .first()
    )
    if not pin_row:
        raise HTTPException(status_code=400, detail="No verification code found. Request a new code.")
    if pin_row.expires_at < datetime.utcnow():
        db.delete(pin_row)
        db.commit()
        raise HTTPException(status_code=400, detail="Verification code expired. Request a new code.")
    if pin_row.attempts >= VERIFICATION_PIN_MAX_ATTEMPTS:
        db.delete(pin_row)
        db.commit()
        raise HTTPException(status_code=400, detail="Too many incorrect attempts. Request a new code.")
    code = (body.code or "").strip()
    if not pwd_context.verify(code, pin_row.pin_hash):
        pin_row.attempts += 1
        if pin_row.attempts >= VERIFICATION_PIN_MAX_ATTEMPTS:
            db.delete(pin_row)
            db.commit()
            raise HTTPException(status_code=400, detail="Too many incorrect attempts. Request a new code.")
        db.commit()
        raise HTTPException(status_code=400, detail="Incorrect code. Please try again.")
    db.delete(pin_row)
    current_user.email_verified = True
    db.commit()
    return {"email_verified": True}


# --- Password Reset Endpoints (issue #99) ---
# One generic failure for every reset-code problem that could reveal
# whether an account exists or a code was issued (piekpk review #117):
# an unknown email and a known email with no live code must fail with
# the exact same message, so the endpoints can never be used to probe
# which emails are registered.
RESET_CODE_GENERIC_FAILURE = "Invalid or expired reset code. Request a new code."
# Minimum gap between reset-code requests for the same email. Re-requesting
# inside the window returns success without issuing or sending a new code,
# so the reset flow cannot be spammed to churn through codes.
PASSWORD_RESET_REQUEST_COOLDOWN_SECONDS = 60
# Per-email budget for password-reset PINs, over a rolling window (piekpk
# review #117): the 60s cooldown and the attempt carry-over only apply
# while a PIN is LIVE, but the wrong-code path deletes the PIN on the 5th
# attempt — so without a budget that survives PIN deletion, an attacker
# could loop unauthenticated (5 wrong guesses -> PIN deleted -> re-request
# -> 5 fresh guesses) at request speed. Issuance rows live in their own
# table (password_reset_pin_issues) precisely because the PIN row is
# deleted. Five PINs an hour is generous for a real user (request, expire,
# re-request a few times) and far too few to brute-force a 6-digit code
# (5 PINs x 5 guesses = 25 guesses/hour vs 1,000,000 possibilities).
PASSWORD_RESET_MAX_PINS_PER_HOUR = 5
PASSWORD_RESET_PIN_ISSUE_WINDOW_MINUTES = 60
# Reuses the Day 1 verification PIN system (purpose="reset"): the same
# 6-digit bcrypt-hashed codes, 15-minute expiry, max 5 attempts. These
# endpoints are unauthenticated (the user is locked out), so the request
# endpoint never reveals whether an email is registered.
@app.post("/auth/password-reset/request")
def request_password_reset(body: PasswordResetRequest, db: Session = Depends(get_db)):
    """Email a 6-digit password-reset code to the given address.

    Always returns success, even when no account exists for the email
    (no code is sent in that case), so the endpoint can never be used
    to probe which emails are registered. Re-requesting a code
    invalidates the previous one. Returns 500 when SMTP is not
    configured, same as email verification.
    """
    email = (body.email or "").strip().lower()
    if not _smtp_configured():
        raise HTTPException(status_code=500, detail="Email sending is not configured on the server")
    user = db.query(User).filter(User.email == email).first()
    if user:
        # Per-email throttle: a code sent very recently is still live, so
        # don't issue (or email) another one yet. Returns the same success
        # as the happy path, and the live code keeps its attempt count.
        now = datetime.utcnow()
        live_pin = (
            db.query(VerificationPin)
            .filter(
                VerificationPin.user_id == user.id,
                VerificationPin.purpose == "reset",
                VerificationPin.used_at.is_(None),
                VerificationPin.expires_at >= now,
            )
            .order_by(VerificationPin.created_at.desc())
            .first()
        )
        if live_pin and (now - live_pin.created_at).total_seconds() < PASSWORD_RESET_REQUEST_COOLDOWN_SECONDS:
            return {"detail": "If an account exists for this email, a password reset code has been sent.", "expires_in_minutes": VERIFICATION_PIN_TTL_MINUTES}
        # Per-email issuance budget (survives PIN deletion): count PINs
        # issued for this user in the last hour. If the budget is spent,
        # return the same success without issuing or emailing, so the
        # response is indistinguishable from the happy path.
        window_start = now - timedelta(minutes=PASSWORD_RESET_PIN_ISSUE_WINDOW_MINUTES)
        issued_recently = (
            db.query(PasswordResetPinIssue)
            .filter(
                PasswordResetPinIssue.user_id == user.id,
                PasswordResetPinIssue.issued_at >= window_start,
            )
            .count()
        )
        if issued_recently >= PASSWORD_RESET_MAX_PINS_PER_HOUR:
            return {"detail": "If an account exists for this email, a password reset code has been sent.", "expires_in_minutes": VERIFICATION_PIN_TTL_MINUTES}
        pin = _issue_verification_pin(db, user, purpose="reset")
        db.add(PasswordResetPinIssue(user_id=user.id, issued_at=now))
        db.commit()
        _send_email(
            user.email,
            "Your Jtap password reset code",
            f"Your Jtap password reset code is: {pin}\n\n"
            f"It expires in {VERIFICATION_PIN_TTL_MINUTES} minutes. "
            "If you didn't ask for this code, you can ignore this email.",
        )
    return {"detail": "If an account exists for this email, a password reset code has been sent.", "expires_in_minutes": VERIFICATION_PIN_TTL_MINUTES}


@app.post("/auth/password-reset/verify-code")
def verify_password_reset_code(body: PasswordResetVerifyCodeRequest, db: Session = Depends(get_db)):
    """Check a password-reset code WITHOUT resetting the password.

    Used by the app's reset flow so a wrong code is rejected at the code
    step, before the user types a new password. Same rules as confirm: a
    code issued for another purpose (e.g. an email-verification code)
    never works here; wrong codes count toward 5 attempts; the 5th wrong
    attempt invalidates the code; expired codes must be re-requested. On
    success the code is NOT consumed and the password is NOT changed —
    the app still has to call confirm with the same code and a new
    password to actually reset it.
    """
    email = (body.email or "").strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user:
        # Same generic failure as a wrong code: never reveal whether the
        # account exists.
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    pin_row = (
        db.query(VerificationPin)
        .filter(
            VerificationPin.user_id == user.id,
            VerificationPin.purpose == "reset",
            VerificationPin.used_at.is_(None),
        )
        .order_by(VerificationPin.created_at.desc())
        .first()
    )
    if not pin_row:
        # Same generic failure as an unknown email: a known email with no
        # live code must be indistinguishable from an unknown one.
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    if pin_row.expires_at < datetime.utcnow():
        db.delete(pin_row)
        db.commit()
        # Same generic failure as an unknown email or no PIN: a distinct
        # "expired" message would reveal the email is registered and had a
        # code issued (piekpk review #117).
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    if pin_row.attempts >= VERIFICATION_PIN_MAX_ATTEMPTS:
        db.delete(pin_row)
        db.commit()
        # Same generic failure as an unknown email: a distinct
        # "too many attempts" message would reveal the email is registered
        # and had a live code (piekpk review #117).
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    code = (body.code or "").strip()
    if not pwd_context.verify(code, pin_row.pin_hash):
        pin_row.attempts += 1
        if pin_row.attempts >= VERIFICATION_PIN_MAX_ATTEMPTS:
            db.delete(pin_row)
            db.commit()
            # Same generic failure as an unknown email: a distinct
            # "too many attempts" message would reveal the email is
            # registered and had a live code (piekpk review #117).
            raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
        db.commit()
        # Same generic failure as an unknown email: a distinct wrong-code
        # message would reveal the email is registered (piekpk review #117).
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    return {"detail": "Reset code verified."}


@app.post("/auth/password-reset/confirm")
def confirm_password_reset(body: PasswordResetConfirmRequest, db: Session = Depends(get_db)):
    """Reset the password with a code emailed by /auth/password-reset/request.

    A code issued for another purpose (e.g. an email-verification code)
    never works here. Wrong codes count toward 5 attempts; the 5th wrong
    attempt invalidates the code, and expired codes must be re-requested.
    On success the new password replaces the old one (same bcrypt hashing
    as signup) and the code is consumed. Signup enforces no password
    strength rules, so reset does not either — only that the new password
    is non-empty (and the app asks for it twice).
    """
    # Blank-password check sits above the user lookup: it used to sit after
    # the user/PIN/expiry checks, so it only fired when a live PIN existed
    # and "Enter a new password." leaked that the email was registered
    # (piekpk review #117). Checked first, it answers the same for any
    # email, registered or not.
    if not (body.new_password or "").strip():
        raise HTTPException(status_code=400, detail="Enter a new password.")
    email = (body.email or "").strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user:
        # Same generic failure as a wrong code: never reveal whether the
        # account exists.
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    pin_row = (
        db.query(VerificationPin)
        .filter(
            VerificationPin.user_id == user.id,
            VerificationPin.purpose == "reset",
            VerificationPin.used_at.is_(None),
        )
        .order_by(VerificationPin.created_at.desc())
        .first()
    )
    if not pin_row:
        # Same generic failure as an unknown email: a known email with no
        # live code must be indistinguishable from an unknown one.
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    if pin_row.expires_at < datetime.utcnow():
        db.delete(pin_row)
        db.commit()
        # Same generic failure as an unknown email or no PIN: a distinct
        # "expired" message would reveal the email is registered and had a
        # code issued (piekpk review #117).
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    if pin_row.attempts >= VERIFICATION_PIN_MAX_ATTEMPTS:
        db.delete(pin_row)
        db.commit()
        # Same generic failure as an unknown email: a distinct
        # "too many attempts" message would reveal the email is registered
        # and had a live code (piekpk review #117).
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    code = (body.code or "").strip()
    if not pwd_context.verify(code, pin_row.pin_hash):
        pin_row.attempts += 1
        if pin_row.attempts >= VERIFICATION_PIN_MAX_ATTEMPTS:
            db.delete(pin_row)
            db.commit()
            # Same generic failure as an unknown email: a distinct
            # "too many attempts" message would reveal the email is
            # registered and had a live code (piekpk review #117).
            raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
        db.commit()
        # Same generic failure as an unknown email: a distinct wrong-code
        # message would reveal the email is registered (piekpk review #117).
        raise HTTPException(status_code=400, detail=RESET_CODE_GENERIC_FAILURE)
    db.delete(pin_row)
    user.hashed_password = pwd_context.hash(body.new_password)
    db.commit()
    # A successful reset clears the failed-login counter for this account,
    # so the user is not still CAPTCHA-gated right after resetting.
    _clear_failed_logins_for_email(db, email)
    return {"detail": "Password has been reset. You can now sign in with your new password."}


# --- Profile Endpoints ---
@app.get("/users/{user_id}/profile", response_model=UserProfileResponse)
def get_profile(user_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    # Story 1.8: a private profile is locked to everyone but its owner.
    # The whole payload is withheld so no modification data can leak.
    if (user.settings or {}).get("private") is True and current_user.id != user_id:
        raise HTTPException(status_code=403, detail="This rig profile is private")
    return user

def _require_clean_profile_settings(settings: dict) -> None:
    """Profanity check on the free-text fields of a profile settings payload."""
    if not isinstance(settings, dict):
        return
    texts = []
    for key in ("ownerName", "vehicleTitle"):
        if settings.get(key):
            texts.append(settings[key])
    mods = settings.get("mods")
    if isinstance(mods, str) and mods:
        texts.append(mods)
    elif isinstance(mods, list):
        texts.extend(item["name"] for item in mods
                     if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"])
    specs = settings.get("specs")
    if isinstance(specs, dict):
        texts.extend(v for v in specs.values() if isinstance(v, str) and v)
    links = settings.get("socialLinks")
    if isinstance(links, list):
        texts.extend(l.get("url") for l in links
                     if isinstance(l, dict) and l.get("url"))
    _require_clean(*texts)


_SOCIAL_DOMAINS = {
    "instagram": ("instagram.com",),
    "facebook": ("facebook.com", "fb.com"),
    "tiktok": ("tiktok.com",),
    "youtube": ("youtube.com", "youtu.be"),
    "x": ("x.com", "twitter.com"),
    "reddit": ("reddit.com",),
    "threads": ("threads.com", "threads.net"),
    "website": None,  # any domain
}


def _valid_social_url(platform: str, url: str) -> bool:
    """The URL must be well-formed and, except for Website, on the platform's domain."""
    from urllib.parse import urlparse
    u = (url or "").strip()
    if not u or " " in u:
        return False
    if not u.lower().startswith(("http://", "https://")):
        u = "https://" + u
    try:
        host = (urlparse(u).hostname or "").lower()
    except Exception:
        return False
    if "." not in host:
        return False
    domains = _SOCIAL_DOMAINS.get(platform)
    if domains is None:
        return True
    return any(host == d or host.endswith("." + d) for d in domains)


# Story 1.4: structured per-item mods. Each mod is {id, category, name}.
# The category list is the dropdown the app offers; ids are stable so
# 1.5 (edit) and 1.6 (remove) can address individual items.
MOD_CATEGORIES = (
    "Suspension", "Armor", "Lighting", "Wheels & Tires", "Engine",
    "Exterior", "Interior", "Recovery", "Other",
)


def _validate_mod_items(mods) -> list:
    """Validate the mods array, normalizing items to {id, category, name}."""
    if not isinstance(mods, list):
        raise HTTPException(status_code=400, detail="Mods must be an array.")
    validated = []
    for item in mods:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="Each mod must have a category and a name.")
        category = item.get("category")
        if category not in MOD_CATEGORIES:
            raise HTTPException(status_code=400, detail="Unknown mod category.")
        name = item.get("name")
        if not isinstance(name, str):
            raise HTTPException(status_code=400, detail="Each mod must have a name.")
        name = name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Each mod must have a name.")
        if len(name) > 100:
            raise HTTPException(status_code=400, detail="Mod names must be 100 characters or fewer.")
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id.strip():
            item_id = uuid4().hex
        validated.append({"id": item_id, "category": category, "name": name})
    return validated


@app.patch("/users/{user_id}/profile", response_model=UserProfileResponse)
def update_profile(user_id: int, profile_data: UserProfileUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_self(user_id, current_user)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if profile_data.settings is not None:
        if len(json.dumps(profile_data.settings)) > 100 * 1024:
            raise HTTPException(status_code=400, detail="Profile data is too large.")
        _require_clean_profile_settings(profile_data.settings)
        links = profile_data.settings.get("socialLinks") if isinstance(profile_data.settings, dict) else None
        if isinstance(links, list):
            for l in links:
                if isinstance(l, dict) and not _valid_social_url(l.get("platform"), l.get("url")):
                    raise HTTPException(status_code=400, detail="One of your social links isn't a valid URL for its platform.")
        name = profile_data.settings.get("ownerName") if isinstance(profile_data.settings, dict) else None
        if isinstance(name, str) and len(name) > 30:
            raise HTTPException(status_code=400, detail="Name must be 30 characters or fewer.")
        title = profile_data.settings.get("vehicleTitle") if isinstance(profile_data.settings, dict) else None
        if isinstance(title, str) and len(title) > 30:
            raise HTTPException(status_code=400, detail="Vehicle title must be 30 characters or fewer.")
        specs = profile_data.settings.get("specs") if isinstance(profile_data.settings, dict) else None
        if isinstance(specs, dict):
            for v in specs.values():
                if isinstance(v, str) and len(v) > 30:
                    raise HTTPException(status_code=400, detail="Spec values must be 30 characters or fewer.")
        mods = profile_data.settings.get("mods") if isinstance(profile_data.settings, dict) else None
        if mods is not None:
            profile_data.settings["mods"] = _validate_mod_items(mods)
        # Merge, don't replace: the app only sends the fields it edits, and
        # server-managed keys (duckCount, ...) must survive a profile save.
        merged = dict(user.settings or {})
        merged.update(profile_data.settings)
        user.settings = merged
    db.commit()
    db.refresh(user)
    return user


# Story 1.3: delete the vehicle profile (the rig data on the user
# profile), not the account. Owner name, social links, discoverable
# flag, and duck showcase survive; the account itself is untouched.
# Uploaded photo files are left on disk, matching the existing upload
# behavior, which orphans replaced photos rather than deleting them.
_VEHICLE_PROFILE_KEYS = ("vehicleTitle", "specs", "mods", "photos", "coverPhoto")


@app.delete("/users/{user_id}/rig")
def delete_vehicle_profile(user_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_self(user_id, current_user)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    settings = dict(user.settings or {})
    for key in _VEHICLE_PROFILE_KEYS:
        settings.pop(key, None)
    user.settings = settings
    user.profile_picture_url = None
    # Reactions pointed at the rig's photo slots; drop them with the rig.
    db.query(PhotoReaction).filter(PhotoReaction.photo_owner_id == user_id).delete()
    db.commit()
    db.refresh(user)

    return {"message": "Vehicle profile deleted", "settings": user.settings, "profile_picture_url": user.profile_picture_url}


# --- Photo likes & reactions ---
@app.get("/users/{user_id}/photos/reactions")
def get_photo_reactions(user_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    owner = db.query(User).filter(User.id == user_id).first()
    if not owner:
        raise HTTPException(status_code=404, detail="User not found")
    mine = {}
    for idx, emoji in db.query(PhotoReaction.photo_index, PhotoReaction.emoji).filter(
        PhotoReaction.photo_owner_id == user_id,
        PhotoReaction.user_id == current_user.id
    ).all():
        mine.setdefault(str(idx), []).append(emoji)
    return {"counts": _photo_slot_counts(db, user_id), "mine": mine}

@app.post("/users/{user_id}/photos/{photo_index}/react")
def react_to_photo(user_id: int, photo_index: int, reaction: ReactionCreate,
                   db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if reaction.emoji not in PHOTO_REACTION_EMOJIS:
        raise HTTPException(status_code=400, detail="Invalid emoji")
    if photo_index < 0 or photo_index > 3:
        raise HTTPException(status_code=400, detail="Invalid photo index")
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="You can't react to your own photos")
    owner = db.query(User).filter(User.id == user_id).first()
    if not owner:
        raise HTTPException(status_code=404, detail="User not found")
    photos = (owner.settings or {}).get("photos") or []
    if photo_index >= len(photos) or not photos[photo_index]:
        raise HTTPException(status_code=404, detail="Photo not found")

    existing = db.query(PhotoReaction).filter(
        PhotoReaction.photo_owner_id == user_id,
        PhotoReaction.photo_index == photo_index,
        PhotoReaction.user_id == current_user.id,
        PhotoReaction.emoji == reaction.emoji
    ).first()
    if existing:
        db.delete(existing)
        status = "removed"
    else:
        db.add(PhotoReaction(photo_owner_id=user_id, photo_index=photo_index,
                             user_id=current_user.id, emoji=reaction.emoji))
        status = "reacted"
    db.commit()

    counts = {}
    for (emoji,) in db.query(PhotoReaction.emoji).filter(
        PhotoReaction.photo_owner_id == user_id,
        PhotoReaction.photo_index == photo_index
    ).all():
        counts[emoji] = counts.get(emoji, 0) + 1
    mine = [emoji for (emoji,) in db.query(PhotoReaction.emoji).filter(
        PhotoReaction.photo_owner_id == user_id,
        PhotoReaction.photo_index == photo_index,
        PhotoReaction.user_id == current_user.id
    ).all()]
    done = _check_milestones(db, current_user.id) if status == "reacted" else []
    return {"status": status, "counts": counts, "mine": mine, "milestones_completed": done}


# Story 1.2: profile-photo validation. JPG/PNG only, strict 5MB limit.
# Format is checked from the file's magic bytes, not the client-supplied
# content type (the app sends image/jpg for .jpg files) and not the
# extension alone (a renamed .pdf would otherwise pass).
MAX_PROFILE_PHOTO_BYTES = 5 * 1024 * 1024
_PROFILE_PHOTO_MAGIC = {
    "jpg": b"\xff\xd8\xff",
    "jpeg": b"\xff\xd8\xff",
    "png": b"\x89PNG\r\n\x1a\n",
}


def _validate_profile_photo(data: bytes, filename: str) -> str:
    """Validate a profile-photo upload (Story 1.2). Returns the safe extension."""
    if len(data) > MAX_PROFILE_PHOTO_BYTES:
        raise HTTPException(status_code=400, detail="File size exceeds 5MB limit")
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    magic = _PROFILE_PHOTO_MAGIC.get(ext)
    if magic is None or not data.startswith(magic):
        raise HTTPException(status_code=400, detail="Invalid file format. Please upload a JPG or PNG")
    return ext


@app.post("/users/{user_id}/profile-picture")
def upload_profile_picture(user_id: int, file: UploadFile = File(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_self(user_id, current_user)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Read at most 1 byte past the limit so an oversized upload is
    # rejected before anything is written to disk.
    data = file.file.read(MAX_PROFILE_PHOTO_BYTES + 1)
    file_extension = _validate_profile_photo(data, file.filename or "")

    os.makedirs(os.path.join(UPLOAD_DIR, "profiles"), exist_ok=True)
    unique_filename = f"user_{user_id}_{uuid4().hex}.{file_extension}"
    file_location = os.path.join(UPLOAD_DIR, "profiles", unique_filename)

    with open(file_location, "wb+") as file_object:
        file_object.write(data)

    user.profile_picture_url = f"/uploads/profiles/{unique_filename}"
    db.commit()

    return {"message": "Profile picture updated", "url": user.profile_picture_url}


@app.post("/users/{user_id}/duck")
def duck_user_rig(user_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Legacy one-tap duck: gives a classic yellow duck, spending it from the giver's inventory."""
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="You can't duck yourself")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    _ensure_starter_ducks(db, current_user.id)
    classic = db.query(DuckType).filter(DuckType.slug == STARTER_DUCK_SLUG).first()
    _spend_duck(db, current_user.id, classic.id, 1)
    _grant_duck(db, user.id, classic.id, 1)
    db.add(DuckGive(giver_id=current_user.id, recipient_id=user.id, duck_type_id=classic.id))
    _bump_legacy_duck_count(db, user)
    db.commit()
    db.refresh(user)
    done = _check_milestones(db, current_user.id) + _check_milestones(db, user.id)

    return {"message": "Rig ducked successfully!", "duckCount": (user.settings or {}).get("duckCount", 0),
            "milestones_completed": done}

@app.get("/users", response_model=list[UserProfileResponse])
def get_all_users(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    users = db.query(User).all()
    return users

@app.get("/users/count")
def get_user_count(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Count of real members (excludes banned users and JtapBot)."""
    count = db.query(User).filter(
        (User.is_banned == False) | (User.is_banned == None),
        User.email != jtapbot.BOT_EMAIL,
    ).count()
    return {"count": count}

# --- Location & Map Endpoints ---
@app.put("/users/{user_id}/location")
def update_location(user_id: int, location: LocationUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_self(user_id, current_user)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
        
    user.latitude = location.lat
    user.longitude = location.lng
    db.commit()
    return {"message": "Location updated successfully"}

@app.get("/users/nearby")
def get_nearby_users(lat: float, lng: float, radiusInMeters: float = 8000, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    users = db.query(User).filter(
        User.latitude.isnot(None), 
        User.longitude.isnot(None)
    ).all()
    
    nearby_users = []
    for user in users:
        distance = haversine(lat, lng, user.latitude, user.longitude)
        if distance <= radiusInMeters:
            nearby_users.append({
                "id": user.id,
                "email": user.email, 
                "latitude": user.latitude,
                "longitude": user.longitude,
                "distance_meters": distance,
                "settings": user.settings,
                "profile_picture_url": user.profile_picture_url
            })
            
    return nearby_users

@app.get("/users/search")
def search_users(q: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Find any registered user by name or rig title.

    Privacy: never returns locations or emails, and skips users who opted out
    via settings.discoverable = false.
    """
    q = (q or "").strip().lower()
    if len(q) < 2:
        return []
    results = []
    for user in db.query(User).filter(User.id != current_user.id).all():
        settings = user.settings or {}
        if settings.get("discoverable") is False:
            continue
        owner = (settings.get("ownerName") or "").lower()
        vehicle = (settings.get("vehicleTitle") or "").lower()
        if q in owner or q in vehicle:
            results.append({
                "id": user.id,
                "settings": user.settings,
                "profile_picture_url": user.profile_picture_url,
            })
        if len(results) >= 20:
            break
    return results

# --- Chat & Reaction Endpoints ---
def _dm_channel(user_a_id, user_b_id):
    low, high = sorted([int(user_a_id), int(user_b_id)])
    return f"dm:{low}:{high}"


def _is_dm_channel(channel, user_id):
    if not channel.startswith("dm:"):
        return False
    parts = channel.split(":")
    if len(parts) != 3:
        return False
    try:
        low, high = int(parts[1]), int(parts[2])
    except ValueError:
        return False
    return low < high and user_id in (low, high)

@app.get("/chat")
def get_chat_messages(channel: str = "global", lat: float = None, lng: float = None, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    channel = (channel or "global").strip() or "global"
    if channel not in ("global", "local") and not channel.startswith(jtapbot.BOT_DM_PREFIX) and not channel.startswith("dm:"):
        raise HTTPException(status_code=400, detail="Unknown chat channel")
    if channel.startswith(jtapbot.BOT_DM_PREFIX) and not jtapbot.is_bot_dm(channel, current_user.id):
        raise HTTPException(status_code=403, detail="Not your bot chat")
    if channel.startswith("dm:") and not _is_dm_channel(channel, current_user.id):
        raise HTTPException(status_code=403, detail="Not your conversation")
    conn = get_raw_db()
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            message TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            reactions TEXT DEFAULT '{}',
            channel TEXT DEFAULT 'global',
            latitude REAL,
            longitude REAL
        )
    ''')
    
    for col_def in [
        ("reactions", "TEXT DEFAULT '{}'"),
        ("channel", "TEXT DEFAULT 'global'"),
        ("latitude", "REAL"),
        ("longitude", "REAL")
    ]:
        try:
            cursor.execute(f"ALTER TABLE messages ADD COLUMN {col_def[0]} {col_def[1]}")
            conn.commit()
        except sqlite3.OperationalError:
            pass
    
    cursor.execute('''
        SELECT m.id, m.user_id, m.message, m.timestamp, m.reactions, m.channel, m.latitude, m.longitude, u.settings 
        FROM messages m
        LEFT JOIN users u ON m.user_id = u.id
        WHERE m.channel = ?
        ORDER BY m.timestamp ASC
        LIMIT 100
    ''', (channel,))
    rows = cursor.fetchall()
    conn.close()
    
    messages = []
    for row in rows:
        msg_distance = None
        if lat is not None and lng is not None and row["latitude"] is not None and row["longitude"] is not None:
            msg_distance = haversine(lat, lng, row["latitude"], row["longitude"])
        if channel == "local" and lat is not None and lng is not None:
            if msg_distance is None:
                continue
            if msg_distance > 16093.4:
                continue

        owner_name = "Fellow Jeeper"
        if row["settings"]:
            try:
                settings_dict = json.loads(row["settings"])
                owner_name = settings_dict.get("ownerName", "Fellow Jeeper")
            except:
                pass
                
        try:
            reactions_dict = json.loads(row["reactions"] or "{}")
        except:
            reactions_dict = {}
                
        messages.append({
            "id": row["id"],
            "user_id": row["user_id"],
            "owner_name": owner_name,
            "message": row["message"],
            "timestamp": row["timestamp"],
            "reactions": reactions_dict,
            "channel": row["channel"],
            **({"distance_mi": round(msg_distance / 1609.34, 1)} if msg_distance is not None else {}),
        })
        
    return messages

@app.post("/chat")
def post_chat_message(chat: ChatMessageCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if chat.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Cannot post as another user")
    channel = (chat.channel or "global").strip() or "global"
    if channel not in ("global", "local") and not channel.startswith(jtapbot.BOT_DM_PREFIX) and not channel.startswith("dm:"):
        raise HTTPException(status_code=400, detail="Unknown chat channel")
    if len(chat.message) > 254:
        raise HTTPException(status_code=400, detail="Messages must be 254 characters or fewer.")
    if channel == "global":
        # Content checks (no DB needed).
        if re.search(r"https?://|www\.", chat.message, re.IGNORECASE):
            raise HTTPException(status_code=400, detail="Links aren't allowed in global chat.")
        if re.search(r"(.)\1{5,}", chat.message):
            raise HTTPException(status_code=400, detail="Messages can't repeat the same character more than 5 times in a row.")
        _require_clean(chat.message)
    if channel.startswith(jtapbot.BOT_DM_PREFIX) and not jtapbot.is_bot_dm(channel, current_user.id):
        raise HTTPException(status_code=403, detail="Not your bot chat")
    if channel.startswith("dm:") and not _is_dm_channel(channel, current_user.id):
        raise HTTPException(status_code=403, detail="Not your conversation")
    conn = get_raw_db()
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            message TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            reactions TEXT DEFAULT '{}',
            channel TEXT DEFAULT 'global',
            latitude REAL,
            longitude REAL
        )
    ''')
    
    try:
        cursor.execute("ALTER TABLE messages ADD COLUMN reactions TEXT DEFAULT '{}'")
        cursor.execute("ALTER TABLE messages ADD COLUMN channel TEXT DEFAULT 'global'")
        cursor.execute("ALTER TABLE messages ADD COLUMN latitude REAL")
        cursor.execute("ALTER TABLE messages ADD COLUMN longitude REAL")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    
    user = db.query(User).filter(User.id == chat.user_id).first()
    sender_lat = user.latitude if user else None
    sender_lng = user.longitude if user else None

    # Global chat anti-spam: a user may send at most 3 messages in a row. Only a
    # real human message resets the streak — JtapBot posts don't count.
    if channel == "global":
        # Slow mode: 30 seconds between messages.
        cursor.execute(
            "SELECT COUNT(*) FROM messages WHERE channel = 'global' AND user_id = ? "
            "AND timestamp > datetime('now', '-30 seconds')",
            (current_user.id,),
        )
        if cursor.fetchone()[0]:
            conn.close()
            raise HTTPException(status_code=429, detail="Slow down — wait 30 seconds between messages in global chat.")
        # No duplicate messages within 5 minutes.
        cursor.execute(
            "SELECT COUNT(*) FROM messages WHERE channel = 'global' AND user_id = ? "
            "AND message = ? AND timestamp > datetime('now', '-5 minutes')",
            (current_user.id, chat.message),
        )
        if cursor.fetchone()[0]:
            conn.close()
            raise HTTPException(status_code=400, detail="You already sent that message — say something new.")
        bot_user = db.query(User).filter(User.email == jtapbot.BOT_EMAIL).first()
        bot_id = bot_user.id if bot_user else -1
        cursor.execute(
            "SELECT user_id FROM messages WHERE channel = 'global' ORDER BY id DESC LIMIT 10"
        )
        recent_human = [r[0] for r in cursor.fetchall() if r[0] != bot_id][:3]
        if len(recent_human) == 3 and all(uid == current_user.id for uid in recent_human):
            conn.close()
            raise HTTPException(
                status_code=429,
                detail="You've sent 3 messages in a row — let someone else jump in before you send again."
            )

    cursor.execute(
        "INSERT INTO messages (user_id, message, timestamp, reactions, channel, latitude, longitude) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (chat.user_id, chat.message, datetime.utcnow(), "{}", channel, sender_lat, sender_lng)
    )
    conn.commit()
    msg_id = cursor.lastrowid
    conn.close()

    # JtapBot replies when @-mentioned in global chat, or to anything in a bot DM (fire-and-forget).
    try:
        jtapbot.maybe_reply(chat.user_id, channel, chat.message)
    except Exception as e:
        print(f"JtapBot mention hook failed: {e}")

    return {"id": msg_id, "status": "success"}

@app.post("/chat/{message_id}/react")
def react_to_message(message_id: int, reaction: ReactionCreate, current_user: User = Depends(get_current_user)):
    conn = get_raw_db()
    cursor = conn.cursor()
    
    cursor.execute("SELECT reactions FROM messages WHERE id = ?", (message_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Message not found")
        
    try:
        reactions_dict = json.loads(row["reactions"] or "{}")
    except:
        reactions_dict = {}
        
    emoji_key = reaction.emoji
    reactions_dict[emoji_key] = reactions_dict.get(emoji_key, 0) + 1
    
    cursor.execute(
        "UPDATE messages SET reactions = ? WHERE id = ?",
        (json.dumps(reactions_dict), message_id)
    )
    conn.commit()
    conn.close()
    
    return {"status": "success", "reactions": reactions_dict}
# ================= Duck Game =================
# Pond (permanent collection) + spendable inventory + drops + trading.
# All tables are created by Base.metadata.create_all at startup, so a
# server restart is the only deploy step needed.

DUCK_CATALOG = [
    {"slug": "classic_yellow", "name": "Classic Duck", "rarity": "common", "emoji": "🐤",
     "description": "The original. Every Jeeper starts here.", "seasonal": None,
     "image_url": "/uploads/ducks/classic/classic-plain.png"},
    {"slug": "mud_duck", "name": "Mud Duck", "rarity": "common", "emoji": "🦆",
     "description": "Fresh from the pit.", "seasonal": None,
     "image_url": "/uploads/ducks/classic/classic-mud.png"},
    {"slug": "golden_duck", "name": "Golden Duck", "rarity": "rare", "emoji": "🐥",
     "description": "24-karat trail bling.", "seasonal": None,
     "image_url": "/uploads/ducks/classic/classic-07.png"},
    {"slug": "glow_duck", "name": "Glow Duck", "rarity": "rare", "emoji": "✨",
     "description": "Charges by day, glows by night.", "seasonal": None,
     "image_url": "/uploads/ducks/classic/classic-08.png"},
    {"slug": "frost_duck", "name": "Frost Duck", "rarity": "rare", "emoji": "❄️",
     "description": "Only drops in the cold months.", "seasonal": "winter",
     "image_url": "/uploads/ducks/holidays/holidays-12.png"},
    {"slug": "black_gold", "name": "Black & Gold Duck", "rarity": "epic", "emoji": "🖤",
     "description": "Matches the app. Obviously the best one.", "seasonal": None,
     "image_url": "/uploads/ducks/classic/classic-20.png"},
    {"slug": "camo_duck", "name": "Camo Duck", "rarity": "epic", "emoji": "🪖",
     "description": "You didn't see it. That's the point.", "seasonal": None,
     "image_url": "/uploads/ducks/classic/classic-03.png"},
    {"slug": "diamond_duck", "name": "Diamond Duck", "rarity": "legendary", "emoji": "💎",
     "description": "One in a thousand.", "seasonal": None,
     "image_url": "/uploads/ducks/classic/classic-18.png"},
    {"slug": "spooky_duck", "name": "Spooky Duck", "rarity": "legendary", "emoji": "🎃",
     "description": "Only drops in October.", "seasonal": "halloween",
     "image_url": "/uploads/ducks/horror/horror-10.png"},
    # --- World holiday ducks (one sprite per holiday shared by 20+ countries) ---
    {"slug": "holiday_new_year", "name": "New Year Duck", "rarity": "common", "emoji": "🎉",
     "description": "First to the trailhead every January 1st.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-01.png"},
    {"slug": "holiday_christmas", "name": "Christmas Duck", "rarity": "common", "emoji": "🎄",
     "description": "Delivers presents to good Jeepers.", "seasonal": "christmas",
     "image_url": "/uploads/ducks/world/world-02.png"},
    {"slug": "holiday_good_friday", "name": "Good Friday Duck", "rarity": "rare", "emoji": "✝️",
     "description": "Quiet, humble, and steady on the trail.", "seasonal": "easter",
     "image_url": "/uploads/ducks/world/world-03.png"},
    {"slug": "holiday_workers_day", "name": "Workers' Day Duck", "rarity": "common", "emoji": "🔨",
     "description": "Built the trail so you can run it.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-04.png"},
    {"slug": "holiday_easter", "name": "Easter Duck", "rarity": "rare", "emoji": "🥚",
     "description": "Painted for the spring egg hunt.", "seasonal": "easter",
     "image_url": "/uploads/ducks/world/world-05.png"},
    {"slug": "holiday_eid_fitr", "name": "Eid al-Fitr Duck", "rarity": "rare", "emoji": "🌙",
     "description": "Lights a lantern at the end of Ramadan.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-06.png"},
    {"slug": "holiday_eid_adha", "name": "Eid al-Adha Duck", "rarity": "rare", "emoji": "🐑",
     "description": "Brings a sheep along for the festival.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-07.png"},
    {"slug": "holiday_boxing_day", "name": "Boxing Day Duck", "rarity": "rare", "emoji": "🎁",
     "description": "Stands guard over the gift boxes.", "seasonal": "christmas",
     "image_url": "/uploads/ducks/world/world-08.png"},
    {"slug": "holiday_assumption", "name": "Assumption Duck", "rarity": "rare", "emoji": "👼",
     "description": "Serene as a mid-August morning.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-09.png"},
    {"slug": "holiday_all_saints", "name": "All Saints' Duck", "rarity": "rare", "emoji": "🕯️",
     "description": "Keeps a candle lit for every saint.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-10.png"},
    {"slug": "holiday_mawlid", "name": "Mawlid Duck", "rarity": "epic", "emoji": "🕌",
     "description": "Celebrates in green and gold.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-11.png"},
    {"slug": "holiday_womens_day", "name": "Women's Day Duck", "rarity": "epic", "emoji": "♀️",
     "description": "Runs point on March 8th.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-12.png"},
    {"slug": "holiday_ascension", "name": "Ascension Duck", "rarity": "epic", "emoji": "🕊️",
     "description": "Rises above the clouds.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-13.png"},
    {"slug": "holiday_whit_monday", "name": "Whit Monday Duck", "rarity": "epic", "emoji": "🔥",
     "description": "Carries the Pentecost flame.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-14.png"},
    {"slug": "holiday_hijri_new_year", "name": "Hijri New Year Duck", "rarity": "legendary", "emoji": "🌟",
     "description": "Navigates by crescent and stars.", "seasonal": None,
     "image_url": "/uploads/ducks/world/world-15.png"},
    {"slug": "holiday_easter_sunday", "name": "Easter Sunday Duck", "rarity": "legendary", "emoji": "🌅",
     "description": "Blooms at sunrise.", "seasonal": "easter",
     "image_url": "/uploads/ducks/world/world-16.png"},
]

STARTER_DUCK_SLUG = "classic_yellow"
STARTER_DUCK_TOTAL = 10
TRADE_EXPIRY_HOURS = 48
MAX_ACTIVE_DROPS_PER_USER = 3


def seed_duck_types():
    db = SessionLocal()
    try:
        new_ids = []
        for d in DUCK_CATALOG:
            existing = db.query(DuckType).filter(DuckType.slug == d["slug"]).first()
            if not existing:
                dt = DuckType(**d)
                db.add(dt)
                db.flush()
                new_ids.append(dt.id)
            elif not existing.image_url and d.get("image_url"):
                # Backfill sprites for ducks seeded before image_url existed.
                existing.image_url = d["image_url"]
        if new_ids:
            db.commit()
            print(f"Seeded {len(new_ids)} new duck type(s).")
        else:
            db.commit()
    finally:
        # AI lore for newcomers (background; no-op if the LLM is unreachable).
        for duck_id in new_ids:
            duck_ai.generate_lore_for_duck(duck_id)
        db.close()


seed_duck_types()

# JtapBot: global-chat bot user + scheduled Jeep jokes/tips.
jtapbot.init_bot(SessionLocal)
jtapbot.start()


@app.get("/places/searches/{search_id}")
def get_place_search(search_id: int, db: Session = Depends(get_db),
                     current_user: User = Depends(get_current_user)):
    """Fetch a JtapBot nearby-places answer so chat can pin it on the map."""
    s = db.query(PlaceSearch).filter(PlaceSearch.id == search_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Search not found")
    return {"id": s.id, "category": s.category, "results": s.results or []}


def _duck_type_or_404(db: Session, duck_type_id: int) -> DuckType:
    dt = db.query(DuckType).filter(DuckType.id == duck_type_id).first()
    if not dt:
        raise HTTPException(status_code=404, detail="Duck type not found")
    return dt


def _duck_type_dict(dt: DuckType) -> dict:
    return {"id": dt.id, "slug": dt.slug, "name": dt.name, "rarity": dt.rarity,
            "emoji": dt.emoji, "description": dt.description, "lore": dt.lore,
            "seasonal": dt.seasonal, "image_url": dt.image_url}


def _owner_name(db: Session, user_id: int) -> str:
    user = db.query(User).filter(User.id == user_id).first()
    if user and user.settings:
        try:
            return (user.settings or {}).get("ownerName") or "Fellow Jeeper"
        except Exception:
            pass
    return "Fellow Jeeper"


# --- Milestone rewards ---
# One-time milestones that mint ducks from controlled rarity pools.
# `counter` maps to a progress query below; collection milestones count pond unlocks.
MILESTONES = [
    {"key": "give_5", "track": "Activity", "name": "Duck Giver",
     "description": "Give 5 ducks to fellow Jeepers", "target": 5,
     "counter": "ducks_given", "reward_pool": ["rare"]},
    {"key": "drops_claimed_5", "track": "Activity", "name": "Treasure Hunter",
     "description": "Claim 5 location drops", "target": 5,
     "counter": "drops_claimed", "reward_pool": ["common", "rare"]},
    {"key": "drops_created_3", "track": "Activity", "name": "Drop Master",
     "description": "Create 3 location drops", "target": 3,
     "counter": "drops_created", "reward_pool": ["common", "rare"]},
    {"key": "trades_done_3", "track": "Activity", "name": "Wheeler Dealer",
     "description": "Complete 3 trades", "target": 3,
     "counter": "trades_completed", "reward_pool": ["rare"]},
    {"key": "photo_react_1", "track": "Activity", "name": "First Like",
     "description": "React to a photo on another Jeeper's profile", "target": 1,
     "counter": "photo_reactions", "reward_pool": ["common"]},
    {"key": "photo_react_5", "track": "Activity", "name": "Photo Fan",
     "description": "React to 5 photos", "target": 5,
     "counter": "photo_reactions", "reward_pool": ["common", "rare"]},
    {"key": "photo_react_10", "track": "Activity", "name": "Hype Squad",
     "description": "React to 10 photos", "target": 10,
     "counter": "photo_reactions", "reward_pool": ["rare"]},
    {"key": "pond_3", "track": "Collection", "name": "Pond Starter",
     "description": "Unlock 3 ducks in your pond", "target": 3,
     "counter": "pond_unlocked", "reward_pool": ["rare"], "prefer_unowned": True},
    {"key": "pond_6", "track": "Collection", "name": "Pond Pro",
     "description": "Unlock 6 ducks in your pond", "target": 6,
     "counter": "pond_unlocked", "reward_pool": ["epic"], "prefer_unowned": True},
    {"key": "pond_9", "track": "Collection", "name": "Diamond Pond",
     "description": "Unlock 10 different ducks in your pond", "target": 10,
     "counter": "pond_unlocked", "reward_slug": "diamond_duck"},
]


# Counters usable by admin-created milestones (same queries as _milestone_progress).
MILESTONE_COUNTERS = {
    "ducks_given": "Ducks given to others",
    "drops_claimed": "Location drops claimed",
    "drops_created": "Location drops created",
    "trades_completed": "Trades completed",
    "pond_unlocked": "Different ducks in pond",
    "photo_reactions": "Photo reactions given",
}


def _db_milestone_dict(row: Milestone) -> dict:
    """Convert an admin-created Milestone row to the milestone dict format."""
    d = {
        "key": f"custom_{row.id}",
        "track": row.track,
        "name": row.name,
        "description": row.description or "",
        "target": row.target,
        "counter": row.counter,
    }
    if row.reward_slug:
        d["reward_slug"] = row.reward_slug
    else:
        try:
            pool = json.loads(row.reward_pool) if row.reward_pool else []
        except Exception:
            pool = []
        d["reward_pool"] = [r for r in pool if r in DUCK_RARITIES] or ["common"]
    if row.prefer_unowned:
        d["prefer_unowned"] = True
    return d


def _all_milestones(db: Session) -> list:
    """Built-in milestones plus admin-created ones."""
    return MILESTONES + [
        _db_milestone_dict(r) for r in db.query(Milestone).order_by(Milestone.id).all()
    ]


def _milestone_progress(db: Session, user_id: int, m: dict) -> int:
    c = m["counter"]
    if c == "ducks_given":
        return db.query(DuckGive).filter(DuckGive.giver_id == user_id).count()
    if c == "drops_claimed":
        return db.query(DropClaim).filter(DropClaim.user_id == user_id).count()
    if c == "drops_created":
        return db.query(DuckDrop).filter(DuckDrop.created_by == user_id).count()
    if c == "trades_completed":
        return db.query(Trade).filter(
            Trade.status == "accepted",
            or_(Trade.proposer_id == user_id, Trade.recipient_id == user_id)).count()
    if c == "pond_unlocked":
        return db.query(UserDuck).filter(UserDuck.user_id == user_id).count()
    if c == "photo_reactions":
        return db.query(PhotoReaction).filter(PhotoReaction.user_id == user_id).count()
    return 0


def _photo_reaction_tiers(db: Session, user_id: int) -> list:
    """Repeating milestones: a duck reward every 20 photo reactions (20, 40, 60, ...).

    Generates tiers up to the user's current count plus the next upcoming tier,
    so the Rewards tab can show progress toward it. Claimed tiers are recorded
    as one-time UserMilestone rows (keyed photo_react_<n>), so toggling a
    reaction off and on can't re-grant a tier.
    """
    count = db.query(PhotoReaction).filter(PhotoReaction.user_id == user_id).count()
    tiers = []
    n = 20
    while n <= count + 20:
        tiers.append({
            "key": f"photo_react_{n}",
            "track": "Activity",
            "name": "Photo Legend",
            "description": f"React to {n} photos",
            "target": n,
            "counter": "photo_reactions",
            "reward_pool": ["rare"],
        })
        n += 20
    return tiers


def _milestone_reward_duck(db: Session, user_id: int, m: dict):
    """Pick the duck this milestone grants. None if the pool is empty."""
    if m.get("reward_slug"):
        return db.query(DuckType).filter(DuckType.slug == m["reward_slug"]).first()
    pool = db.query(DuckType).filter(
        DuckType.rarity.in_(m["reward_pool"]),
        DuckType.seasonal.is_(None)).order_by(DuckType.id).all()
    if not pool:
        return None
    if m.get("prefer_unowned"):
        owned_ids = {r.duck_type_id for r in
                     db.query(UserDuck).filter(UserDuck.user_id == user_id).all()}
        unowned = [d for d in pool if d.id not in owned_ids]
        if unowned:
            pool = unowned
    return random.choice(pool)


def _milestone_reward_text(db: Session, m: dict) -> str:
    if m.get("reward_slug"):
        dt = db.query(DuckType).filter(DuckType.slug == m["reward_slug"]).first()
        return f"{dt.name} {dt.emoji}" if dt else "Special duck"
    return "Random " + " or ".join(m["reward_pool"]) + " duck"


def _milestone_dict(db: Session, m: dict) -> dict:
    return {"key": m["key"], "track": m["track"], "name": m["name"],
            "description": m["description"], "target": m["target"],
            "reward": _milestone_reward_text(db, m)}


def _check_milestones(db: Session, user_id: int) -> list:
    """Grant every newly-completed milestone for the user (loops for cascades).

    Called after the triggering action's commit, so progress queries see the
    latest state. Each grant commits separately; returns
    [{"milestone": {...}, "duck": {...}}] for the response payload.
    """
    completed = []
    skipped = set()  # milestones with an empty reward pool (defensive)
    while True:
        claimed_keys = {r.key for r in
                        db.query(UserMilestone).filter(UserMilestone.user_id == user_id).all()}
        found = False
        for m in _all_milestones(db) + _photo_reaction_tiers(db, user_id):
            if m["key"] in claimed_keys or m["key"] in skipped:
                continue
            if _milestone_progress(db, user_id, m) < m["target"]:
                continue
            dt = _milestone_reward_duck(db, user_id, m)
            if not dt:
                skipped.add(m["key"])
                continue
            _grant_duck(db, user_id, dt.id, 1)
            db.add(UserMilestone(user_id=user_id, key=m["key"]))
            db.commit()
            completed.append({"milestone": _milestone_dict(db, m), "duck": _duck_type_dict(dt)})
            found = True
        if not found:
            break
    return completed


def _ensure_starter_ducks(db: Session, user_id: int):
    """Grant STARTER_DUCK_TOTAL common ducks once, spread across common types.

    Fires only if the user has no user_ducks rows at all."""
    if db.query(UserDuck).filter(UserDuck.user_id == user_id).count() == 0:
        commons = db.query(DuckType).filter(DuckType.rarity == "common").order_by(DuckType.id).all()
        if commons:
            now = datetime.utcnow()
            per, rem = divmod(STARTER_DUCK_TOTAL, len(commons))
            for i, dt in enumerate(commons):
                qty = per + (1 if i < rem else 0)
                if qty:
                    db.add(UserDuck(user_id=user_id, duck_type_id=dt.id,
                                    count=qty, first_received_at=now))
            db.commit()


def _grant_duck(db: Session, user_id: int, duck_type_id: int, qty: int = 1):
    row = db.query(UserDuck).filter(
        UserDuck.user_id == user_id, UserDuck.duck_type_id == duck_type_id).first()
    now = datetime.utcnow()
    if row:
        row.count += qty
        if not row.first_received_at:
            row.first_received_at = now
    else:
        db.add(UserDuck(user_id=user_id, duck_type_id=duck_type_id,
                        count=qty, first_received_at=now))


def _remove_duck(db: Session, user_id: int, duck_type_id: int, qty: int) -> int:
    """Remove up to qty ducks from a user's inventory. Clamps at zero. Returns removed."""
    row = db.query(UserDuck).filter(
        UserDuck.user_id == user_id, UserDuck.duck_type_id == duck_type_id).first()
    if not row or row.count <= 0:
        return 0
    removed = min(qty, row.count)
    row.count -= removed
    return removed


def _spend_duck(db: Session, user_id: int, duck_type_id: int, qty: int = 1):
    row = db.query(UserDuck).filter(
        UserDuck.user_id == user_id, UserDuck.duck_type_id == duck_type_id).first()
    if not row or row.count < qty:
        raise HTTPException(status_code=400, detail="Not enough ducks of that type")
    row.count -= qty


def _bump_legacy_duck_count(db: Session, user: User):
    """Keep the legacy settings.duckCount in sync so existing UI keeps working."""
    settings = dict(user.settings or {})
    settings["duckCount"] = settings.get("duckCount", 0) + 1
    user.settings = settings


class DuckGiveCreate(BaseModel):
    recipient_id: int
    duck_type_id: int
    note: str = None


@app.get("/ducks/catalog")
def list_duck_catalog(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return [_duck_type_dict(dt) for dt in db.query(DuckType).order_by(DuckType.id).all()]


@app.get("/ducks/inventory")
def get_my_inventory(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _ensure_starter_ducks(db, current_user.id)
    rows = db.query(UserDuck).filter(UserDuck.user_id == current_user.id, UserDuck.count > 0).all()
    result = []
    for row in rows:
        dt = _duck_type_or_404(db, row.duck_type_id)
        result.append({"duck": _duck_type_dict(dt), "count": row.count})
    return result


def _pond_for(db: Session, user_id: int) -> dict:
    _ensure_starter_ducks(db, user_id)
    types = db.query(DuckType).order_by(DuckType.id).all()
    owned = {r.duck_type_id: r for r in db.query(UserDuck).filter(UserDuck.user_id == user_id).all()}
    slots = []
    unlocked = 0
    for dt in types:
        row = owned.get(dt.id)
        is_unlocked = row is not None
        if is_unlocked:
            unlocked += 1
        slots.append({
            "duck": _duck_type_dict(dt),
            "unlocked": is_unlocked,
            "count": row.count if row else 0,
            "first_received_at": row.first_received_at.isoformat() if row and row.first_received_at else None,
        })
    return {"user_id": user_id, "unlocked": unlocked, "total": len(types), "slots": slots}


@app.get("/ducks/pond")
def get_my_pond(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _pond_for(db, current_user.id)


@app.get("/ducks/milestones")
def list_milestones(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    claimed_keys = {r.key for r in
                    db.query(UserMilestone).filter(UserMilestone.user_id == current_user.id).all()}
    out = []
    for m in _all_milestones(db) + _photo_reaction_tiers(db, current_user.id):
        d = _milestone_dict(db, m)
        d["progress"] = _milestone_progress(db, current_user.id, m)
        d["claimed"] = m["key"] in claimed_keys
        out.append(d)
    return out


@app.get("/users/{user_id}/pond")
def get_user_pond(user_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not db.query(User).filter(User.id == user_id).first():
        raise HTTPException(status_code=404, detail="User not found")
    return _pond_for(db, user_id)


@app.post("/ducks/give")
def give_duck(payload: DuckGiveCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if payload.recipient_id == current_user.id:
        raise HTTPException(status_code=400, detail="You can't duck yourself")
    recipient = db.query(User).filter(User.id == payload.recipient_id).first()
    if not recipient:
        raise HTTPException(status_code=404, detail="Recipient not found")
    dt = _duck_type_or_404(db, payload.duck_type_id)
    _ensure_starter_ducks(db, current_user.id)
    note = (payload.note or "").strip() or None
    if note and len(note) > 140:
        raise HTTPException(status_code=400, detail="Note too long (140 chars max)")
    if note:
        _require_clean(note)

    _spend_duck(db, current_user.id, payload.duck_type_id, 1)
    _grant_duck(db, recipient.id, payload.duck_type_id, 1)
    db.add(DuckGive(giver_id=current_user.id, recipient_id=recipient.id,
                    duck_type_id=payload.duck_type_id, note=note))
    _bump_legacy_duck_count(db, recipient)
    _notify_user(db, recipient.id, "ducked",
                 "🦆 You've been ducked!",
                 f"{_owner_name(db, current_user.id)} ducked you with {dt.emoji} {dt.name}",
                 {"giver_id": current_user.id, "duck_type_id": dt.id})
    db.commit()
    done = _check_milestones(db, current_user.id) + _check_milestones(db, recipient.id)
    return {"message": "Duck given!", "recipient_duck_count": (recipient.settings or {}).get("duckCount", 0),
            "milestones_completed": done}


def _send_expo_push(push_token: str, title: str, body: str, data: dict = None):
    """Fire-and-forget push via the Expo Push API. Never raises."""
    if not push_token or not push_token.startswith("ExponentPushToken["):
        return
    try:
        import urllib.request
        payload = json.dumps({
            "to": push_token,
            "sound": "default",
            "title": title,
            "body": body,
            "data": data or {},
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://exp.host/--/api/v2/push/send",
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            ticket = json.loads(raw).get("data", {})
            if isinstance(ticket, dict) and ticket.get("status") == "error":
                print(f"Push ticket error: {ticket.get('message')} "
                      f"({ticket.get('details')})")
            else:
                print(f"Push ticket ok: {ticket.get('id') or ticket.get('status')}")
        except Exception:
            print(f"Push ticket unparseable: {raw[:200]}")
    except Exception as e:
        print(f"Push send failed: {e}")


def _notify_user(db: Session, user_id: int, ntype: str, title: str, body: str, data: dict = None):
    """Create an in-app notification and mirror it as a push if the user has a token."""
    db.add(Notification(user_id=user_id, type=ntype, title=title, body=body, data=data))
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        return
    # Direct FCM first (no Expo middleman); fall back to the Expo Push API.
    if user.fcm_token and fcm_direct.send_fcm_direct(user.fcm_token, title, body, data):
        return
    if user.push_token:
        _send_expo_push(user.push_token, title, body, data)


def _notification_dict(n: Notification) -> dict:
    return {
        "id": n.id, "type": n.type, "title": n.title, "body": n.body,
        "data": n.data or {}, "is_read": bool(n.is_read),
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


@app.get("/notifications")
def list_notifications(limit: int = 30, offset: int = 0,
                       db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The current user's notification inbox, newest first."""
    _check_holiday_ducks(db, current_user)
    base = db.query(Notification).filter(Notification.user_id == current_user.id)
    unread = base.filter(Notification.is_read == False).count()  # noqa: E712
    rows = (base.order_by(Notification.id.desc())
            .limit(min(max(limit, 1), 100)).offset(max(offset, 0)).all())
    return {"unread": unread, "notifications": [_notification_dict(n) for n in rows]}


@app.post("/notifications/read-all")
def read_all_notifications(db: Session = Depends(get_db),
                           current_user: User = Depends(get_current_user)):
    """Mark all of the current user's notifications as read."""
    db.query(Notification).filter(
        Notification.user_id == current_user.id,
        Notification.is_read == False).update({"is_read": True})  # noqa: E712
    db.commit()
    return {"ok": True}


@app.post("/notifications/{notification_id}/read")
def read_notification(notification_id: int, db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    """Mark one notification as read."""
    n = db.query(Notification).filter(
        Notification.id == notification_id,
        Notification.user_id == current_user.id).first()
    if not n:
        raise HTTPException(status_code=404, detail="Notification not found")
    n.is_read = True
    db.commit()
    return {"ok": True}


class PushTokenUpdate(BaseModel):
    token: str = ""


@app.post("/users/me/push-token")
def set_push_token(payload: PushTokenUpdate, db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    """Register (or clear) the current device's Expo push token."""
    token = (payload.token or "").strip()
    if token and not token.startswith("ExponentPushToken["):
        raise HTTPException(status_code=400, detail="Not a valid Expo push token")
    current_user.push_token = token or None
    db.commit()
    return {"ok": True}


class FCMTokenUpdate(BaseModel):
    fcm_token: str = ""


@app.post("/users/me/fcm-token")
def set_fcm_token(payload: FCMTokenUpdate, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    """Register (or clear) the current device's native FCM token for direct push."""
    token = (payload.fcm_token or "").strip()
    if token and len(token) < 20:
        raise HTTPException(status_code=400, detail="Not a valid FCM token")
    current_user.fcm_token = token or None
    db.commit()
    return {"ok": True}


@app.get("/ducks/feed")
def duck_feed(limit: int = 50, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    limit = max(1, min(limit, 100))
    gives = db.query(DuckGive).order_by(DuckGive.created_at.desc()).limit(limit).all()
    feed = []
    for g in gives:
        dt = _duck_type_or_404(db, g.duck_type_id)
        feed.append({
            "id": g.id,
            "giver_id": g.giver_id,
            "giver_name": _owner_name(db, g.giver_id),
            "recipient_id": g.recipient_id,
            "recipient_name": _owner_name(db, g.recipient_id),
            "duck": _duck_type_dict(dt),
            "note": g.note,
            "created_at": g.created_at.isoformat() if g.created_at else None,
        })
    return feed


@app.get("/ducks/leaderboard")
def duck_leaderboard(metric: str = "given", days: int = 0, lat: float = None, lng: float = None,
                     radius_m: float = 50000, db: Session = Depends(get_db),
                     current_user: User = Depends(get_current_user)):
    if metric not in ("given", "received"):
        raise HTTPException(status_code=400, detail="metric must be 'given' or 'received'")
    query = db.query(DuckGive)
    if days and days > 0:
        query = query.filter(DuckGive.created_at >= datetime.utcnow() - timedelta(days=days))
    gives = query.all()

    counts = {}
    bot_user = db.query(User).filter(User.email == jtapbot.BOT_EMAIL).first()
    bot_id = bot_user.id if bot_user else None
    for g in gives:
        uid = g.giver_id if metric == "given" else g.recipient_id
        if bot_id is not None and uid == bot_id:
            continue
        counts[uid] = counts.get(uid, 0) + 1

    board = []
    for uid, total in counts.items():
        if lat is not None and lng is not None:
            user = db.query(User).filter(User.id == uid).first()
            if not user or user.latitude is None or user.longitude is None:
                continue
            if haversine(lat, lng, user.latitude, user.longitude) > radius_m:
                continue
        board.append({"user_id": uid, "name": _owner_name(db, uid), "ducks": total})
    board.sort(key=lambda x: x["ducks"], reverse=True)
    return board[:50]


# --- Duck Drops ---
class DropCreate(BaseModel):
    duck_type_id: int
    latitude: float
    longitude: float
    radius_m: float = 200.0
    duration_hours: float = 2.0
    max_claims: int = 5
    # Required for user drops, but kept Optional here so a missing/blank label
    # fails in the endpoint with a plain "Label can't be blank" instead of
    # Pydantic's raw 422.
    label: Optional[str] = None


class DropClaimCreate(BaseModel):
    lat: float
    lng: float


@app.post("/drops")
def create_drop(payload: DropCreate, background_tasks: BackgroundTasks,
                db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _duck_type_or_404(db, payload.duck_type_id)
    now = datetime.utcnow()
    active = db.query(DuckDrop).filter(
        DuckDrop.created_by == current_user.id,
        DuckDrop.expires_at > now,
        DuckDrop.claims_count < DuckDrop.max_claims).count()
    if active >= MAX_ACTIVE_DROPS_PER_USER:
        raise HTTPException(status_code=400, detail="You already have 3 active drops")
    claims = max(1, min(payload.max_claims, 500))
    label = (payload.label or "").strip()
    if not label:
        raise HTTPException(status_code=400, detail="Label can't be blank")
    if len(label) > 80:
        raise HTTPException(status_code=400, detail="Drop label too long (max 80 characters)")
    _require_clean(label)
    # Drops are stocked from the creator's inventory: 1 duck per claim.
    # No minting — a legendary drop costs legendary ducks.
    _ensure_starter_ducks(db, current_user.id)
    _spend_duck(db, current_user.id, payload.duck_type_id, claims)
    drop = DuckDrop(
        duck_type_id=payload.duck_type_id,
        latitude=payload.latitude, longitude=payload.longitude,
        radius_m=min(5000.0, max(50.0, payload.radius_m)),
        starts_at=now,
        expires_at=now + timedelta(hours=max(0.25, min(payload.duration_hours, 72))),
        max_claims=claims,
        created_by=current_user.id, label=label)
    db.add(drop)
    db.commit()
    db.refresh(drop)
    # AI scavenger-hunt clue fills in shortly (background; drop is live immediately).
    background_tasks.add_task(duck_ai.generate_clue_for_drop, drop.id)
    done = _check_milestones(db, current_user.id)
    return {"id": drop.id, "message": "Drop is live!", "milestones_completed": done}


@app.get("/drops/active")
def list_active_drops(lat: float, lng: float, radius_m: float = 10000,
                      db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    now = datetime.utcnow()
    drops = db.query(DuckDrop).filter(
        DuckDrop.starts_at <= now,
        DuckDrop.expires_at > now,
        DuckDrop.claims_count < DuckDrop.max_claims).all()
    claimed_ids = {c.drop_id for c in db.query(DropClaim).filter(
        DropClaim.user_id == current_user.id).all()}
    result = []
    for d in drops:
        dist = haversine(lat, lng, d.latitude, d.longitude)
        if dist > radius_m:
            continue
        dt = _duck_type_or_404(db, d.duck_type_id)
        result.append({
            "id": d.id, "duck": _duck_type_dict(dt),
            "latitude": d.latitude, "longitude": d.longitude,
            "radius_m": d.radius_m, "distance_m": dist,
            "expires_at": d.expires_at.isoformat(),
            "claims_left": d.max_claims - d.claims_count,
            "label": d.label, "clue": d.clue, "claimed_by_me": d.id in claimed_ids,
        })
    result.sort(key=lambda x: x["distance_m"])
    return result


@app.post("/drops/{drop_id}/claim")
def claim_drop(drop_id: int, payload: DropClaimCreate, db: Session = Depends(get_db),
               current_user: User = Depends(get_current_user)):
    drop = db.query(DuckDrop).filter(DuckDrop.id == drop_id).first()
    if not drop:
        raise HTTPException(status_code=404, detail="Drop not found")
    now = datetime.utcnow()
    if not (drop.starts_at <= now <= drop.expires_at):
        raise HTTPException(status_code=400, detail="Drop is not active")
    if drop.claims_count >= drop.max_claims:
        raise HTTPException(status_code=400, detail="Drop is fully claimed")
    if db.query(DropClaim).filter(DropClaim.drop_id == drop_id,
                                 DropClaim.user_id == current_user.id).first():
        raise HTTPException(status_code=400, detail="You already claimed this drop")
    if haversine(payload.lat, payload.lng, drop.latitude, drop.longitude) > drop.radius_m:
        raise HTTPException(status_code=400, detail="You're not close enough to claim this drop")

    drop.claims_count += 1
    db.add(DropClaim(drop_id=drop_id, user_id=current_user.id))
    _ensure_starter_ducks(db, current_user.id)
    _grant_duck(db, current_user.id, drop.duck_type_id, 1)
    db.commit()
    done = _check_milestones(db, current_user.id)
    dt = _duck_type_or_404(db, drop.duck_type_id)
    return {"message": "Duck claimed!", "duck": _duck_type_dict(dt), "milestones_completed": done}


# --- Meetups ---
MAX_ACTIVE_MEETUPS_PER_USER = 5


def _as_naive_utc(dt: datetime) -> datetime:
    """Clients send ISO strings with a 'Z' suffix (offset-aware); the DB layer
    uses naive UTC everywhere, so strip tzinfo on the way in."""
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


class MeetupParseRequest(BaseModel):
    note: str


@app.post("/meetups/parse")
def parse_meetup(payload: MeetupParseRequest,
                 current_user: User = Depends(get_current_user)):
    """Turn a free-text meetup note into a structured draft (Sprint 3 LLM feature).

    Never creates a meetup: the caller shows the draft in the meetup form
    for the user to review, then POST /meetups creates it. When the model is
    unavailable or returns unusable output the response still succeeds with
    parsed=false and the caller falls back to the manual form with the note
    pre-filled — that fallback is a normal outcome, not an error.
    """
    note = (payload.note or "").strip()
    if not note:
        raise HTTPException(status_code=400, detail="Describe your meetup first")
    if len(note) > 500:
        raise HTTPException(status_code=400, detail="Keep the note under 500 characters")
    _require_clean(note)
    return parse_meetup_note(note)


class MeetupCreate(BaseModel):
    title: str
    description: str = None
    latitude: float
    longitude: float
    start_time: datetime
    end_time: datetime


def _meetup_dict(db: Session, m: Meetup, lat: float, lng: float, viewer_id: int) -> dict:
    attendee_count = db.query(MeetupRsvp).filter(MeetupRsvp.meetup_id == m.id).count()
    joined = db.query(MeetupRsvp).filter(
        MeetupRsvp.meetup_id == m.id, MeetupRsvp.user_id == viewer_id).first() is not None
    return {
        "id": m.id,
        "title": m.title,
        "description": m.description,
        "latitude": m.latitude, "longitude": m.longitude,
        "distance_m": haversine(lat, lng, m.latitude, m.longitude),
        "start_time": m.start_time.isoformat() if m.start_time else None,
        "end_time": m.end_time.isoformat() if m.end_time else None,
        "created_by": m.created_by,
        "host_name": _owner_name(db, m.created_by),
        "attendee_count": attendee_count,
        "joined_by_me": joined,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def _fan_out_meetup_alerts(db: Session, m: Meetup, title: str, host_name: str):
    """Notify every user within 25 miles of the meetup (except the host)."""
    try:
        alert_radius_m = 25 * 1609.34
        when = m.start_time.strftime("%a %b %d, %I:%M %p")
        nearby = db.query(User).filter(
            User.id != m.created_by,
            User.latitude.isnot(None),
            User.longitude.isnot(None)).all()
        for u in nearby:
            if haversine(m.latitude, m.longitude, u.latitude, u.longitude) <= alert_radius_m:
                _notify_user(
                    db, u.id, "meetup",
                    "📍 New meetup nearby!",
                    f"{host_name} planned \"{title}\" — {when}",
                    {"meetup_id": m.id})
        db.commit()
    except Exception as e:
        print(f"Meetup alert fan-out failed: {e}")


def _require_clean(*texts: str) -> None:
    """Reject postings containing vulgar language (marketplace, meetups)."""
    try:
        profanity.assert_clean(*texts)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Please keep postings family-friendly — remove the profanity and try again.")


def _check_holiday_ducks(db: Session, user: User) -> list:
    """Gift holiday ducks when the user is active on the holiday itself.

    Runs on login, signup, and the notification poll (every 30s in the app),
    so long-lived sessions still get the grant on the day. Each holiday duck
    is granted at most once per calendar year; repeats just return [].
    """
    today = datetime.utcnow().date()
    settings = dict(user.settings or {})
    granted = dict(settings.get("holidayGrants") or {})
    newly = []
    for slug, holiday_name, duck_name in holiday_ducks.holidays_on(today):
        if granted.get(slug) == today.year:
            continue
        dt = db.query(DuckType).filter(DuckType.slug == slug).first()
        if not dt:
            continue
        _grant_duck(db, user.id, dt.id, 1)
        granted[slug] = today.year
        newly.append((holiday_name, duck_name, dt.id))
    if newly:
        settings["holidayGrants"] = granted
        user.settings = settings
        for holiday_name, duck_name, duck_type_id in newly:
            _notify_user(db, user.id, "duck",
                         f"🎁 Happy {holiday_name}!",
                         f"A wild {duck_name} appeared in your pond!",
                         {"duck_type_id": duck_type_id})
        db.commit()
    return newly


@app.post("/meetups")
def create_meetup(payload: MeetupCreate, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Give your meetup a title")
    if len(title) > 80:
        raise HTTPException(status_code=400, detail="Title is too long (max 80 characters)")
    if payload.description and len(payload.description) > 500:
        raise HTTPException(status_code=400, detail="Description is too long (max 500 characters)")
    _require_clean(title, payload.description)
    now = datetime.utcnow()
    start_time = _as_naive_utc(payload.start_time)
    end_time = _as_naive_utc(payload.end_time)
    if end_time <= start_time:
        raise HTTPException(status_code=400, detail="End time must be after start time")
    if start_time < now - timedelta(minutes=5):
        raise HTTPException(status_code=400, detail="Start time must be in the future")
    if end_time - start_time > timedelta(hours=72):
        raise HTTPException(status_code=400, detail="Meetups can't run longer than 72 hours")
    active = db.query(Meetup).filter(
        Meetup.created_by == current_user.id,
        Meetup.end_time > now).count()
    if active >= MAX_ACTIVE_MEETUPS_PER_USER:
        raise HTTPException(status_code=400, detail="You already have 5 upcoming meetups")
    m = Meetup(
        title=title,
        description=(payload.description or "").strip()[:500] or None,
        latitude=payload.latitude, longitude=payload.longitude,
        start_time=start_time, end_time=end_time,
        created_by=current_user.id)
    db.add(m)
    db.commit()
    db.refresh(m)
    # The host is automatically on the attendee list.
    db.add(MeetupRsvp(meetup_id=m.id, user_id=current_user.id))
    db.commit()
    _fan_out_meetup_alerts(db, m, title, _owner_name(db, current_user.id))
    return _meetup_dict(db, m, payload.latitude, payload.longitude, current_user.id)


@app.get("/meetups/active")
def list_active_meetups(lat: float, lng: float, radius_m: float = 50000,
                        db: Session = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    now = datetime.utcnow()
    result = []
    for m in db.query(Meetup).filter(Meetup.end_time > now).all():
        dist = haversine(lat, lng, m.latitude, m.longitude)
        if dist > radius_m:
            continue
        result.append(_meetup_dict(db, m, lat, lng, current_user.id))
    result.sort(key=lambda x: x["start_time"])
    return result


@app.post("/meetups/{meetup_id}/rsvp")
def rsvp_meetup(meetup_id: int, db: Session = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    m = db.query(Meetup).filter(Meetup.id == meetup_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Meetup not found")
    if m.end_time <= datetime.utcnow():
        raise HTTPException(status_code=400, detail="This meetup is over")
    existing = db.query(MeetupRsvp).filter(
        MeetupRsvp.meetup_id == meetup_id, MeetupRsvp.user_id == current_user.id).first()
    if not existing:
        db.add(MeetupRsvp(meetup_id=meetup_id, user_id=current_user.id))
        db.commit()
    return {"message": "You're in!", "meetup_id": meetup_id}


@app.delete("/meetups/{meetup_id}/rsvp")
def leave_meetup(meetup_id: int, db: Session = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    rsvp = db.query(MeetupRsvp).filter(
        MeetupRsvp.meetup_id == meetup_id, MeetupRsvp.user_id == current_user.id).first()
    if rsvp:
        db.delete(rsvp)
        db.commit()
    return {"message": "RSVP removed", "meetup_id": meetup_id}


@app.delete("/meetups/{meetup_id}")
def cancel_meetup(meetup_id: int, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    m = db.query(Meetup).filter(Meetup.id == meetup_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Meetup not found")
    if m.created_by != current_user.id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Only the host can cancel this meetup")
    title = m.title
    cancelled_by_admin = m.created_by != current_user.id
    db.query(MeetupRsvp).filter(MeetupRsvp.meetup_id == meetup_id).delete()
    db.delete(m)
    db.commit()
    if cancelled_by_admin:
        _log_admin(db, current_user, "cancel_meetup", "meetup", meetup_id, title)
    return {"message": "Meetup cancelled", "meetup_id": meetup_id}


# --- SOS / help requests ---
class SosCreate(BaseModel):
    issue_type: str
    details: Optional[str] = None
    latitude: float
    longitude: float


SOS_ISSUE_TYPES = {"stuck", "breakdown", "flat_tire", "dead_battery", "out_of_fuel", "other"}
SOS_ISSUE_LABELS = {
    "stuck": "Stuck", "breakdown": "Breakdown", "flat_tire": "Flat tire",
    "dead_battery": "Dead battery", "out_of_fuel": "Out of fuel", "other": "Other",
}
SOS_DURATION_HOURS = 1
SOS_ALERT_RADIUS_M = 10 * 1609.34  # 10 miles


def _expire_sos_requests(db: Session) -> None:
    """Lazily mark past-due SOS requests as expired."""
    db.query(SosRequest).filter(
        SosRequest.status == "active",
        SosRequest.expires_at <= datetime.utcnow()
    ).update({"status": "expired"}, synchronize_session=False)
    db.commit()


def _sos_dict(db: Session, s: SosRequest, lat: float, lng: float, viewer_id: int) -> dict:
    requester = db.query(User).filter(User.id == s.user_id).first()
    vehicle = ""
    if requester and requester.settings:
        try:
            vehicle = (requester.settings or {}).get("vehicleTitle") or ""
        except Exception:
            pass
    return {
        "id": s.id,
        "user_id": s.user_id,
        "user_name": _owner_name(db, s.user_id),
        "vehicle_title": vehicle,
        "issue_type": s.issue_type,
        "issue_label": SOS_ISSUE_LABELS.get(s.issue_type, s.issue_type),
        "details": s.details,
        "latitude": s.latitude,
        "longitude": s.longitude,
        "status": s.status,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "expires_at": s.expires_at.isoformat() if s.expires_at else None,
        "distance_m": haversine(lat, lng, s.latitude, s.longitude),
        "responder_count": db.query(SosResponse).filter(SosResponse.request_id == s.id).count(),
        "responded_by_me": db.query(SosResponse).filter(
            SosResponse.request_id == s.id, SosResponse.user_id == viewer_id).first() is not None,
        "is_mine": s.user_id == viewer_id,
    }


def _fan_out_sos_alerts(db: Session, s: SosRequest, requester_name: str):
    """Push an SOS alert to every non-banned user within 10 miles (except the requester)."""
    try:
        label = SOS_ISSUE_LABELS.get(s.issue_type, s.issue_type)
        nearby = db.query(User).filter(
            User.id != s.user_id,
            User.is_banned == False,  # noqa: E712
            User.latitude.isnot(None),
            User.longitude.isnot(None)).all()
        for u in nearby:
            dist_m = haversine(s.latitude, s.longitude, u.latitude, u.longitude)
            if dist_m <= SOS_ALERT_RADIUS_M:
                mi = dist_m / 1609.34
                dist_txt = f"{mi:.1f} mi away" if mi < 10 else f"{round(mi)} mi away"
                _notify_user(
                    db, u.id, "sos",
                    "🆘 Jeeper needs help!",
                    f"{requester_name}: {label} — {dist_txt}",
                    {"sos_id": s.id})
        db.commit()
    except Exception as e:
        print(f"SOS alert fan-out failed: {e}")


@app.post("/sos")
def create_sos(payload: SosCreate, db: Session = Depends(get_db),
               current_user: User = Depends(get_current_user)):
    issue = (payload.issue_type or "").strip().lower()
    if issue not in SOS_ISSUE_TYPES:
        raise HTTPException(status_code=400, detail="Unknown issue type")
    details = (payload.details or "").strip() or None
    if details and len(details) > 254:
        raise HTTPException(status_code=400, detail="SOS details must be 254 characters or fewer.")
    if details:
        _require_clean(details)
    _expire_sos_requests(db)
    existing = db.query(SosRequest).filter(
        SosRequest.user_id == current_user.id,
        SosRequest.status == "active").first()
    if existing:
        raise HTTPException(status_code=400, detail="You already have an active SOS request")
    now = datetime.utcnow()
    s = SosRequest(
        user_id=current_user.id,
        issue_type=issue,
        details=details,
        latitude=payload.latitude,
        longitude=payload.longitude,
        status="active",
        created_at=now,
        expires_at=now + timedelta(hours=SOS_DURATION_HOURS))
    db.add(s)
    db.commit()
    db.refresh(s)
    _fan_out_sos_alerts(db, s, _owner_name(db, current_user.id))
    return _sos_dict(db, s, payload.latitude, payload.longitude, current_user.id)


@app.get("/sos/nearby")
def list_nearby_sos(lat: float, lng: float, radius_m: float = SOS_ALERT_RADIUS_M,
                    db: Session = Depends(get_db),
                    current_user: User = Depends(get_current_user)):
    """Active SOS requests near a point (for map pins)."""
    _expire_sos_requests(db)
    result = []
    for s in db.query(SosRequest).filter(SosRequest.status == "active").all():
        dist = haversine(lat, lng, s.latitude, s.longitude)
        if dist > radius_m:
            continue
        result.append(_sos_dict(db, s, lat, lng, current_user.id))
    result.sort(key=lambda x: x["created_at"] or "")
    return result


@app.post("/sos/{sos_id}/respond")
def respond_sos(sos_id: int, db: Session = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    """Toggle 'I'm on my way' for an SOS request."""
    s = db.query(SosRequest).filter(SosRequest.id == sos_id).first()
    if not s or s.status != "active" or s.expires_at <= datetime.utcnow():
        raise HTTPException(status_code=404, detail="SOS request not found or expired")
    existing = db.query(SosResponse).filter(
        SosResponse.request_id == sos_id, SosResponse.user_id == current_user.id).first()
    if existing:
        db.delete(existing)
        db.commit()
        responding = False
    else:
        db.add(SosResponse(request_id=sos_id, user_id=current_user.id))
        db.commit()
        responding = True
        try:
            _notify_user(
                db, s.user_id, "sos",
                "🛻 Help is on the way!",
                f"{_owner_name(db, current_user.id)} is heading to your SOS.",
                {"sos_id": s.id})
            db.commit()
        except Exception as e:
            print(f"SOS responder notify failed: {e}")
    count = db.query(SosResponse).filter(SosResponse.request_id == sos_id).count()
    return {"responding": responding, "responder_count": count, "sos_id": sos_id}


def _get_own_sos(db: Session, sos_id: int, user_id: int) -> SosRequest:
    s = db.query(SosRequest).filter(SosRequest.id == sos_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="SOS request not found")
    if s.user_id != user_id:
        raise HTTPException(status_code=403, detail="Only the requester can do that")
    return s


@app.post("/sos/{sos_id}/resolve")
def resolve_sos(sos_id: int, db: Session = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    s = _get_own_sos(db, sos_id, current_user.id)
    s.status = "resolved"
    db.commit()
    return {"message": "SOS resolved", "sos_id": sos_id}


@app.post("/sos/{sos_id}/cancel")
def cancel_sos(sos_id: int, db: Session = Depends(get_db),
               current_user: User = Depends(get_current_user)):
    s = _get_own_sos(db, sos_id, current_user.id)
    s.status = "cancelled"
    db.commit()
    return {"message": "SOS cancelled", "sos_id": sos_id}


# --- Trading ---
class TradeCreate(BaseModel):
    recipient_id: int
    offered_duck_type_id: int
    offered_qty: int = 1
    requested_duck_type_id: int
    requested_qty: int = 1


def _trade_dict(db: Session, t: Trade) -> dict:
    return {
        "id": t.id,
        "proposer_id": t.proposer_id, "proposer_name": _owner_name(db, t.proposer_id),
        "recipient_id": t.recipient_id, "recipient_name": _owner_name(db, t.recipient_id),
        "offered": {"duck": _duck_type_dict(_duck_type_or_404(db, t.offered_duck_type_id)),
                    "qty": t.offered_qty},
        "requested": {"duck": _duck_type_dict(_duck_type_or_404(db, t.requested_duck_type_id)),
                      "qty": t.requested_qty},
        "status": t.status,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "expires_at": t.expires_at.isoformat() if t.expires_at else None,
    }


def _sweep_expired_trades(db: Session):
    now = datetime.utcnow()
    expired = db.query(Trade).filter(Trade.status == "pending", Trade.expires_at < now).all()
    for t in expired:
        t.status = "expired"
        t.decided_at = now
    if expired:
        db.commit()


@app.post("/trades")
def propose_trade(payload: TradeCreate, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    if payload.recipient_id == current_user.id:
        raise HTTPException(status_code=400, detail="You can't trade with yourself")
    if not db.query(User).filter(User.id == payload.recipient_id).first():
        raise HTTPException(status_code=404, detail="Recipient not found")
    if payload.offered_qty < 1 or payload.requested_qty < 1:
        raise HTTPException(status_code=400, detail="Quantities must be at least 1")
    _duck_type_or_404(db, payload.offered_duck_type_id)
    _duck_type_or_404(db, payload.requested_duck_type_id)
    _ensure_starter_ducks(db, current_user.id)
    _spend_duck_check_only(db, current_user.id, payload.offered_duck_type_id, payload.offered_qty)
    pending = db.query(Trade).filter(
        Trade.proposer_id == current_user.id, Trade.status == "pending").count()
    if pending >= 10:
        raise HTTPException(status_code=400, detail="Too many pending trade offers")
    trade = Trade(
        proposer_id=current_user.id, recipient_id=payload.recipient_id,
        offered_duck_type_id=payload.offered_duck_type_id, offered_qty=payload.offered_qty,
        requested_duck_type_id=payload.requested_duck_type_id, requested_qty=payload.requested_qty,
        expires_at=datetime.utcnow() + timedelta(hours=TRADE_EXPIRY_HOURS))
    db.add(trade)
    db.commit()
    db.refresh(trade)
    return _trade_dict(db, trade)


def _spend_duck_check_only(db: Session, user_id: int, duck_type_id: int, qty: int):
    row = db.query(UserDuck).filter(
        UserDuck.user_id == user_id, UserDuck.duck_type_id == duck_type_id).first()
    if not row or row.count < qty:
        raise HTTPException(status_code=400, detail="You don't have enough of the offered duck")


@app.get("/trades")
def list_trades(box: str = "all", db: Session = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    _sweep_expired_trades(db)
    query = db.query(Trade)
    if box == "incoming":
        query = query.filter(Trade.recipient_id == current_user.id)
    elif box == "outgoing":
        query = query.filter(Trade.proposer_id == current_user.id)
    else:
        query = query.filter((Trade.proposer_id == current_user.id) |
                             (Trade.recipient_id == current_user.id))
    trades = query.order_by(Trade.created_at.desc()).limit(100).all()
    return [_trade_dict(db, t) for t in trades]


def _get_open_trade(db: Session, trade_id: int) -> Trade:
    _sweep_expired_trades(db)
    t = db.query(Trade).filter(Trade.id == trade_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Trade not found")
    if t.status != "pending":
        raise HTTPException(status_code=400, detail=f"Trade is {t.status}")
    return t


@app.post("/trades/{trade_id}/accept")
def accept_trade(trade_id: int, db: Session = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    t = _get_open_trade(db, trade_id)
    if t.recipient_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the recipient can accept")
    # Re-validate both sides still hold the ducks, then swap atomically in one commit.
    _spend_duck_check_only(db, t.proposer_id, t.offered_duck_type_id, t.offered_qty)
    _spend_duck_check_only(db, t.recipient_id, t.requested_duck_type_id, t.requested_qty)
    _spend_duck(db, t.proposer_id, t.offered_duck_type_id, t.offered_qty)
    _grant_duck(db, t.recipient_id, t.offered_duck_type_id, t.offered_qty)
    _spend_duck(db, t.recipient_id, t.requested_duck_type_id, t.requested_qty)
    _grant_duck(db, t.proposer_id, t.requested_duck_type_id, t.requested_qty)
    t.status = "accepted"
    t.decided_at = datetime.utcnow()
    db.commit()
    done = _check_milestones(db, t.proposer_id) + _check_milestones(db, t.recipient_id)
    return {"message": "Trade completed!", "trade": _trade_dict(db, t), "milestones_completed": done}


@app.post("/trades/{trade_id}/decline")
def decline_trade(trade_id: int, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    t = _get_open_trade(db, trade_id)
    if t.recipient_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the recipient can decline")
    t.status = "declined"
    t.decided_at = datetime.utcnow()
    db.commit()
    return {"message": "Trade declined"}


@app.post("/trades/{trade_id}/cancel")
def cancel_trade(trade_id: int, db: Session = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    t = _get_open_trade(db, trade_id)
    if t.proposer_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the proposer can cancel")
    t.status = "cancelled"
    t.decided_at = datetime.utcnow()
    db.commit()
    return {"message": "Trade cancelled"}


# --- Marketplace ---
REPORT_REASONS = ["Scam", "Inappropriate", "Spam", "Other"]
REPORT_HIDE_THRESHOLD = 3

LISTING_CONDITIONS = ["New", "Like-new", "Used", "For parts"]

MAX_LISTING_PHOTOS = 5


def _photo_urls(l: MarketListing) -> list:
    urls = list(l.photo_urls or [])
    if not urls and l.photo_url:
        urls = [l.photo_url]
    return urls


def _read_validated_photo(photo: UploadFile) -> bytes:
    if not photo.content_type or not photo.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Photo must be an image")
    data = photo.file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Photo must be 10MB or less")
    return data


def _save_listing_photo(listing_id: int, photo: UploadFile, data: bytes) -> str:
    os.makedirs(os.path.join(UPLOAD_DIR, "marketplace"), exist_ok=True)
    ext = re.sub(r"[^a-z0-9]", "", ((photo.filename or "jpg").split(".")[-1].lower()[:5])) or "jpg"
    filename = f"listing_{listing_id}_{uuid4().hex}.{ext}"
    with open(os.path.join(UPLOAD_DIR, "marketplace", filename), "wb+") as f:
        f.write(data)
    return f"/uploads/marketplace/{filename}"

def _listing_dict(db: Session, l: MarketListing) -> dict:
    seller = db.query(User).filter(User.id == l.user_id).first()
    settings = (seller.settings or {}) if seller else {}
    return {
        "id": l.id, "user_id": l.user_id,
        "seller_name": _owner_name(db, l.user_id),
        "seller_verified": _seller_verified(db, l.user_id),
        "photo_url": l.photo_url, "photo_urls": _photo_urls(l),
        "title": l.title, "price": l.price,
        "description": l.description, "contact_info": l.contact_info,
        "category": l.category, "is_sold": l.is_sold,
        "is_obo": l.is_obo,
        "accepts_trades": l.accepts_trades,
        "condition": l.condition,
        "created_at": l.created_at.isoformat() if l.created_at else None,
        "seller_has_rig": bool(settings.get("vehicleTitle")),
        "seller_rig_private": settings.get("private") is True,
    }


SELLER_VERIFIED_MIN_AGE_DAYS = 90


def _seller_verified(db: Session, user_id: int) -> bool:
    seller = db.query(User).filter(User.id == user_id).first()
    if not seller or seller.is_banned:
        return False
    if not seller.created_at:
        return False
    if seller.created_at > datetime.utcnow() - timedelta(days=SELLER_VERIFIED_MIN_AGE_DAYS):
        return False
    sold = (db.query(MarketListing)
            .filter(MarketListing.user_id == user_id,
                    MarketListing.is_sold == True)
            .count())
    return sold >= 1


LISTING_EXPIRY_DAYS = 30


def _listing_expired(l: MarketListing) -> bool:
    if not l.created_at:
        return False
    return l.created_at < datetime.utcnow() - timedelta(days=LISTING_EXPIRY_DAYS)


@app.post("/marketplace")
def create_listing(photo: UploadFile = File(None), photos: List[UploadFile] = File(None),
                   title: str = Form(...), price: float = Form(0.0),
                   description: str = Form(...), contact_info: str = Form(...),
                   category: str = Form("Other"), condition: str = Form(None),
                   is_obo: bool = Form(False), accepts_trades: bool = Form(False),
                   db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    title = (title or "").strip()
    description = (description or "").strip()
    contact_info = (contact_info or "").strip()
    if not title or not description or not contact_info:
        raise HTTPException(status_code=400, detail="Title, description, and contact info are required")
    if len(title) > 120:
        raise HTTPException(status_code=400, detail="Title too long (120 chars max)")
    if len(description) > 1000:
        raise HTTPException(status_code=400, detail="Description too long (1000 chars max)")
    if len(contact_info) > 120:
        raise HTTPException(status_code=400, detail="Contact info too long (120 chars max)")
    _require_clean(title, description, contact_info)
    if price < 0:
        raise HTTPException(status_code=400, detail="Price cannot be negative")
    if not condition:
        raise HTTPException(status_code=400, detail="Item condition is required")
    if condition not in LISTING_CONDITIONS:
        raise HTTPException(status_code=400, detail="Invalid condition")
    # "photo" is the legacy single-photo field; "photos" carries up to 5.
    uploads = ([photo] if photo is not None else []) + (photos or [])
    if not uploads:
        raise HTTPException(status_code=400, detail="Photo required")
    if len(uploads) > MAX_LISTING_PHOTOS:
        raise HTTPException(status_code=400, detail="Maximum 5 photos per listing")
    # Validate every photo before anything is written or saved.
    photo_datas = [_read_validated_photo(p) for p in uploads]
    listing = MarketListing(
        user_id=current_user.id, photo_url="", title=title, price=price,
        description=description, contact_info=contact_info,
        category=(category or "Other").strip() or "Other",
        condition=condition, is_obo=is_obo, accepts_trades=accepts_trades)
    db.add(listing)
    db.commit()
    db.refresh(listing)
    urls = [_save_listing_photo(listing.id, p, d) for p, d in zip(uploads, photo_datas)]
    listing.photo_url = urls[0]
    listing.photo_urls = urls
    db.commit()
    db.refresh(listing)
    for s in db.query(SavedSearch).filter(SavedSearch.user_id != current_user.id).all():
        if _search_matches(s, listing):
            _notify_user(db, s.user_id, "saved_search_match",
                         "New listing matches your saved search",
                         listing.title,
                         data={"listing_id": listing.id, "saved_search_id": s.id})
    db.commit()
    return _listing_dict(db, listing)


@app.get("/marketplace")
def list_marketplace(q: str = None, category: str = None, condition: str = None, include_sold: bool = False,
                     include_expired: bool = False,
                     seller_id: int = None,
                     lat: float = None, lng: float = None,
                     radius_miles: float = None,
                     limit: int = 50, offset: int = 0,
                     db: Session = Depends(get_db),
                     current_user: User = Depends(get_current_user)):
    query = db.query(MarketListing)
    report_counts = (db.query(ListingReport.listing_id, func.count(ListingReport.id))
                     .group_by(ListingReport.listing_id).all())
    hidden_ids = [lid for lid, n in report_counts if n >= REPORT_HIDE_THRESHOLD]
    if hidden_ids:
        query = query.filter(~MarketListing.id.in_(hidden_ids))
    if not include_sold:
        query = query.filter(MarketListing.is_sold == False)  # noqa: E712
    if not include_expired:
        cutoff = datetime.utcnow() - timedelta(days=LISTING_EXPIRY_DAYS)
        query = query.filter(MarketListing.created_at >= cutoff)
    if seller_id:
        query = query.filter(MarketListing.user_id == seller_id)
    if category and category.lower() != "all":
        query = query.filter(MarketListing.category == category)
    if condition:
        query = query.filter(MarketListing.condition == condition)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(or_(MarketListing.title.ilike(like),
                                 MarketListing.description.ilike(like)))
    if radius_miles is not None and lat is not None and lng is not None:
        all_rows = query.order_by(MarketListing.created_at.desc()).all()
        kept = []
        for l in all_rows:
            seller = db.query(User).filter(User.id == l.user_id).first()
            if not seller or seller.latitude is None or seller.longitude is None:
                continue
            if (seller.settings or {}).get("discoverable") is False:
                continue
            if haversine(lat, lng, seller.latitude, seller.longitude) / 1609.34 <= radius_miles:
                kept.append(l)
        total = len(kept)
        rows = kept[max(offset, 0):max(offset, 0) + min(limit, 100)]
        return {"total": total, "listings": [_listing_dict(db, l) for l in rows]}
    total = query.count()
    rows = (query.order_by(MarketListing.created_at.desc())
            .limit(min(limit, 100)).offset(max(offset, 0)).all())
    listings = []
    for l in rows:
        d = _listing_dict(db, l)
        seller = db.query(User).filter(User.id == l.user_id).first()
        hidden = (not seller or seller.latitude is None
                or seller.longitude is None
                or (seller.settings or {}).get("discoverable") is False)
        d["location_hidden"] = hidden
        d["distance_miles"] = None
        if not hidden and lat is not None and lng is not None:
            d["distance_miles"] = round(
                haversine(lat, lng, seller.latitude, seller.longitude) / 1609.34, 1)
        listings.append(d)
    return {"total": total, "listings": listings}


class SavedSearchCreate(BaseModel):
    query: str = ""
    category: str = "All"


def _saved_search_dict(s: SavedSearch) -> dict:
    return {"id": s.id, "user_id": s.user_id, "query": s.query,
            "category": s.category,
            "created_at": s.created_at.isoformat() if s.created_at else None}


def _search_matches(s: SavedSearch, listing: MarketListing) -> bool:
    if s.category and s.category != "All" and (listing.category or "Other") != s.category:
        return False
    q = (s.query or "").strip().lower()
    if not q:
        return True
    haystack = f"{listing.title} {listing.description or ''}".lower()
    return all(word in haystack for word in q.split())


@app.get("/marketplace/saved-searches")
def list_saved_searches(db: Session = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    rows = (db.query(SavedSearch).filter(SavedSearch.user_id == current_user.id)
            .order_by(SavedSearch.id.desc()).all())
    return {"saved_searches": [_saved_search_dict(s) for s in rows]}


@app.post("/marketplace/saved-searches")
def create_saved_search(payload: SavedSearchCreate, db: Session = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    q = (payload.query or "").strip()
    category = (payload.category or "All").strip() or "All"
    if not q and category == "All":
        raise HTTPException(status_code=400, detail="Enter a search term or pick a category")
    existing = (db.query(SavedSearch)
                .filter(SavedSearch.user_id == current_user.id,
                        SavedSearch.query == q, SavedSearch.category == category)
                .first())
    if existing:
        return _saved_search_dict(existing)
    s = SavedSearch(user_id=current_user.id, query=q, category=category)
    db.add(s)
    db.commit()
    db.refresh(s)
    return _saved_search_dict(s)


@app.delete("/marketplace/saved-searches/{search_id}")
def delete_saved_search(search_id: int, db: Session = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    s = db.query(SavedSearch).filter(SavedSearch.id == search_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Saved search not found")
    if s.user_id != current_user.id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Not your saved search")
    db.delete(s)
    db.commit()
    return {"deleted": True}

@app.get("/marketplace/favorites")
def list_favorites(db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    favs = (db.query(Favorite).filter(Favorite.user_id == current_user.id)
            .order_by(Favorite.id.desc()).all())
    out = []
    for f in favs:
        l = db.query(MarketListing).filter(MarketListing.id == f.listing_id).first()
        if l:
            out.append(_listing_dict(db, l))
    return {"listings": out}


@app.post("/marketplace/{listing_id}/favorite")
def favorite_listing(listing_id: int, db: Session = Depends(get_db),
                     current_user: User = Depends(get_current_user)):
    l = db.query(MarketListing).filter(MarketListing.id == listing_id).first()
    if not l:
        raise HTTPException(status_code=404, detail="Listing not found")
    existing = (db.query(Favorite)
                .filter(Favorite.user_id == current_user.id,
                        Favorite.listing_id == listing_id).first())
    if existing:
        return {"favorited": True}
    db.add(Favorite(user_id=current_user.id, listing_id=listing_id,
                    price_snapshot=l.price))
    db.commit()
    return {"favorited": True}


@app.delete("/marketplace/{listing_id}/favorite")
def unfavorite_listing(listing_id: int, db: Session = Depends(get_db),
                       current_user: User = Depends(get_current_user)):
    f = (db.query(Favorite)
         .filter(Favorite.user_id == current_user.id,
                 Favorite.listing_id == listing_id).first())
    if not f:
        raise HTTPException(status_code=404, detail="Favorite not found")
    db.delete(f)
    db.commit()
    return {"favorited": False}

PRICE_HISTORY_DAYS = 90
PRICE_HISTORY_MIN_SAMPLE = 5


@app.get("/marketplace/price-history")
def price_history(category: str, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    cutoff = datetime.utcnow() - timedelta(days=PRICE_HISTORY_DAYS)
    prices = [p for (p,) in (db.query(MarketListing.price)
                             .filter(MarketListing.category == category,
                                     MarketListing.is_sold == True,
                                     MarketListing.created_at >= cutoff)
                             .all())]
    count = len(prices)
    if count < PRICE_HISTORY_MIN_SAMPLE:
        return {"category": category, "count": count, "enough_data": False,
                "median": None, "min": None, "max": None}
    prices.sort()
    n = len(prices)
    mid = n // 2
    median = prices[mid] if n % 2 else (prices[mid - 1] + prices[mid]) / 2
    return {"category": category, "count": count, "enough_data": True,
            "median": round(median, 2), "min": prices[0], "max": prices[-1]}

@app.get("/marketplace/{listing_id}")
def get_listing(listing_id: int, db: Session = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    l = db.query(MarketListing).filter(MarketListing.id == listing_id).first()
    if not l:
        raise HTTPException(status_code=404, detail="Listing not found")
    return _listing_dict(db, l)


def _listing_or_403(db: Session, listing_id: int, current_user: User) -> MarketListing:
    l = db.query(MarketListing).filter(MarketListing.id == listing_id).first()
    if not l:
        raise HTTPException(status_code=404, detail="Listing not found")
    if l.user_id != current_user.id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Not your listing")
    return l


@app.delete("/marketplace/{listing_id}")
def delete_listing(listing_id: int, db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    l = _listing_or_403(db, listing_id, current_user)
    for url in _photo_urls(l):
        try:
            os.remove(os.path.join(UPLOAD_DIR, "marketplace", os.path.basename(url)))
        except OSError:
            pass
    db.delete(l)
    db.commit()
    return {"deleted": True}


@app.post("/marketplace/{listing_id}/sold")
def mark_listing_sold(listing_id: int, sold: bool = True,
                      db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    l = _listing_or_403(db, listing_id, current_user)
    l.is_sold = sold
    db.commit()
    return _listing_dict(db, l)

class PriceUpdate(BaseModel):
    price: float


def _fmt_price(v: float) -> str:
    return f"${v:g}"


@app.post("/marketplace/{listing_id}/price")
def update_listing_price(listing_id: int, payload: PriceUpdate,
                         db: Session = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    l = _listing_or_403(db, listing_id, current_user)
    if l.is_sold:
        raise HTTPException(status_code=400, detail="Sold listings can't be repriced")
    if payload.price < 0:
        raise HTTPException(status_code=400, detail="Price cannot be negative")
    new_price = payload.price
    old_price = l.price
    if new_price != old_price:
        l.price = new_price
        favs = db.query(Favorite).filter(Favorite.listing_id == l.id).all()
        for f in favs:
            baseline = f.price_snapshot if f.price_snapshot is not None else old_price
            if new_price < baseline and f.user_id != current_user.id:
                _notify_user(db, f.user_id, "price_drop",
                             "Price drop on a watched listing",
                             f"Price drop: {_fmt_price(baseline)} → {_fmt_price(new_price)}",
                             data={"listing_id": l.id})
            f.price_snapshot = new_price
        db.commit()
    return _listing_dict(db, l)


class ListingReportCreate(BaseModel):
    reason: str
    note: str | None = None


@app.post("/marketplace/{listing_id}/report")
def report_listing(listing_id: int, report: ListingReportCreate,
                   db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    l = db.query(MarketListing).filter(MarketListing.id == listing_id).first()
    if not l:
        raise HTTPException(status_code=404, detail="Listing not found")
    if l.user_id == current_user.id:
        raise HTTPException(status_code=400, detail="You can't report your own listing")
    if report.reason not in REPORT_REASONS:
        raise HTTPException(status_code=400, detail="Invalid report reason")
    existing = (db.query(ListingReport)
                .filter(ListingReport.listing_id == listing_id,
                        ListingReport.reporter_id == current_user.id).first())
    if existing:
        raise HTTPException(status_code=400, detail="You've already reported this listing")
    db.add(ListingReport(listing_id=listing_id, reporter_id=current_user.id,
                         reason=report.reason,
                         note=(report.note or "").strip() or None))
    db.commit()
    count = db.query(ListingReport).filter(ListingReport.listing_id == listing_id).count()
    return {"reported": True, "report_count": count,
            "hidden": count >= REPORT_HIDE_THRESHOLD}


@app.post("/marketplace/{listing_id}/repost")
def repost_listing(listing_id: int, db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    l = _listing_or_403(db, listing_id, current_user)
    if l.is_sold:
        raise HTTPException(status_code=400, detail="Sold listings can't be reposted")
    if not _listing_expired(l):
        raise HTTPException(status_code=400, detail="Listing has not expired yet")
    l.created_at = datetime.utcnow()
    db.commit()
    db.refresh(l)
    return _listing_dict(db, l)


@app.put("/marketplace/{listing_id}")
def update_listing(listing_id: int, photo: UploadFile = File(None),
                   photos: List[UploadFile] = File(None),
                   title: str = Form(...), price: float = Form(0.0),
                   description: str = Form(...), contact_info: str = Form(...),
                   category: str = Form("Other"), db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    l = _listing_or_403(db, listing_id, current_user)
    if l.is_sold:
        raise HTTPException(status_code=400, detail="Sold listings can't be edited")
    title = (title or "").strip()
    description = (description or "").strip()
    contact_info = (contact_info or "").strip()
    if not title or not description or not contact_info:
        raise HTTPException(status_code=400, detail="Title, description, and contact info are required")
    if len(title) > 120:
        raise HTTPException(status_code=400, detail="Title too long (120 chars max)")
    if len(description) > 1000:
        raise HTTPException(status_code=400, detail="Description too long (1000 chars max)")
    if len(contact_info) > 120:
        raise HTTPException(status_code=400, detail="Contact info too long (120 chars max)")
    _require_clean(title, description, contact_info)
    if price < 0:
        raise HTTPException(status_code=400, detail="Price cannot be negative")

    # Photos are optional on edit: none sent -> keep the existing ones.
    # Any sent are appended, up to the 5-photo cap.
    uploads = ([photo] if photo is not None else []) + (photos or [])
    existing_urls = _photo_urls(l)
    if len(existing_urls) + len(uploads) > MAX_LISTING_PHOTOS:
        raise HTTPException(status_code=400, detail="Maximum 5 photos per listing")
    photo_datas = [_read_validated_photo(p) for p in uploads]

    l.title = title
    l.price = price
    l.description = description
    l.contact_info = contact_info
    l.category = (category or "Other").strip() or "Other"

    if uploads:
        new_urls = [_save_listing_photo(l.id, p, d) for p, d in zip(uploads, photo_datas)]
        l.photo_urls = existing_urls + new_urls
        l.photo_url = l.photo_urls[0]

    db.commit()
    db.refresh(l)

    return _listing_dict(db, l)

# --- Admin web panel ---
# Single-page admin UI served at /admin. Sign in with an admin account;
# it talks to the /admin/* JSON endpoints below using your JWT.
ADMIN_HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "admin.html")


@app.get("/admin", response_class=HTMLResponse)
def admin_panel():
    with open(ADMIN_HTML_PATH, encoding="utf-8") as f:
        return f.read()


# --- Admin API ---
# Read-only browse + delete over every table, restricted to admin users.
ADMIN_TABLES = {
    "users": User,
    "duck_types": DuckType,
    "user_ducks": UserDuck,
    "duck_gives": DuckGive,
    "duck_drops": DuckDrop,
    "drop_claims": DropClaim,
    "trades": Trade,
    "user_milestones": UserMilestone,
    "milestones": Milestone,
    "notifications": Notification,
    "photo_reactions": PhotoReaction,
    "market_listings": MarketListing,
    "meetups": Meetup,
    "meetup_rsvps": MeetupRsvp,
    "sos_requests": SosRequest,
    "sos_responses": SosResponse,
    "admin_audit_log": AdminAuditLog,
}

# Columns never exposed through the admin API.
ADMIN_HIDDEN_COLUMNS = {
    "users": {"hashed_password"},
}

MESSAGE_COLUMNS = ["id", "user_id", "message", "timestamp", "reactions", "channel", "latitude", "longitude"]
MESSAGE_TABLE_DDL = """CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    message TEXT,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    reactions TEXT DEFAULT '{}',
    channel TEXT DEFAULT 'global',
    latitude REAL,
    longitude REAL
)"""


def _admin_table_or_404(name: str) -> str:
    if name != "messages" and name not in ADMIN_TABLES:
        raise HTTPException(status_code=404, detail="Unknown table")
    return name


def _row_to_dict(row, hidden: set) -> dict:
    out = {}
    for col in row.__table__.columns:
        if col.name in hidden:
            continue
        v = getattr(row, col.name)
        if isinstance(v, datetime):
            v = v.isoformat()
        out[col.name] = v
    return out


def _editable_columns(name: str) -> list:
    """Column metadata for the admin edit form: name, type, nullable. Skips id + hidden."""
    from sqlalchemy import Boolean, Integer, Float, DateTime, JSON
    hidden = ADMIN_HIDDEN_COLUMNS.get(name, set()) | {"id"}
    if name == "messages":
        types = {"user_id": "integer", "message": "string", "timestamp": "datetime",
                 "reactions": "string", "channel": "string",
                 "latitude": "float", "longitude": "float"}
        return [{"name": c, "type": types.get(c, "string"), "nullable": True}
                for c in MESSAGE_COLUMNS if c not in hidden]
    model = ADMIN_TABLES[name]
    cols = []
    for col in model.__table__.columns:
        if col.name in hidden:
            continue
        t = col.type
        if isinstance(t, Boolean):
            ctype = "boolean"
        elif isinstance(t, Integer):
            ctype = "integer"
        elif isinstance(t, Float):
            ctype = "float"
        elif isinstance(t, DateTime):
            ctype = "datetime"
        elif isinstance(t, JSON):
            ctype = "json"
        else:
            ctype = "string"
        cols.append({"name": col.name, "type": ctype, "nullable": col.nullable})
    return cols


def _coerce_value(ctype: str, value):
    """Coerce a JSON value to a column type. Raises ValueError on bad input."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    if ctype == "boolean":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if ctype == "integer":
        return int(value)
    if ctype == "float":
        return float(value)
    if ctype == "datetime":
        if isinstance(value, str):
            return datetime.fromisoformat(value.strip())
        return value
    if ctype == "json":
        if isinstance(value, str):
            return json.loads(value) if value.strip() else None
        return value
    return str(value)


@app.get("/admin/overview")
def admin_overview(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Row counts for every table."""
    tables = [{"table": name, "count": db.query(model).count()} for name, model in ADMIN_TABLES.items()]
    conn = get_raw_db()
    try:
        conn.execute(MESSAGE_TABLE_DDL)
        count = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
    finally:
        conn.close()
    tables.append({"table": "messages", "count": count})
    return {"tables": tables}


@app.get("/admin/tables/{name}")
def admin_table_rows(name: str, limit: int = 50, offset: int = 0,
                     db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Paginated rows for one table, newest first."""
    _admin_table_or_404(name)
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    if name == "messages":
        conn = get_raw_db()
        try:
            rows = conn.execute(
                "SELECT * FROM messages ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
            return {"columns": MESSAGE_COLUMNS, "rows": [dict(r) for r in rows]}
        finally:
            conn.close()
    model = ADMIN_TABLES[name]
    hidden = ADMIN_HIDDEN_COLUMNS.get(name, set())
    q = db.query(model).order_by(model.id.desc())
    total = q.count()
    rows = q.offset(offset).limit(limit).all()
    columns = [c.name for c in model.__table__.columns if c.name not in hidden]
    return {"columns": columns, "total": total, "rows": [_row_to_dict(r, hidden) for r in rows]}


@app.get("/admin/tables/{name}/{row_id}")
def admin_row_detail(name: str, row_id: int,
                     db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Full detail for a single row."""
    _admin_table_or_404(name)
    if name == "messages":
        conn = get_raw_db()
        try:
            r = conn.execute("SELECT * FROM messages WHERE id = ?", (row_id,)).fetchone()
            if not r:
                raise HTTPException(status_code=404, detail="Row not found")
            return {"row": dict(r), "editable": _editable_columns(name)}
        finally:
            conn.close()
    model = ADMIN_TABLES[name]
    hidden = ADMIN_HIDDEN_COLUMNS.get(name, set())
    row = db.query(model).filter(model.id == row_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Row not found")
    return {"row": _row_to_dict(row, hidden), "editable": _editable_columns(name)}


@app.put("/admin/tables/{name}/{row_id}")
def admin_update_row(name: str, row_id: int, payload: dict,
                     db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Update a single row. Only real, non-hidden columns; id is immutable."""
    _admin_table_or_404(name)
    if name == "users" and row_id == admin.id and "is_admin" in payload and not payload["is_admin"]:
        raise HTTPException(status_code=403, detail="You cannot remove your own admin access")
    editable = {c["name"]: c["type"] for c in _editable_columns(name)}
    updates = {}
    for key, value in (payload or {}).items():
        if key not in editable:
            continue
        try:
            updates[key] = _coerce_value(editable[key], value)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail=f"Bad value for '{key}'")
    if not updates:
        raise HTTPException(status_code=400, detail="Nothing to update")
    if name == "duck_types" and updates.get("image_url"):
        taken = db.query(DuckType).filter(
            DuckType.image_url == updates["image_url"], DuckType.id != row_id).first()
        if taken:
            raise HTTPException(status_code=400,
                                detail=f"That sprite is already used by '{taken.name}'")
    if name == "messages":
        conn = get_raw_db()
        try:
            r = conn.execute("SELECT id FROM messages WHERE id = ?", (row_id,)).fetchone()
            if not r:
                raise HTTPException(status_code=404, detail="Row not found")
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE messages SET {sets} WHERE id = ?", (*updates.values(), row_id))
            conn.commit()
            _log_admin(db, admin, "edit_row", "messages", row_id, f"fields: {', '.join(updates)}")
            return {"row": dict(conn.execute("SELECT * FROM messages WHERE id = ?", (row_id,)).fetchone())}
        finally:
            conn.close()
    model = ADMIN_TABLES[name]
    row = db.query(model).filter(model.id == row_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Row not found")
    for key, value in updates.items():
        setattr(row, key, value)
    db.commit()
    db.refresh(row)
    _log_admin(db, admin, "edit_row", name, row_id, f"fields: {', '.join(updates)}")
    hidden = ADMIN_HIDDEN_COLUMNS.get(name, set())
    return {"row": _row_to_dict(row, hidden)}


@app.delete("/admin/tables/{name}/{row_id}")
def admin_delete_row(name: str, row_id: int,
                     db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Delete a single row. The duck catalog and your own admin account are protected."""
    _admin_table_or_404(name)
    if name == "duck_types":
        # Guarded delete: a duck with no references can go; one that's owned,
        # dropped, traded, or in the give history is blocked with the reason.
        row = db.query(model).filter(model.id == row_id).first() if (model := ADMIN_TABLES.get(name)) else None
        if not row:
            raise HTTPException(status_code=404, detail="Row not found")
        blockers = []
        if db.query(UserDuck).filter(UserDuck.duck_type_id == row_id, UserDuck.count > 0).count():
            blockers.append("owned by users")
        if db.query(DuckDrop).filter(DuckDrop.duck_type_id == row_id).count():
            blockers.append("used by duck drops")
        if db.query(Trade).filter(
                or_(Trade.offered_duck_type_id == row_id,
                    Trade.requested_duck_type_id == row_id),
                Trade.status == "pending").count():
            blockers.append("in open trades")
        if db.query(DuckGive).filter(DuckGive.duck_type_id == row_id).count():
            blockers.append("in give history")
        if blockers:
            raise HTTPException(
                status_code=400,
                detail=f"Can't delete this duck: {', '.join(blockers)}. "
                       f"Remove those references first.")
        db.delete(row)
        db.commit()
        return {"deleted": True}
    if name == "users" and row_id == admin.id:
        raise HTTPException(status_code=403, detail="You cannot delete your own admin account")
    if name == "messages":
        conn = get_raw_db()
        try:
            cur = conn.execute("DELETE FROM messages WHERE id = ?", (row_id,))
            conn.commit()
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Row not found")
            return {"deleted": True}
        finally:
            conn.close()
    model = ADMIN_TABLES[name]
    row = db.query(model).filter(model.id == row_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Row not found")
    if name == "market_listings" and getattr(row, "photo_url", None):
        try:
            os.remove(os.path.join(UPLOAD_DIR, "marketplace", os.path.basename(row.photo_url)))
        except OSError:
            pass
    db.delete(row)
    db.commit()
    _log_admin(db, admin, "delete_row", name, row_id)
    return {"deleted": True}


# --- Duck AI (lore + drop clues) ---
@app.post("/admin/duck-types/{duck_type_id}/lore")
def admin_generate_lore(duck_type_id: int, force: bool = False,
                        db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """(Re)generate AI lore for one duck. Runs in the background; poll the duck to see it."""
    _duck_type_or_404(db, duck_type_id)
    duck_ai.generate_lore_for_duck(duck_type_id, force=force)
    _log_admin(db, admin, "generate_lore", "duck_type", duck_type_id)
    return {"started": True}


@app.post("/admin/duck-types/backfill-lore")
def admin_backfill_lore(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Generate AI lore for every duck missing it. Runs in the background."""
    ids = [r[0] for r in db.query(DuckType.id).filter(DuckType.lore.is_(None)).all()]
    for duck_id in ids:
        duck_ai.generate_lore_for_duck(duck_id)
    _log_admin(db, admin, "backfill_lore", None, None, f"{len(ids)} ducks")
    return {"started": True, "ducks": len(ids)}


@app.post("/admin/duck-drops/{drop_id}/clue")
def admin_generate_clue(drop_id: int, force: bool = False,
                        db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """(Re)generate the AI scavenger-hunt clue for one drop. Runs in the background."""
    drop = db.query(DuckDrop).filter(DuckDrop.id == drop_id).first()
    if not drop:
        raise HTTPException(status_code=404, detail="Drop not found")
    duck_ai.generate_clue_for_drop(drop_id, force=force)
    _log_admin(db, admin, "generate_clue", "duck_drop", drop_id)
    return {"started": True}


class DuckGrant(BaseModel):
    email: str
    duck_type_id: int
    qty: int = 1


class MilestoneCreate(BaseModel):
    name: str
    description: str = ""
    track: str = "Activity"
    target: int = 1
    counter: str = "ducks_given"
    reward_mode: str = "pool"  # "pool" | "duck"
    reward_pool: list = []
    reward_slug: str = ""
    prefer_unowned: bool = False


@app.get("/admin/milestones")
def admin_list_milestones(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """List admin-created milestones (built-ins are hardcoded, not listed here)."""
    out = []
    for r in db.query(Milestone).order_by(Milestone.id).all():
        d = _db_milestone_dict(r)
        d["id"] = r.id
        d["created_at"] = r.created_at.isoformat() if r.created_at else None
        out.append(d)
    return out


@app.post("/admin/milestones")
def admin_create_milestone(payload: MilestoneCreate, db: Session = Depends(get_db),
                           admin: User = Depends(require_admin)):
    """Create a custom milestone. Claim key is auto-derived as custom_<id>."""
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    if len(name) > 80:
        raise HTTPException(status_code=400, detail="Name too long (80 chars max)")
    description = (payload.description or "").strip()
    if len(description) > 200:
        raise HTTPException(status_code=400, detail="Description too long (200 chars max)")
    track = (payload.track or "Activity").strip() or "Activity"
    if len(track) > 40:
        raise HTTPException(status_code=400, detail="Track too long (40 chars max)")
    target = payload.target
    if not isinstance(target, int) or isinstance(target, bool) or target < 1:
        raise HTTPException(status_code=400, detail="Target must be a whole number of at least 1")
    counter = (payload.counter or "").strip()
    if counter not in MILESTONE_COUNTERS:
        raise HTTPException(status_code=400,
                            detail=f"Counter must be one of: {', '.join(MILESTONE_COUNTERS)}")
    reward_pool = None
    reward_slug = None
    if (payload.reward_mode or "pool").strip() == "duck":
        slug = (payload.reward_slug or "").strip()
        dt = db.query(DuckType).filter(DuckType.slug == slug).first()
        if not dt:
            raise HTTPException(status_code=400, detail="Reward duck not found")
        reward_slug = dt.slug
    else:
        pool = [r for r in (payload.reward_pool or []) if r in DUCK_RARITIES]
        if not pool:
            raise HTTPException(status_code=400, detail="Pick at least one reward rarity")
        reward_pool = json.dumps(pool)
    row = Milestone(track=track, name=name, description=description, target=target,
                    counter=counter, reward_pool=reward_pool, reward_slug=reward_slug,
                    prefer_unowned=bool(payload.prefer_unowned))
    db.add(row)
    db.commit()
    db.refresh(row)
    d = _db_milestone_dict(row)
    d["id"] = row.id
    _log_admin(db, admin, "create_milestone", "milestone", row.id, row.name)
    return d


@app.delete("/admin/milestones/{milestone_id}")
def admin_delete_milestone(milestone_id: int, db: Session = Depends(get_db),
                           admin: User = Depends(require_admin)):
    """Delete a custom milestone. Users who already claimed it keep the reward."""
    row = db.query(Milestone).filter(Milestone.id == milestone_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Milestone not found")
    db.delete(row)
    db.commit()
    _log_admin(db, admin, "delete_milestone", "milestone", milestone_id, row.name)
    return {"deleted": True}


DUCK_RARITIES = ("common", "rare", "epic", "legendary")


@app.get("/admin/duck-sprites")
def admin_duck_sprites(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """List the bundled duck sprite library by theme, as URLs served from /uploads/ducks/.
    Includes which sprite each existing duck type uses."""
    base = os.path.join(UPLOAD_DIR, "ducks")
    themes = {}
    if os.path.isdir(base):
        for theme in sorted(os.listdir(base)):
            tdir = os.path.join(base, theme)
            if not os.path.isdir(tdir):
                continue
            files = sorted(f for f in os.listdir(tdir) if f.endswith(".png"))
            if files:
                themes[theme] = [f"/uploads/ducks/{theme}/{f}" for f in files]
    used = {dt.image_url: dt.name for dt in db.query(DuckType).filter(
        DuckType.image_url.isnot(None)).all()}
    return {"themes": themes, "used": used}


class DuckTypeCreate(BaseModel):
    name: str
    rarity: str = "common"
    emoji: str = "🐤"
    description: Optional[str] = None
    seasonal: Optional[str] = None
    image_url: Optional[str] = None


def _unique_duck_slug(db: Session, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_") or "duck"
    slug, i = base, 2
    while db.query(DuckType).filter(DuckType.slug == slug).first():
        slug = f"{base}_{i}"
        i += 1
    return slug


@app.post("/admin/duck-types")
def admin_create_duck_type(payload: DuckTypeCreate, db: Session = Depends(get_db),
                           admin: User = Depends(require_admin)):
    """Create a new duck type. Slug is auto-generated; lore generates in the background."""
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    if len(name) > 60:
        raise HTTPException(status_code=400, detail="Name too long (60 chars max)")
    rarity = (payload.rarity or "common").strip().lower()
    if rarity not in DUCK_RARITIES:
        raise HTTPException(status_code=400,
                            detail=f"Rarity must be one of: {', '.join(DUCK_RARITIES)}")
    image_url = (payload.image_url or "").strip() or None
    if image_url and not image_url.startswith("/uploads/ducks/"):
        raise HTTPException(status_code=400, detail="image_url must be a bundled duck sprite")
    if image_url:
        taken = db.query(DuckType).filter(DuckType.image_url == image_url).first()
        if taken:
            raise HTTPException(status_code=400,
                                detail=f"That sprite is already used by '{taken.name}'")
    dt = DuckType(
        slug=_unique_duck_slug(db, name),
        name=name,
        rarity=rarity,
        emoji=(payload.emoji or "🐤").strip() or "🐤",
        description=(payload.description or "").strip() or None,
        seasonal=(payload.seasonal or "").strip() or None,
        image_url=image_url,
    )
    db.add(dt)
    db.commit()
    db.refresh(dt)
    _log_admin(db, admin, "create_duck_type", "duck_type", dt.id, dt.name)
    duck_ai.generate_lore_for_duck(dt.id)
    return _duck_type_dict(dt)


@app.post("/admin/ducks/grant")
def admin_grant_duck(payload: DuckGrant, db: Session = Depends(get_db),
                     admin: User = Depends(require_admin)):
    """Give ducks to a user by email, or take them away with a negative qty.
    Unlocks the pond entry and adds spendable ducks. Removal clamps at zero."""
    user = db.query(User).filter(User.email == (payload.email or "").strip().lower()).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    dt = _duck_type_or_404(db, payload.duck_type_id)
    qty = payload.qty or 0
    if qty == 0 or abs(qty) > 100:
        raise HTTPException(status_code=400, detail="Qty must be between -100 and 100, excluding 0")
    removed = 0
    if qty > 0:
        _grant_duck(db, user.id, payload.duck_type_id, qty)
        # Same duck-received alert as any other gift; removals stay silent.
        _notify_user(db, user.id, "ducked",
                     "🦆 You've been ducked!",
                     f"An admin gifted you {dt.emoji or '🦆'} {dt.name}" + (f" ×{qty}" if qty > 1 else ""),
                     {"giver_id": admin.id, "duck_type_id": dt.id})
    else:
        removed = _remove_duck(db, user.id, payload.duck_type_id, -qty)
    db.commit()
    _log_admin(db, admin, "grant_ducks" if qty > 0 else "remove_ducks",
               "user", user.id, f"{user.email}: {dt.name} x{qty}")
    return {"granted": True, "email": user.email,
            "duck_type_id": payload.duck_type_id, "qty": qty, "removed": removed}


class BulkGrantCreate(BaseModel):
    duck_type_id: int
    qty: int = 1


@app.post("/admin/ducks/grant-all")
def admin_grant_all(payload: BulkGrantCreate, db: Session = Depends(get_db),
                    admin: User = Depends(require_admin)):
    """Grant a duck to every non-banned, non-bot user. For events and apologies."""
    dt = _duck_type_or_404(db, payload.duck_type_id)
    qty = payload.qty or 0
    if qty < 1 or qty > 100:
        raise HTTPException(status_code=400, detail="Qty must be between 1 and 100")
    users = db.query(User).filter(User.is_banned.is_(False),
                                  User.email != jtapbot.BOT_EMAIL).all()
    n = 0
    for u in users:
        _grant_duck(db, u.id, dt.id, qty)
        _notify_user(db, u.id, "ducked",
                     "🦆 You've been ducked!",
                     f"An admin gifted you {dt.emoji or '🦆'} {dt.name}" + (f" ×{qty}" if qty > 1 else ""),
                     {"giver_id": admin.id, "duck_type_id": dt.id})
        n += 1
    db.commit()
    _log_admin(db, admin, "grant_all_ducks", "duck_type", dt.id,
               f"{dt.name} x{qty} to {n} users")
    return {"granted": True, "users": n, "duck_type_id": dt.id, "qty": qty}


@app.get("/admin/duck-types/options")
def admin_duck_type_options(db: Session = Depends(get_db),
                            admin: User = Depends(require_admin)):
    """Full duck-type list for admin dropdowns (no pagination cap)."""
    rows = db.query(DuckType).order_by(DuckType.name).all()
    return [{"id": d.id, "name": d.name, "emoji": d.emoji,
             "rarity": d.rarity} for d in rows]


@app.get("/admin/stats")
def admin_stats(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """App health at a glance: users, ducks, drops, trades, marketplace, chat."""
    now = datetime.utcnow()
    week_ago = now - timedelta(days=7)
    conn = get_raw_db()
    try:
        conn.execute(MESSAGE_TABLE_DDL)
        msg_total = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
    finally:
        conn.close()
    return {
        "users": {
            "total": db.query(User).count(),
            "admins": db.query(User).filter(User.is_admin == True).count(),  # noqa: E712
            "banned": db.query(User).filter(User.is_banned == True).count(),  # noqa: E712
        },
        "ducks": {
            "types": db.query(DuckType).count(),
            "inventory": db.query(func.sum(UserDuck.count)).scalar() or 0,
            "pond_unlocks": db.query(UserDuck).count(),
        },
        "drops": {
            "total": db.query(DuckDrop).count(),
            "active": db.query(DuckDrop).filter(DuckDrop.expires_at > now).count(),
            "created_7d": db.query(DuckDrop).filter(DuckDrop.created_at >= week_ago).count(),
        },
        "trades": {
            "total": db.query(Trade).count(),
            "pending": db.query(Trade).filter(Trade.status == "pending").count(),
            "created_7d": db.query(Trade).filter(Trade.created_at >= week_ago).count(),
        },
        "marketplace": {
            "active": db.query(MarketListing).filter(MarketListing.is_sold == False).count(),  # noqa: E712
            "sold": db.query(MarketListing).filter(MarketListing.is_sold == True).count(),  # noqa: E712
            "created_7d": db.query(MarketListing).filter(MarketListing.created_at >= week_ago).count(),
        },
        "messages": {"total": msg_total},
    }


@app.get("/admin/marketplace/queue")
def admin_marketplace_queue(limit: int = 20, db: Session = Depends(get_db),
                            admin: User = Depends(require_admin)):
    """Newest marketplace listings with seller email, for quick moderation."""
    limit = max(1, min(limit, 50))
    out = []
    for l in db.query(MarketListing).order_by(MarketListing.id.desc()).all():
        d = _listing_dict(db, l)
        seller = db.query(User).filter(User.id == l.user_id).first()
        d["seller_email"] = seller.email if seller else None
        reports = (db.query(ListingReport)
                    .filter(ListingReport.listing_id == l.id)
                    .order_by(ListingReport.created_at.asc()).all())
        d["report_count"] = len(reports)
        d["reports"] = [{"reason": r.reason, "note": r.note,
                         "reporter_id": r.reporter_id,
                         "created_at": r.created_at.isoformat() if r.created_at else None}
                        for r in reports]
        out.append(d)
    out.sort(key=lambda d: d["report_count"], reverse=True)
    return {"listings": out[:limit]}


@app.get("/admin/users/lookup")
def admin_user_lookup(email: str, db: Session = Depends(get_db),
                      admin: User = Depends(require_admin)):
    """Find a user by email and see their ducks, listings, trades, and drops in one view."""
    user = db.query(User).filter(User.email == (email or "").strip().lower()).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    hidden = ADMIN_HIDDEN_COLUMNS.get("users", set())
    ducks = []
    for row in db.query(UserDuck).filter(UserDuck.user_id == user.id).all():
        dt = db.query(DuckType).filter(DuckType.id == row.duck_type_id).first()
        ducks.append({"duck": _duck_type_dict(dt) if dt else {"id": row.duck_type_id},
                      "count": row.count})
    listings = [_listing_dict(db, l) for l in
                db.query(MarketListing).filter(MarketListing.user_id == user.id)
                .order_by(MarketListing.id.desc()).limit(20).all()]
    trades = []
    for t in db.query(Trade).filter(
            or_(Trade.proposer_id == user.id, Trade.recipient_id == user.id)).order_by(
            Trade.id.desc()).limit(20).all():
        trades.append({"id": t.id, "status": t.status,
                       "proposer_id": t.proposer_id, "recipient_id": t.recipient_id})
    drops = db.query(DuckDrop).filter(DuckDrop.created_by == user.id).count()
    milestones = db.query(UserMilestone).filter(UserMilestone.user_id == user.id).count()
    given = db.query(DuckGive).filter(DuckGive.giver_id == user.id).count()
    received = db.query(DuckGive).filter(DuckGive.recipient_id == user.id).count()
    claims = db.query(DropClaim).filter(DropClaim.user_id == user.id).count()
    sos_count = db.query(SosRequest).filter(SosRequest.user_id == user.id).count()
    now = datetime.utcnow()
    hosted = []
    for m in db.query(Meetup).filter(Meetup.created_by == user.id,
                                     Meetup.end_time > now).order_by(Meetup.start_time.asc()).all():
        rsvps = db.query(MeetupRsvp).filter(MeetupRsvp.meetup_id == m.id).count()
        hosted.append({"id": m.id, "title": m.title,
                       "start": m.start_time.isoformat() if m.start_time else None,
                       "rsvps": rsvps})
    attending = []
    for r in db.query(MeetupRsvp).filter(MeetupRsvp.user_id == user.id).all():
        m = db.query(Meetup).filter(Meetup.id == r.meetup_id, Meetup.end_time > now).first()
        if m and m.created_by != user.id:
            attending.append({"id": m.id, "title": m.title})
    conn = get_raw_db()
    try:
        msg_count = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE user_id = ?", (user.id,)).fetchone()[0]
    except sqlite3.OperationalError:
        msg_count = 0
    finally:
        conn.close()
    return {
        "user": _row_to_dict(user, hidden),
        "ducks": ducks,
        "pond_unlocked": sum(1 for d in ducks),
        "listings": listings,
        "trades": trades,
        "drops_created": drops,
        "milestones": milestones,
        "ducks_given": given,
        "ducks_received": received,
        "drops_claimed": claims,
        "sos_requests": sos_count,
        "chat_messages": msg_count,
        "meetups_hosted": hosted,
        "meetups_attending": attending,
    }


def _log_admin(db: Session, admin: User, action: str, target_type: str = None,
               target_id=None, detail: str = None) -> None:
    """Record an admin-panel action. Best-effort: a logging failure never
    breaks the action itself."""
    try:
        db.add(AdminAuditLog(
            admin_id=admin.id, action=action, target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            detail=(detail or "")[:500] or None))
        db.commit()
    except Exception:
        db.rollback()


def _set_banned(db: Session, admin: User, user_id: int, banned: bool) -> dict:
    if user_id == admin.id:
        raise HTTPException(status_code=403, detail="You cannot ban your own account")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if banned and user.is_admin:
        raise HTTPException(status_code=403, detail="You cannot ban another admin")
    user.is_banned = banned
    db.commit()
    _log_admin(db, admin, "ban_user" if banned else "unban_user",
               "user", user.id, user.email)
    return {"banned": banned, "user_id": user.id, "email": user.email}


@app.post("/admin/users/{user_id}/ban")
def admin_ban_user(user_id: int, db: Session = Depends(get_db),
                   admin: User = Depends(require_admin)):
    """Ban a user. Their token stops working on every protected route."""
    return _set_banned(db, admin, user_id, True)


@app.post("/admin/users/{user_id}/unban")
def admin_unban_user(user_id: int, db: Session = Depends(get_db),
                     admin: User = Depends(require_admin)):
    """Lift a ban."""
    return _set_banned(db, admin, user_id, False)


class AdminDropCreate(BaseModel):
    duck_type_id: int
    latitude: float
    longitude: float
    radius_m: float = 200.0
    duration_hours: float = 2.0
    max_claims: int = 5
    label: Optional[str] = None


@app.post("/admin/drops")
def admin_create_drop(payload: AdminDropCreate, background_tasks: BackgroundTasks,
                      db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Create a duck drop from the admin panel. Minted (no inventory spend),
    not counted against the per-user active-drop cap."""
    _duck_type_or_404(db, payload.duck_type_id)
    if not (-90 <= payload.latitude <= 90) or not (-180 <= payload.longitude <= 180):
        raise HTTPException(status_code=400, detail="Invalid coordinates")
    now = datetime.utcnow()
    drop = DuckDrop(
        duck_type_id=payload.duck_type_id,
        latitude=payload.latitude, longitude=payload.longitude,
        radius_m=min(5000.0, max(50.0, payload.radius_m)),
        starts_at=now,
        expires_at=now + timedelta(hours=max(0.25, min(payload.duration_hours, 72))),
        max_claims=max(1, min(payload.max_claims, 500)),
        created_by=admin.id, label=(payload.label or "").strip() or None)
    db.add(drop)
    db.commit()
    db.refresh(drop)
    _log_admin(db, admin, "create_drop", "duck_drop", drop.id,
               f"duck_type {payload.duck_type_id}, {drop.max_claims} claims")
    background_tasks.add_task(duck_ai.generate_clue_for_drop, drop.id)
    return {"id": drop.id, "message": "Drop is live!"}


class AdminMeetupCreate(BaseModel):
    title: str
    description: Optional[str] = None
    latitude: float
    longitude: float
    start_time: datetime
    end_time: datetime


@app.post("/admin/meetups")
def admin_create_meetup(payload: AdminMeetupCreate,
                        db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)):
    """Create a meetup from the admin panel. Hosted by the admin (auto-RSVP'd),
    fires the 25-mile alerts, and doesn't count against the admin's 5-meetup cap."""
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Give the meetup a title")
    if len(title) > 80:
        raise HTTPException(status_code=400, detail="Title is too long (max 80 characters)")
    if payload.description and len(payload.description) > 500:
        raise HTTPException(status_code=400, detail="Description is too long (max 500 characters)")
    _require_clean(title, payload.description)
    if not (-90 <= payload.latitude <= 90) or not (-180 <= payload.longitude <= 180):
        raise HTTPException(status_code=400, detail="Invalid coordinates")
    now = datetime.utcnow()
    start_time = _as_naive_utc(payload.start_time)
    end_time = _as_naive_utc(payload.end_time)
    if end_time <= start_time:
        raise HTTPException(status_code=400, detail="End time must be after start time")
    if start_time < now - timedelta(minutes=5):
        raise HTTPException(status_code=400, detail="Start time must be in the future")
    if end_time - start_time > timedelta(hours=72):
        raise HTTPException(status_code=400, detail="Meetups can't run longer than 72 hours")
    m = Meetup(
        title=title,
        description=(payload.description or "").strip()[:500] or None,
        latitude=payload.latitude, longitude=payload.longitude,
        start_time=start_time, end_time=end_time,
        created_by=admin.id)
    db.add(m)
    db.commit()
    db.refresh(m)
    db.add(MeetupRsvp(meetup_id=m.id, user_id=admin.id))
    db.commit()
    _fan_out_meetup_alerts(db, m, title, _owner_name(db, admin.id))
    _log_admin(db, admin, "create_meetup", "meetup", m.id, title)
    return {"id": m.id, "message": "Meetup is live!"}


class BroadcastCreate(BaseModel):
    message: str
    push: bool = False


@app.post("/admin/broadcast")
def admin_broadcast(payload: BroadcastCreate, db: Session = Depends(get_db),
                    admin: User = Depends(require_admin)):
    """Post a message to global chat as the admin.

    When push=True, every non-banned user also gets an announcement
    notification (in-app + push), e.g. for server maintenance notices.
    """
    text = (payload.message or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message is required")
    if len(text) > 500:
        raise HTTPException(status_code=400, detail="Message too long (500 chars max)")
    conn = get_raw_db()
    try:
        conn.execute(MESSAGE_TABLE_DDL)
        cur = conn.execute(
            "INSERT INTO messages (user_id, message, timestamp, reactions, channel) "
            "VALUES (?, ?, ?, ?, ?)",
            (admin.id, text, datetime.utcnow(), "{}", "global"))
        conn.commit()
        msg_id = cur.lastrowid
    finally:
        conn.close()
    pushed = 0
    if payload.push:
        for u in db.query(User).filter(
                User.is_banned.is_(False),
                User.email != jtapbot.BOT_EMAIL).all():
            _notify_user(db, u.id, "announcement", "\U0001f4e2 Jtap announcement",
                         text, {"tab": "chat"})
            pushed += 1
        db.commit()
    _log_admin(db, admin, "broadcast", None, None,
               f"{text[:200]}{' (push)' if payload.push else ''}")
    return {"id": msg_id, "message": text, "pushed": pushed}


@app.get("/admin/audit-log")
def admin_audit_log(limit: int = 100, offset: int = 0,
                    db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Newest-first admin action trail."""
    limit = max(1, min(limit, 200))
    rows = (db.query(AdminAuditLog).order_by(AdminAuditLog.id.desc())
            .limit(limit).offset(max(offset, 0)).all())
    admin_ids = {r.admin_id for r in rows}
    emails = {u.id: u.email for u in db.query(User).filter(User.id.in_(admin_ids)).all()} if admin_ids else {}
    return [{"id": r.id,
             "admin_email": emails.get(r.admin_id, f"id {r.admin_id}"),
             "action": r.action, "target_type": r.target_type,
             "target_id": r.target_id, "detail": r.detail,
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in rows]


@app.get("/admin/drops/active")
def admin_active_drops(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    now = datetime.utcnow()
    drops = (db.query(DuckDrop).filter(DuckDrop.expires_at > now,
                                       DuckDrop.claims_count < DuckDrop.max_claims)
             .order_by(DuckDrop.expires_at.asc()).all())
    creator_ids = {d.created_by for d in drops if d.created_by}
    emails = {u.id: u.email for u in db.query(User).filter(User.id.in_(creator_ids)).all()} if creator_ids else {}
    duck_ids = {d.duck_type_id for d in drops}
    names = {d.id: d.name for d in db.query(DuckType).filter(DuckType.id.in_(duck_ids)).all()} if duck_ids else {}
    return [{"id": d.id, "label": d.label, "duck": names.get(d.duck_type_id, f"#{d.duck_type_id}"),
             "claims": f"{d.claims_count}/{d.max_claims}",
             "expires_at": d.expires_at.isoformat() if d.expires_at else None,
             "creator": emails.get(d.created_by, f"id {d.created_by}")} for d in drops]


@app.post("/admin/duck-drops/{drop_id}/cancel")
def admin_cancel_drop(drop_id: int, db: Session = Depends(get_db),
                      admin: User = Depends(require_admin)):
    """Expire a drop now and refund unclaimed ducks to the creator."""
    d = db.query(DuckDrop).filter(DuckDrop.id == drop_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Drop not found")
    now = datetime.utcnow()
    if d.expires_at <= now or d.claims_count >= d.max_claims:
        raise HTTPException(status_code=400, detail="Drop is already over")
    unclaimed = d.max_claims - d.claims_count
    if d.created_by and unclaimed > 0:
        _grant_duck(db, d.created_by, d.duck_type_id, unclaimed)
    d.expires_at = now
    db.commit()
    _log_admin(db, admin, "cancel_drop", "duck_drop", d.id,
               f"refunded {unclaimed} unclaimed" if d.created_by else "no creator")
    return {"cancelled": True, "refunded": unclaimed if d.created_by else 0}


@app.get("/admin/meetups/upcoming")
def admin_upcoming_meetups(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    now = datetime.utcnow()
    rows = (db.query(Meetup).filter(Meetup.end_time > now)
            .order_by(Meetup.start_time.asc()).all())
    host_ids = {m.created_by for m in rows if m.created_by}
    emails = {u.id: u.email for u in db.query(User).filter(User.id.in_(host_ids)).all()} if host_ids else {}
    out = []
    for m in rows:
        rsvps = db.query(MeetupRsvp).filter(MeetupRsvp.meetup_id == m.id).count()
        out.append({"id": m.id, "title": m.title,
                    "start": m.start_time.isoformat() if m.start_time else None,
                    "rsvps": rsvps,
                    "host": emails.get(m.created_by, f"id {m.created_by}")})
    return out


@app.get("/admin/trades/pending")
def admin_pending_trades(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    rows = (db.query(Trade).filter(Trade.status == "pending")
            .order_by(Trade.created_at.desc()).all())
    if not rows:
        return []
    user_ids = {t.proposer_id for t in rows} | {t.recipient_id for t in rows}
    emails = {u.id: u.email for u in db.query(User).filter(User.id.in_(user_ids)).all()}
    duck_ids = {t.offered_duck_type_id for t in rows} | {t.requested_duck_type_id for t in rows}
    names = {d.id: d.name for d in db.query(DuckType).filter(DuckType.id.in_(duck_ids)).all()}
    return [{"id": t.id,
             "proposer": emails.get(t.proposer_id, f"id {t.proposer_id}"),
             "recipient": emails.get(t.recipient_id, f"id {t.recipient_id}"),
             "offer": f"{names.get(t.offered_duck_type_id, '?')} x{t.offered_qty}",
             "request": f"{names.get(t.requested_duck_type_id, '?')} x{t.requested_qty}",
             "created_at": t.created_at.isoformat() if t.created_at else None}
            for t in rows]


@app.post("/admin/trades/{trade_id}/cancel")
def admin_cancel_trade(trade_id: int, db: Session = Depends(get_db),
                       admin: User = Depends(require_admin)):
    t = db.query(Trade).filter(Trade.id == trade_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Trade not found")
    if t.status != "pending":
        raise HTTPException(status_code=400, detail=f"Trade is {t.status}")
    t.status = "cancelled"
    t.decided_at = datetime.utcnow()
    db.commit()
    _log_admin(db, admin, "cancel_trade", "trade", t.id)
    return {"cancelled": True}


@app.get("/admin/sos/active")
def admin_active_sos(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """Live list of active SOS requests for the admin monitor."""
    _expire_sos_requests(db)
    now = datetime.utcnow()
    rows = (db.query(SosRequest).filter(SosRequest.status == "active")
            .order_by(SosRequest.created_at.asc()).all())
    user_ids = {s.user_id for s in rows}
    users = {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()} if user_ids else {}
    out = []
    for s in rows:
        u = users.get(s.user_id)
        responders = db.query(SosResponse).filter(SosResponse.request_id == s.id).count()
        age_min = int((now - s.created_at).total_seconds() // 60) if s.created_at else 0
        out.append({"id": s.id, "issue_type": s.issue_type, "details": s.details,
                    "user_email": u.email if u else f"id {s.user_id}",
                    "user_name": _owner_name(db, s.user_id),
                    "latitude": s.latitude, "longitude": s.longitude,
                    "age_min": age_min, "responders": responders,
                    "expires_at": s.expires_at.isoformat() if s.expires_at else None})
    return out


def _admin_set_sos_status(db: Session, admin: User, sos_id: int, status: str) -> dict:
    s = db.query(SosRequest).filter(SosRequest.id == sos_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="SOS request not found")
    if s.status != "active":
        raise HTTPException(status_code=400, detail=f"SOS is {s.status}")
    s.status = status
    db.commit()
    _log_admin(db, admin, f"sos_{status}", "sos_request", s.id, s.issue_type)
    return {"message": f"SOS {status}", "sos_id": sos_id}


@app.post("/admin/sos/{sos_id}/resolve")
def admin_resolve_sos(sos_id: int, db: Session = Depends(get_db),
                      admin: User = Depends(require_admin)):
    return _admin_set_sos_status(db, admin, sos_id, "resolved")


@app.post("/admin/sos/{sos_id}/cancel")
def admin_cancel_sos(sos_id: int, db: Session = Depends(get_db),
                     admin: User = Depends(require_admin)):
    return _admin_set_sos_status(db, admin, sos_id, "cancelled")


@app.get("/admin/jtapbot")
def admin_jtapbot_status(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """JtapBot scheduler status for the admin panel."""
    return jtapbot.get_status()


class JtapBotPause(BaseModel):
    paused: bool


@app.post("/admin/jtapbot/pause")
def admin_jtapbot_pause(payload: JtapBotPause, db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)):
    """Pause/resume scheduled posts and drops. @-mentions and DMs still reply."""
    jtapbot.set_paused(payload.paused)
    _log_admin(db, admin, "jtapbot_pause" if payload.paused else "jtapbot_resume")
    return jtapbot.get_status()


class JtapBotInterval(BaseModel):
    hours: float


@app.post("/admin/jtapbot/interval")
def admin_jtapbot_interval(payload: JtapBotInterval, db: Session = Depends(get_db),
                           admin: User = Depends(require_admin)):
    if not 0.25 <= payload.hours <= 168:
        raise HTTPException(status_code=400, detail="Interval must be between 0.25 and 168 hours")
    jtapbot.set_post_interval(payload.hours)
    _log_admin(db, admin, "jtapbot_interval", detail=f"{payload.hours}h")
    return jtapbot.get_status()


@app.post("/admin/jtapbot/post-now")
def admin_jtapbot_post_now(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    result = jtapbot.post_now()
    if result is None:
        raise HTTPException(status_code=429, detail="Wait a minute between manual posts")
    if not result:
        raise HTTPException(status_code=502, detail="Bot post failed (LLM may be down)")
    _log_admin(db, admin, "jtapbot_post_now")
    return {"posted": True}


# --- Squads (Epic 2) ---
@app.post("/squads", response_model=SquadResponse)
def create_squad(payload: SquadCreate, db: Session = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    """Create a squad; the creator becomes its leader."""
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Squad name is required.")
    if len(name) > 80:
        raise HTTPException(status_code=400, detail="Squad name is too long (max 80 characters).")
    if db.query(Squad).filter(Squad.name == name).first():
        raise HTTPException(status_code=400, detail="That squad name is taken.")
    description = (payload.description or "").strip() or None
    if description and len(description) > 500:
        raise HTTPException(status_code=400, detail="Description is too long (max 500 characters).")
    _require_clean(name, description or "")
    squad = Squad(
        name=name,
        description=description,
        avatar_url=(payload.avatar_url or "").strip() or None,
        created_by=current_user.id,
        is_private=bool(payload.is_private),
    )
    db.add(squad)
    db.flush()  # assign squad.id without committing yet
    db.add(SquadMember(squad_id=squad.id, user_id=current_user.id, role="leader"))
    try:
        db.commit()  # single transaction: squad + leader membership together
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="That squad name is taken.")
    db.refresh(squad)
    return SquadResponse(
        id=squad.id, name=squad.name, description=squad.description,
        avatar_url=squad.avatar_url, created_by=squad.created_by,
        is_private=squad.is_private, created_at=squad.created_at,
        member_count=1, my_role="leader",
    )

# --- Squads: discovery (S7.1, #57) ---
@app.get("/squads", response_model=list[SquadResponse])
def list_squads(q: Optional[str] = None, mine: bool = False,
                limit: int = 20, offset: int = 0,
                db: Session = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    """Discover squads: public squads plus the caller's private squads.

    Query params: q (case-insensitive name search), mine (only squads the
    caller joined), limit (default 20, max 50), offset (default 0).
    Newest squads first.
    """
    limit = max(1, min(limit, 50))
    offset = max(0, offset)
    my_squad_ids = db.query(SquadMember.squad_id).filter(
        SquadMember.user_id == current_user.id)
    query = db.query(Squad)
    if q and q.strip():
        query = query.filter(Squad.name.ilike(f"%{q.strip()}%"))
    if mine:
        query = query.filter(Squad.id.in_(my_squad_ids))
    else:
        # Public squads, plus private squads the caller belongs to.
        query = query.filter(or_(Squad.is_private == False,  # noqa: E712
                                 Squad.id.in_(my_squad_ids)))
    squads = (query.order_by(Squad.created_at.desc())
              .offset(offset).limit(limit).all())
    ids = [s.id for s in squads]
    counts = dict(db.query(SquadMember.squad_id, func.count(SquadMember.id))
                  .filter(SquadMember.squad_id.in_(ids))
                  .group_by(SquadMember.squad_id).all()) if ids else {}
    roles = dict(db.query(SquadMember.squad_id, SquadMember.role)
                 .filter(SquadMember.user_id == current_user.id,
                         SquadMember.squad_id.in_(ids)).all()) if ids else {}
    return [SquadResponse(
        id=s.id, name=s.name, description=s.description,
        avatar_url=s.avatar_url, created_by=s.created_by,
        is_private=s.is_private, created_at=s.created_at,
        member_count=counts.get(s.id, 0), my_role=roles.get(s.id),
    ) for s in squads]


# --- Squads: profile retrieval (S4.1, #48) ---
@app.get("/squads/{squad_id}", response_model=SquadDetailResponse)
def get_squad(squad_id: int, db: Session = Depends(get_db),
              current_user: User = Depends(get_current_user)):
    """Squad profile: squad fields + member list + the caller's role.

    Private squads are members-only: a non-member gets 403 with no
    member data, so the client can show its locked state. Public
    squads are viewable by any signed-in user. Members are listed
    leader first, then by join date.
    """
    squad = db.query(Squad).filter(Squad.id == squad_id).first()
    if squad is None:
        raise HTTPException(status_code=404, detail="Squad not found.")
    my_membership = db.query(SquadMember).filter(
        SquadMember.squad_id == squad.id,
        SquadMember.user_id == current_user.id).first()
    if squad.is_private and my_membership is None:
        raise HTTPException(status_code=403, detail="This squad is private.")
    rows = (db.query(SquadMember, User.profile_picture_url, User.settings)
            .join(User, User.id == SquadMember.user_id)
            .filter(SquadMember.squad_id == squad.id).all())
    # Leader first, then oldest membership first.
    rows.sort(key=lambda row: (row[0].role != "leader",
                               row[0].joined_at or datetime.min))
    members = [SquadMemberDetail(
        user_id=m.user_id,
        # The public display name the app already uses for a user:
        # settings["ownerName"] (profile preview, nearby search),
        # with the same "Fellow Jeeper" fallback. Never the email.
        display_name=(settings.get("ownerName")
                      if isinstance(settings, dict) else None)
        or "Fellow Jeeper",
        role=m.role, joined_at=m.joined_at,
        profile_picture_url=picture_url,
    ) for m, picture_url, settings in rows]
    return SquadDetailResponse(
        id=squad.id, name=squad.name, description=squad.description,
        avatar_url=squad.avatar_url, created_by=squad.created_by,
        is_private=squad.is_private, created_at=squad.created_at,
        member_count=len(members),
        my_role=my_membership.role if my_membership else None,
        members=members,
    )


# --- Rigs (Epic 1) ---
@app.post("/rigs", response_model=RigResponse)
def create_rig(payload: RigCreate, db: Session = Depends(get_db),
               current_user: User = Depends(get_current_user)):
    """Create a rig profile for the caller (Ticket 1.1.1)."""
    make = (payload.make or "").strip()
    model = (payload.model or "").strip()
    if not make or not model:
        raise HTTPException(status_code=400, detail="Make and Model are required fields.")
    if len(make) > 60 or len(model) > 60:
        raise HTTPException(status_code=400, detail="Make and Model are too long (max 60 characters).")
    _require_clean(make, model)
    rig = RigProfile(
        user_id=current_user.id,
        year=payload.year,
        make=make,
        model=model,
    )
    db.add(rig)
    db.commit()
    db.refresh(rig)
    return RigResponse(
        id=rig.id, user_id=rig.user_id, year=rig.year,
        make=rig.make, model=rig.model, created_at=rig.created_at,
    )


@app.get("/rigs", response_model=List[RigResponse])
def list_my_rigs(db: Session = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    """List the caller's rig profiles, newest first."""
    rigs = (
        db.query(RigProfile)
        .filter(RigProfile.user_id == current_user.id)
        .order_by(RigProfile.created_at.desc(), RigProfile.id.desc())
        .all()
    )
    return [
        RigResponse(
            id=r.id, user_id=r.user_id, year=r.year,
            make=r.make, model=r.model, created_at=r.created_at,
        )
        for r in rigs
    ]


def _squad_or_404(db: Session, squad_id: int) -> Squad:
    squad = db.query(Squad).filter(Squad.id == squad_id).first()
    if not squad:
        raise HTTPException(status_code=404, detail="Squad not found.")
    return squad


def _membership(db: Session, squad_id: int, user_id: int):
    return db.query(SquadMember).filter(
        SquadMember.squad_id == squad_id,
        SquadMember.user_id == user_id).first()


def _squad_response(db: Session, squad: Squad, current_user: User) -> SquadResponse:
    count = db.query(SquadMember).filter(
        SquadMember.squad_id == squad.id).count()
    mine = _membership(db, squad.id, current_user.id)
    return SquadResponse(
        id=squad.id, name=squad.name, description=squad.description,
        avatar_url=squad.avatar_url, created_by=squad.created_by,
        is_private=squad.is_private, created_at=squad.created_at,
        member_count=count, my_role=mine.role if mine else None,
    )


@app.post("/squads/{squad_id}/join", response_model=SquadResponse)
def join_squad(squad_id: int, db: Session = Depends(get_db),
               current_user: User = Depends(get_current_user)):
    """Join a public squad. Private squads are invite-only (S2.3)."""
    squad = _squad_or_404(db, squad_id)
    if _membership(db, squad.id, current_user.id):
        raise HTTPException(status_code=400,
                            detail="You are already a member of this squad.")
    if squad.is_private:
        # Invite-only: joining requires a pending invite. Invites land in
        # S2.3 (#46); until then no direct join can qualify.
        raise HTTPException(status_code=403,
                            detail="This squad is invite-only.")
    db.add(SquadMember(squad_id=squad.id, user_id=current_user.id,
                       role="member"))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400,
                            detail="You are already a member of this squad.")
    return _squad_response(db, squad, current_user)


@app.delete("/squads/{squad_id}/leave", response_model=SquadResponse)
def leave_squad(squad_id: int, db: Session = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    """Leave a squad. The leader must transfer leadership first (S2.5)."""
    squad = _squad_or_404(db, squad_id)
    mine = _membership(db, squad.id, current_user.id)
    if not mine:
        raise HTTPException(status_code=400,
                            detail="You are not a member of this squad.")
    if mine.role == "leader":
        raise HTTPException(
            status_code=400,
            detail="The squad leader cannot leave. "
                   "Transfer leadership to another member first.")
    db.delete(mine)
    db.commit()
    return _squad_response(db, squad, current_user)


@app.delete("/squads/{squad_id}")
def delete_squad(squad_id: int, db: Session = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    """Delete a squad, its memberships, and its pending invites. Leader only (S2.8)."""
    squad = _squad_or_404(db, squad_id)
    mine = _membership(db, squad.id, current_user.id)
    if not mine or mine.role != "leader":
        raise HTTPException(status_code=403,
                            detail="Only the squad leader can delete this squad.")
    db.query(SquadMember).filter(
        SquadMember.squad_id == squad.id).delete()
    # Pending invites die with the squad: without this they survive as
    # orphans, rendering in the invitee's pending list with a null squad
    # name and Accept buttons that can never succeed.
    db.query(SquadInvite).filter(
        SquadInvite.squad_id == squad.id).delete()
    db.delete(squad)
    db.commit()
    return {"message": "Squad deleted."}
# --- Squads: invites (S3.1, #46) ---

def _display_name(settings) -> str:
    """The public display name for a user: settings["ownerName"] with
    the shared "Fellow Jeeper" fallback (same pattern as the squad
    member list in GET /squads/{id}). Never the email."""
    return (settings.get("ownerName")
            if isinstance(settings, dict) else None) or "Fellow Jeeper"


def _invite_response(db: Session, invite: SquadInvite) -> SquadInviteResponse:
    squad = db.query(Squad).filter(Squad.id == invite.squad_id).first()
    inviter = db.query(User).filter(User.id == invite.invited_by).first()
    return SquadInviteResponse(
        id=invite.id, squad_id=invite.squad_id,
        squad_name=squad.name if squad else None,
        invited_user_id=invite.invited_user_id,
        invited_by=invite.invited_by,
        inviter_display_name=_display_name(inviter.settings)
        if inviter else None,
        status=invite.status, created_at=invite.created_at,
    )


def _invite_or_404(db: Session, invite_id: int) -> SquadInvite:
    invite = db.query(SquadInvite).filter(SquadInvite.id == invite_id).first()
    if not invite:
        raise HTTPException(status_code=404, detail="Invite not found.")
    return invite


@app.post("/squads/{squad_id}/invites", response_model=SquadInviteResponse)
def create_invite(squad_id: int, payload: SquadInviteCreate,
                  db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    """Invite a user to a squad. Any squad member may invite."""
    squad = _squad_or_404(db, squad_id)
    if not _membership(db, squad.id, current_user.id):
        raise HTTPException(status_code=403,
                            detail="Only squad members can invite.")
    target = db.query(User).filter(User.id == payload.user_id).first()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if _membership(db, squad.id, target.id):
        raise HTTPException(
            status_code=400,
            detail="That user is already a member of this squad.")
    pending = db.query(SquadInvite).filter(
        SquadInvite.squad_id == squad.id,
        SquadInvite.invited_user_id == target.id,
        SquadInvite.status == "pending").first()
    if pending:
        raise HTTPException(
            status_code=400,
            detail="That user already has a pending invite to this squad.")
    invite = SquadInvite(squad_id=squad.id, invited_user_id=target.id,
                         invited_by=current_user.id, status="pending")
    db.add(invite)
    db.commit()
    db.refresh(invite)
    return _invite_response(db, invite)


@app.get("/invites", response_model=list[SquadInviteResponse])
def list_my_invites(db: Session = Depends(get_db),
                    current_user: User = Depends(get_current_user)):
    """The caller's pending squad invites, newest first, with the
    squad name and the inviter's display name (S3.2, #47)."""
    invites = (db.query(SquadInvite)
               .filter(SquadInvite.invited_user_id == current_user.id,
                       SquadInvite.status == "pending")
               .order_by(SquadInvite.created_at.desc(),
                         SquadInvite.id.desc())
               .all())
    return [_invite_response(db, invite) for invite in invites]


@app.post("/invites/{invite_id}/accept", response_model=SquadInviteResponse)
def accept_invite(invite_id: int, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    """Accept a squad invite: the invited user joins as a member."""
    invite = _invite_or_404(db, invite_id)
    if invite.invited_user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the invited user can respond to this invite.")
    if invite.status != "pending":
        raise HTTPException(status_code=400,
                            detail="This invite has already been answered.")
    squad = _squad_or_404(db, invite.squad_id)
    if not _membership(db, squad.id, current_user.id):
        db.add(SquadMember(squad_id=squad.id, user_id=current_user.id,
                           role="member"))
    invite.status = "accepted"
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="You are already a member of this squad.")
    db.refresh(invite)
    return _invite_response(db, invite)


@app.post("/invites/{invite_id}/decline", response_model=SquadInviteResponse)
def decline_invite(invite_id: int, db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    """Decline a squad invite."""
    invite = _invite_or_404(db, invite_id)
    if invite.invited_user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the invited user can respond to this invite.")
    if invite.status != "pending":
        raise HTTPException(status_code=400,
                            detail="This invite has already been answered.")
    invite.status = "declined"
    db.commit()
    db.refresh(invite)
    return _invite_response(db, invite)


# --- Squads: role enforcement (S5.1, #50) ---

def _leader_membership(db: Session, squad_id: int, user_id: int):
    """The caller's membership if they lead the squad; 403 otherwise.
    Every leader-only endpoint in this section goes through here so a
    non-leader attempt always answers 403."""
    mine = _membership(db, squad_id, user_id)
    if not mine or mine.role != "leader":
        raise HTTPException(status_code=403,
                            detail="Only the squad leader can do that.")
    return mine


@app.patch("/squads/{squad_id}", response_model=SquadResponse)
def update_squad(squad_id: int, payload: SquadUpdate,
                 db: Session = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    """Edit a squad's name, description, avatar, or privacy. Leader only."""
    squad = _squad_or_404(db, squad_id)
    _leader_membership(db, squad.id, current_user.id)
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400,
                                detail="Squad name is required.")
        if len(name) > 80:
            raise HTTPException(
                status_code=400,
                detail="Squad name is too long (max 80 characters).")
        taken = db.query(Squad).filter(
            Squad.name == name, Squad.id != squad.id).first()
        if taken:
            raise HTTPException(status_code=400,
                                detail="That squad name is taken.")
        _require_clean(name)
        squad.name = name
    if payload.description is not None:
        description = payload.description.strip() or None
        if description and len(description) > 500:
            raise HTTPException(
                status_code=400,
                detail="Description is too long (max 500 characters).")
        _require_clean(description or "")
        squad.description = description
    if payload.avatar_url is not None:
        squad.avatar_url = payload.avatar_url.strip() or None
    if payload.is_private is not None:
        squad.is_private = bool(payload.is_private)
    db.commit()
    db.refresh(squad)
    return _squad_response(db, squad, current_user)


@app.delete("/squads/{squad_id}/members/{user_id}",
            response_model=SquadResponse)
def remove_member(squad_id: int, user_id: int,
                  db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    """Remove a member from the squad. Leader only. The leader cannot
    remove themselves this way -- they must transfer leadership first,
    mirroring the leave guard in DELETE /squads/{id}/leave."""
    squad = _squad_or_404(db, squad_id)
    _leader_membership(db, squad.id, current_user.id)
    if user_id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail="The squad leader cannot remove themselves. "
                   "Transfer leadership to another member first.")
    target = _membership(db, squad.id, user_id)
    if not target:
        raise HTTPException(status_code=404,
                            detail="That user is not a member of this squad.")
    db.delete(target)
    db.commit()
    return _squad_response(db, squad, current_user)


@app.post("/squads/{squad_id}/transfer", response_model=SquadResponse)
def transfer_leadership(squad_id: int, payload: SquadTransfer,
                        db: Session = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    """Transfer leadership to another member. Leader only. The target
    becomes leader and the caller becomes a regular member."""
    squad = _squad_or_404(db, squad_id)
    mine = _leader_membership(db, squad.id, current_user.id)
    if payload.user_id == current_user.id:
        raise HTTPException(status_code=400,
                            detail="You are already the squad leader.")
    target_user = db.query(User).filter(User.id == payload.user_id).first()
    if target_user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    target = _membership(db, squad.id, target_user.id)
    if not target:
        raise HTTPException(status_code=400,
                            detail="That user is not a member of this squad.")
    target.role = "leader"
    mine.role = "member"
    db.commit()
    return _squad_response(db, squad, current_user)


# --- Squads: activity feed (S6.1, #52) ---

@app.get("/squads/{squad_id}/feed", response_model=list[SquadFeedEvent])
def get_squad_feed(squad_id: int, limit: int = 20, offset: int = 0,
                   db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    """Squad activity feed, newest first. Members only -- including
    for public squads.

    Events are derived from existing tables only (there is no feed
    table): member joins from squad_members.joined_at, duck drops
    from duck_drops.created_by, duck claims from drop_claims, and
    duck gives from duck_gives, in each case restricted to events by
    the squad's current members. Rig and mod changes cannot be
    derived: rig data lives in the User.settings JSON blob, which
    records no per-change timestamps.
    """
    squad = _squad_or_404(db, squad_id)
    if not _membership(db, squad.id, current_user.id):
        raise HTTPException(
            status_code=403,
            detail="Only squad members can see this squad's feed.")
    limit = max(1, min(limit, 50))
    offset = max(0, offset)

    member_rows = db.query(SquadMember).filter(
        SquadMember.squad_id == squad.id).all()
    member_ids = [m.user_id for m in member_rows]
    if not member_ids:
        return []

    drops = db.query(DuckDrop).filter(
        DuckDrop.created_by.in_(member_ids)).all()
    claims = db.query(DropClaim).filter(
        DropClaim.user_id.in_(member_ids)).all()
    gives = db.query(DuckGive).filter(
        DuckGive.giver_id.in_(member_ids)).all()

    # Display names for everyone named in an event (actors plus duck
    # recipients), and duck type names for the detail strings.
    user_ids = set(member_ids)
    user_ids.update(g.recipient_id for g in gives)
    names = {}
    if user_ids:
        for uid, settings in (db.query(User.id, User.settings)
                              .filter(User.id.in_(user_ids)).all()):
            names[uid] = _display_name(settings)
    duck_type_ids = ({d.duck_type_id for d in drops}
                     | {g.duck_type_id for g in gives})
    drop_duck = {d.id: d.duck_type_id for d in drops}
    if claims:
        claimed_drop_ids = {c.drop_id for c in claims} - set(drop_duck)
        if claimed_drop_ids:
            for drop_id, type_id in (db.query(DuckDrop.id,
                                              DuckDrop.duck_type_id)
                                     .filter(DuckDrop.id.in_(
                                         claimed_drop_ids)).all()):
                drop_duck[drop_id] = type_id
                duck_type_ids.add(type_id)
    duck_names = {}
    if duck_type_ids:
        for type_id, name in (db.query(DuckType.id, DuckType.name)
                              .filter(DuckType.id.in_(duck_type_ids)).all()):
            duck_names[type_id] = name

    def _duck_phrase(type_id):
        name = duck_names.get(type_id)
        return f"a {name} duck" if name else "a duck"

    events = []
    for m in member_rows:
        actor = names.get(m.user_id, "Fellow Jeeper")
        events.append(SquadFeedEvent(
            type="member_joined", user_id=m.user_id,
            display_name=actor, created_at=m.joined_at,
            detail=f"{actor} joined the squad"))
    for d in drops:
        actor = names.get(d.created_by, "Fellow Jeeper")
        detail = (f"{actor} dropped a duck: {d.label}" if d.label
                  else f"{actor} dropped {_duck_phrase(d.duck_type_id)}")
        events.append(SquadFeedEvent(
            type="duck_drop_created", user_id=d.created_by,
            display_name=actor, created_at=d.created_at, detail=detail))
    for c in claims:
        actor = names.get(c.user_id, "Fellow Jeeper")
        events.append(SquadFeedEvent(
            type="duck_claimed", user_id=c.user_id,
            display_name=actor, created_at=c.claimed_at,
            detail=f"{actor} claimed {_duck_phrase(drop_duck.get(c.drop_id))}"))
    for g in gives:
        actor = names.get(g.giver_id, "Fellow Jeeper")
        recipient = names.get(g.recipient_id, "Fellow Jeeper")
        events.append(SquadFeedEvent(
            type="duck_given", user_id=g.giver_id,
            display_name=actor, created_at=g.created_at,
            detail=f"{actor} gave {_duck_phrase(g.duck_type_id)} to {recipient}"))

    events.sort(key=lambda e: e.created_at or datetime.min, reverse=True)
    return events[offset:offset + limit]
