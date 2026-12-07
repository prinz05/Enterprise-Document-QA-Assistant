from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.passwords import weakness


def _strong(password: str) -> str:
    """Validator for fields that *set* a password (never for sign-in)."""
    problem = weakness(password)
    if problem:
        raise ValueError(problem)
    return password


class Citation(BaseModel):
    index: int
    document_id: str | None = None
    source: str
    page: int | None = None
    chunk_index: int | None = None
    score: float | None = None
    snippet: str


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = None


class ChatResponse(BaseModel):
    conversation_id: str
    message_id: str
    answer: str
    citations: list[Citation]
    rewritten_query: str | None = None
    latency_ms: int
    usage: Usage
    trace_id: str | None = None  # Langfuse trace id when tracing is on


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: str
    content: str
    citations: list[Citation] | None = None
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    rating: Literal["up", "down"] | None = None
    created_at: datetime


class Feedback(BaseModel):
    rating: Literal["up", "down"] | None  # None takes the rating back


class FeedbackOut(BaseModel):
    message_id: str
    rating: Literal["up", "down"] | None


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    content_type: str | None
    owner_id: str
    owner_email: str | None = None
    visibility: Literal["private", "shared"]
    status: Literal["processing", "ready", "failed"]
    error: str | None = None
    num_pages: int
    num_chunks: int
    created_at: datetime


class DocumentUpdate(BaseModel):
    visibility: Literal["private", "shared"]


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)


class Registration(Credentials):
    invite_token: str | None = None

    @model_validator(mode="after")
    def _password_is_not_weak(self) -> "Registration":
        problem = weakness(self.password, self.email)
        if problem:
            raise ValueError(problem)
        return self


class EmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class TokenRequest(BaseModel):
    token: str = Field(min_length=1, max_length=2000)


class ResetConfirm(TokenRequest):
    new_password: str = Field(min_length=8, max_length=200)

    _check = field_validator("new_password")(_strong)


class InviteRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    send_email: bool = False


class InviteOut(BaseModel):
    email: str
    link: str
    expires_in_hours: int
    emailed: bool = False  # True only when the message was handed to the mail server


class PublicConfig(BaseModel):
    app_name: str
    allow_registration: bool


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)

    _check = field_validator("new_password")(_strong)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    is_admin: bool = False


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---- admin ----------------------------------------------------------------
class AdminUserOut(BaseModel):
    id: str
    email: str
    is_admin: bool
    is_active: bool
    created_at: datetime
    document_count: int
    conversation_count: int


class AdminUserUpdate(BaseModel):
    is_active: bool | None = None
    is_admin: bool | None = None


class PasswordReset(BaseModel):
    password: str = Field(min_length=8, max_length=200)

    _check = field_validator("password")(_strong)


class AdminStats(BaseModel):
    users: int
    active_users: int
    admins: int
    documents: int
    documents_ready: int
    conversations: int
    messages: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    answers_rated_up: int = 0
    answers_rated_down: int = 0


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    at: datetime
    actor: str
    action: str
    target: str
