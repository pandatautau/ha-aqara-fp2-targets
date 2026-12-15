from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def fake_frontend_and_http(hass):
    """The test env has no built frontend: stand in for frontend and http."""
    registered = []

    async def http_setup(hass, config):
        hass.http = MagicMock()
        hass.http.async_register_static_paths = AsyncMock(side_effect=registered.extend)
        return True

    with patch("homeassistant.components.frontend.async_setup", AsyncMock(return_value=True)), \
            patch("homeassistant.components.http.async_setup", http_setup), \
            patch("custom_components.aqara_fp2_targets.add_extra_js_url") as extra:
        yield {"static": registered, "extra_js": extra}
