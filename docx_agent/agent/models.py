"""Pydantic schemas shared across the planning -> generation -> reflection -> docx pipeline."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class AgentRequest(BaseModel):
    request: str = Field(..., min_length=3, description="Natural language request from the user")


class SectionPlan(BaseModel):
    heading: str
    purpose: str  # what this section should accomplish - guides content generation
    content_type: Literal["paragraphs", "bullets", "table"] = "paragraphs"


class DocumentPlan(BaseModel):
    document_type: str  # e.g. "Project Proposal", "Meeting Minutes"
    title: str
    assumptions: list[str] = Field(default_factory=list)
    sections: list[SectionPlan]


class SectionContent(BaseModel):
    heading: str
    content_type: Literal["paragraphs", "bullets", "table"] = "paragraphs"
    paragraphs: list[str] = Field(default_factory=list)
    bullets: list[str] = Field(default_factory=list)
    table_headers: list[str] = Field(default_factory=list)
    table_rows: list[list[str]] = Field(default_factory=list)


class ReflectionResult(BaseModel):
    ok: bool
    issues_found: list[str] = Field(default_factory=list)
    revised_sections: dict[str, SectionContent] = Field(default_factory=dict)


class AgentResponse(BaseModel):
    status: str
    document_type: str
    title: str
    assumptions: list[str]
    task_plan: list[str]  # human-readable task list the agent generated for itself
    reflection_notes: list[str]
    download_url: str
    filename: str
    summary: str
