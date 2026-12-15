from pydantic import BaseModel, ConfigDict, Field


class LocationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    is_default: bool = False


class LocationOut(LocationCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int


class SimulationConfig(BaseModel):
    panel_watts: float = Field(gt=0, le=100000)
    battery_capacity_wh: float = Field(gt=0, le=1000000)
    system_efficiency: float = Field(gt=0, le=1)
    daily_consumption_wh: float = Field(ge=0, le=1000000)
