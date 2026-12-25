"""Pure-python/numpy analysis for Room Thermal Compare (no Home Assistant imports).

Model, per room r, per hour t (T = room temp, To = outdoor, Tref = mean temp of
the other rooms that are not being heated, sun = max(0, sin(solar elevation)),
P = electric heating power in kW):

    dT/dt = a*(To - T) + b*(Tref - T) + s*sun + p*P   (P < 0 while the unit cools)

a   : coupling to outdoors           [1/h]   (ranking and insulation metric)
c   : coupling to slow wall/furniture storage, an exponentially lagged copy of the room's own
      temperature (time constant 6-48 h, only kept if it improves a time-split cross-validation)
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
HEAT_TAIL = 1
CENTRAL_TAIL = 2              # hours skipped after the central system stops (ducts, water and walls still release heat)
WALL_TAUS = (6, 12, 24, 48)   # candidate time constants (h) of the slow wall/furniture storage
NIGHT_SUN = 0.02              # step counts as night when mean sun factor is below this
MIN_NIGHT_HOURS = 36
DARK_LEAD = 4                 # hours of darkness before a step counts as 'deep night' (stored solar heat has left)
N_BOOT = 60
LAGS = (0, 1, 2, 3, 4, 6, 8, 12)   # candidate delays (h) between outdoor temperature and the room's response
WIND_GAIN = 0.92              # wind term must cut held-out error by 8% (it has few independent days)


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


def solar_position(ts: float, lat: float, lon: float) -> tuple[float, float]:
    """(sin elevation, azimuth in degrees clockwise from north) at unix time ts (approximate)."""
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    n = dt.timetuple().tm_yday
    hour = dt.hour + dt.minute / 60 + dt.second / 3600
    g = 2 * math.pi / 365 * (n - 1 + (hour - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    ha = math.radians((hour * 60 + eqt + 4 * lon) / 4 - 180)
    lat_r = math.radians(lat)
    sin_el = math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha)
    az = math.atan2(math.sin(ha), math.cos(ha) * math.sin(lat_r) - math.tan(decl) * math.cos(lat_r))
    return sin_el, (math.degrees(az) + 180) % 360


def facade_sun(sin_el: np.ndarray, az_deg: np.ndarray, window_az_deg: float) -> np.ndarray:
    """Direct-sun factor on a vertical window facing window_az_deg: cos(elevation)*cos(azimuth difference), >= 0."""
    cos_el = np.sqrt(np.clip(1 - sin_el ** 2, 0, 1))
    diff = np.radians(az_deg - window_az_deg)
    return np.where(sin_el > 0, np.clip(cos_el * np.cos(diff), 0, None), 0.0)


@dataclass
class RoomSeries:
    name: str
    temp: np.ndarray                      # hourly mean degC, NaN = missing
    power_w: np.ndarray | None = None     # hourly mean W (None = room has no heating)
    heating_threshold_w: float = 50.0
    wind: np.ndarray | None = None           # per-hour wind speed relative to the mean, weighted by exposure of this room's windows
    sun_override: np.ndarray | None = None   # per-hour sun factor on this room's windows (replaces the horizontal factor)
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
    loss_index: float | None = None          # outdoor loss a vs median room, 100 = typical
    loss_index_lo: float | None = None
    loss_index_hi: float | None = None
    a_lo: float | None = None
    a_hi: float | None = None
    lag_hours: int | None = None             # delay of the room's response to outdoor temperature
    delta_t_mean: float | None = None        # mean indoor - outdoor over the window [degC]
    delta_t_24h: float | None = None         # mean indoor - outdoor over the last 24 h
    wind_coef: float | None = None           # extra outdoor coupling per unit of relative wind [1/h]
    a_calm: float | None = None              # outdoor coupling at zero wind [1/h]
    c_wall: float | None = None              # coupling to slow wall/furniture storage [1/h]
    wall_tau_h: float | None = None
    sun_model: str = "horizontal"          # horizontal / facade (window-direction sun)
    model: str = "simple"                   # simple / wall
    night_hours: int = 0
    w_el_per_degc: float | None = None       # electric W to hold +1 degC (COP-free)
    solar_rise_c_per_day: float | None = None
    solar_index: float | None = None         # 100 = median room
    passive_hours: int = 0
    central_hours: int = 0                   # hours skipped because the central system ran (tail included)
    heating_hours: int = 0
    r2: float | None = None
    r2_day: float | None = None              # daytime fit of the sun term (after night-fitted losses)
    confidence: str = "none"                 # none / low / medium / high
    notes: list[str] = field(default_factory=list)


def _dark_before(sun: np.ndarray, m_: int, K: int, lead: int) -> np.ndarray:
    """True where the sun factor was 0 for the step's hours and the `lead` hours before."""
    lit = sun > 0.005
    out = np.ones(m_, dtype=bool)
    for j in range(-lead, K + 1):
        idx = np.arange(m_) + j
        ok = (idx >= 0) & (idx < len(sun))
        out &= ~(ok & lit[np.clip(idx, 0, len(sun) - 1)])
    return out


def _fill(a: np.ndarray) -> np.ndarray:
    m = np.isfinite(a)
    if m.sum() < 2:
        return np.nan_to_num(a, nan=0.0)
    return np.interp(np.arange(len(a)), np.where(m)[0], a[m])


def _ema(a: np.ndarray, tau: float) -> np.ndarray:
    out = np.empty_like(a)
    out[0] = a[0]
    al = 1.0 / tau
    for t in range(1, len(a)):
        out[t] = out[t - 1] + (a[t] - out[t - 1]) * al
    return out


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
    central_on: np.ndarray | None = None,   # bool per hour: whole-house heating/cooling ran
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
    # The central system adds an unmeasured amount of heat to every room, so those hours fit no term of the model.
    central = np.zeros(n, dtype=bool)
    if central_on is not None:
        on = np.asarray(central_on, dtype=bool)
        for lag in range(CENTRAL_TAIL + 1):
            central[lag:] |= on[:n - lag]
        for j in range(K + 1):
            bad_step |= central[j:j + m_]
    heat_step = np.zeros_like(dT, dtype=bool)
    for j in range(K + 1):
        heat_step |= heating[:, j:j + m_]

    results: dict[str, RoomResult] = {}
    wind_all = {i: (avg(r.wind) if r.wind is not None else None) for i, r in enumerate(rooms)}
    sun_room_all = {i: (avg(r.sun_override) if r.sun_override is not None else sunm) for i, r in enumerate(rooms)}
    for i, r in enumerate(rooms):
        sun_i = sun_room_all[i]
        wind_i = wind_all[i]
        res = RoomResult(name=r.name, central_hours=int(central.sum()))
        results[r.name] = res
        others = [j for j in range(len(rooms)) if j != i]
        # reference: mean of other rooms not heated in this step
        ref_vals = np.where(heat_step[others] | ~np.isfinite(Tm[others]), np.nan, Tm[others])
        with np.errstate(all="ignore"):
            ref = np.nanmean(ref_vals, axis=0) if others else np.full(m_, np.nan)
        base_ok = np.isfinite(dT[i]) & np.isfinite(Tm[i]) & np.isfinite(Om) & np.isfinite(sun_i) & np.isfinite(sunm) & (np.isfinite(wind_i) if wind_i is not None else True) & ~bad_step[i]
        use_ref = np.isfinite(ref)
        passive = base_ok & ~heat_step[i]
        res.passive_hours = int(passive.sum())
        res.heating_hours = int((base_ok & heat_step[i]).sum())
        if res.passive_hours < MIN_PASSIVE_HOURS:
            res.notes.append("not enough hours without heating")
            continue
        def shifted(d):
            return outdoor if d == 0 else np.concatenate([np.full(d, outdoor[0]), outdoor[:-d]])

        f_out_by_lag = {d: avg(shifted(d)) - Tm[i] for d in LAGS}
        f_out = f_out_by_lag[0]
        okT = np.isfinite(T[i]) & np.isfinite(outdoor)
        if okT.sum() >= 24:
            res.delta_t_mean = float(np.mean(T[i][okT] - outdoor[okT]))
            last = okT.copy(); last[:-24] = False
            if last.sum() >= 12:
                res.delta_t_24h = float(np.mean(T[i][last] - outdoor[last]))
        f_ref = np.where(use_ref, ref - Tm[i], 0.0)
        has_ref = int((passive & use_ref).sum()) >= MIN_PASSIVE_HOURS
        if not has_ref:
            res.notes.append("no reference rooms available; outdoor coupling only")
        Tfill = _fill(T[i])
        Wm = {tau: avg(_ema(Tfill, tau)) - Tm[i] for tau in WALL_TAUS}

        def design(tau, with_sun, with_wind=False, lag=0):
            fo = f_out_by_lag[lag]
            c = [fo] + ([f_ref] if has_ref else [])
            if tau:
                c.append(Wm[tau])
            if with_wind and wind_i is not None:
                c.append(wind_i * fo)
            if with_sun:
                c.append(sun_i)
            return np.column_stack(c)

        valid = passive & (use_ref if has_ref else True)
        night = valid & (sunm < NIGHT_SUN) & _dark_before(sun, m_, K, DARK_LEAD)
        res.night_hours = int(night.sum())
        used_night = res.night_hours >= MIN_NIGHT_HOURS
        fit_mask = night if used_night else valid
        if not used_night:
            res.notes.append("few night hours: fitted on all hours (sun term joint)")
        with_sun = not used_night
        y_all = dT[i]

        # choose simple vs wall-storage model by time-split cross-validation
        idx = np.where(fit_mask)[0]
        tau_best = None
        use_wind = False
        lag_best = 0
        if len(idx) >= 60:
            cut = idx[int(len(idx) * 0.7)]
            tr = fit_mask & (np.arange(m_) <= cut)
            te = fit_mask & (np.arange(m_) > cut)

            def rmse(tau, wnd=False, lag=0):
                X = design(tau, with_sun, wnd, lag)
                c = _nnls(X[tr], y_all[tr])
                return float(np.sqrt(np.mean((y_all[te] - X[te] @ c) ** 2)))

            base_err = rmse(None)
            errs = {tau: rmse(tau) for tau in WALL_TAUS}
            t_min = min(errs, key=errs.get)
            if errs[t_min] < 0.97 * base_err:
                tau_best = t_min
            cur = errs[t_min] if tau_best else base_err
            lag_errs = {d: rmse(tau_best, False, d) for d in LAGS}
            d_min = min(lag_errs, key=lag_errs.get)
            if d_min > 0 and lag_errs[d_min] < 0.97 * cur:
                lag_best = d_min
                cur = lag_errs[d_min]
            if wind_i is not None and rmse(tau_best, True, lag_best) < WIND_GAIN * cur:
                use_wind = True
        res.model = ("wall" if tau_best else "simple") + ("+lag" if lag_best else "") + ("+wind" if use_wind else "")
        res.lag_hours = lag_best
        f_out = f_out_by_lag[lag_best]
        f_wind = wind_i * f_out if wind_i is not None else None
        X = design(tau_best, with_sun, use_wind, lag_best)
        y = y_all[fit_mask]
        coef = _nnls(X[fit_mask], y)
        pred = X[fit_mask] @ coef
        ss_tot = float(np.sum((y - y.mean()) ** 2))
        res.r2 = float(1 - np.sum((y - pred) ** 2) / ss_tot) if ss_tot > 1e-9 else None
        k = 0
        res.a_out = float(coef[k]); k += 1
        res.b_nbr = float(coef[k]) if has_ref else 0.0
        k += 1 if has_ref else 0
        if tau_best:
            res.c_wall = float(coef[k]); res.wall_tau_h = float(tau_best); k += 1
        wall = Wm[tau_best] if tau_best else 0.0
        wind_col = None
        if use_wind:
            wind_col = k
            res.wind_coef = float(coef[k]); k += 1
            res.a_calm = res.a_out
            res.a_out = res.a_out + res.wind_coef          # reported at average wind
        wterm = (res.wind_coef or 0.0) * f_wind if use_wind else 0.0
        if with_sun:
            res.s_sun = float(coef[k])
        else:  # sun gain from daytime residual after the night-fitted losses
            day = passive & (sunm > 0.05) & (use_ref if has_ref else True)
            base = (res.a_calm if use_wind else res.a_out) * f_out + res.b_nbr * f_ref + (res.c_wall or 0.0) * wall + wterm
            if day.sum() >= 12:
                resid_d = y_all[day] - base[day]
                ss_d = float(np.sum((resid_d - resid_d.mean()) ** 2))

                def day_fit(sx):
                    sm = sx[day]
                    sv = float(max(0.0, np.sum(resid_d * sm) / np.sum(sm * sm)))
                    r2d = float(1 - np.sum((resid_d - sv * sm) ** 2) / ss_d) if ss_d > 1e-9 else None
                    return sv, r2d

                res.s_sun, res.r2_day = day_fit(sun_i)
                res.sun_model = "facade" if r.sun_override is not None else "horizontal"
                if r.sun_override is not None:       # keep the window-direction sun only if it explains the day better
                    s_h, r2_h = day_fit(sunm)
                    if (r2_h or -9) > (res.r2_day or -9):
                        res.s_sun, res.r2_day, res.sun_model = s_h, r2_h, "horizontal"
                        sun_i = sunm
                        res.notes.append("window direction did not improve the sun fit; horizontal sun used")
            else:
                res.s_sun = 0.0
        res.loss_total = res.a_out + res.b_nbr
        res.tau_hours = 1 / res.loss_total if res.loss_total > 1e-4 else None
        days = max((times[-1] - times[0]) / 86400, 1)
        res.solar_rise_c_per_day = float(res.s_sun * np.nansum(sun_i[base_ok]) / days)

        # uncertainty: bootstrap over whole days
        day_id = (times[:m_] // 86400).astype(int)
        ud = np.unique(day_id[fit_mask])
        rng = np.random.default_rng(7)
        a_samples = []
        if len(ud) >= 4:
            rows = {d: np.where(fit_mask & (day_id == d))[0] for d in ud}
            for _ in range(N_BOOT):
                pick = np.concatenate([rows[d] for d in rng.choice(ud, len(ud))])
                cb = _nnls(X[pick], y_all[pick])
                a_samples.append(cb[0] + (cb[wind_col] if wind_col is not None else 0.0))
            res.a_lo, res.a_hi = (float(v) for v in np.percentile(a_samples, [10, 90]))
        ci_rel = ((res.a_hi - res.a_lo) / max(res.a_out, 0.004)) if res.a_lo is not None else 9.0

        # heating response
        hm = base_ok & heat_step[i] & (np.abs(Pm[i]) > 0)
        if res.heating_hours >= MIN_HEATING_HOURS and hm.sum() >= MIN_HEATING_HOURS:
            passive_pred = ((res.a_calm if use_wind else res.a_out) * f_out + wterm + res.b_nbr * f_ref + (res.c_wall or 0.0) * wall
                            + res.s_sun * sun_i)
            resid = (dT[i] - passive_pred)[hm]
            pk = Pm[i][hm]
            p = float(np.sum(resid * pk) / np.sum(pk * pk))
            if p > 0.01:
                res.p_heat = p
                res.w_el_per_degc = res.loss_total / p * 1000
            else:
                res.notes.append("heating response not measurable")

        # confidence (a wide outdoor-loss range means outdoor vs neighbour loss cannot be separated)
        n_fit = int(fit_mask.sum())
        if used_night and n_fit >= 96 and (res.r2 or 0) >= 0.5 and ci_rel < 0.6 and has_ref:
            res.confidence = "high"
        elif n_fit >= 48 and (res.r2 or 0) >= 0.3 and ci_rel < 1.2:
            res.confidence = "medium"
        else:
            res.confidence = "low"
            if ci_rel >= 1.2:
                res.notes.append("outdoor loss poorly determined (wide range)")

    for r in results.values():
        if r.confidence == "low":
            r.notes.append("low confidence: sensor too noisy/coarse or too little data")
    fitted = [r for r in results.values() if r.a_out is not None]
    ok = [r for r in fitted if r.confidence in ("medium", "high")]
    ref_rooms = ok if len(ok) >= 2 else fitted      # median comes from trustworthy rooms when possible
    if len(ref_rooms) >= 2:
        med_a = float(np.median([r.a_out for r in ref_rooms]))
        med_sol = float(np.median([r.solar_rise_c_per_day for r in ref_rooms]))
        for r in fitted:                            # low-confidence rooms still get a value + range, flagged
            if med_a > 1e-6:
                r.loss_index = 100 * r.a_out / med_a
                if r.a_lo is not None:
                    r.loss_index_lo, r.loss_index_hi = 100 * r.a_lo / med_a, 100 * r.a_hi / med_a
            if med_sol > 1e-6:
                r.solar_index = 100 * r.solar_rise_c_per_day / med_sol
    return results
