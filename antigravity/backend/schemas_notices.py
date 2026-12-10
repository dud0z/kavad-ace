"""공개 공지 목록과 관리자 변경 입력의 평문 계약."""
from pydantic import BaseModel, Field, field_validator, model_validator

from schemas import ORMModel, UTCDateTime


def _plain_text(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("공지 제목과 본문은 공백만 입력할 수 없습니다.")
    return value


class NoticeCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=10_000)
    pinned: bool = False

    @field_validator("title", "body")
    @classmethod
    def validate_text(cls, value: str) -> str:
        return _plain_text(value)


class NoticeUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    body: str | None = Field(default=None, min_length=1, max_length=10_000)
    pinned: bool | None = None

    @field_validator("title", "body")
    @classmethod
    def validate_text(cls, value: str | None) -> str | None:
        return _plain_text(value) if value is not None else None

    @model_validator(mode="after")
    def reject_null_fields(self):
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("변경 항목에 null 대신 값을 입력해주세요.")
        return self


class NoticeResponse(ORMModel):
    id: int
    title: str
    body: str
    pinned: bool
    published_at: UTCDateTime
    updated_at: UTCDateTime


class NoticePage(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[NoticeResponse]
