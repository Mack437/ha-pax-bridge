# Pax Bridge

Relay Home Assistant Assist utterances to Pax and speak the replies.

## Configuration

- **token**: Shared secret for the bridge API. Leave empty and the add-on
  generates one (shown in the Log tab on first start). Give it to Pax.
- **port**: Port the bridge listens on (default 8791).
- **tts_entity**: Text-to-speech entity used to speak replies
  (default `tts.piper`).
- **media_player_entity**: Speaker Pax answers on. Leave empty to get
  replies as persistent notifications only.

## How it works

An Assist conversation-trigger automation sends your sentence to `/ask`.
Pax's watcher polls `/queue`, Pax composes an answer and posts it to
`/reply`, and the add-on speaks it. Replies also appear as persistent
notifications in Home Assistant.

Expect about a minute per exchange.

## Device control (v1.2.0)

Pax can also act on devices directly, using the same bridge token:

- `POST /service` with `{"domain": "light", "service": "turn_on",
  "data": {"entity_id": "light.example"}}` calls an allowlisted Home
  Assistant service (lights, switches, buttons, scenes, media players,
  climate, covers, locks, alarm panels, and similar everyday domains).
  Anything outside the allowlist — `shell_command`,
  `homeassistant.restart`, `hassio`, `backup`, `recorder`, ... — is
  rejected with 403. Entity-targeted calls must name entities of the
  matching domain. Every call is written to the add-on log.
- `GET /state?entity_id=light.example` returns one entity's state.
- `GET /states?domain=light` lists entity ids, states, and names.

All endpoints except `/health` require the bridge token
(`Authorization: Bearer <token>` or `X-Pax-Token: <token>`).
