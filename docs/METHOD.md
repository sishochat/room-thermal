# How Room Thermal Compare calculates

## 1. Data
Once an hour the integration reads the last 14 days from the Home Assistant recorder (long-term statistics, hourly mean; if a sensor has none, raw history is averaged per hour, time-weighted). Nothing is stored by the integration itself, so a restart loses nothing.

Inputs: an outdoor temperature sensor, and for each room a temperature sensor plus, optionally, a **power** sensor (W, hourly mean) or an **energy** counter (kWh, hourly change converted to W). A room without a power/energy sensor is treated as never heated.

## 2. Model
Optional inputs: a **weather entity** (its `cloud_coverage` attribute, from the recorder history) and a **climate entity** per room (its state, to tell cooling from heating).

For room *r*, step of 3 hours (overlapping windows, to average out sensor quantisation):

    ΔT/h = a·(T_out − T) + b·(T_ref − T) + s·sun + p·P

| term | meaning | unit |
|---|---|---|
| `T` | room temperature (mean over the step) | °C |
| `T_out` | outdoor temperature | °C |
| `T_ref` | mean temperature of the *other* rooms that are not heated in that step | °C |
| `sun` | max(0, sin of solar elevation) from the HA latitude/longitude and time, times a cloud factor `1 − 0.75·c^3.4` (c = cloud cover 0..1, Kasten–Czeplak). Without a weather entity: clear sky | 0..1 |
| `P` | electric power of the room's unit, **positive while heating, negative while cooling** (climate state `cool`/`dry` → negative; without a climate entity always heating) | kW |
| `a` | coupling to outdoors | 1/h |
| `b` | heat exchange with the rest of the house | 1/h |
| `s` | natural (solar) warming at full sun | °C/h |
| `p` | heating response | °C/h per kW |

**Fit.**
1. `a`, `b`, `s` are fitted by non-negative least squares (standardised columns, tiny ridge) on steps with **no heating** in the room, including 2 hours after heating stops (the unit and walls still release heat).
2. `p` is then fitted on steps with heating: the residual `ΔT/h − (passive prediction)` is regressed on `P` through the origin.

## 3. Results
* **Loss rate** `a + b` (1/h). **Cooling time constant** = 1 / (a + b), in hours.
* **Heat loss vs other rooms** = 100 × (a+b) / median(a+b over all rooms with medium/high confidence). 100 = typical; 200 = loses heat twice as fast.
* **Natural sun warming** = `s` × Σ sun / days = °C per day gained from the sun with no energy; **vs other rooms** is the same median ratio.
* **Heating response** `p` and **electric power per degree** = (a+b)/p × 1000 W per °C. This is the electric power needed to hold the room 1 °C above its surroundings. Because `p` is measured (it already contains the heat pump COP and the room's heat capacity), **no COP is assumed**. This is the key difference from Home Performance.
* **Confidence**: *high* ≥ 96 passive hours, R² ≥ 0.5 and a reference room available; *medium* ≥ 48 hours and R² ≥ 0.3; otherwise *low* (the room is then not ranked).

## 4. Differences from Home Performance
Home Performance (v1.4.2) computes `K = energy × assumed efficiency / (ΔT × hours)` for one room against the outdoor temperature, and then derives COP back from that same K, so the "measured" COP only returns the assumption. Room Thermal Compare instead:
* compares **every room against the others** and against outdoors,
* models **free solar warming** explicitly, so a sunny room is not mistaken for a leaky or well-insulated one,
* uses **cooling and heating dynamics together**, with no assumed COP.

## 5. Limitations
* The recorder usually keeps fewer days than the 14-day window (e.g. 10). Weather attributes and climate modes only exist for those days: hours without cloud data (when a weather entity is configured) and heating hours with unknown mode (when a climate entity is configured) are **excluded**, never assumed clear-sky or heating. The analysis therefore uses fewer hours until enough history accumulates; the `passive_hours` attribute shows how many.
* Cloud cover only affects the sun term through the hourly weather attribute. Cooling is assumed to remove heat with the same response `p` as heating adds it.
* Without a climate entity the sign of `P` is always positive, so a cooling season would be mis-fitted: add the climate entity to rooms with an AC.
* Identifiability: outdoor and neighbour coupling are correlated; trust `a + b` and the ranking more than the split.
* A sensor in direct sun, next to glass, or measuring the heater's own air gives biased values (low confidence is reported when the fit is poor).
* Absolute numbers (W/°C) are relative to "surroundings", not a calibrated building K. Use them to compare rooms and days.
* Not validated against a blower-door or co-heating test.
