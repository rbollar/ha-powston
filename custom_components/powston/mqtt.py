"""Integration-owned MQTT client for Powston's broker.

Powston prefers MQTT: every inverter publishes a JSON snapshot roughly once a
minute to ``<prefix>/powston/inverter_<id>/state``. The broker also carries the
site's price-threshold sensors under ``<prefix>/homeassistant/sensor/<name>/state``
and the shared AEMO spot price under ``aemo/<STATE>/price``.

This client is independent of Home Assistant's own MQTT integration, so it works
for people who already use that single MQTT config entry for a local broker.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import json
import logging
import re
import ssl
from typing import Any

import aiomqtt

from homeassistant.core import HomeAssistant, callback

_LOGGER = logging.getLogger(__name__)

_INVERTER_RE = re.compile(r"inverter_(\d+)")
_MAX_BACKOFF = 300


class PowstonMqttNotConnected(Exception):
    """Raised when a publish is attempted while disconnected."""


class PowstonMqtt:
    """Background task holding one connection to mqtt.powston.com."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        host: str,
        port: int,
        tls: bool,
        username: str,
        password: str,
        prefix: str,
        nem_state: str | None,
        client_id: str,
        on_inverter: Callable[[int, dict[str, Any]], None],
        on_site_value: Callable[[str, str], None],
        on_status: Callable[[bool], None],
    ) -> None:
        self._hass = hass
        self._host = host
        self._port = port
        self._tls = tls
        self._username = username
        self._password = password
        self._prefix = prefix.strip("/")
        self._nem_state = (nem_state or "").upper() or None
        self._client_id = client_id
        self._on_inverter = on_inverter
        self._on_site_value = on_site_value
        self._on_status = on_status
        self._client: aiomqtt.Client | None = None
        self._task: asyncio.Task | None = None
        self.connected = False

    @property
    def prefix(self) -> str:
        return self._prefix

    @property
    def topics(self) -> list[str]:
        topics = [
            f"{self._prefix}/powston/+/state",
            f"{self._prefix}/homeassistant/sensor/+/state",
        ]
        if self._nem_state:
            topics.append(f"aemo/{self._nem_state}/price")
        return topics

    async def async_start(self) -> None:
        if self._task is None:
            self._task = self._hass.async_create_background_task(
                self._run(), name=f"powston-mqtt-{self._client_id}"
            )

    async def async_stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def async_publish(self, topic: str, payload: str, *, retain: bool = True) -> None:
        if self._client is None or not self.connected:
            raise PowstonMqttNotConnected("Not connected to the Powston MQTT broker")
        await self._client.publish(topic, payload, retain=retain, qos=0)

    async def _run(self) -> None:
        backoff = 5
        tls_context: ssl.SSLContext | None = None
        if self._tls:
            # Loading the system CA bundle is blocking I/O.
            tls_context = await self._hass.async_add_executor_job(ssl.create_default_context)
        while True:
            try:
                async with aiomqtt.Client(
                    hostname=self._host,
                    port=self._port,
                    username=self._username,
                    password=self._password,
                    tls_context=tls_context,
                    identifier=self._client_id,
                    keepalive=60,
                ) as client:
                    self._client = client
                    self._set_status(True)
                    backoff = 5
                    for topic in self.topics:
                        await client.subscribe(topic)
                    _LOGGER.debug("Subscribed to %s", self.topics)
                    async for message in client.messages:
                        self._handle(message)
            except asyncio.CancelledError:
                raise
            except aiomqtt.MqttError as err:
                _LOGGER.warning("Powston MQTT connection lost (%s); retrying in %ss", err, backoff)
            except Exception:
                _LOGGER.exception("Unexpected Powston MQTT error; retrying in %ss", backoff)
            finally:
                self._client = None
                self._set_status(False)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, _MAX_BACKOFF)

    @callback
    def _set_status(self, connected: bool) -> None:
        if connected != self.connected:
            self.connected = connected
            self._on_status(connected)

    @callback
    def _handle(self, message: aiomqtt.Message) -> None:
        topic = message.topic.value
        payload = message.payload
        if isinstance(payload, bytes | bytearray):
            text = payload.decode("utf-8", errors="replace")
        else:
            text = str(payload)
        parts = topic.split("/")

        if parts[0] == "aemo" and len(parts) == 3 and parts[2] == "price":
            self._on_site_value("aemo_price", text)
            return

        if not topic.startswith(f"{self._prefix}/"):
            return
        rel = topic[len(self._prefix) + 1 :].split("/")

        if len(rel) == 3 and rel[0] == "powston" and rel[2] == "state":
            match = _INVERTER_RE.fullmatch(rel[1])
            if not match:
                return
            try:
                data = json.loads(text)
            except ValueError:
                _LOGGER.debug("Ignoring non-JSON payload on %s", topic)
                return
            if isinstance(data, dict):
                self._on_inverter(int(match.group(1)), data)
            return

        if len(rel) == 4 and rel[0] == "homeassistant" and rel[1] == "sensor" and rel[3] == "state":
            self._on_site_value(rel[2], text)
