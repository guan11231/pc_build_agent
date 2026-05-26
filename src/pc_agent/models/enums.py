from enum import StrEnum


class ComponentType(StrEnum):
    CPU = "cpu"
    GPU = "gpu"
    MB = "mb"
    RAM = "ram"
    SSD = "ssd"
    PSU = "psu"
    CASE = "case"
    COOLER = "cooler"


class Usage(StrEnum):
    GAMING = "gaming"
    OFFICE = "office"


class GpuMode(StrEnum):
    INTEGRATED = "integrated"
    DISCRETE = "discrete"
    NONE = "none"


class CoolerStatus(StrEnum):
    STOCK_INCLUDED = "stock_included"
    INDEPENDENT = "independent"
    NOT_REQUIRED = "not_required"


class BudgetWarning(StrEnum):
    NONE = "none"
    LOW_UTILIZATION = "low_utilization"
    OVER_BUDGET = "over_budget"


class BudgetRangeFlag(StrEnum):
    REJECTED_LOW = "rejected_low"
    SUBOPTIMAL_LOW = "suboptimal_low"
    OPTIMAL = "optimal"
    SUBOPTIMAL_HIGH = "suboptimal_high"
    REJECTED_HIGH = "rejected_high"


class DiscreteGpuNeed(StrEnum):
    LIGHT_GAMING = "light_gaming"
    VIDEO_EDITING = "video_editing"
    AI_CUDA = "ai_cuda"
    MULTI_MONITOR = "multi_monitor"
    GPU_ACCELERATION = "gpu_acceleration"


class CpuBrandPref(StrEnum):
    INTEL = "intel"
    AMD = "amd"
    NONE = "none"


class GpuBrandPref(StrEnum):
    NVIDIA = "nvidia"
    AMD = "amd"
    NONE = "none"


class CaseSizePref(StrEnum):
    ITX = "itx"
    MATX = "matx"
    ATX = "atx"
    NONE = "none"


class CoolerPreference(StrEnum):
    AUTO = "auto"
    PREFER_INDEPENDENT = "prefer_independent"
    PREFER_STOCK_IF_POSSIBLE = "prefer_stock_if_possible"


class ParseStatus(StrEnum):
    PENDING = "pending"
    PARSED = "parsed"
    FAILED = "failed"
    NO_BUILD = "no_build"


class CommentType(StrEnum):
    PUSH = "推"
    BOO = "噓"
    ARROW = "→"


class Sentiment(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"
    UNKNOWN = "unknown"


class EvidenceSourceType(StrEnum):
    FORUM_POST = "forum_post"
    FORUM_COMMENT = "forum_comment"
    SPEC = "spec"
    PRICE = "price"


class RuleStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    WARNING = "warning"
    NOT_VERIFIED = "not_verified"


class RuleSeverity(StrEnum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class SelectionNote(StrEnum):
    FORUM_BACKED = "forum_backed"
    SPEC_BASED = "spec_based"
    FALLBACK = "fallback"
    INTEGRATED_GRAPHICS = "integrated_graphics"


class ExtractedBy(StrEnum):
    REGEX = "regex"
    LLM = "llm"
    MIXED = "mixed"


class GpuTier(StrEnum):
    ENTRY = "entry"
    MID = "mid"
    HIGH = "high"
    FLAGSHIP = "flagship"


class RamGen(StrEnum):
    DDR4 = "ddr4"
    DDR5 = "ddr5"


class FormFactor(StrEnum):
    ITX = "itx"
    MATX = "matx"
    ATX = "atx"


class Interface(StrEnum):
    SATA = "sata"
    NVME = "nvme"
