"""Sensors: per-room comparison values and house summary."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .analysis import RoomResult
from .const import CONF_ROOM_NAME, CONF_ROOMS, DOMAIN


@dataclass(frozen=True, kw_only=True)
class RoomDesc(SensorEntityDescription):
    value: Callable[[RoomResult], float | str | None]


def _r(x, n=2):
    return None if x is None else round(x, n)


ROOM_SENSORS = (
    RoomDesc(key="loss_index", translation_key="loss_index", native_unit_of_measurement="%",
             icon="mdi:home-thermometer-outline", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(r.loss_index, 0)),
    RoomDesc(key="cooling_tau", translation_key="cooling_tau", native_unit_of_measurement="h",
             icon="mdi:timer-outline", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(r.tau_hours, 0)),
    RoomDesc(key="outdoor_coupling", translation_key="outdoor_coupling", native_unit_of_measurement="%/h",
             icon="mdi:weather-windy", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(None if r.a_out is None else r.a_out * 100, 2)),
    RoomDesc(key="neighbour_coupling", translation_key="neighbour_coupling", native_unit_of_measurement="%/h",
             icon="mdi:swap-horizontal", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(None if r.b_nbr is None else r.b_nbr * 100, 2)),
    RoomDesc(key="solar_rise", translation_key="solar_rise", native_unit_of_measurement="°C/day",
             icon="mdi:white-balance-sunny", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(r.solar_rise_c_per_day, 1)),
    RoomDesc(key="solar_index", translation_key="solar_index", native_unit_of_measurement="%",
             icon="mdi:weather-sunny-alert", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(r.solar_index, 0)),
    RoomDesc(key="heating_response", translation_key="heating_response", native_unit_of_measurement="°C/h/kW",
             icon="mdi:radiator", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(r.p_heat, 2)),
    RoomDesc(key="power_per_degree", translation_key="power_per_degree", native_unit_of_measurement="W/°C",
             icon="mdi:flash", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(r.w_el_per_degc, 0)),
    RoomDesc(key="response_lag", translation_key="response_lag", native_unit_of_measurement="h",
             icon="mdi:clock-time-four-outline", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: r.lag_hours),
    RoomDesc(key="delta_t", translation_key="delta_t", native_unit_of_measurement="°C",
             icon="mdi:thermometer-lines", state_class=SensorStateClass.MEASUREMENT,
             value=lambda r: _r(r.delta_t_mean, 1)),
    RoomDesc(key="confidence", translation_key="confidence", icon="mdi:check-decagram",
             value=lambda r: r.confidence),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    coord = hass.data[DOMAIN][entry.entry_id]
    ents: list[SensorEntity] = []
    for room in entry.data[CONF_ROOMS]:
        for d in ROOM_SENSORS:
            ents.append(RoomSensor(coord, entry, room[CONF_ROOM_NAME], d))
    ents.append(SummarySensor(coord, entry, "worst", "worst_room", "mdi:thermometer-alert", max))
    ents.append(SummarySensor(coord, entry, "best", "best_room", "mdi:shield-home", min))
    add(ents)


class _Base(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coord, entry: ConfigEntry, room: str | None) -> None:
        super().__init__(coord)
        self._room = room
        name = room or "House"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{name}")}, name=f"Thermal {name}",
            manufacturer="Room Thermal Compare")


class RoomSensor(_Base, SensorEntity):
    def __init__(self, coord, entry, room, desc: RoomDesc) -> None:
        super().__init__(coord, entry, room)
        self.entity_description = desc
        self._attr_unique_id = f"{entry.entry_id}_{room}_{desc.key}"

    @property
    def _res(self) -> RoomResult | None:
        return (self.coordinator.data or {}).get("rooms", {}).get(self._room)

    @property
    def native_value(self):
        r = self._res
        return None if r is None else self.entity_description.value(r)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        r = self._res
        if r is None:
            return {}
        return {"passive_hours": r.passive_hours, "night_hours": r.night_hours,
                "heating_hours": r.heating_hours, "central_hours_skipped": r.central_hours, "model": r.model, "delta_t_last_24h": _r(r.delta_t_24h, 1), "sun_model": r.sun_model, "r2_day": _r(r.r2_day, 2),
                "wind_coupling_pct_per_h": _r(None if r.wind_coef is None else r.wind_coef * 100, 2),
                "wall_time_constant_h": r.wall_tau_h, "wall_coupling_pct_per_h": _r(None if r.c_wall is None else r.c_wall * 100, 2),
                "outdoor_loss_range_pct_per_h": None if r.a_lo is None else [_r(r.a_lo * 100, 2), _r(r.a_hi * 100, 2)],
                "loss_index_range": None if r.loss_index_lo is None else [_r(r.loss_index_lo, 0), _r(r.loss_index_hi, 0)],
                "r2": _r(r.r2, 2), "notes": r.notes}


class SummarySensor(_Base, SensorEntity):
    def __init__(self, coord, entry, key, tkey, icon, fn) -> None:
        super().__init__(coord, entry, None)
        self._fn = fn
        self._attr_translation_key = tkey
        self._attr_icon = icon
        self._attr_unique_id = f"{entry.entry_id}_house_{key}"

    @property
    def native_value(self):
        rooms = (self.coordinator.data or {}).get("rooms", {})
        ok = {k: v for k, v in rooms.items() if v.loss_index is not None and v.confidence in ("medium", "high")}
        if not ok:
            return None
        return self._fn(ok, key=lambda k: ok[k].loss_index)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rooms = (self.coordinator.data or {}).get("rooms", {})
        return {k: _r(v.loss_index, 0) for k, v in rooms.items()}
