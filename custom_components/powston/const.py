"""Constants for the Powston integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "powston"

API_BASE: Final = "https://app.powston.com/api"
APP_URL: Final = "https://app.powston.com"

DEFAULT_MQTT_HOST: Final = "mqtt.powston.com"
DEFAULT_MQTT_PORT: Final = 8883
DEFAULT_MQTT_TLS: Final = True

CONF_API_KEY: Final = "api_key"
CONF_SITE_ID: Final = "site_id"
CONF_SITE_NAME: Final = "site_name"
CONF_NEM_STATE: Final = "nem_state"
CONF_MQTT_ENABLED: Final = "mqtt_enabled"
CONF_MQTT_HOST: Final = "mqtt_host"
CONF_MQTT_PORT: Final = "mqtt_port"
CONF_MQTT_TLS: Final = "mqtt_tls"
CONF_MQTT_USER: Final = "mqtt_user"
CONF_MQTT_PASSWORD: Final = "mqtt_password"
CONF_MQTT_PREFIX: Final = "mqtt_prefix"
CONF_PARAMS_INTERVAL: Final = "params_interval"
CONF_MANUAL_MINUTES: Final = "manual_minutes"

DEFAULT_PARAMS_INTERVAL: Final = 300
MIN_PARAMS_INTERVAL: Final = 60
DEFAULT_MANUAL_MINUTES: Final = 60

# REST fallback polling cadence and how long MQTT may be silent before REST kicks in.
RUNTIME_POLL_SECONDS: Final = 60
MQTT_STALE_SECONDS: Final = 180

# Manual action modes accepted by Powston's set_manual_action endpoint.
MANUAL_ACTIONS: Final = ["auto", "charge", "discharge", "import", "export", "stopped"]

ISSUE_SUBSCRIPTION: Final = "subscription_inactive"

SERVICE_SET_MANUAL_ACTION: Final = "set_manual_action"
SERVICE_PUBLISH_MQTT_DATA: Final = "publish_mqtt_data"
SERVICE_SCHEDULE_CHANGE: Final = "schedule_change"
SERVICE_UPDATE_TUNING: Final = "update_tuning"
SERVICE_CANCEL_SCHEDULED_CHANGE: Final = "cancel_scheduled_change"

ATTR_MODE: Final = "mode"
ATTR_MINUTES: Final = "minutes"
ATTR_NOTES: Final = "notes"
ATTR_KEY: Final = "key"
ATTR_PAYLOAD: Final = "payload"
ATTR_RETAIN: Final = "retain"
ATTR_KIND: Final = "kind"
ATTR_START: Final = "start"
ATTR_END: Final = "end"
ATTR_PARAMS: Final = "params"
ATTR_REASON: Final = "reason"
ATTR_INVERTER_ID: Final = "inverter_id"
ATTR_PREVIEW: Final = "preview"
ATTR_ACKNOWLEDGE: Final = "acknowledge_below_advised_guide"
ATTR_CHANGE_ID: Final = "change_id"
ATTR_EXPORT_LIMIT: Final = "export_limit"
