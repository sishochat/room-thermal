"""Fetches hourly history from the recorder and runs the analysis once an hour."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .analysis import RoomSeries, analyze, effective_sun, facade_sun, solar_position
from .const import (CONF_AZIMUTH, CONF_CENTRAL, CONF_OFFSET, CONF_CLIMATE, CONF_OUTDOOR, CONF_WEATHER, CONF_POWER, CONF_ROOM_NAME, CONF_ROOMS, CONF_TEMP,
                    CONF_THRESHOLD, DEFAULT_THRESHOLD, DOMAIN, HISTORY_DAYS)

_LOGGER = logging.getLogger(__name__)


def _hour_grid(end: datetime) -> np.ndarray:
    end_h = end.replace(minute=0, second=0, microsecond=0)
    n = HISTORY_DAYS * 24
    return np.array([(end_h - timedelta(hours=n - i)).timestamp() for i in range(n + 1)])


def _from_stats(stats: list[dict], grid: np.ndarray, key: str = "mean", mult: float = 1.0) -> np.ndarray:
    out = np.full(len(grid), np.nan)
    idx = {int(t): i for i, t in enumerate(grid)}
    for row in stats:
        start = row["start"]
        start = start.timestamp() if isinstance(start, datetime) else float(start)
        i = idx.get(int(start))
        if i is not None and row.get(key) is not None:
            out[i] = row[key] * mult
    return out


def _from_states(states: list, grid: np.ndarray) -> np.ndarray:
    """Time-weighted hourly mean from raw states."""
    pts = []
    for s in states:
        try:
            v = float(s.state)
        except (ValueError, TypeError, AttributeError):
            continue
        pts.append((s.last_changed.timestamp(), v))
    out = np.full(len(grid), np.nan)
    if not pts:
        return out
    for i in range(len(grid) - 1):
        a, b = grid[i], grid[i + 1]
        acc = w = 0.0
        for k, (t, v) in enumerate(pts):
            nxt = pts[k + 1][0] if k + 1 < len(pts) else b
            lo, hi = max(t, a), min(nxt, b)
            if hi > lo:
                acc += v * (hi - lo)
                w += hi - lo
        if w >= 1800:
            out[i] = acc / w
    return out


def _energy_from_states(states: list, grid: np.ndarray) -> np.ndarray:
    """Cumulative kWh counter -> mean W per hour, from raw states (last value at each hour edge)."""
    pts = []
    for s in states:
        try:
            pts.append((s.last_changed.timestamp(), float(s.state)))
        except (ValueError, TypeError, AttributeError):
            continue
    out = np.full(len(grid), np.nan)
    if len(pts) < 2:
        return out
    ts = np.array([p[0] for p in pts])
    vs = np.array([p[1] for p in pts])
    # value at each grid edge = last known reading at or before it
    pos = np.searchsorted(ts, grid, side="right") - 1
    edge = np.where(pos >= 0, vs[np.clip(pos, 0, None)], np.nan)
    out[:-1] = np.maximum(np.diff(edge), 0) * 1000.0   # kWh per hour == kW -> W; counter resets clipped
    return out


def _attr_hourly(states: list, grid: np.ndarray, attr: str) -> np.ndarray:
    """Time-weighted hourly mean of a numeric state attribute (e.g. weather cloud_coverage)."""
    pts = []
    for s in states:
        try:
            pts.append((s.last_updated.timestamp(), float(s.attributes[attr])))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    out = np.full(len(grid), np.nan)
    for i in range(len(grid) - 1):
        a, b = grid[i], grid[i + 1]
        acc = w = 0.0
        for k, (t, v) in enumerate(pts):
            nxt = pts[k + 1][0] if k + 1 < len(pts) else b
            lo, hi = max(t, a), min(nxt, b)
            if hi > lo:
                acc += v * (hi - lo)
                w += hi - lo
        if w >= 1800:
            out[i] = acc / w
    return out


def _mode_sign(states: list, grid: np.ndarray) -> np.ndarray:
    """-1 while the climate entity is in cool/dry mode, +1 otherwise, NaN where unknown (older than the recorder keeps)."""
    pts = sorted((s.last_changed.timestamp(), -1.0 if s.state in ("cool", "dry") else 1.0) for s in states)
    out = np.full(len(grid), np.nan)   # unknown before the first recorded state
    j = -1
    for i, t in enumerate(grid):
        while j + 1 < len(pts) and pts[j + 1][0] <= t:
            j += 1
        if j >= 0:
            out[i] = pts[j][1]
    return out


def _on_hourly(states: list, grid: np.ndarray) -> np.ndarray:
    """1 where an on/off entity was on at any time in the hour, 0 where it was off, NaN where unknown."""
    pts = sorted((s.last_changed.timestamp(), s.state) for s in states)
    out = np.full(len(grid), np.nan)
    for k, (t, st) in enumerate(pts):
        if st not in ("on", "off"):
            continue
        nxt = pts[k + 1][0] if k + 1 < len(pts) else grid[-1] + 3600
        hit = (grid < nxt) & (grid + 3600 > t)
        out[hit] = np.fmax(out[hit], 1.0 if st == "on" else 0.0)
    return out


def _central_active(signals: list[np.ndarray]) -> np.ndarray | None:
    """Hours when every signal that has data is active. Hours with no data at all count as not running."""
    if not signals:
        return None
    arr = np.vstack(signals)
    known = np.isfinite(arr)
    return known.any(axis=0) & np.where(known, arr > 0, True).all(axis=0)


class RoomThermalCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(hours=1))
        self.entry = entry

    def _fetch(self, ids: list[str], energy: set[str], start: datetime, end: datetime, grid: np.ndarray) -> dict[str, np.ndarray]:
        """Runs in the recorder executor."""
        stats = statistics_during_period(self.hass, start, end, set(ids), "hour", None, {"mean", "change"})
        result: dict[str, np.ndarray] = {}
        missing = []
        for eid in ids:
            arr = _from_stats(stats.get(eid, []), grid)
            if eid in energy:                      # cumulative kWh counter -> hourly W
                arr = _from_stats(stats.get(eid, []), grid, "change", 1000.0)
            if np.isfinite(arr).sum() < 24:
                missing.append(eid)
            else:
                result[eid] = arr
        if missing:
            hist = get_significant_states(
                self.hass, start, end, missing, None, True, False, False, True)
            for eid in missing:
                conv = _energy_from_states if eid in energy else _from_states
                result[eid] = conv(hist.get(eid, []), grid)
        return result

    def _fetch_extra(self, ids: list[str], start: datetime, end: datetime) -> dict[str, list]:
        """Full-state history (with attributes) for the weather and climate entities."""
        return get_significant_states(self.hass, start, end, ids, None, True, False, False, False)

    async def _async_update_data(self) -> dict[str, Any]:
        cfg = self.entry.data
        rooms_cfg = cfg[CONF_ROOMS]
        now = datetime.now(timezone.utc)
        grid = _hour_grid(now)
        start = datetime.fromtimestamp(grid[0], tz=timezone.utc)
        end = datetime.fromtimestamp(grid[-1], tz=timezone.utc)
        ids = [cfg[CONF_OUTDOOR]]
        for r in rooms_cfg:
            ids.append(r[CONF_TEMP])
            if r.get(CONF_POWER):
                ids.append(r[CONF_POWER])
        central_ids = list(cfg.get(CONF_CENTRAL) or [])
        central_power = [e for e in central_ids if e.startswith("sensor.")]
        central_onoff = [e for e in central_ids if not e.startswith("sensor.")]
        ids += central_power
        climate_ids = [r[CONF_CLIMATE] for r in rooms_cfg if r.get(CONF_CLIMATE)]
        energy = {
            e for e in [*(r[CONF_POWER] for r in rooms_cfg if r.get(CONF_POWER)), *central_power]
            if (st := self.hass.states.get(e))
            and st.attributes.get("device_class") == "energy"
        }
        try:
            data = await get_instance(self.hass).async_add_executor_job(
                self._fetch, list(dict.fromkeys(ids)), energy, start, end, grid)
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"history fetch failed: {err}") from err

        extra = {}
        if cfg.get(CONF_WEATHER) or climate_ids or central_onoff:
            try:
                extra = await get_instance(self.hass).async_add_executor_job(
                    self._fetch_extra, ([cfg[CONF_WEATHER]] if cfg.get(CONF_WEATHER) else []) + climate_ids + central_onoff, start, end)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("weather/climate/central history unavailable: %s", err)
        weather_states = extra.get(cfg.get(CONF_WEATHER), []) if cfg.get(CONF_WEATHER) else []
        cloud = _attr_hourly(weather_states, grid, "cloud_coverage") if cfg.get(CONF_WEATHER) else None
        wspeed = _attr_hourly(weather_states, grid, "wind_speed") if cfg.get(CONF_WEATHER) else None
        wbear = _attr_hourly(weather_states, grid, "wind_bearing") if cfg.get(CONF_WEATHER) else None
        if wspeed is not None and np.isfinite(wspeed).sum() < 48:
            wspeed = None                      # not enough wind history: no wind term
        wrel = wspeed / np.nanmean(wspeed) if wspeed is not None else None

        lat, lon = self.hass.config.latitude, self.hass.config.longitude
        pos = [solar_position(t + 1800, lat, lon) for t in grid]
        sin_el = np.array([p[0] for p in pos])
        az = np.array([p[1] for p in pos])
        sun0 = np.clip(sin_el, 0.0, None)
        cf = effective_sun(np.ones(len(grid)), cloud)       # cloud factor (NaN where unknown)
        sun = sun0 * cf
        series = []
        for r in rooms_cfg:
            w_az = r.get(CONF_AZIMUTH)
            series.append(RoomSeries(
                name=r[CONF_ROOM_NAME],
                temp=data[r[CONF_TEMP]] + float(r.get(CONF_OFFSET, 0.0)),
                power_w=data.get(r[CONF_POWER]) if r.get(CONF_POWER) else None,
                heating_threshold_w=float(r.get(CONF_THRESHOLD, DEFAULT_THRESHOLD)),
                mode_sign=_mode_sign(extra.get(r[CONF_CLIMATE], []), grid) if r.get(CONF_CLIMATE) else None,
                sun_override=facade_sun(sin_el, az, float(w_az)) * cf if w_az is not None else None,
                wind=(wrel * (0.5 + 0.5 * np.cos(np.radians(wbear - float(w_az))))
                      if wrel is not None and w_az is not None and wbear is not None else wrel),
            ))
        central = _central_active(
            [np.where(np.isfinite(data[e]), (data[e] > DEFAULT_THRESHOLD).astype(float), np.nan) for e in central_power]
            + [_on_hourly(extra.get(e, []), grid) for e in central_onoff])
        results = await self.hass.async_add_executor_job(analyze, grid, data[cfg[CONF_OUTDOOR]], series, sun, central)
        return {"rooms": results, "updated": now, "outdoor_hours": int(np.isfinite(data[cfg[CONF_OUTDOOR]]).sum())}
