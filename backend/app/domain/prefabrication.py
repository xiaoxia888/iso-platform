"""Project-level prefabrication policy, independent from weld numbering."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class PrefabricationSettings(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    small_bore_mode: Literal['exclude','all']='exclude'
    small_bore_dn: float=Field(default=50,gt=0,le=10000)
