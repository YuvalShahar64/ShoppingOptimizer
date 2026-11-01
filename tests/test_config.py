import json

import pytest
from pydantic import ValidationError

from src.config import CONFIG_PATH, PROJECT_ROOT, load_settings, settings
from src.chains import CHAINS
from src.pipeline.updater import SupermarketDataPipeline


def test_config_json_loads_with_expected_sections():
    assert settings.scraper.target_chains == ["RamiLevy", "Shufersal"]
    assert "מותג פרטי" in settings.scraper.private_label_keywords
    assert settings.optimizer.delivery["Shufersal"].fee == 35.9


def test_every_target_chain_is_supported_by_the_pipeline():
    assert set(settings.scraper.target_chains) <= set(CHAINS)


def test_relative_output_directory_resolves_against_project_root():
    assert settings.scraper.output_path == PROJECT_ROOT / settings.scraper.output_directory
    assert SupermarketDataPipeline().output_dir == str(PROJECT_ROOT / settings.scraper.output_directory)


def test_misspelled_config_key_is_rejected(tmp_path):
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    config["optimizer"]["max_price_age_day"] = config["optimizer"].pop("max_price_age_days")
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValidationError):
        load_settings(path)


def write_config(tmp_path, change):
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    change(config)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def test_every_target_chain_needs_delivery_terms(tmp_path):
    path = write_config(tmp_path, lambda c: c["optimizer"]["delivery"].pop("Shufersal"))

    with pytest.raises(ValidationError, match="no entry for target chains"):
        load_settings(path)


def test_delivery_terms_must_be_valid(tmp_path):
    path = write_config(tmp_path, lambda c: c["optimizer"]["delivery"]["RamiLevy"].update(fee=-1))

    with pytest.raises(ValidationError):
        load_settings(path)


def test_cart_address_is_optional_but_complete_when_given(tmp_path):
    assert load_settings(write_config(tmp_path, lambda c: c["cart"].update(address=None))).cart.address is None

    full = {"city": "באר שבע", "street": "יעקב כהן", "number": "10"}
    assert load_settings(write_config(tmp_path, lambda c: c["cart"].update(address=full))).cart.address.number == "10"

    with pytest.raises(ValidationError):
        load_settings(write_config(tmp_path, lambda c: c["cart"].update(address={"city": "באר שבע", "street": ""})))
