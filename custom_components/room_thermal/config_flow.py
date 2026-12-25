"""Config flow: pick the outdoor sensor, then add rooms one by one. Options: add/remove rooms."""
from __future__ import annotations

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers import selector

from .const import (CONF_AZIMUTH, CONF_CENTRAL, CONF_OFFSET, CONF_CLIMATE, CONF_WEATHER, CONF_OUTDOOR, CONF_POWER, CONF_ROOM_NAME, CONF_ROOMS, CONF_TEMP,
                    CONF_THRESHOLD, DEFAULT_THRESHOLD, DOMAIN)

TEMP_SEL = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", device_class="temperature"))
POWER_SEL = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", device_class=["power", "energy"]))

CENTRAL_SEL = selector.EntitySelector(selector.EntitySelectorConfig(multiple=True, filter=[
    {"domain": "sensor", "device_class": ["power", "energy"]}, {"domain": ["switch", "binary_sensor", "input_boolean"]}]))


def _offset_sel():
    return selector.NumberSelector(selector.NumberSelectorConfig(min=-10, max=10, step=0.1, unit_of_measurement="°C", mode="box"))


def _room_schema():
    return vol.Schema({
        vol.Required(CONF_ROOM_NAME): str,
        vol.Required(CONF_TEMP): TEMP_SEL,
        vol.Optional(CONF_POWER): POWER_SEL,
        vol.Optional(CONF_CLIMATE): selector.EntitySelector(selector.EntitySelectorConfig(domain="climate")),
        vol.Optional(CONF_AZIMUTH): selector.NumberSelector(selector.NumberSelectorConfig(min=0, max=360, step=1, unit_of_measurement="°", mode="box")),
        vol.Optional(CONF_OFFSET): _offset_sel(),
        vol.Optional(CONF_THRESHOLD, default=DEFAULT_THRESHOLD): vol.Coerce(float),
        vol.Optional("add_another", default=False): bool,
    })


class RoomThermalFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._outdoor = None
        self._rooms: list[dict] = []
        self._weather = None

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            self._outdoor = user_input[CONF_OUTDOOR]
            self._weather = user_input.get(CONF_WEATHER)
            return await self.async_step_room()
        return self.async_show_form(step_id="user", data_schema=vol.Schema({vol.Required(CONF_OUTDOOR): TEMP_SEL, vol.Optional(CONF_WEATHER): selector.EntitySelector(selector.EntitySelectorConfig(domain="weather"))}))

    async def async_step_room(self, user_input=None):
        if user_input is not None:
            more = user_input.pop("add_another", False)
            self._rooms.append({k: v for k, v in user_input.items() if v not in (None, "")})
            if more or len(self._rooms) < 2:
                return await self.async_step_room()
            return self.async_create_entry(title="Room Thermal Compare",
                                           data={CONF_OUTDOOR: self._outdoor, CONF_ROOMS: self._rooms,
                                                 **({CONF_WEATHER: self._weather} if self._weather else {})})
        return self.async_show_form(step_id="room", data_schema=_room_schema())

    @staticmethod
    def async_get_options_flow(entry):
        return OptionsFlow(entry)


class OptionsFlow(config_entries.OptionsFlow):
    def __init__(self, entry) -> None:
        self._entry = entry

    async def async_step_init(self, user_input=None):
        return self.async_show_menu(step_id="init", menu_options=["add_room", "remove_room", "set_azimuth", "set_offset", "set_central"])

    async def async_step_add_room(self, user_input=None):
        if user_input is not None:
            user_input.pop("add_another", None)
            data = dict(self._entry.data)
            data[CONF_ROOMS] = [*data[CONF_ROOMS], {k: v for k, v in user_input.items() if v not in (None, "")}]
            self.hass.config_entries.async_update_entry(self._entry, data=data)
            return self.async_create_entry(title="", data={})
        return self.async_show_form(step_id="add_room", data_schema=_room_schema())

    async def async_step_remove_room(self, user_input=None):
        names = [r[CONF_ROOM_NAME] for r in self._entry.data[CONF_ROOMS]]
        if user_input is not None:
            data = dict(self._entry.data)
            data[CONF_ROOMS] = [r for r in data[CONF_ROOMS] if r[CONF_ROOM_NAME] != user_input["room"]]
            self.hass.config_entries.async_update_entry(self._entry, data=data)
            return self.async_create_entry(title="", data={})
        return self.async_show_form(step_id="remove_room", data_schema=vol.Schema(
            {vol.Required("room"): vol.In(names)}))

    async def async_step_set_azimuth(self, user_input=None):
        names = [r[CONF_ROOM_NAME] for r in self._entry.data[CONF_ROOMS]]
        if user_input is not None:
            data = dict(self._entry.data)
            data[CONF_ROOMS] = [
                {**r, CONF_AZIMUTH: user_input[CONF_AZIMUTH]} if r[CONF_ROOM_NAME] == user_input["room"] else r
                for r in data[CONF_ROOMS]]
            self.hass.config_entries.async_update_entry(self._entry, data=data)
            return self.async_create_entry(title="", data={})
        return self.async_show_form(step_id="set_azimuth", data_schema=vol.Schema({
            vol.Required("room"): vol.In(names),
            vol.Required(CONF_AZIMUTH): selector.NumberSelector(selector.NumberSelectorConfig(
                min=0, max=360, step=1, unit_of_measurement="°", mode="box"))}))

    async def async_step_set_offset(self, user_input=None):
        names = [r[CONF_ROOM_NAME] for r in self._entry.data[CONF_ROOMS]]
        if user_input is not None:
            data = dict(self._entry.data)
            data[CONF_ROOMS] = [
                {**r, CONF_OFFSET: user_input[CONF_OFFSET]} if r[CONF_ROOM_NAME] == user_input["room"] else r
                for r in data[CONF_ROOMS]]
            self.hass.config_entries.async_update_entry(self._entry, data=data)
            return self.async_create_entry(title="", data={})
        return self.async_show_form(step_id="set_offset", data_schema=vol.Schema({
            vol.Required("room"): vol.In(names), vol.Required(CONF_OFFSET): _offset_sel()}))

    async def async_step_set_central(self, user_input=None):
        if user_input is not None:
            data = dict(self._entry.data)
            data[CONF_CENTRAL] = user_input.get(CONF_CENTRAL) or []
            self.hass.config_entries.async_update_entry(self._entry, data=data)
            return self.async_create_entry(title="", data={})
        return self.async_show_form(step_id="set_central", data_schema=vol.Schema({
            vol.Optional(CONF_CENTRAL, description={"suggested_value": self._entry.data.get(CONF_CENTRAL, [])}): CENTRAL_SEL}))
