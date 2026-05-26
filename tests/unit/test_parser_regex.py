"""Unit tests for Parser L1 (regex menu extraction)."""

from __future__ import annotations

from pathlib import Path

import pc_agent.parser as parser_pkg
from pc_agent.models.enums import ComponentType
from pc_agent.parser.regex_parser import extract_items_from_body


# ---------------------------------------------------------------------------
# Standard menu extraction
# ---------------------------------------------------------------------------

STANDARD_MENU = """
預算 50k 遊戲機

CPU: Intel Core i5-14400F - 6200
GPU: RTX 4070 - 18000
MB: MSI PRO B760-A WiFi - 4200
RAM: Kingston FURY 32GB DDR5-6000 - 3200
SSD: Samsung 980 1TB - 2300
PSU: Seasonic Focus GX-650 - 2500
CASE: Phanteks Eclipse P400A - 2500
COOLER: DeepCool AK620 - 1900

謝謝指教!
"""

CHINESE_MENU = """
預算 30k 文書

處理器: Intel Core i5-13400
顯卡: 內顯即可
主機板: B760
記憶體: 16GB DDR5
儲存: 1TB NVMe
電源: 550W Bronze
機殼: 平價 ATX
散熱: 風冷
"""

MIXED_LABEL_MENU = """
CPU (中央處理器)：Intel Core i5-13400 $6,800
VGA (顯示卡)：MSI RTX 4070 GAMING X TRIO 22000元
M/B (主機板): MSI B650 Tomahawk
"""


def test_parse_standard_menu_extracts_all_eight_categories():
    items = extract_items_from_body(STANDARD_MENU)
    assert set(items.keys()) == {
        ComponentType.CPU, ComponentType.GPU, ComponentType.MB, ComponentType.RAM,
        ComponentType.SSD, ComponentType.PSU, ComponentType.CASE, ComponentType.COOLER,
    }
    assert items[ComponentType.CPU].raw_text == "Intel Core i5-14400F"
    assert items[ComponentType.CPU].price_twd == 6200
    assert items[ComponentType.GPU].price_twd == 18000
    assert items[ComponentType.COOLER].price_twd == 1900


def test_parse_chinese_labels_recognised():
    items = extract_items_from_body(CHINESE_MENU)
    assert ComponentType.CPU in items
    assert "i5-13400" in items[ComponentType.CPU].raw_text
    assert ComponentType.GPU in items
    assert items[ComponentType.GPU].raw_text == "內顯即可"
    assert ComponentType.MB in items
    assert ComponentType.RAM in items
    assert ComponentType.SSD in items
    assert ComponentType.PSU in items
    assert ComponentType.CASE in items
    assert ComponentType.COOLER in items


def test_parse_extracts_price_with_dollar_sign_and_comma():
    items = extract_items_from_body(MIXED_LABEL_MENU)
    assert items[ComponentType.CPU].price_twd == 6800
    assert items[ComponentType.GPU].price_twd == 22000


def test_parse_handles_full_width_colon():
    body = "CPU：Intel Core i5-14400F"
    items = extract_items_from_body(body)
    assert ComponentType.CPU in items
    assert items[ComponentType.CPU].raw_text == "Intel Core i5-14400F"


def test_parse_first_occurrence_wins_per_category():
    body = """
CPU: i5-13400
CPU: this is just commentary
"""
    items = extract_items_from_body(body)
    assert items[ComponentType.CPU].raw_text == "i5-13400"


def test_parse_missing_categories_leave_items_dict_smaller():
    body = "CPU: i5-13400\nGPU: RTX 4060\n"
    items = extract_items_from_body(body)
    assert set(items.keys()) == {ComponentType.CPU, ComponentType.GPU}


def test_parse_no_menu_lines_returns_empty_dict():
    body = """
這篇不是菜單文，只是想問
有人推薦 50k 預算的組合嗎？
"""
    items = extract_items_from_body(body)
    assert items == {}


def test_parse_does_not_crash_on_empty_body():
    assert extract_items_from_body("") == {}


def test_parse_ignores_obviously_non_price_numbers():
    # Trailing tiny number (e.g. quantity '1') must not be picked up as price.
    items = extract_items_from_body("CPU: i5-13400 1")
    assert items[ComponentType.CPU].price_twd is None
    assert items[ComponentType.CPU].raw_text == "i5-13400 1"


def test_parse_extracts_hdd_under_ssd_category():
    body = "HDD: WD 4TB 藍標"
    items = extract_items_from_body(body)
    assert ComponentType.SSD in items
    assert "4TB" in items[ComponentType.SSD].raw_text


# ---------------------------------------------------------------------------
# Import hygiene
# ---------------------------------------------------------------------------

def test_parser_package_has_no_forbidden_imports():
    forbidden = (
        "pc_agent.builder",
        "pc_agent.scoring",
        "pc_agent.compatibility",
        "pc_agent.llm",
        "pc_agent.agents",
        "pc_agent.orchestrator",
        "pc_agent.crawler",
        "anthropic",
        "openai",
        "requests",
        "httpx",
        "hermes",
    )
    pkg_dir = Path(parser_pkg.__file__).parent
    offenders: list[str] = []
    for f in pkg_dir.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        for needle in forbidden:
            if f"import {needle}" in text or f"from {needle}" in text:
                offenders.append(f"{f.name} imports forbidden {needle!r}")
    assert not offenders, offenders
