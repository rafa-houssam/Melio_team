"""Request and response bodies. Option ids are the frontend's (mizan-workbench.html, onboarding)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from mizan_api.db import User

Role = Literal["pro", "student", "business", "citizen"]
Intent = Literal["rights", "check", "draft", "research", "learn"]
Domain = Literal["work", "business", "family", "property", "admin", "criminal", "other"]


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=6, max_length=128)

    @field_validator("username", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class Profile(BaseModel):
    """`background` is the user's role, chosen at onboarding."""

    background: Role | None = None
    intents: list[Intent] = []
    domains: list[Domain] = []


class UserOut(BaseModel):
    username: str
    role: Role | None
    profile: Profile | None              # None until the onboarding is completed or skipped
    created_at: str

    @classmethod
    def of(cls, user: User) -> UserOut:
        profile = Profile(background=user.role, intents=user.intents, domains=user.domains) if user.onboarded else None
        return cls(username=user.username, role=user.role, profile=profile, created_at=user.created_at)


class Session(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user: UserOut


class SourceCitation(BaseModel):
    text: str
    article: str
    passage_id: str | None = None
    page_url: str | None = None          # the Journal Officiel issue, for the source viewer
    page: int | None = None              # its PDF page where the cited passage starts
    highlight: list[str] = []            # the passage text(s), which the viewer finds and highlights


class WorkbenchAnswer(BaseModel):
    """answers.json fields, plus links to the official PDF for each citation."""

    answer: str
    refused: bool
    citations: list[SourceCitation]
    passages: list[str]
    asked: str | None = None             # a follow-up, as rewritten into the standalone question answered
