"""Round-trip and integrity checks for Pydantic schemas in pc_agent.models."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from pc_agent.models import (
    Build,
    BudgetWarning,
    CaseSizePref,
    CaseSpec,
    CommentType,
    CompatibilityCheck,
    CompatibilityReport,
    Component,
    ComponentType,
    CoolerPreference,
    CoolerSpec,
    CoolerStatus,
    CpuBrandPref,
    CpuSpec,
    DiscreteGpuNeed,
    Evidence,
    EvidenceSourceType,
    ExtractedBuild,
    ExtractedBy,
    ExtractedItem,
    FormFactor,
    ForumComment,
    ForumPost,
    ForumScore,
    GpuBrandPref,
    GpuMode,
    GpuSpec,
    GpuTier,
    Interface,
    MbSpec,
    ParseStatus,
    PsuSpec,
    RamGen,
    RamSpec,
    RecommendationReport,
    RuleSeverity,
    RuleStatus,
    ScoredComponent,
    SelectionNote,
    Sentiment,
    SsdSpec,
    Usage,
    UserRequirement,
)


# ---------------------------------------------------------------------------
# Fixtures: minimal valid instances we can reuse.
# ---------------------------------------------------------------------------

def _cpu_component() -> Component:
    return Component(
        id="cpu_amd_ryzen_5_7500f",
        type=ComponentType.CPU,
        brand="AMD",
        model="Ryzen 5 7500F",
        aliases=["R5 7500F", "7500F"],
        spec=CpuSpec(
            socket="AM5",
            tdp_w=65,
            cores=6,
            threads=12,
            has_igpu=False,
            stock_cooler_included=False,
        ),
        seed_price_twd=5990,
    )


def _gpu_component() -> Component:
    return Component(
        id="gpu_nvidia_rtx_4070",
        type=ComponentType.GPU,
        brand="NVIDIA",
        model="RTX 4070",
        spec=GpuSpec(
            vram_gb=12,
            tdp_w=200,
            length_mm=270,
            power_connector="12VHPWR",
            tier=GpuTier.HIGH,
        ),
        seed_price_twd=18900,
    )


def _user_requirement() -> UserRequirement:
    return UserRequirement(
        budget_twd=40000,
        usage=Usage.GAMING,
        raw_input="預算四萬，主要打遊戲",
    )


# ---------------------------------------------------------------------------
# UserRequirement
# ---------------------------------------------------------------------------

def test_user_requirement_defaults():
    req = _user_requirement()
    assert req.budget_twd == 40000
    assert req.usage is Usage.GAMING
    assert req.discrete_gpu_needs == []
    assert req.cpu_brand_pref is CpuBrandPref.NONE
    assert req.gpu_brand_pref is GpuBrandPref.NONE
    assert req.case_size_pref is CaseSizePref.NONE
    assert req.cooler_preference is CoolerPreference.AUTO
    assert req.needs_peripherals is False


def test_user_requirement_roundtrip():
    req = UserRequirement(
        budget_twd=50000,
        usage=Usage.OFFICE,
        discrete_gpu_needs=[DiscreteGpuNeed.VIDEO_EDITING, DiscreteGpuNeed.AI_CUDA],
        cpu_brand_pref=CpuBrandPref.AMD,
        prefer_quiet=True,
        raw_input="office plus light editing",
    )
    blob = req.model_dump_json()
    restored = UserRequirement.model_validate_json(blob)
    assert restored == req


def test_user_requirement_rejects_zero_budget():
    with pytest.raises(ValidationError):
        UserRequirement(budget_twd=0, usage=Usage.GAMING, raw_input="x")


def test_user_requirement_rejects_extra_field():
    with pytest.raises(ValidationError):
        UserRequirement(
            budget_twd=30000,
            usage=Usage.GAMING,
            raw_input="x",
            unknown_field="oops",
        )


# ---------------------------------------------------------------------------
# Component + discriminated-union spec
# ---------------------------------------------------------------------------

def test_component_cpu_roundtrip_preserves_spec_subtype():
    cpu = _cpu_component()
    blob = cpu.model_dump_json()
    restored = Component.model_validate_json(blob)
    assert restored == cpu
    assert isinstance(restored.spec, CpuSpec)


def test_component_gpu_roundtrip_preserves_spec_subtype():
    gpu = _gpu_component()
    restored = Component.model_validate_json(gpu.model_dump_json())
    assert isinstance(restored.spec, GpuSpec)
    assert restored.spec.tier is GpuTier.HIGH


def test_component_type_kind_mismatch_raises():
    # type says CPU but spec is GpuSpec → validator should reject.
    with pytest.raises(ValidationError):
        Component(
            id="bad_mix",
            type=ComponentType.CPU,
            brand="x",
            model="x",
            spec=GpuSpec(
                vram_gb=12,
                tdp_w=200,
                length_mm=270,
                power_connector="12VHPWR",
                tier=GpuTier.MID,
            ),
        )


def test_component_discriminator_dispatches_from_dict():
    raw = {
        "id": "ram_kingston_fury_32g",
        "type": "ram",
        "brand": "Kingston",
        "model": "Fury Beast 32GB",
        "spec": {
            "kind": "ram",
            "gen": "ddr5",
            "capacity_gb": 32,
            "speed_mhz": 6000,
            "modules": 2,
        },
    }
    c = Component.model_validate(raw)
    assert isinstance(c.spec, RamSpec)
    assert c.spec.gen is RamGen.DDR5


def test_all_eight_specs_roundtrip():
    mb = MbSpec(
        socket="AM5",
        form_factor=FormFactor.ATX,
        ram_gen=RamGen.DDR5,
        ram_slots=4,
        m2_slots=3,
        chipset="B650",
    )
    ssd = SsdSpec(capacity_gb=1000, interface=Interface.NVME, read_mb_s=7000)
    psu = PsuSpec(wattage=750, efficiency="80+ Gold", modular_bool=True)
    case = CaseSpec(
        form_factor_support=[FormFactor.ATX, FormFactor.MATX],
        max_gpu_length_mm=360,
        max_cooler_height_mm=165,
    )
    cooler = CoolerSpec(
        socket_support=["AM4", "AM5", "LGA1700"],
        tdp_rating_w=180,
        height_mm=158,
        noise_db=27.5,
    )
    for spec, comp_type in [
        (mb, ComponentType.MB),
        (ssd, ComponentType.SSD),
        (psu, ComponentType.PSU),
        (case, ComponentType.CASE),
        (cooler, ComponentType.COOLER),
    ]:
        c = Component(id=f"x_{comp_type.value}", type=comp_type, brand="b", model="m", spec=spec)
        restored = Component.model_validate_json(c.model_dump_json())
        assert restored == c


# ---------------------------------------------------------------------------
# ForumPost / ForumComment / ExtractedBuild
# ---------------------------------------------------------------------------

def test_forum_post_requires_posted_at_and_defaults_crawled_at():
    # posted_at omitted → should fail.
    with pytest.raises(ValidationError):
        ForumPost(
            id="p1",
            board="PC_Shopping",
            author="u",
            title="t",
            body_text="b",
            url="https://example.com",
        )
    post = ForumPost(
        id="p1",
        board="PC_Shopping",
        author="u",
        title="t",
        posted_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
        body_text="b",
        url="https://example.com",
    )
    assert post.parse_status is ParseStatus.PENDING
    assert post.crawled_at.tzinfo is not None  # defaulted to UTC now
    restored = ForumPost.model_validate_json(post.model_dump_json())
    assert restored == post


def test_forum_comment_requires_commented_at():
    with pytest.raises(ValidationError):
        ForumComment(
            id="c1",
            post_id="p1",
            author="u",
            text="推 7500F 香",
            comment_type=CommentType.PUSH,
        )
    c = ForumComment(
        id="c1",
        post_id="p1",
        author="u",
        commented_at=datetime(2026, 5, 2, tzinfo=timezone.utc),
        text="推 7500F 香",
        comment_type=CommentType.PUSH,
        sentiment=Sentiment.POSITIVE,
        has_reasoning=False,
    )
    assert ForumComment.model_validate_json(c.model_dump_json()) == c


def test_extracted_build_roundtrip():
    eb = ExtractedBuild(
        id="eb1",
        post_id="p1",
        budget_twd=40000,
        usage_label="遊戲機",
        items={
            ComponentType.CPU: ExtractedItem(
                component_id="cpu_amd_ryzen_5_7500f",
                raw_text="CPU: R5 7500F",
                price_twd=5990,
                confidence=0.95,
            ),
            ComponentType.GPU: ExtractedItem(
                raw_text="GPU: 不確定型號",
                confidence=0.2,
            ),
        },
        extracted_by=ExtractedBy.MIXED,
        schema_valid=True,
    )
    assert ExtractedBuild.model_validate_json(eb.model_dump_json()) == eb


# ---------------------------------------------------------------------------
# ForumScore / ScoredComponent
# ---------------------------------------------------------------------------

def test_forum_score_roundtrip_and_defaults_computed_at():
    fs = ForumScore(
        component_id="cpu_amd_ryzen_5_7500f",
        positive_score=0.7,
        negative_score=0.1,
        controversy_score=0.14,
        evidence_count=12,
        recency_score=0.9,
        final_forum_score=0.55,
    )
    assert fs.computed_at.tzinfo is not None
    assert ForumScore.model_validate_json(fs.model_dump_json()) == fs


def test_scored_component_roundtrip():
    sc = ScoredComponent(
        component=_cpu_component(),
        value_score=0.8,
        usage_match_score=0.9,
        forum_score=0.55,
        budget_fit_score=0.7,
        preference_match_score=0.3,
        total_score=0.72,
    )
    assert ScoredComponent.model_validate_json(sc.model_dump_json()) == sc


def test_forum_score_rejects_out_of_range():
    with pytest.raises(ValidationError):
        ForumScore(
            component_id="x",
            positive_score=1.5,  # > 1.0
            negative_score=0.0,
            controversy_score=0.0,
            evidence_count=0,
            recency_score=0.0,
            final_forum_score=0.0,
        )


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def test_build_office_igpu_mode_allows_none_gpu():
    build = Build(
        items={
            ComponentType.CPU: _cpu_component(),
            ComponentType.GPU: None,
        },
        gpu_mode=GpuMode.INTEGRATED,
        cooler_status=CoolerStatus.STOCK_INCLUDED,
        total_price_twd=25000,
        budget_utilization=0.83,
        budget_warning=BudgetWarning.LOW_UTILIZATION,
    )
    restored = Build.model_validate_json(build.model_dump_json())
    assert restored == build
    assert restored.items[ComponentType.GPU] is None


def test_build_gaming_with_discrete_gpu_roundtrip():
    build = Build(
        items={
            ComponentType.CPU: _cpu_component(),
            ComponentType.GPU: _gpu_component(),
        },
        gpu_mode=GpuMode.DISCRETE,
        cooler_status=CoolerStatus.INDEPENDENT,
        total_price_twd=39000,
        budget_utilization=0.97,
    )
    assert Build.model_validate_json(build.model_dump_json()) == build


# ---------------------------------------------------------------------------
# Compatibility
# ---------------------------------------------------------------------------

def test_compatibility_report_roundtrip():
    report = CompatibilityReport(
        checks=[
            CompatibilityCheck(
                rule_id="R1",
                rule_name="cpu_mb_socket",
                status=RuleStatus.PASS,
                severity=RuleSeverity.CRITICAL,
                message="AM5 socket matches.",
                related_components=["cpu_amd_ryzen_5_7500f", "mb_msi_b650"],
            ),
            CompatibilityCheck(
                rule_id="W1",
                rule_name="gpu_length_vs_case",
                status=RuleStatus.NOT_VERIFIED,
                severity=RuleSeverity.WARNING,
                message="GPU length / case clearance not verified in MVP.",
            ),
        ],
        has_critical_error=False,
        has_warning=True,
        not_verified_count=1,
    )
    assert CompatibilityReport.model_validate_json(report.model_dump_json()) == report


# ---------------------------------------------------------------------------
# Evidence + RecommendationReport
# ---------------------------------------------------------------------------

def test_evidence_timestamp_is_not_auto_defaulted():
    ev = Evidence(
        source_type=EvidenceSourceType.FORUM_POST,
        source_ref="https://www.ptt.cc/bbs/PC_Shopping/M.xxx.html",
        snippet="這顆 C/P 值不錯",
        weight=0.7,
    )
    assert ev.timestamp is None
    restored = Evidence.model_validate_json(ev.model_dump_json())
    assert restored == ev


def test_recommendation_report_roundtrip():
    rr = RecommendationReport(
        user_requirement=_user_requirement(),
        build=Build(
            items={
                ComponentType.CPU: _cpu_component(),
                ComponentType.GPU: _gpu_component(),
            },
            gpu_mode=GpuMode.DISCRETE,
            cooler_status=CoolerStatus.INDEPENDENT,
            total_price_twd=39000,
            budget_utilization=0.97,
        ),
        compatibility=CompatibilityReport(
            checks=[],
            has_critical_error=False,
            has_warning=False,
            not_verified_count=0,
        ),
        per_item_explanation={
            ComponentType.CPU: "6 核心 12 緒，遊戲表現足夠且功耗低。",
            ComponentType.GPU: "12GB VRAM，1440p 高設定遊戲流暢。",
        },
        overall_summary="預算內接近滿配的遊戲機。",
        evidences={
            ComponentType.CPU: [
                Evidence(
                    source_type=EvidenceSourceType.FORUM_COMMENT,
                    weight=0.8,
                )
            ],
        },
        selection_notes={
            ComponentType.CPU: SelectionNote.FORUM_BACKED,
            ComponentType.GPU: SelectionNote.FORUM_BACKED,
        },
    )
    assert rr.generated_at.tzinfo is not None
    restored = RecommendationReport.model_validate_json(rr.model_dump_json())
    assert restored == rr
