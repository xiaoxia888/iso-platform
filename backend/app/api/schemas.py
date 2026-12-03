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


class PdmsInstallation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    install: str = Field(max_length=4096)


class EngineSettings(PdmsInstallation):
    project: str = 'SAM'
    user: str = 'SYSTEM'
    mdb: str = '/SAMPLE'
    options: str = ''
    timeout_seconds: int = Field(default=180, ge=10, le=1800)
    password: str = Field(default='', repr=False, max_length=1024)


class PdmsConnectionSettings(EngineSettings):
    id: str | None = Field(default=None, pattern=r'^(?:[a-f0-9]{32}|legacy-default)$')
    name: str = Field(min_length=1, max_length=80)
    project: str = Field(pattern=r'^[A-Z0-9_-]{2,10}$')
    user: str = Field(min_length=1, max_length=100, pattern=r'^[A-Za-z0-9_-]+$')
    mdb: str = Field(max_length=100, pattern=r'^/[-A-Za-z0-9_/]+$')


class PdmsConnectionDeletion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_default_id: str | None = Field(pattern=r'^(?:[a-f0-9]{32}|legacy-default)$')
    replacement_id: str | None = Field(default=None, pattern=r'^(?:[a-f0-9]{32}|legacy-default)$')
