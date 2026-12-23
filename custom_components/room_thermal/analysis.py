"""Pure-python/numpy analysis for Room Thermal Compare (no Home Assistant imports).

Model, per room r, per hour t (T = room temp, To = outdoor, Tref = mean temp of
the other rooms that are not being heated, sun = max(0, sin(solar elevation)),
P = electric heating power in kW):

    dT/dt = a*(To - T) + b*(Tref - T) + s*sun + p*P   (P < 0 while the unit cools)

a   : coupling to outdoors           [1/h]
b   : coupling to the other rooms    [1/h]
s   : natural (solar) warming        [degC/h at full sun]
p   : heating response               [degC/h per electric kW]  (includes COP and capacity,
                                      so no COP has to be assumed)

a, b, s are fitted on hours with no heating; p on hours with heating.
Derived from the idea of Home Performance (MIT, Hugofromfrance), but K is not computed from
an assumed COP.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

MIN_PASSIVE_HOURS = 24
MIN_HEATING_HOURS = 3
STEP_HOURS = 3
HEAT_TAIL = 2


def solar_sin_elevation(ts: float, lat: float, lon: float) -> float:
    """sin(elevation) of the sun at unix time ts (approximate, +-1 degree)."""
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    n = dt.timetuple().tm_yday
    hour = dt.hour + dt.minute / 60 + dt.second / 3600
    g = 2 * math.pi / 365 * (n - 1 + (hour - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    solar_min = hour * 60 + eqt + 4 * lon
    ha = math.radians(solar_min / 4 - 180)
    lat_r = math.radians(lat)
    return math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha)


def effective_sun(sun: np.ndarray, cloud_pct: np.ndarray | None) -> np.ndarray:
    """Clear-sky sin(elevation) attenuated by cloud cover (Kasten-Czeplak).

    cloud_pct None = no weather entity configured -> clear sky. Hours where a configured
    weather entity has no data (older than the recorder keeps) become NaN and are excluded.
    """
    if cloud_pct is None:
        return sun
    c = np.clip(cloud_pct, 0, 100) / 100.0
    return sun * (1 - 0.75 * c ** 3.4)


@dataclass
class RoomSeries:
    name: str
    temp: np.ndarray                      # hourly mean degC, NaN = missing
    power_w: np.ndarray | None = None     # hourly mean W (None = room has no heating)
    heating_threshold_w: float = 50.0
    mode_sign: np.ndarray | None = None   # +1 heating, -1 cooling per hour (None = always heating)


@dataclass
class RoomResult:
    name: str
    a_out: float | None = None
    b_nbr: float | None = None
    s_sun: float | None = None
    p_heat: float | None = None
    loss_total: float | None = None          # a+b [1/h]
    tau_hours: float | None = None
    loss_index: float | None = None          # 100 = median room
    w_el_per_degc: float | None = None       # electric W to hold +1 degC (COP-free)
    solar_rise_c_per_day: float | None = None
    solar_index: float | None = None         # 100 = median room
    passive_hours: int = 0
    heating_hours: int = 0
    r2: float | None = None
    confidence: str = "none"                 # none / low / medium / high
    notes: list[str] = field(default_factory=list)


def _nnls(X: np.ndarray, y: np.ndarray, ridge: float = 1e-4) -> np.ndarray:
    """Non-negative least squares (active-set elimination) on standardised columns."""
    scale = X.std(axis=0)
    scale[scale < 1e-9] = 1.0
    Xs = X / scale
    k = X.shape[1]
    active = list(range(k))
    coef = np.zeros(k)
    while active:
        A = Xs[:, active]
        sol = np.linalg.solve(A.T @ A + ridge * len(y) * np.eye(len(active)), A.T @ y)
        if np.all(sol >= 0):
            coef[active] = sol / scale[active]
            return coef
        active.pop(int(np.argmin(sol)))
    return coef


def analyze(
    times: np.ndarray,                 # unix seconds of hour starts
    outdoor: np.ndarray,
    rooms: list[RoomSeries],
    sun: np.ndarray,                   # sin(elevation) clipped at 0, per hour start
) -> dict[str, RoomResult]:
    n = len(times)
    names = [r.name for r in rooms]
    T = np.vstack([r.temp for r in rooms])                      # rooms x n
    heating = np.zeros_like(T, dtype=bool)
    unknown_mode = np.zeros_like(T, dtype=bool)   # heating/cooling hour whose mode is unknown
    P = np.zeros_like(T)
    for i, r in enumerate(rooms):
        if r.power_w is not None:
            pw = np.nan_to_num(r.power_w, nan=0.0)
            heating[i] = pw > r.heating_threshold_w
            P[i] = pw / 1000.0 * (np.nan_to_num(r.mode_sign, nan=1.0) if r.mode_sign is not None else 1.0)
            if r.mode_sign is not None:
                unknown_mode[i] = heating[i] & ~np.isfinite(r.mode_sign)
                P[i] = np.where(unknown_mode[i], 0.0, P[i])
            for lag in range(1, HEAT_TAIL + 1):   # unit/walls keep releasing heat afterwards
                heating[i, lag:] |= heating[i, :-lag] & (P[i, lag:] == 0)
    # K-hour steps (overlapping): K>1 averages out sensor quantisation noise
    K = STEP_HOURS
    m_ = n - K

    def avg(a):  # mean of the K+1 points covering the step (trapezoid-ish)
        return np.mean([a[..., j:j + m_] for j in range(K + 1)], axis=0)

    dT = (T[:, K:] - T[:, :m_]) / K                       # degC per hour
    Tm = avg(T)
    Om = avg(outdoor)
    sunm = avg(sun)
    Pm = avg(P)
    bad_step = np.zeros_like(dT, dtype=bool)
    for j in range(K + 1):
        bad_step |= unknown_mode[:, j:j + m_]
    heat_step = np.zeros_like(dT, dtype=bool)
    for j in range(K + 1):
        heat_step |= heating[:, j:j + m_]

    results: dict[str, RoomResult] = {}
    for i, r in enumerate(rooms):
        res = RoomResult(name=r.name)
        results[r.name] = res
        others = [j for j in range(len(rooms)) if j != i]
        # reference: mean of other rooms not heated in this step
        ref_vals = np.where(heat_step[others] | ~np.isfinite(Tm[others]), np.nan, Tm[others])
        with np.errstate(all="ignore"):
            ref = np.nanmean(ref_vals, axis=0) if others else np.full(m_, np.nan)
        base_ok = np.isfinite(dT[i]) & np.isfinite(Tm[i]) & np.isfinite(Om) & np.isfinite(sunm) & ~bad_step[i]
        use_ref = np.isfinite(ref)
        passive = base_ok & ~heat_step[i]
        res.passive_hours = int(passive.sum())
        res.heating_hours = int((base_ok & heat_step[i]).sum())
        if res.passive_hours < MIN_PASSIVE_HOURS:
            res.notes.append("not enough hours without heating")
            continue
        m = passive & use_ref
        cols = [Om - Tm[i], ref - Tm[i], sunm]
        if m.sum() >= MIN_PASSIVE_HOURS:
            X = np.column_stack([c[m] for c in cols])
            has_ref = True
        else:
            m = passive
            X = np.column_stack([cols[0][m], cols[2][m]])
            has_ref = False
            res.notes.append("no reference rooms available; outdoor coupling only")
        y = dT[i][m]
        coef = _nnls(X, y)
        pred = X @ coef
        ss_tot = float(np.sum((y - y.mean()) ** 2))
        res.r2 = float(1 - np.sum((y - pred) ** 2) / ss_tot) if ss_tot > 1e-9 else None
        if has_ref:
            res.a_out, res.b_nbr, res.s_sun = (float(c) for c in coef)
        else:
            res.a_out, res.s_sun = float(coef[0]), float(coef[1])
            res.b_nbr = 0.0
        res.loss_total = res.a_out + res.b_nbr
        res.tau_hours = 1 / res.loss_total if res.loss_total > 1e-4 else None
        # daily solar rise (mean over days seen)
        days = max((times[-1] - times[0]) / 86400, 1)
        res.solar_rise_c_per_day = float(res.s_sun * np.nansum(sunm[base_ok]) / days)

        # heating response
        hm = base_ok & heat_step[i] & (np.abs(Pm[i]) > 0)
        if res.heating_hours >= MIN_HEATING_HOURS and hm.sum() >= MIN_HEATING_HOURS:
            rr = (ref if has_ref else Tm[i]) - Tm[i]
            rr = np.where(np.isfinite(rr), rr, 0.0)
            passive_pred = res.a_out * (Om - Tm[i]) + (res.b_nbr * rr if has_ref else 0) + res.s_sun * sunm
            resid = (dT[i] - passive_pred)[hm]
            pk = Pm[i][hm]
            p = float(np.sum(resid * pk) / np.sum(pk * pk))
            if p > 0.01:
                res.p_heat = p
                res.w_el_per_degc = res.loss_total / p * 1000
            else:
                res.notes.append("heating response not measurable")

        # confidence
        if res.passive_hours >= 96 and (res.r2 or 0) >= 0.5 and has_ref:
            res.confidence = "high"
        elif res.passive_hours >= 48 and (res.r2 or 0) >= 0.3:
            res.confidence = "medium"
        else:
            res.confidence = "low"

    for r in results.values():
        if r.confidence == "low":
            r.notes.append("low confidence: sensor too noisy/coarse or too little data")
    ok = [r for r in results.values() if r.loss_total is not None and r.confidence in ("medium", "high")]
    if len(ok) >= 2:
        med_loss = float(np.median([r.loss_total for r in ok]))
        med_sol = float(np.median([r.solar_rise_c_per_day for r in ok]))
        for r in ok:
            if med_loss > 1e-6:
                r.loss_index = 100 * r.loss_total / med_loss
            if med_sol > 1e-6:
                r.solar_index = 100 * r.solar_rise_c_per_day / med_sol
    return results
