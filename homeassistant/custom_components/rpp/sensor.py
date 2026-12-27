"""Sensor platform for the Router Proxy Panel integration."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import RppCoordinator
from .entity import RppEntity


def _i18n_bool(value: Any) -> str:
    return "已生效" if value else "未生效"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c: RppCoordinator = hass.data[DOMAIN][entry.entry_id]
    eid = entry.entry_id
    async_add_entities(
        [
            RppSensor(c, eid, "download_speed", "实时下载速度",
                      lambda d: (d.get("stats") or {}).get("downSpeed"),
                      unit="B/s", device_class=SensorDeviceClass.DATA_RATE,
                      state_class=SensorStateClass.MEASUREMENT, icon="mdi:download-network"),
            RppSensor(c, eid, "upload_speed", "实时上传速度",
                      lambda d: (d.get("stats") or {}).get("upSpeed"),
                      unit="B/s", device_class=SensorDeviceClass.DATA_RATE,
                      state_class=SensorStateClass.MEASUREMENT, icon="mdi:upload-network"),
            RppSensor(c, eid, "download_total", "累计下载流量",
                      lambda d: (d.get("stats") or {}).get("downloadTotal"),
                      unit="B", device_class=SensorDeviceClass.DATA_SIZE,
                      state_class=SensorStateClass.TOTAL_INCREASING, icon="mdi:download"),
            RppSensor(c, eid, "upload_total", "累计上传流量",
                      lambda d: (d.get("stats") or {}).get("uploadTotal"),
                      unit="B", device_class=SensorDeviceClass.DATA_SIZE,
                      state_class=SensorStateClass.TOTAL_INCREASING, icon="mdi:upload"),
            RppSensor(c, eid, "connections", "活跃连接数",
                      lambda d: (d.get("stats") or {}).get("count"),
                      state_class=SensorStateClass.MEASUREMENT, icon="mdi:lan-connect"),
            RppSensor(c, eid, "current_node", "当前代理节点",
                      lambda d: (d.get("nodes") or {}).get("now"),
                      icon="mdi:server-network"),
            RppSensor(c, eid, "route_mode", "代理路由模式",
                      lambda d: (d.get("nodes") or {}).get("mode"),
                      icon="mdi:shuffle-variant"),
            RppSensor(c, eid, "match_mode", "分流匹配方式",
                      lambda d: (d.get("status") or {}).get("match"),
                      icon="mdi:filter"),
            RppSensor(c, eid, "ip_count", "分流 IP 数量",
                      lambda d: len((d.get("status") or {}).get("ips") or []),
                      state_class=SensorStateClass.MEASUREMENT, icon="mdi:format-list-bulleted"),
            RppSensor(c, eid, "node_delay", "当前节点延迟",
                      lambda d: c.last_delay if c.last_delay is not None
                      else _node_delay(d.get("nodes") or {}),
                      unit="ms", device_class=SensorDeviceClass.DURATION,
                      state_class=SensorStateClass.MEASUREMENT, icon="mdi:speedometer"),
            RppSensor(c, eid, "router_rule", "路由器引流规则",
                      lambda d: _i18n_bool(_rule_ok(d.get("status") or {})),
                      icon="mdi:router-network"),
        ]
    )


def _node_delay(nodes: dict[str, Any]) -> int | None:
    now = nodes.get("now")
    for n in nodes.get("nodes") or []:
        if n.get("name") == now:
            return n.get("delay") or None
    return None


def _rule_ok(status: dict[str, Any]) -> bool:
    router = status.get("router") or {}
    return (
        bool(status.get("enabled"))
        and router.get("rule") == "1"
        and router.get("nat") == "1"
        and router.get("fwd") == "1"
        and router.get("iprule") == "1"
        and router.get("route") == "1"
    )


class RppSensor(RppEntity, SensorEntity):
    """Generic sensor pulling its value from the coordinator data."""

    def __init__(
        self,
        coordinator: RppCoordinator,
        entry_id: str,
        key: str,
        name: str,
        value_fn: Callable[[dict[str, Any]], Any],
        *,
        unit: str | None = None,
        device_class: SensorDeviceClass | None = None,
        state_class: SensorStateClass | None = None,
        icon: str | None = None,
    ) -> None:
        super().__init__(coordinator, entry_id, key)
        self._attr_name = name
        self._value_fn = value_fn
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class
        self._attr_icon = icon

    @property
    def native_value(self) -> Any:
        return self._value_fn(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self._attr_unique_id and self._attr_unique_id.endswith("_node_delay"):
            return {"delay_result": self.coordinator.delay_result}
        if self._attr_unique_id and self._attr_unique_id.endswith("_match_mode"):
            return {"desc_zh": "src=来源设备，dst=目标 IP"}
        if self._attr_unique_id and self._attr_unique_id.endswith("_route_mode"):
            return {"desc_zh": "rule=规则分流，global=全局代理，direct=直连"}
        return {}
