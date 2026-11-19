from pydantic import BaseModel
from datetime import datetime
from typing import Optional, Dict, Any

class UserCreate(BaseModel):
    email: str
    password: str

class UserProfileUpdate(BaseModel):
    settings: Optional[Dict[str, Any]] = None

class UserProfileResponse(BaseModel):
    id: int
    email: str
    profile_picture_url: Optional[str] = None
    settings: Optional[Dict[str, Any]] = None
    is_admin: bool = False
    email_verified: bool = False

    class Config:
        from_attributes = True


class SquadCreate(BaseModel):
    name: str
    description: Optional[str] = None
    avatar_url: Optional[str] = None
    is_private: bool = False


class SquadMemberResponse(BaseModel):
    id: int
    squad_id: int
    user_id: int
    role: str
    joined_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class SquadResponse(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    avatar_url: Optional[str] = None
    created_by: int
    is_private: bool = False
    created_at: Optional[datetime] = None
    member_count: int = 0
    my_role: Optional[str] = None

    class Config:
        from_attributes = True


class SquadMemberDetail(BaseModel):
    """One member in a squad detail payload.

    Deliberately carries no email: member lists are visible to other
    users, and email exposure in list/profile responses is a known
    open issue the team has not decided to widen.
    """

    user_id: int
    display_name: Optional[str] = None
    role: str
    joined_at: Optional[datetime] = None
    profile_picture_url: Optional[str] = None

    class Config:
        from_attributes = True


class SquadDetailResponse(SquadResponse):
    members: list[SquadMemberDetail] = []


class SquadUpdate(BaseModel):
    """Leader-only squad edit (S5.1, #50). All fields optional; only
    the fields sent are changed."""

    name: Optional[str] = None
    description: Optional[str] = None
    avatar_url: Optional[str] = None
    is_private: Optional[bool] = None


class SquadTransfer(BaseModel):
    user_id: int


class SquadFeedEvent(BaseModel):
    """One entry in a squad's activity feed (S6.1, #52). Events are
    derived from existing tables; like the other squad payloads, this
    carries a display name and never an email."""

    type: str  # member_joined | duck_drop_created | duck_claimed | duck_given
    user_id: int
    display_name: Optional[str] = None
    created_at: Optional[datetime] = None
    detail: str


class SquadInviteCreate(BaseModel):
    user_id: int


class SquadInviteResponse(BaseModel):
    """One squad invite. Like SquadMemberDetail, it carries display
    names only -- never an email address."""

    id: int
    squad_id: int
    squad_name: Optional[str] = None
    invited_user_id: int
    invited_by: int
    inviter_display_name: Optional[str] = None
    status: str
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class RigCreate(BaseModel):
    year: Optional[int] = None
    make: Optional[str] = None
    model: Optional[str] = None


class RigResponse(BaseModel):
    id: int
    user_id: int
    year: Optional[int] = None
    make: str
    model: str
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True
