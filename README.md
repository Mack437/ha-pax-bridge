# Pax Bridge

Talk to Pax through Home Assistant Assist.

Pax (Melvin's Muse assistant) has no public API, so this add-on relays
utterances asynchronously:

1. You speak to Assist: "Pax, what's on my schedule tomorrow?"
2. A conversation-trigger automation POSTs the sentence to this add-on
   (`/ask`), which queues it and immediately acks ("Asking Pax…").
3. Pax's watcher polls `/queue` (long-poll) through the Cloudflare tunnel,
   wakes Pax, and Pax posts the answer to `/reply`.
4. The add-on speaks the answer with HA TTS and also creates a persistent
   notification so nothing is lost.

Expect roughly a minute per exchange — this is a relay, not a real-time
conversation agent.

## Setup

1. Install the add-on and start it. If no token is set in the configuration,
   the add-on generates one and prints it in the Log tab. Give that token
   to Pax.
2. Set `media_player_entity` to the speaker Pax should answer on
   (and `tts_entity` if your TTS entity is not `tts.piper`).
3. Add a tunnel public hostname (e.g. `pax.example.com`) pointing to
   `http://homeassistant:8791`.
4. In `configuration.yaml`, add the REST command:

   ```yaml
   rest_command:
     pax_ask:
       url: "http://127.0.0.1:8791/ask"
       method: post
       headers:
         Authorization: "Bearer YOUR_TOKEN"
         Content-Type: "application/json"
       payload: '{"text": "{{ text }}"}'
   ```

5. Create an automation with conversation triggers
   ("Pax {query}", "ask Pax {query}", "hey Pax {query}") that calls
   `rest_command.pax_ask` with `text: "{{ trigger.slots.query }}"` and then
   `set_conversation_response: "Asking Pax. Give me a moment."`.

## Security

Every endpoint except `/health` requires the shared token. The queue holds
your utterances and Pax's replies on your own HA machine (`/data`).
