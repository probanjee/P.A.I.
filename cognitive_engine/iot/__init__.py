"""Ubiquitous Control & IoT Hub subsystem (Phase C2)."""
from __future__ import annotations

from cognitive_engine.iot.adapters import (
    BaseIoTAdapter,
    HttpRestIoTAdapter,
    IoTExecutionResult,
    MqttIoTAdapter,
    WakeOnLanAdapter,
    assert_iot_endpoint_allowed,
)
from cognitive_engine.iot.hub import IoTHubManager, get_iot_hub, reset_iot_hub_for_tests
from cognitive_engine.iot.models import IoTCommandLog, IoTDevice, ensure_iot_tables

__all__ = [
    "BaseIoTAdapter",
    "HttpRestIoTAdapter",
    "IoTCommandLog",
    "IoTDevice",
    "IoTExecutionResult",
    "IoTHubManager",
    "MqttIoTAdapter",
    "WakeOnLanAdapter",
    "assert_iot_endpoint_allowed",
    "ensure_iot_tables",
    "get_iot_hub",
    "reset_iot_hub_for_tests",
]
