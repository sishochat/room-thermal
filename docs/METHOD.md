# How Room Thermal Compare calculates

## 1. Data
Once an hour the integration reads the last 14 days from the Home Assistant recorder (long-term statistics, hourly mean; if a sensor has none, raw history is averaged per hour, time-weighted). Nothing is stored by the integration itself, so a restart loses nothing.

Inputs: an outdoor temperature sensor, and for each room a temperature sensor plus, optionally, a **power** sensor (W, hourly mean) or an **energy** counter (kWh, hourly change converted to W). A room without a power/energy sensor is treated as never heated.

**Central system (optional).** A system that heats or cools the whole house adds an unmeasured amount of heat to every room, so its hours fit no term of the model. Every step that touches an hour when it ran, or one of the 2 hours after, is excluded for all rooms. A power/energy sensor is active above 50 W (hourly mean); a switch is active if it was on at any time in the hour. With several entities, all those with data in that hour must be active. Hours with no data for any of them count as not running. The attribute `central_hours_skipped` shows how many hours were left out.

## 2. Model
Optional inputs: a **weather entity** (its `cloud_coverage`, `wind_speed` and `wind_bearing` attributes, from the recorder history), a **climate entity** per room (its state, to tell cooling from heating) and a **window direction** per room (degrees from north; kept in the Home Assistant config entry, not in this repository).

For room *r*, step of 3 hours (overlapping windows, to average out sensor quantisation):

    ΔT/h = a·(T_out − T) + w·v·(T_out − T) + b·(T_ref − T) + c·(W − T) + s·sun + p·P

| term | meaning | unit |
|---|---|---|
| `T` | room temperature (mean over the step) | °C |
| `T_out` | outdoor temperature | °C |
| `T_ref` | mean temperature of the *other* rooms that are not heated in that step | °C |
| `W` | slow storage (walls, floor, furniture): an exponentially lagged copy of the room's own temperature, time constant 6, 12, 24 or 48 h | °C |
| `sun` | max(0, sin of solar elevation) from the HA latitude/longitude and time, times a cloud factor `1 − 0.75·c^3.4` (cloud cover 0..1, Kasten–Czeplak). Without a weather entity: clear sky | 0..1 |
| `P` | electric power of the room's unit, **positive while heating, negative while cooling** (climate state `cool`/`dry`; without a climate entity always heating) | kW |
| `a` | coupling to outdoors, the insulation metric | 1/h |
| `v`, `w` | wind speed relative to its mean, weighted by how much the room's windows face the wind (0.5 + 0.5·cos of the angle between the wind-from bearing and the window direction; 1 if no direction); `w` is an extra outdoor coupling per unit of relative wind. The reported `a` is at average wind, and `a` at calm is an attribute | 1/h |
| `b` | heat exchange with the rest of the house | 1/h |
| `c` | coupling to the slow storage | 1/h |
| `s` | natural (solar) warming at full sun | °C/h |
| `p` | heating response | °C/h per kW |

**Fit, in this order.**
1. **Losses from deep night only.** `a`, `b` (and `c`) are fitted by non-negative least squares (standardised columns, tiny ridge) on steps that are dark *and* were dark for the 4 hours before (stored solar heat has gone), with no heating in the room (plus 1 hour after it stops). If fewer than 36 such hours exist, all unheated hours are used and `s` is fitted jointly (a note says so).
2. **Wall storage, response delay and wind only if they help.** The outdoor temperature may enter with a delay `d` of 0, 1, 2, 3, 4, 6, 8 or 12 hours (the room reacts to what outdoors did `d` hours ago); the delay with the lowest held-out error is kept only if it is at least 3% better than no delay, and is reported as *response delay*. The model with `c` replaces the simple one only when its error on a held-out last 30% of the nights is at least 3% lower. The wind term must lower it by 8% (it has few independent days). With 10 to 14 days of history they often do not help; then they stay out.
3. **Sun.** `s` is fitted on daylight steps from what is left after the night-fitted losses, so daytime heating cannot pollute the insulation estimate. With a window direction, the sun term is the direct sun on a vertical facade, `cos(elevation)·cos(sun azimuth − window direction)`, and it replaces the horizontal factor `sin(elevation)` **only if it explains the daytime residual better** (`r2_day`); the attribute `sun_model` says which was used.
4. **Heating response.** `p` is fitted on steps with heating from the remaining residual, through the origin.
5. **Uncertainty.** The night fit is repeated 60 times on resampled whole days; the 10th to 90th percentile of `a` is the shown range.

## 3. Results
* **Heat loss vs other rooms** = 100 × `a` / median(`a` over rooms with medium/high confidence). 100 is typical, 200 loses heat to outdoors twice as fast. It is based on outdoor loss only, not on heat passing to neighbouring rooms. The attribute `loss_index_range` gives the range from the bootstrap.
* **Mean indoor-outdoor difference** over the whole window, with the last 24 hours as an attribute (`delta_t_last_24h`), to follow the long-run gap between inside and outside.
* **Cooling time constant** = 1 / (a + b) in hours (air to its surroundings).
* **Natural sun warming** = `s` × Σ sun / days = °C per day gained from the sun with no energy; **vs other rooms** is the same median ratio.
* **Heating response** `p` and **electric power per degree** = (a+b)/p × 1000 W per °C: the electric power needed to hold the room 1 °C above its surroundings. Because `p` is measured (it already contains the heat pump COP and the room's heat capacity), **no COP is assumed**. This is the key difference from Home Performance.
* **Confidence**: *high*: ≥ 96 deep-night hours, R² ≥ 0.5, range of `a` narrower than 60% of `a`, and a reference room; *medium*: ≥ 48 hours, R² ≥ 0.3, range narrower than 120%; otherwise *low*, and the room is not ranked (a wide range means outdoor and neighbour loss cannot be separated).

## 4. Differences from Home Performance
Home Performance (v1.4.2) computes `K = energy × assumed efficiency / (ΔT × hours)` for one room against the outdoor temperature, and then derives COP back from that same K, so the "measured" COP only returns the assumption. Room Thermal Compare instead:
* compares **every room against the others** and against outdoors,
* models **free solar warming** explicitly, so a sunny room is not mistaken for a leaky or well-insulated one,
* uses **cooling and heating dynamics together**, with no assumed COP.

## 5. Limitations
* The recorder usually keeps fewer days than the 14-day window (e.g. 10). Weather attributes and climate modes only exist for those days: hours without cloud data (when a weather entity is configured) and heating hours with unknown mode (when a climate entity is configured) are **excluded**, never assumed clear-sky or heating. The analysis therefore uses fewer hours until enough history accumulates; the `passive_hours` attribute shows how many.
* Cloud cover only affects the sun term through the hourly weather attribute. Cooling is assumed to remove heat with the same response `p` as heating adds it.
* Without a climate entity the sign of `P` is always positive, so a cooling season would be mis-fitted: add the climate entity to rooms with an AC.
* Identifiability: outdoor and neighbour coupling are correlated. When their split is not determined the room gets low confidence instead of a precise-looking number.
* Without knowing how much heat actually enters a room, rooms can be ranked but a true insulation value (W/K) cannot be obtained. A closed room heated overnight with an electric heater on a meter (all of the power becomes heat) gives that value.
* Window direction: only direct sun on one facade is modelled. Rooms with windows on several sides, skylights, roof heating, shading and thermal lag make the horizontal factor win; this is checked per room, not assumed.
* Wind uses the weather entity's wind at its station, not at the building.
* A sensor in direct sun, next to glass, or measuring the heater's own air gives biased values (low confidence is reported when the fit is poor).
* Absolute numbers (W/°C) are relative to "surroundings", not a calibrated building K. Use them to compare rooms and days.
* Not validated against a blower-door or co-heating test.
