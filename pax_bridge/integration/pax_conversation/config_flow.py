"""Config flow for the Pax conversation integration."""

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_TOKEN, CONF_URL, DEFAULT_URL, DOMAIN


class PaxConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Pax."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        errors = {}
        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            session = async_get_clientsession(self.hass)
            try:
                async with session.get(
                    f"{url}/status",
                    headers={"Authorization": f"Bearer {user_input[CONF_TOKEN]}"},
                    timeout=10,
                ) as resp:
                    if resp.status == 200:
                        return self.async_create_entry(
                            title="Pax",
                            data={CONF_URL: url, CONF_TOKEN: user_input[CONF_TOKEN]},
                        )
                    errors["base"] = (
                        "invalid_auth" if resp.status == 401 else "cannot_connect"
                    )
            except Exception:  # noqa: BLE001 - any failure means unreachable
                errors["base"] = "cannot_connect"

        schema = vol.Schema(
            {
                vol.Required(CONF_URL, default=DEFAULT_URL): str,
                vol.Required(CONF_TOKEN): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
