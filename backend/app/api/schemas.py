from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.rules import WeldRules


class Revision(BaseModel):
    revision: int = Field(ge=1)


class RuleUpdate(Revision):
    rules: WeldRules


class TemplateUpdate(Revision):
    template_id: str = Field(min_length=1, max_length=50)


class Location(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    page: int = Field(ge=1)
    x_mm: float = Field(ge=0)
    y_mm: float = Field(ge=0)


class WeldUpdate(Revision):
    number: str | None = Field(default=None, max_length=80)
    classification: Literal['unknown', 'shop', 'field'] | None = None
    location: Location | None = None
    numbering_start: bool | None = None


class ClassificationBatch(Revision):
    mapping: dict[str, Literal['unknown', 'shop', 'field']]
    version: str = Field(default='external', min_length=1, max_length=100)


class EngineSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    install: str
    project: str = 'SAM'
    user: str = 'SYSTEM'
    mdb: str = '/SAMPLE'
    options: str = ''
    timeout_seconds: int = Field(default=180, ge=10, le=1800)
    password: str = ''
