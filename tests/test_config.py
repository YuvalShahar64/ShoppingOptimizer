import json

import pytest
from pydantic import ValidationError

from src.config import CONFIG_PATH, PROJECT_ROOT, load_settings, settings
from src.optimizer.core import optimize_basket
from src.pipeline.updater import CHAIN_PACKAGE_NAMES, SupermarketDataPipeline


def test_config_json_loads_with_expected_sections():
    assert settings.scraper.target_chains == ["RamiLevy", "Shufersal"]
    assert "מותג פרטי" in settings.scraper.private_label_keywords
    assert settings.optimizer.default_delivery_fee == 30.0


def test_every_target_chain_is_supported_by_the_pipeline():
    assert set(settings.scraper.target_chains) <= set(CHAIN_PACKAGE_NAMES)


def test_relative_output_directory_resolves_against_project_root():
    assert settings.scraper.output_path == PROJECT_ROOT / settings.scraper.output_directory
    assert SupermarketDataPipeline().output_dir == str(PROJECT_ROOT / settings.scraper.output_directory)


def test_misspelled_config_key_is_rejected(tmp_path):
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    config["optimizer"]["default_delivery_fe"] = config["optimizer"].pop("default_delivery_fee")
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValidationError):
        load_settings(path)


def test_optimizer_uses_configured_delivery_fee_by_default():
    result = optimize_basket(["Milk"], ["a"], {"Milk": {"a": 5.0}})

    assert result["summary"]["total_delivery_fee"] == settings.optimizer.default_delivery_fee
