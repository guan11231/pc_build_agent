from datetime import datetime
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pc_agent.models.enums import (
    ComponentType,
    FormFactor,
    GpuTier,
    Interface,
    RamGen,
)


class CpuSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["cpu"] = "cpu"
    socket: str
    tdp_w: int = Field(ge=0)
    cores: int = Field(gt=0)
    threads: int = Field(gt=0)
    has_igpu: bool
    stock_cooler_included: bool


class GpuSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["gpu"] = "gpu"
    vram_gb: int = Field(ge=0)
    tdp_w: int = Field(ge=0)
    length_mm: int = Field(gt=0)
    power_connector: str
    tier: GpuTier


class MbSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["mb"] = "mb"
    socket: str
    form_factor: FormFactor
    ram_gen: RamGen
    ram_slots: int = Field(gt=0)
    m2_slots: int = Field(ge=0)
    chipset: str


class RamSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["ram"] = "ram"
    gen: RamGen
    capacity_gb: int = Field(gt=0)
    speed_mhz: int = Field(gt=0)
    modules: int = Field(gt=0)


class SsdSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["ssd"] = "ssd"
    capacity_gb: int = Field(gt=0)
    interface: Interface
    read_mb_s: int = Field(gt=0)


class PsuSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["psu"] = "psu"
    wattage: int = Field(gt=0)
    efficiency: str
    modular_bool: bool


class CaseSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["case"] = "case"
    form_factor_support: list[FormFactor] = Field(min_length=1)
    max_gpu_length_mm: int = Field(gt=0)
    max_cooler_height_mm: int = Field(gt=0)


class CoolerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["cooler"] = "cooler"
    socket_support: list[str] = Field(min_length=1)
    tdp_rating_w: int = Field(gt=0)
    height_mm: int = Field(gt=0)
    noise_db: float | None = None


ComponentSpec = Annotated[
    Union[
        CpuSpec,
        GpuSpec,
        MbSpec,
        RamSpec,
        SsdSpec,
        PsuSpec,
        CaseSpec,
        CoolerSpec,
    ],
    Field(discriminator="kind"),
]


_TYPE_TO_KIND: dict[ComponentType, str] = {
    ComponentType.CPU: "cpu",
    ComponentType.GPU: "gpu",
    ComponentType.MB: "mb",
    ComponentType.RAM: "ram",
    ComponentType.SSD: "ssd",
    ComponentType.PSU: "psu",
    ComponentType.CASE: "case",
    ComponentType.COOLER: "cooler",
}


class Component(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    type: ComponentType
    brand: str
    model: str
    aliases: list[str] = Field(default_factory=list)
    spec: ComponentSpec
    seed_price_twd: int | None = Field(default=None, ge=0)
    price_updated_at: datetime | None = None
    last_seen_post_id: str | None = None

    @model_validator(mode="after")
    def _type_matches_spec_kind(self) -> "Component":
        expected = _TYPE_TO_KIND[self.type]
        if self.spec.kind != expected:
            raise ValueError(
                f"Component.type={self.type.value!r} requires spec.kind={expected!r}, "
                f"got spec.kind={self.spec.kind!r}"
            )
        return self
