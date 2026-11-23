"""Project-owned numbering options, independent of weld connection rules."""
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ObjectNumbering(BaseModel):
    model_config = ConfigDict(extra='forbid')
    prefix: str = Field(default='', max_length=16)
    start: int = Field(default=1, ge=1, le=999999)

    @model_validator(mode='before')
    @classmethod
    def discard_old_switch(cls,value):
        # Read old SQLite snapshots without retaining the obsolete project switch.
        return {k:v for k,v in value.items() if k!='enabled'} if isinstance(value,dict) else value

    @field_validator('prefix')
    @classmethod
    def printable(cls, value):
        if any(ord(c)<32 for c in value):raise ValueError('前缀不能包含控制字符')
        return value.strip()


class ComponentNumbering(BaseModel):
    model_config = ConfigDict(extra='forbid')
    valve: ObjectNumbering = Field(default_factory=lambda:ObjectNumbering(prefix='V'))
    flange: ObjectNumbering = Field(default_factory=lambda:ObjectNumbering(prefix='FL'))
    support: ObjectNumbering = Field(default_factory=lambda:ObjectNumbering(prefix='SP'))

    @model_validator(mode='before')
    @classmethod
    def discard_old_unit(cls,value):
        return {k:v for k,v in value.items() if k!='unit_no'} if isinstance(value,dict) else value


OBJECT_LABELS = {'valve':'阀门','flange':'法兰','support':'支架'}
