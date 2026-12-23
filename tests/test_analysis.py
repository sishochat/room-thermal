"""Synthetic check: simulate rooms with known coefficients and recover them."""
import sys, pathlib
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "custom_components" / "room_thermal"))
from analysis import RoomSeries, analyze, solar_sin_elevation  # noqa: E402

rng = np.random.default_rng(1)
N = 14 * 24
t0 = 1_766_000_000 - (1_766_000_000 % 3600)
times = t0 + 3600 * np.arange(N)
lat, lon = 40.0, 20.0  # arbitrary test location
sun = np.array([max(0, solar_sin_elevation(t + 1800, lat, lon)) for t in times])
hour = (times // 3600) % 24
cloud = np.repeat(rng.uniform(0.3, 1, N // 24 + 1), 24)[:N]
sun_eff = sun * cloud
out = 11 + 5 * sun_eff + 2 * np.sin(np.arange(N) / 40) + rng.normal(0, 0.3, N)

true = {  # a, b, s, p
    "bed": (0.010, 0.010, 0.3, 0),
    "office": (0.012, 0.008, 0.5, 0),
    "living": (0.020, 0.010, 2.0, 0),
    "guest": (0.008, 0.012, 0.8, 1.2),
}
T = {k: np.full(N, 15.0) for k in true}
power = np.zeros(N); power[24 * 3: 24 * 5] = 1000  # guest heated for 2 days
for t in range(N - 1):
    ref = np.mean([T[k][t] for k in true])
    for k, (a, b, s, p) in true.items():
        P = power[t] / 1000 if k == "guest" else 0
        T[k][t + 1] = T[k][t] + a * (out[t] - T[k][t]) + b * (ref - T[k][t]) + s * sun_eff[t] + p * P
for k in T:
    T[k] = T[k] + rng.normal(0, 0.05, N)
rooms = [RoomSeries(k, T[k], power if k == "guest" else None) for k in true]
res = analyze(times.astype(float), out, rooms, sun)
for k, r in res.items():
    a, b, s, p = true[k]
    print(f"{k:7s} loss true={a+b:.3f} est={r.loss_total:.3f} | sun true={s} est={r.s_sun:.2f} | "
          f"p true={p} est={r.p_heat} | idx={r.loss_index:.0f} conf={r.confidence} r2={r.r2:.2f}")
# (sim reference includes the room itself, so true b_eff = 0.75*b; clouds attenuate fitted sun)
assert max(res, key=lambda k: res[k].loss_total) == "living"
assert max(res, key=lambda k: res[k].s_sun) == "living"
assert abs(res["living"].loss_total - 0.0275) < 0.01
assert res["living"].s_sun > res["bed"].s_sun
assert res["guest"].p_heat and abs(res["guest"].p_heat - 1.2) < 0.4
print("OK")

# --- cooling sign: a cooling unit with mode_sign=-1 must give the same positive p
from analysis import effective_sun  # noqa: E402
P2 = np.zeros(N); P2[24 * 8: 24 * 10] = 1000
T2 = T["bed"].copy()
for t_ in range(N - 1):
    pass
rooms2 = [RoomSeries(k, T[k], None) for k in true if k != "guest"]
g = np.full(N, 15.0)
for t_ in range(N - 1):
    ref = np.mean([T[k][t_] for k in ("bed", "office", "living")])
    a, b, s_, _ = true["guest"]
    g[t_ + 1] = g[t_] + a * (out[t_] - g[t_]) + b * (ref - g[t_]) + s_ * sun_eff[t_] - 1.2 * P2[t_] / 1000
rooms2.append(RoomSeries("guest", g, P2, mode_sign=-np.ones(N)))
res2 = analyze(times.astype(float), out, rooms2, sun)
print("cooling p est", res2["guest"].p_heat)
assert res2["guest"].p_heat and abs(res2["guest"].p_heat - 1.2) < 0.4
assert effective_sun(np.array([1.0]), np.array([100.0]))[0] < 0.3 and effective_sun(np.array([1.0]), None)[0] == 1.0
print("OK2")

# --- missing cloud data (older than recorder) must be excluded, not treated as clear sky
cl = np.full(N, 30.0); cl[:96] = np.nan
res3 = analyze(times.astype(float), out, rooms, effective_sun(sun, cl))
assert res3["living"].passive_hours <= N - 3 - 96 + 3, res3["living"].passive_hours
print("passive hours with 4 days of cloud gap:", res3["living"].passive_hours)
# unknown cooling/heating mode while the unit runs -> those hours excluded
ms = np.ones(N); ms[:24 * 6] = np.nan
res4 = analyze(times.astype(float), out, [RoomSeries(r.name, r.temp, r.power_w, mode_sign=ms if r.name == "guest" else None) for r in rooms], sun)
assert res4["guest"].heating_hours < res["guest"].heating_hours
print("OK3")
