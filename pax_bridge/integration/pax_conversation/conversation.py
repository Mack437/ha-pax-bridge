"""Pax conversation agent.

Local Home Assistant intents (device control, timers, state questions) are
handled instantly by the built-in agent. Anything it cannot match is
forwarded to the Pax Bridge add-on, which queues it for Pax; Pax's reply is
spoken by the bridge and shown as a notification.
"""

import logging

from homeassistant.components import conversation
from homeassistant.components.conversation import (
    ConversationEntity,
    ConversationInput,
    ConversationResult,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_TOKEN, CONF_URL

_LOGGER = logging.getLogger(__name__)

ACK_TEXT = "Asking Pax. Give me a moment."
FAIL_TEXT = "I couldn't reach Pax just now."

try:
    from homeassistant.components.conversation.const import MATCH_ALL
except Exception:  # noqa: BLE001
    MATCH_ALL = "*"

HOME_ASSISTANT_AGENT = getattr(
    conversation, "HOME_ASSISTANT_AGENT", "conversation.home_assistant"
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the Pax conversation entity."""
    async_add_entities([PaxConversationEntity(entry)])


class PaxConversationEntity(ConversationEntity):
    """Conversation agent that forwards unmatched input to Pax."""

    _attr_has_entity_name = True
    _attr_name = "Pax"

    def __init__(self, entry: ConfigEntry) -> None:
        """Initialize the entity."""
        self._entry = entry
        self._attr_unique_id = entry.entry_id

    @property
    def supported_languages(self) -> list[str] | str:
        """Return supported languages."""
        return MATCH_ALL

    async def async_process(self, user_input: ConversationInput) -> ConversationResult:
        """Process a conversation input."""
        local_result = await self._async_try_local(user_input)
        if local_result is not None:
            return local_result
        return await self._async_forward_to_pax(user_input)

    async def _async_try_local(
        self, user_input: ConversationInput
    ) -> ConversationResult | None:
        """Let the built-in agent handle local intents; None means no match."""
        try:
            result = await conversation.async_converse(
                self.hass,
                text=user_input.text,
                conversation_id=user_input.conversation_id,
                context=user_input.context,
                language=user_input.language,
                agent_id=HOME_ASSISTANT_AGENT,
                device_id=user_input.device_id,
                satellite_id=user_input.satellite_id,
            )
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Local intent handling failed; forwarding to Pax")
            return None
        response = result.response
        if (
            response.response_type == intent.IntentResponseType.ERROR
            and response.error_code == intent.IntentResponseErrorCode.NO_INTENT_MATCH
        ):
            return None
        return result

    async def _async_forward_to_pax(
        self, user_input: ConversationInput
    ) -> ConversationResult:
        """Queue the utterance with the Pax Bridge add-on."""
        url = self._entry.data[CONF_URL].rstrip("/")
        token = self._entry.data[CONF_TOKEN]
        response = intent.IntentResponse(language=user_input.language)
        session = async_get_clientsession(self.hass)
        try:
            async with session.post(
                f"{url}/ask",
                json={"text": user_input.text},
                headers={"Authorization": f"Bearer {token}"},
                timeout=15,
            ) as resp:
                if resp.status == 200:
                    response.async_set_speech(ACK_TEXT)
                else:
                    _LOGGER.error("Pax Bridge returned HTTP %s", resp.status)
                    response.async_set_speech(FAIL_TEXT)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Pax Bridge unreachable")
            response.async_set_speech(FAIL_TEXT)
        return ConversationResult(
            response=response, conversation_id=user_input.conversation_id
        )
