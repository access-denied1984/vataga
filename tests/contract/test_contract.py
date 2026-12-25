"""Every example of `product/contract/` is a test, once for each engine that may serve a machine (`stand.SERVING`)."""
from pathlib import Path

import pytest
from pytest_bdd import scenarios
from pytest_bdd.utils import CONFIG_STACK

from tests.contract.stand import SERVING

CONTRACT = Path(__file__).resolve().parents[2] / "product" / "contract"
pytestmark = pytest.mark.contract


@pytest.fixture(autouse=True, params=SERVING, ids=lambda one: one.__name__)
def implementation(request):
    return request.param


if CONFIG_STACK:       # a plain import binds nothing
    scenarios(*(str(path) for path in sorted(CONTRACT.rglob("*.feature"))), features_base_dir=str(CONTRACT))
