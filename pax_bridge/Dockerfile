ARG BUILD_FROM=alpine:3.21
FROM ${BUILD_FROM}

RUN apk add --no-cache python3

COPY bridge.py /bridge.py
COPY integration /integration
COPY run.sh /run.sh
RUN chmod +x /run.sh

LABEL \
    org.opencontainers.image.title="Pax Bridge" \
    org.opencontainers.image.description="Relay Home Assistant Assist utterances to Pax and speak the replies" \
    org.opencontainers.image.source="https://github.com/Mack437/ha-pax-bridge" \
    org.opencontainers.image.licenses="MIT"

CMD ["/run.sh"]
