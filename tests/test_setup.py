from importlib import import_module
from importlib.metadata import version

import pytest


@pytest.mark.parametrize("feature", ["review", "daily_summary", "notification"])
def test_feature_package_is_importable(feature: str) -> None:
    assert version("aepisode-ai")
    assert import_module(f"aepisode_ai.{feature}")
