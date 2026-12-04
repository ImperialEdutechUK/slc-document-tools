from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class JobResponse(BaseModel):
    id: str
    job_type: str
    status: str
    original_filename: str | None = None
    output_filename: str | None = None
    download_url: str | None = None
    report_url: str | None = None
    report: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None


class SimpleEditRequest(BaseModel):
    paragraph_indices: list[int] = Field(default_factory=list)
    action: str


class TextEditRequest(BaseModel):
    paragraph_index: int
    text: str


class FooterEditRequest(BaseModel):
    course_text: str = ""
    copyright_text: str = "© South London College Ltd"
    page_label: str = " | Page"
    page_offset: int = Field(default=0, ge=-6, le=6)
    course_offset: int = Field(default=0, ge=-6, le=6)
    copyright_offset: int = Field(default=0, ge=-6, le=6)


class CleanSpacingRequest(BaseModel):
    remove_extra_blanks: bool = True
    remove_multi_breaks: bool = True
    fix_orphan_headings: bool = True


class ConfirmCourseImagePreviewRequest(BaseModel):
    selected_ids: list[int] = Field(default_factory=list, max_length=120)


class ReplaceCourseImagePreviewRequest(BaseModel):
    image_id: int = Field(ge=0)
    search: str = Field(min_length=3, max_length=110)


from typing import Literal


class FormatterQualityRequest(BaseModel):
    mode: Literal['structural', 'full', 'agent'] = 'full'
    vision: bool = False


class BatchChapterEditRequest(BaseModel):
    chapter: str = Field(min_length=1, max_length=500)
    action: Literal['replace_text','update_toc','heading1','heading2','heading3','normal','bullets','numbering','page_break_before','remove_page_break_before','keep_together','allow_split','blank_line_before','blank_line_after']
    paragraph_indices: list[int] = Field(default_factory=list, max_length=2000)
    text: str | None = Field(default=None, max_length=100000)
