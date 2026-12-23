"""Extraction only: no whitespace stripping or text normalization in these models."""
from abc import ABC, abstractmethod
from typing import Literal
from pydantic import BaseModel, Field, model_validator

VERSION = '1.0.0'
Status = Literal['PENDING','EXTRACTED','PARTIALLY_EXTRACTED','NEEDS_OCR_REVIEW',
                 'UNSUPPORTED_FORMAT','EXTRACTION_FAILED','SOURCE_INVALID']


class ExtractionIssue(Exception):
    def __init__(self, status: Status, message: str):
        self.status = status
        super().__init__(message)


class Paragraph(BaseModel):
    text: str
    order: int = Field(ge=1)
    location: str
    page: int | None = Field(default=None, ge=1)
    bbox: list[float] | None = None
    markup: str | None = None


class Section(BaseModel):
    section_id: str
    title: str | None = None
    parent_id: str | None = None
    source_id: str | None = None
    location: str
    order: int
    paragraphs: list[Paragraph] = Field(default_factory=list)


class ExtractedDocument(BaseModel):
    document_id: str
    title: str | None
    document_type: str
    source: str
    publication_year: int
    source_url: str
    doi: str | None
    source_identifiers: dict
    original_file_path: str
    original_format: str
    original_sha256: str
    extractor_type: str
    extractor_version: str = VERSION
    extraction_timestamp: str
    extraction_status: Status
    warnings: list[str]
    authors: list = Field(default_factory=list)
    affiliations: list = Field(default_factory=list)
    abstract: list = Field(default_factory=list)
    keywords: list = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)
    tables: list[dict] = Field(default_factory=list)
    figures: list[dict] = Field(default_factory=list)
    references: list[dict] = Field(default_factory=list)
    registry: dict | None = None
    metadata: dict = Field(default_factory=dict)

    @model_validator(mode='after')
    def quality(self):
        seen = set()
        locations = set()
        previous = -1
        for section in self.sections:
            if section.section_id in seen or section.order <= previous:
                raise ValueError('Duplicate or unordered section')
            if section.parent_id and section.parent_id not in seen:
                raise ValueError('Unknown parent')
            seen.add(section.section_id)
            previous = section.order
            last = 0
            for paragraph in section.paragraphs:
                if not paragraph.text.strip() or paragraph.location in locations or paragraph.order <= last:
                    raise ValueError('Empty, duplicate or unordered paragraph')
                last = paragraph.order
                locations.add(paragraph.location)
        if not locations and not self.registry:
            raise ValueError('No usable source content')
        return self


class BaseDocumentExtractor(ABC):
    @abstractmethod
    def extract(self, data: bytes) -> dict:
        """Return source structure; IDs and provenance are added by the dispatcher."""
