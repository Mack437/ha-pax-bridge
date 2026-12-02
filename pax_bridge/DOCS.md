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
