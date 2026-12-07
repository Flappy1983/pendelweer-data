#!/usr/bin/env python3
"""Pendelweer: speedpedelec-pendel Hasselt -> Lummen (vertrek 7u30, terug 15u; woensdag 12u20)
en MTB-weer op vrije dagen. Kledij volgt Geerts eigen lagensysteem (functie outfit).

Gebruik:
  python3 pendelweer.py --modellen DATA_DIR [--datum JJJJ-MM-DD] [--kmi JSON] [--dashboard OUT.json]
      DATA_DIR: map data/ uit github.com/Flappy1983/pendelweer-data (9 weermodellen, Open-Meteo)
      exitcode 3 = modeldata ouder dan 24 u of te weinig modellen: gebruik dan de reserve hieronder
  python3 pendelweer.py --bronnen bronnen.json         (reserve: 5 weersites)
bronnen.json: {"datum": "JJJJ-MM-DD", "reserve": true, "kmi": [{"kleur": "geel", "fenomeen": "gladheid"}],
  "modder": "...", "bronnen": {"naam": {"t_heen", "t_terug", "rain_heen_mmh", "rain_terug_mmh", "rain_day_mm",
  "rain_prob", "rain_night_mm", "wind_kmh", "gust_kmh", "humidity_heen", "humidity_terug", "fog"}}}  (null = onbekend)
"""
import argparse, csv, datetime as dt, glob, json, math, os, statistics as st, sys
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Brussels")
SPEED = 45.0                                # km/u
FACE = 0.6                                  # wind op 10 m -> wind op rijhoogte
HEAD = {"heen": 310.0, "terug": 130.0}      # koers Hasselt->Lummen (NW) en terug (ZO)
# label, uren temperatuur, uren neerslag tijdens de rit, uren neerslag ervoor (wegdek)
GO = ("7u30", [7, 8], [8, 9], range(0, 8))
RETURN = {2: ("12u20", [12, 13], [13, 14], range(5, 13))}
RETURN_DEFAULT = ("15u", [15, 16], [15, 16], range(8, 16))
FREE = [("2026-11-02", "2026-11-08", "herfstvakantie"), ("2026-11-11", "2026-11-11", "Wapenstilstand"),
        ("2026-12-21", "2027-01-03", "kerstvakantie"), ("2027-02-08", "2027-02-14", "krokusvakantie"),
        ("2027-03-29", "2027-04-11", "paasvakantie"), ("2027-05-06", "2027-05-07", "Hemelvaart"),
        ("2027-05-17", "2027-05-17", "Pinkstermaandag"), ("2027-07-01", "2027-08-31", "zomervakantie")]
EXTRA_FREE = {}                             # school-eigen vrije dagen: {"JJJJ-MM-DD": "studiedag"}
DAYS = ["ma", "di", "wo", "do", "vr", "za", "zo"]
HEADS = ["🟢 SPEEDPEDELEC", "🟠 SPEEDPEDELEC, MET VOORBEHOUD", "🔴 AUTO"]
BASE = {"t-shirt", "thermische bloes", "2 thermische bloezen", "innerlayer lange mouwen",
        "thermische onderbroek"}                                     # onderlagen: blijven aan
FOG_VIS, FOG_SPREAD, FOG_WIND = 1000, 0.3, 8     # mist: zicht < 1 km, anders verzadigd (<=0,3°) en bijna windstil
MAX_AGE_H, STALE_MAX_H, MIN_MODELS = 9, 24, 3   # vers; tot 24 u bruikbaar met waarschuwing
COLS = {"temperature_2m": "T", "precipitation": "P", "snowfall": "S", "wind_speed_10m": "W",
        "wind_direction_10m": "D", "wind_gusts_10m": "G", "dew_point_2m": "Td", "visibility": "V",
        "cloud_cover_low": "CL", "cloud_cover_mid": "CM", "cloud_cover_high": "CH"}
ORDER = ["ecmwf_ifs025", "ecmwf_aifs025_single", "icon_seamless", "gfs_seamless", "meteofrance_seamless",
         "knmi_seamless", "dmi_seamless", "ukmo_seamless", "gem_seamless"]
NAMES = dict(zip(ORDER, ["ECMWF", "ECMWF-AI", "ICON", "GFS", "AROME", "HARMONIE-KNMI", "HARMONIE-DMI",
                         "UKMO", "GEM"]))
DASH_URL = "https://claude.ai/artifact/K6DQsSvSYcqM3NQpDMMLAD"
FEEDBACK_TOT = "2026-12-14"                 # tot dan vraagt het bericht elke schooldag of de wolken klopten


# ---------- hulpjes ----------

def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def n(x):
    """Afronden voor weergave: 0.5 naar boven, nooit -0."""
    return int(math.floor(x + 0.5)) or 0


def order(m):
    return ORDER.index(m) if m in ORDER else 99


def hhmm(iso):
    return iso[11:16] if iso and len(iso) >= 16 else None


def sun_times(day, lat=50.95, lon=5.25):
    """Zonsopkomst en -ondergang (NOAA-benadering, ~1-2 min nauwkeurig), lokale tijd HH:MM."""
    g = 2 * math.pi / 365 * (day.timetuple().tm_yday - 1)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    phi = math.radians(lat)
    ha = math.degrees(math.acos(math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(decl))
                                - math.tan(phi) * math.tan(decl)))
    base = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
    f = lambda m: (base + dt.timedelta(minutes=m)).astimezone(TZ).strftime("%H:%M")
    return f(720 - 4 * (lon + ha) - eqt), f(720 - 4 * (lon - ha) - eqt)


def free_label(d):
    s = d.isoformat()
    if s in EXTRA_FREE:
        return EXTRA_FREE[s]
    for a, b, name in FREE:
        if a <= s <= b:
            return name
    return "weekend" if d.weekday() >= 5 else None


def default_day():
    now = dt.datetime.now(TZ)
    return now.date() if now.hour < 16 else now.date() + dt.timedelta(days=1)


def wind_chill(T, v10):
    """JAG/TI-windchill (KMI, Environment Canada); v10 = wind op 10 m hoogte in km/u."""
    f = v10 ** 0.16
    return 13.12 + 0.6215 * T - 11.37 * f + 0.3965 * T * f


def frac(rs, cond, need=("T",)):
    sel = [r for r in rs if all(r.get(k) is not None for k in need)]
    return (sum(1 for r in sel if cond(r)), len(sel))


def p(fr):
    return fr[0] / fr[1] if fr[1] else 0.0


def fs(fr):
    return f"{fr[0]}/{fr[1]}"


def dewpoint(T, rh):
    if T is None or not rh:
        return None
    a, b = 17.62, 243.12
    g = math.log(min(max(rh, 1), 100) / 100) + a * T / (b + T)
    return b * g / (a - g)


# ---------- kledij: Geerts eigen lagensysteem ----------

def outfit(T_raw, rain, wet):
    """Op luchttemperatuur bij vertrek: zijn basis is al afgestemd op 45 km/u.
    Basis 5-10°: t-shirt, thermische bloes, windstopper, shacket, regenjas (windlaag) + winterhandschoenen.
    Onder 5°: 2 thermische bloezen, shacket én dikke softshell, inner + winterhandschoenen, buff + hoofd-windstopper,
    thermische onderbroek (zo gedragen en goed op 10/11 bij ~0° en op 12/11 bij ~4°).
    Kouder: lagen erbij. Warmer: lagen eraf. Regen: regenjas + regenbroek. Nat wegdek: overtrekschoenen.
    Beslist op de afgeronde temperatuur, dezelfde die in het bericht staat."""
    T = n(T_raw)
    if T >= 18:
        romp, handen = ["t-shirt"], []
    elif T >= 14:
        romp, handen = ["t-shirt", "innerlayer lange mouwen", "windstopper"], ["inner handschoenen"]
    elif T >= 10:
        romp, handen = ["t-shirt", "thermische bloes", "windstopper", "regenjas"], ["winterhandschoenen"]
    else:
        romp, handen = ["t-shirt", "thermische bloes", "windstopper", "shacket", "regenjas"], ["winterhandschoenen"]
    hoofd, benen = [], []
    if T < 5:
        benen, handen = ["thermische onderbroek"], ["inner handschoenen", "winterhandschoenen"]
        hoofd = ["buff", "hoofd-windstopper"]
        romp[romp.index("thermische bloes")] = "2 thermische bloezen"
        romp.insert(romp.index("regenjas"), "dikke softshell")
    if T <= -2:
        romp.insert(1, "innerlayer lange mouwen")
        i = romp.index("shacket")
        romp[i:i + 1] = ["shacket grijs", "shacket blauw"]     # vanaf -2°: twee shackets (30/11)
    if rain and "regenjas" not in romp:
        romp.append("regenjas")
    if rain:
        benen.append("regenbroek")
    voeten = ["overtrekschoenen"] if (rain or wet) else []
    return {"romp": romp, "handen": handen, "hoofd": hoofd, "benen": benen, "voeten": voeten}


CATS = ("romp", "handen", "hoofd", "benen", "voeten")
LAYERS = ["t-shirt", "innerlayer lange mouwen", "thermische bloes", "2 thermische bloezen", "2e thermische bloes",
          "windstopper", "shacket", "shacket grijs", "shacket blauw", "dikke softshell", "regenjas",
          "inner handschoenen", "winterhandschoenen", "buff", "hoofd-windstopper",
          "thermische onderbroek", "regenbroek", "overtrekschoenen"]          # van binnen naar buiten


def show_outfit(o, rain=False):
    o = {**o, "romp": [x + " (als windlaag)" if x == "regenjas" and not rain else x for x in o["romp"]]}
    handen = "inner + winterhandschoenen" if len(o["handen"]) == 2 else " + ".join(o["handen"])
    parts = [" + ".join(o["romp"]), handen] + [" + ".join(o[c]) for c in ("hoofd", "benen", "voeten")]
    return " · ".join(x for x in parts if x)


def back_change(morning, back, colder=True):
    """Wat mag uit voor de terugrit, wat moet extra mee, en wat je dan aanhebt (per categorie).
    Onderlagen (BASE) blijven aan. De gewone shacket is de grijze. Wie 's ochtends al 2 thermische bloezen
    draagt, heeft de enkele bloes al aan; is het 's middags kouder, dan gaat de 2e bloes mee."""
    canon = lambda x: "shacket grijs" if x == "shacket" else x
    worn = [x for c in CATS for x in morning[c]]
    worn_c = [canon(x) for x in worn]
    need_all = [x for c in CATS for x in back[c]]
    need_c = [canon(x) for x in need_all]
    glove_keep = ("inner handschoenen" in need_all and "winterhandschoenen" not in need_all
                  and "winterhandschoenen" in worn and "inner handschoenen" not in worn)   # enkel winterhandschoenen bij
    uit, mee, terug = [], [], {}
    for c in CATS:
        kept = []
        for x in morning[c]:
            if x in BASE or canon(x) in need_c or (glove_keep and x == "winterhandschoenen") \
                    or (x == "2 thermische bloezen" and "thermische bloes" in need_c):
                kept.append(x)
            else:
                uit.append(x)
        now = []
        for y in back[c]:
            if canon(y) in worn_c:
                now.append(next(x for x in morning[c] if canon(x) == canon(y)))
            elif y == "thermische bloes" and "2 thermische bloezen" in worn:
                now.append("2 thermische bloezen")
            elif y == "2 thermische bloezen" and "thermische bloes" in worn:
                now += ["thermische bloes", "2e thermische bloes"]
                mee.append("2e thermische bloes")
            elif y == "inner handschoenen" and glove_keep:
                continue
            elif y in BASE and not colder:
                continue                                  # warmer: geen extra onderlaag aantrekken
            else:
                now.append(y)
                mee.append(y)
        terug[c] = sorted(now + [x for x in kept if x not in now],
                          key=lambda x: LAYERS.index(x) if x in LAYERS else 99)
    return uit, mee, terug


# ---------- samenvoegen en beslissen ----------

def aggregate(res):
    """Gemiddelde over modellen/bronnen; wie >4 °C van de mediaan afwijkt telt niet mee.
    Bronnen zonder eigen temperatuur (Timp) tellen wel mee voor regen/mist/wind, niet voor temperatuur."""
    res = {m: r for m, r in res.items() if r}
    own = [r["T"] for r in res.values() if not r.get("Timp")]
    if not own:
        return None
    med = st.median(own)
    keep = {m: r for m, r in res.items() if r.get("Timp") or abs(r["T"] - med) <= 4.0}
    rs = list(keep.values())
    rt = [r for r in rs if not r.get("Timp")]
    hourly = [r for r in rt if r.get("Phourly")] or rt     # sneeuw/ijzel: uurwaarden eerst
    a = {"out": sorted(set(res) - set(keep)), "rs": rt,
         "fog_names": [NAMES.get(m, m) for m in sorted(keep, key=order) if keep[m].get("fogv")],
         "T": mean([r["T"] for r in rt]), "Tlo": min(r["T"] for r in rt), "Thi": max(r["T"] for r in rt),
         "W": mean([r.get("W") for r in rs]), "G": mean([r.get("G") for r in rs]),
         "R": mean([r.get("R") for r in rt])}
    for k in ("CL", "CM", "CH"):
        a[k] = mean([r.get(k) for r in rs])
    a["wet"] = frac(rs, lambda r: r["P"] >= 0.2, ("P",))
    a["Pwet"] = mean([r["P"] for r in rs if r.get("P") is not None and r["P"] >= 0.2])
    a["heavy"] = frac(rs, lambda r: r["P"] >= 1.0, ("P",))
    a["winter"] = frac(hourly, lambda r: (r.get("S") or 0) > 0 or (r["T"] <= 1.5 and r["P"] >= 0.1), ("T", "P"))
    a["fog"] = frac(rs, lambda r: r["fogv"], ("fogv",))
    a["frost0"] = frac(rt, lambda r: r["T"] <= 0.5)
    a["frost1"] = frac(rt, lambda r: r["T"] <= 1.0)
    a["night"] = frac(rs, lambda r: r["Pn"] >= 0.3, ("Pn",))
    a["road"] = frac(rs, lambda r: r["Pprev"] >= 0.3, ("Pprev",))
    return a


def verdict(a):
    """0 = speedpedelec, 1 = met voorbehoud, 2 = auto (ook bij motregen). Rijm alleen is géén reden voor de auto."""
    lvl, why = 0, []

    def hit(level, text):
        nonlocal lvl
        lvl = max(lvl, level)
        why.append(text)
    refreeze = p(a["night"]) >= 0.4 and p(a["frost0"]) >= 0.5
    if p(a["winter"]) >= 0.3: hit(2, f"sneeuw of ijzel mogelijk ({fs(a['winter'])})")
    if refreeze: hit(2, "natte weg vriest op na nachtregen: zout spoelt weg")
    if (a["G"] or 0) >= 65: hit(2, f"stormstoten {a['G']:.0f} km/u")
    if p(a["heavy"]) >= 0.5 and (a["Pwet"] or 0) >= 1.5: hit(2, f"zware regen ~{a['Pwet']:.1f} mm/u")
    if p(a["wet"]) >= 0.4: hit(2, f"regen {fs(a['wet'])}")  # ook motregen = auto
    if p(a["fog"]) >= 0.5 and a["fog"][0] >= 2:
        hit(1, f"mist {fs(a['fog'])}: nat en slecht zicht, lichten aan")
    elif a["fog"][0] >= 2:
        why.append(f"mist mogelijk ({', '.join(a.get('fog_names') or []) or fs(a['fog'])}): lichten aan, val op")
    if 50 <= (a["G"] or 0) < 65: hit(1, f"stoten {a['G']:.0f} km/u")
    if a["T"] <= -6: hit(1, f"streng koud ({n(a['T'])}°)")
    if not refreeze and p(a["winter"]) < 0.3 and p(a["frost1"]) >= 0.5:
        why.append("rijm mogelijk op bruggen en markeringen")
    if p(a["road"]) >= 0.4 and p(a["wet"]) < 0.3:
        why.append("wegdek nog nat van eerdere regen")
    return lvl, why


# ---------- tekst ----------

def ride_line(label, a, feel):
    s = f"{label}: {n(a['T'])}°" + (f" (rijgevoel {n(a['R'])}°)" if feel and a["R"] is not None else "")
    if a["wet"][1] == 0:
        s += " · regen onbekend"
    elif a["wet"][0] == 0:
        s += f" · droog ({fs(a['wet'])})"
    else:
        s += f" · regen {fs(a['wet'])}" + (f" (~{a['Pwet']:.1f} mm/u)" if a["Pwet"] else "")
    if a["fog"][0]:
        s += f" · mist {fs(a['fog'])}"
    if a["W"] is not None:
        s += f" · wind {a['W']:.0f}" + (f", stoten {a['G']:.0f}" if a["G"] is not None else "") + " km/u"
    if a["Thi"] - a["Tlo"] >= 3:
        s += f" · spreiding {n(a['Tlo'])}..{n(a['Thi'])}°"
    return s


def format_work(day, ao, ab, ret, sunrise):
    lo, wo = verdict(ao)
    lb, wb = verdict(ab) if ab else (0, [])
    lvl = max(lo, lb)
    morning = outfit(ao["T"], p(ao["wet"]) >= 0.3, p(ao["road"]) >= 0.4)
    lines = [f"{HEADS[lvl]} — {DAYS[day.weekday()]} {day.day}/{day.month}",
             ride_line(f"Heen 7u30 (zon op {sunrise})", ao, True),
             ("Als je toch fietst: " if lvl == 2 else "Aan: ") + show_outfit(morning, p(ao["wet"]) >= 0.3)]
    if ab:
        lines.append(ride_line(f"Terug {ret}", ab, False))
        uit, mee, _ = back_change(morning, outfit(ab["T"], p(ab["wet"]) >= 0.3, p(ab["road"]) >= 0.4),
                                  n(ab["T"]) < n(ao["T"]))
        if mee:
            lines.append("Mee voor terug: " + ", ".join(mee))
        if uit:
            lines.append("Terug kan uit: " + ", ".join(uit))
    why = [f"heen: {w}" for w in wo] + [f"terug: {w}" for w in wb]
    if why:
        lines.append("Let op: " + "; ".join(why))
    return lvl, lines, set(ao["out"]) | set(ab["out"] if ab else [])


def format_mtb(day, label, a, mud, sunset, unit):
    rs = a["rs"]
    tlo, thi = mean([r["Tlo"] for r in rs]), mean([r["Thi"] for r in rs])
    psum = mean([r.get("Psum") for r in rs if r.get("Psum") is not None and (r.get("P") or 0) >= 0.2])
    lvl, why = 0, []
    if (a["G"] or 0) >= 60: lvl, why = 2, why + [f"stoten {a['G']:.0f} km/u: takken in het bos"]
    if p(a["wet"]) >= 0.5: lvl, why = max(lvl, 1), why + [f"nat ({fs(a['wet'])} {unit})"]
    if tlo is not None and tlo <= 0.5 and p(a["wet"]) >= 0.3: lvl, why = max(lvl, 1), why + ["glad (wortels, ijs)"]
    head = ["🟢 MTB-weer", "🟠 MTB kan, nat/glad", "🔴 geen MTB-weer"][lvl]
    s = f"Overdag: {n(tlo)}–{n(thi)}° · " + (f"droog ({fs(a['wet'])})" if a["wet"][0] == 0 else f"regen {fs(a['wet'])}")
    if psum:
        s += f" (~{psum:.0f} mm)"
    if a["G"] is not None:
        s += f" · wind {a['W']:.0f}, stoten {a['G']:.0f} km/u"
    elif a["W"]:
        s += f" · wind {a['W']:.0f} km/u"
    if mud:
        s += f" · {mud}"
    if sunset:
        s += f" · zon onder {sunset}"
    lines = [f"{head} — {DAYS[day.weekday()]} {day.day}/{day.month} ({label})", s]
    if why:
        lines.append("Let op: " + "; ".join(why))
    return lvl, lines, set(a["out"])


def apply_kmi(lines, lvl, label, kmi):
    kmi = [w for w in kmi or [] if isinstance(w, dict) and w.get("kleur")]
    if not kmi:
        return lines
    hard = ("glad", "sneeuw", "ijzel", "storm", "wind")
    if not label:
        sev = max(2 if w["kleur"].lower() in ("oranje", "rood") and any(h in (w.get("fenomeen") or "").lower() for h in hard)
                  else 1 if any(h in (w.get("fenomeen") or "").lower() for h in hard[:3]) else 0 for w in kmi)
        if sev > lvl:
            lines[0] = HEADS[sev] + lines[0][lines[0].index(" — "):]
    lines.insert(1, "KMI: " + "; ".join(f"code {w['kleur']} {w.get('fenomeen') or ''}".strip() for w in kmi))
    return lines


# ---------- route 1: 9 weermodellen (Open-Meteo via GitHub) ----------

def read_models(data_dir):
    models = {}
    for path in sorted(glob.glob(os.path.join(data_dir, "*.csv"))):
        name = os.path.splitext(os.path.basename(path))[0]
        if name == "daily":
            continue
        rows = {}
        with open(path, encoding="utf-8") as f:
            for rec in csv.DictReader(f):
                try:
                    t = dt.datetime.fromisoformat(rec["time"])
                except (KeyError, TypeError, ValueError):
                    continue
                rows[t] = {short: num(rec.get(col)) for col, short in COLS.items()}
        if any(r["T"] is not None for r in rows.values()):
            models[name] = rows
    return models


def read_daily(path):
    days = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for rec in csv.DictReader(f):
                try:
                    d = dt.date.fromisoformat((rec.get("time") or "")[:10])
                except ValueError:
                    continue
                days[d] = {"rain": num(rec.get("precipitation_sum")),
                           "sunrise": rec.get("sunrise") or None, "sunset": rec.get("sunset") or None}
    return days


def pick(rows, day, hours, key):
    """Waarden op uren t.o.v. middernacht van 'day' (negatief = de avond ervoor)."""
    base = dt.datetime(day.year, day.month, day.day)
    out = []
    for h in hours:
        r = rows.get(base + dt.timedelta(hours=h))
        if r and r.get(key) is not None:
            out.append(r[key])
    return out


def model_ride(rows, day, t_hours, p_hours, prev_hours, heading, night=False):
    Ts = pick(rows, day, t_hours, "T")
    if not Ts:
        return None
    T = mean(Ts)
    Td = mean(pick(rows, day, t_hours, "Td"))
    W = mean(pick(rows, day, t_hours, "W")) or 0.0
    Ds = pick(rows, day, t_hours, "D")
    if Ds:
        D = math.degrees(math.atan2(sum(math.sin(math.radians(x)) for x in Ds),
                                    sum(math.cos(math.radians(x)) for x in Ds)))
        a = math.radians(D - heading)
        va = math.hypot(SPEED + W * FACE * math.cos(a), W * FACE * math.sin(a))
    else:
        va = math.hypot(SPEED, W * FACE)
    Pn = pick(rows, day, range(-4, 7), "P") if night else []
    Pprev = pick(rows, day, prev_hours, "P")
    Vs = pick(rows, day, t_hours, "V")
    spread = (T - Td) if Td is not None else None
    fogv = (min(Vs) < FOG_VIS if Vs else
            (spread <= FOG_SPREAD and W <= FOG_WIND) if spread is not None else None)
    clouds = {k: mean(pick(rows, day, t_hours, k)) for k in ("CL", "CM", "CH")}
    return {**clouds, "T": T, "W": W, "fogv": fogv, "G": max(pick(rows, day, list(t_hours) + list(p_hours), "G"), default=None),
            "P": max(pick(rows, day, p_hours, "P"), default=None), "S": max(pick(rows, day, p_hours, "S"), default=None),
            "Phourly": True, "Pn": sum(Pn) if Pn else None, "Pprev": sum(Pprev) if Pprev else None,
            "spread": spread, "Timp": False, "R": wind_chill(T, va * 1.5)}


def model_mtb(rows, day):
    Ts = pick(rows, day, range(9, 17), "T")
    if not Ts:
        return None
    Ps = pick(rows, day, range(10, 17), "P")
    return {"T": mean(Ts), "Tlo": min(Ts), "Thi": max(Ts), "P": max(Ps, default=None),
            "Psum": sum(Ps) if Ps else None, "W": mean(pick(rows, day, range(9, 17), "W")) or 0.0,
            "G": max(pick(rows, day, range(9, 17), "G"), default=None)}


def dedup(models, day):
    """Seamless-modellen die buiten hun domein terugvallen op een ander model tellen maar één keer."""
    seen, keep, dup = {}, {}, []
    for m in sorted(models, key=order):
        sig = tuple(pick(models[m], day, range(24), "T"))
        if not sig:
            continue
        if sig in seen:
            dup.append((m, seen[sig]))
            continue
        seen[sig] = m
        keep[m] = models[m]
    return keep, dup


def run_models(data_dir, datum=None, kmi=None):
    day = dt.date.fromisoformat(datum) if datum else default_day()
    fetched = None
    try:
        with open(os.path.join(data_dir, "meta.json"), encoding="utf-8") as f:
            fetched = dt.datetime.fromisoformat(json.load(f)["fetched_utc"].replace("Z", "+00:00"))
    except (OSError, KeyError, ValueError):
        pass
    raw = read_models(data_dir)
    models, dup = dedup(raw, day)
    age = (dt.datetime.now(dt.timezone.utc) - fetched).total_seconds() / 3600 if fetched else None
    if fetched and not any(t.date() == day for r in raw.values() for t in r):
        return 3, f"MODELDATA_ONBRUIKBAAR: {day} valt buiten de verwachting in de data"
    if age is None or age > STALE_MAX_H or len(models) < MIN_MODELS:
        why = "geen tijdstempel" if age is None else f"data {age:.0f}u oud"
        return 3, f"MODELDATA_ONBRUIKBAAR: {why}, {len(models)} modellen voor {day}"
    daily = read_daily(os.path.join(data_dir, "daily.csv"))
    label = free_label(day)
    if label:
        a = aggregate({m: model_mtb(r, day) for m, r in models.items()})
        past = [daily.get(day - dt.timedelta(days=k), {}).get("rain") for k in (1, 2)]
        past = [x for x in past if x is not None]
        mud = None
        if past:
            tot = sum(past)
            mud = f"paden {'droog' if tot <= 1 else 'vochtig' if tot <= 5 else 'modderig'} ({n(tot)} mm de 2 dagen ervoor)"
        sunset = hhmm(daily.get(day, {}).get("sunset")) or sun_times(day)[1]
        lvl, lines, outs = format_mtb(day, label, a, mud, sunset, "modellen")
    else:
        ret, th, ph, prev = RETURN.get(day.weekday(), RETURN_DEFAULT)
        ao = aggregate({m: model_ride(r, day, GO[1], GO[2], GO[3], HEAD["heen"], night=True)
                        for m, r in models.items()})
        ab = aggregate({m: model_ride(r, day, th, ph, prev, HEAD["terug"]) for m, r in models.items()})
        if not ao:
            return 3, f"MODELDATA_ONBRUIKBAAR: geen uurwaarden voor de heenrit op {day}"
        sunrise = hhmm(daily.get(day, {}).get("sunrise")) or sun_times(day)[0]
        lvl, lines, outs = format_work(day, ao, ab, ret, sunrise)
    lines = apply_kmi(lines, lvl, label, kmi)
    q = None if label else cloud_question(data_dir, day)
    loc = fetched.astimezone(TZ)
    stamp = f"{loc:%H:%M}" if loc.date() == dt.datetime.now(TZ).date() else f"{DAYS[loc.weekday()]} {loc:%H:%M}"
    if age > MAX_AGE_H:
        lines.insert(1, f"⚠️ Modeldata van {stamp} ({age:.0f} u oud): de nachtelijke ophaalrun liep niet")
    used = [NAMES.get(m, m) for m in sorted(models, key=order) if m not in outs]
    foot = f"Modellen ({len(used)}): " + ", ".join(used)
    skip = ([f"{NAMES.get(m, m)} (uitschieter)" for m in sorted(outs, key=order)]
            + [f"{NAMES.get(a, a)} (kopie {NAMES.get(b, b)})" for a, b in dup])
    if skip:
        foot += " · niet geteld: " + ", ".join(skip)
    missing = [NAMES[m] for m in ORDER if m not in raw]
    if missing:
        foot += " · ontbreekt: " + ", ".join(missing)
    foot += f" · data van {stamp}"
    return 0, "\n".join(lines + [foot] + ([q] if q else []))


# ---------- dashboard: alle dagen in de data, per model en per uur ----------

def kmi_sev(kmi):
    kmi = [w for w in kmi or [] if isinstance(w, dict) and w.get("kleur")]
    hard = ("glad", "sneeuw", "ijzel", "storm", "wind")
    sev = max([2 if w["kleur"].lower() in ("oranje", "rood") and any(h in (w.get("fenomeen") or "").lower() for h in hard)
               else 1 if any(h in (w.get("fenomeen") or "").lower() for h in hard[:3]) else 0 for w in kmi] or [0])
    return sev, "; ".join(f"code {w['kleur']} {w.get('fenomeen') or ''}".strip() for w in kmi)


def hour_fog(rec):
    """Mist in één uur van één model, met dezelfde regel als de rit: zicht < 1 km, anders verzadigd en windstil."""
    if rec.get("V") is not None:
        return 1 if rec["V"] < FOG_VIS else 0
    if rec.get("T") is None or rec.get("Td") is None:
        return None
    return 1 if rec["T"] - rec["Td"] <= FOG_SPREAD and (rec.get("W") or 0) <= FOG_WIND else 0


def r1(x):
    return None if x is None else round(x, 1)


def read_profile(data_dir):
    """Wolkenprofiel (ICON): {uur: [(hoogte_km, bedekking%)]}; leeg als het bestand ontbreekt."""
    prof = {}
    fn = os.path.join(data_dir, "wolkenprofiel.csv")
    if os.path.exists(fn):
        with open(fn, encoding="utf-8") as f:
            for rec in csv.DictReader(f):
                try:
                    t = dt.datetime.fromisoformat(rec["time"])
                except (KeyError, TypeError, ValueError):
                    continue
                z, c = num(rec.get("height_m")), num(rec.get("cloud_cover"))
                if z is not None and c is not None:
                    prof.setdefault(t, []).append((round(max(z, 0) / 1000, 2), n(c)))
    return prof


def cloud_class(b):
    """Zelfde klassen als de wolkenkaart op het dashboard."""
    if b is None:
        return "geen dikke wolkenlaag"
    if b < 0.35:
        return f"laag grijs dek op {n(b * 10) * 100} m"
    if b < 1:
        return f"wolken laag, op {n(b * 10) * 100} m"
    if b < 2:
        return "wolken op 1 tot 2 km"
    return "wolken hoog, boven 2 km"


def cloud_question(data_dir, day):
    """Controlevraag: klopt de ICON-wolkenbasis bij vertrek met wat Geert buiten ziet?"""
    if day.isoformat() > FEEDBACK_TOT:
        return None
    prof = read_profile(data_dir)
    base = dt.datetime(day.year, day.month, day.day)
    lv = [z for h in GO[1] for z, c in prof.get(base + dt.timedelta(hours=h), []) if c >= 50]
    if not any(prof.get(base + dt.timedelta(hours=h)) for h in GO[1]):
        return None
    return (f"❓ Controle wolken 7u30: {cloud_class(min(lv) if lv else None)}. "
            "Klopt dat met wat je ziet? Antwoord kort (bv. \"klopt\" of \"was helder\").")


def export_dashboard(data_dir, path, first_day, kmi):
    """Schrijft één JSON met drie tabellen (dagen, modellen, uren) voor het dashboard."""
    fetched = None
    with open(os.path.join(data_dir, "meta.json"), encoding="utf-8") as f:
        fetched = dt.datetime.fromisoformat(json.load(f)["fetched_utc"].replace("Z", "+00:00"))
    raw = read_models(data_dir)
    daily = read_daily(os.path.join(data_dir, "daily.csv"))
    prof = read_profile(data_dir)
    dates = sorted({t.date() for r in raw.values() for t in r if t.date() >= first_day})
    out = {"meta": {"data_van": fetched.astimezone(TZ).strftime("%Y-%m-%d %H:%M"), "eerste_dag": first_day.isoformat()},
           "dagen": [], "modellen": [], "uren": [], "wolken": []}
    for day in dates[:4]:
        models, dup = dedup(raw, day)
        if len(models) < MIN_MODELS:
            continue
        label = free_label(day)
        row = {"datum": day.isoformat(), "dag": f"{DAYS[day.weekday()]} {day.day}/{day.month}",
               "vrij": label or "", "eerst": 1 if day == first_day else 0}
        kmi_txt = kmi_sev(kmi)[1] if day == first_day else ""
        kmi_note = [f"KMI: {kmi_txt}"] if kmi_txt else []
        if label:
            a = aggregate({m: model_mtb(r, day) for m, r in models.items()})
            if not a:
                continue
            lvl, lines, outs = format_mtb(day, label, a, None, None, "modellen")
            rs = a["rs"]
            past = [daily.get(day - dt.timedelta(days=k), {}).get("rain") for k in (1, 2)]
            past = [x for x in past if x is not None]
            psum = mean([r.get("Psum") for r in rs if r.get("Psum") is not None and (r.get("P") or 0) >= 0.2])
            notes = [w for l in lines if l.startswith("Let op: ") for w in l[len("Let op: "):].split("; ")]
            row.update(soort="mtb", niveau=lvl, keuze=["MTB-weer", "MTB kan, nat of glad", "Geen MTB-weer"][lvl],
                       kort=["MTB", "MTB, let op", "geen MTB"][lvl],
                       mtb_laag=n(mean([r["Tlo"] for r in rs])), mtb_hoog=n(mean([r["Thi"] for r in rs])),
                       regen=a["wet"][0], regen_van=a["wet"][1], regen_mm=n(psum) if psum else 0,
                       wind=n(a["W"] or 0), stoten=n(a["G"]) if a["G"] is not None else None,
                       paden_mm=n(sum(past)) if past else None,
                       zon_onder=hhmm(daily.get(day, {}).get("sunset")) or sun_times(day)[1],
                       letop=" · ".join(kmi_note + notes), kmi=kmi_txt)
        else:
            ret, th, ph, prev = RETURN.get(day.weekday(), RETURN_DEFAULT)
            ao = aggregate({m: model_ride(r, day, GO[1], GO[2], GO[3], HEAD["heen"], night=True)
                            for m, r in models.items()})
            ab = aggregate({m: model_ride(r, day, th, ph, prev, HEAD["terug"]) for m, r in models.items()})
            if not ao or not ab:
                continue
            lo, wo = verdict(ao)
            lb, wb = verdict(ab)
            lvl = max(lo, lb)
            if day == first_day:
                lvl = max(lvl, kmi_sev(kmi)[0])
            outs = set(ao["out"]) | set(ab["out"])
            morning = outfit(ao["T"], p(ao["wet"]) >= 0.3, p(ao["road"]) >= 0.4)
            back = outfit(ab["T"], p(ab["wet"]) >= 0.3, p(ab["road"]) >= 0.4)
            uit, mee, terug = back_change(morning, back, n(ab["T"]) < n(ao["T"]))
            why = [f"heen: {w}" for w in wo] + [f"terug: {w}" for w in wb]
            row.update(soort="werk", niveau=lvl,
                       keuze=["Speedpedelec", "Speedpedelec, met voorbehoud", "Auto"][lvl],
                       kort=["fiets", "fiets, let op", "auto"][lvl],
                       zon_op=hhmm(daily.get(day, {}).get("sunrise")) or sun_times(day)[0],
                       heen_t=n(ao["T"]), heen_laag=n(ao["Tlo"]), heen_hoog=n(ao["Thi"]), rijgevoel=n(ao["R"]),
                       heen_regen=ao["wet"][0], heen_regen_van=ao["wet"][1], mist=ao["fog"][0], mist_van=ao["fog"][1],
                       wind=n(ao["W"] or 0), stoten=n(ao["G"]) if ao["G"] is not None else None,
                       terug_tijd=ret, terug_t=n(ab["T"]), terug_regen=ab["wet"][0], terug_regen_van=ab["wet"][1],
                       terug_rijgevoel=n(ab["R"]) if ab["R"] is not None else None,
                       **{f"{w}_wolk_{nm}": (n(x[k]) if x.get(k) is not None else None)
                          for w, x in (("heen", ao), ("terug", ab))
                          for nm, k in (("laag", "CL"), ("midden", "CM"), ("hoog", "CH"))},
                       terug_laag=n(ab["Tlo"]), terug_hoog=n(ab["Thi"]),
                       terug_mist=ab["fog"][0], terug_mist_van=ab["fog"][1],
                       terug_wind=n(ab["W"] or 0), terug_stoten=n(ab["G"]) if ab["G"] is not None else None,
                       terug_romp=" + ".join(terug["romp"]),
                       terug_handen=" + ".join(terug["handen"]) or "geen",
                       terug_hoofd=" + ".join(terug["hoofd"]) or "niets extra",
                       terug_benen=" + ".join(terug["benen"]) or "niets extra",
                       terug_voeten=" + ".join(terug["voeten"]) or "niets extra",
                       aan_romp=" + ".join(morning["romp"]),
                       aan_handen=" + ".join(morning["handen"]) or "geen",
                       aan_hoofd=" + ".join(morning["hoofd"]) or "niets extra",
                       aan_benen=" + ".join(morning["benen"]) or "niets extra",
                       aan_voeten=" + ".join(morning["voeten"]) or "niets extra",
                       terug_uit=", ".join(uit) or "niets", mee_terug=", ".join(mee) or "niets",
                       letop=" · ".join(kmi_note + why), kmi=kmi_txt)
        used = [m for m in sorted(models, key=order) if m not in outs]
        row["modellen"] = len(used)
        row["data_van"] = fetched.astimezone(TZ).strftime("%H:%M")
        out["dagen"].append(row)
        for m in sorted(models, key=order):
            telt = "uitschieter" if m in outs else "ja"
            if label:
                mm = model_mtb(models[m], day)
                if not mm:
                    continue
                out["modellen"].append({"datum": day.isoformat(), "model": NAMES.get(m, m), "telt": telt,
                                        "laag": r1(mm["Tlo"]), "hoog": r1(mm["Thi"]),
                                        "regen_max": r1(mm["P"]), "regen_tot": r1(mm["Psum"]),
                                        "stoot": n(mm["G"]) if mm["G"] is not None else None})
                continue
            h = model_ride(models[m], day, GO[1], GO[2], GO[3], HEAD["heen"], night=True)
            if not h:
                continue
            b = model_ride(models[m], day, th, ph, prev, HEAD["terug"])
            vs = pick(models[m], day, GO[1], "V")
            out["modellen"].append({"datum": day.isoformat(), "model": NAMES.get(m, m), "telt": telt,
                                    "heen_t": r1(h["T"]), "heen_regen": r1(h["P"]),
                                    "zicht_km": r1(min(vs) / 1000) if vs else None,
                                    "stoot": n(h["G"]) if h["G"] is not None else None,
                                    "terug_t": r1(b["T"]) if b else None, "terug_regen": r1(b["P"]) if b else None})
        for a_, b_ in dup:
            out["modellen"].append({"datum": day.isoformat(), "model": NAMES.get(a_, a_),
                                    "telt": f"kopie {NAMES.get(b_, b_)}"})
        base = dt.datetime(day.year, day.month, day.day)
        for m in sorted(models, key=order):
            for hr in range(5, 19):
                rec = models[m].get(base + dt.timedelta(hours=hr))
                if rec and rec.get("T") is not None:
                    out["uren"].append({"datum": day.isoformat(), "uur": hr, "model": NAMES.get(m, m),
                                        "temp": r1(rec["T"]), "neerslag": r1(rec.get("P") or 0),
                                        "zicht_km": r1(rec["V"] / 1000) if rec.get("V") is not None else None,
                                        "mist": hour_fog(rec)})
        for hr in range(24):                                       # wolkendoorsnede: tijd x hoogte
            for z, c in prof.get(base + dt.timedelta(hours=hr), []):
                out["wolken"].append({"datum": day.isoformat(), "uur": hr, "hoogte_km": z, "bedekking": c})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    return out


# ---------- route 2 (reserve): weersites ----------

def src_rate(s, which):
    """Neerslag in mm/u rond de rit; bronnen met alleen een dagtotaal: dagtotaal/12 x kans."""
    r = s.get(f"rain_{which}_mmh")
    if r is None and s.get("rain_day_mm") is not None:
        prob = s.get("rain_prob")
        r = s["rain_day_mm"] / 12 * ((prob / 100) if prob is not None else 1)
    return r


def src_ride(s, which, T_fill):
    T, imp = s.get(f"t_{which}"), False
    if T is None:
        T, imp = T_fill, True
    if T is None:
        return None
    W = s.get("wind_kmh") or 0.0
    Td = dewpoint(T, s.get(f"humidity_{which}"))
    spread = (T - Td) if Td is not None else None
    if s.get("fog") and which == "heen":
        fogv = True
    elif spread is not None:
        fogv = spread <= FOG_SPREAD and W <= FOG_WIND
    else:
        fogv = None
    va = math.hypot(SPEED, W * FACE)               # windrichting onbekend: zijwind
    night = s.get("rain_night_mm") if which == "heen" else None
    return {"T": T, "W": W, "G": s.get("gust_kmh"), "P": src_rate(s, which),
            "Phourly": s.get(f"rain_{which}_mmh") is not None, "Pn": night, "Pprev": night,
            "spread": spread, "fogv": fogv, "Timp": imp, "R": wind_chill(T, va * 1.5)}


def run_sources(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    day = dt.date.fromisoformat(data["datum"])
    src = {k: v for k, v in (data.get("bronnen") or {}).items() if v}
    label = free_label(day)
    if not src:
        return f"{DAYS[day.weekday()]} {day.day}/{day.month}: geen bruikbare bronnen"
    if label:
        res = {}
        for k, s in src.items():
            lo, hi = s.get("t_heen"), s.get("t_terug")
            if lo is None and hi is None:
                continue
            lo, hi = (lo if lo is not None else hi), (hi if hi is not None else lo)
            res[k] = {"T": (lo + hi) / 2, "Tlo": lo, "Thi": hi, "P": src_rate(s, "terug"),
                      "Psum": s.get("rain_day_mm"), "W": s.get("wind_kmh") or 0.0, "G": s.get("gust_kmh")}
        a = aggregate(res)
        if not a:
            return f"{DAYS[day.weekday()]} {day.day}/{day.month}: geen temperaturen in de bronnen"
        lvl, lines, outs = format_mtb(day, label, a, data.get("modder"),
                                      data.get("zon_onder") or sun_times(day)[1], "bronnen")
    else:
        fill = {w: (st.median([s[f"t_{w}"] for s in src.values() if s.get(f"t_{w}") is not None])
                    if any(s.get(f"t_{w}") is not None for s in src.values()) else None) for w in ("heen", "terug")}
        ao = aggregate({k: src_ride(s, "heen", fill["heen"]) for k, s in src.items()})
        ab = aggregate({k: src_ride(s, "terug", fill["terug"]) for k, s in src.items()})
        if not ao:
            return f"{DAYS[day.weekday()]} {day.day}/{day.month}: geen temperaturen in de bronnen"
        lvl, lines, outs = format_work(day, ao, ab, RETURN.get(day.weekday(), RETURN_DEFAULT)[0],
                                       data.get("zon_op") or sun_times(day)[0])
    lines = apply_kmi(lines, lvl, label, data.get("kmi"))
    foot = f"Bronnen ({len(src) - len(outs)}): " + ", ".join(k for k in src if k not in outs)
    if outs:
        foot += " · uitschieter genegeerd: " + ", ".join(sorted(outs))
    if data.get("reserve"):
        foot += " · reserve: modeldata niet beschikbaar"
    return "\n".join(lines + [foot])


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--modellen")
    g.add_argument("--bronnen")
    ap.add_argument("--datum")
    ap.add_argument("--kmi", default="[]")
    ap.add_argument("--dashboard", help="schrijf ook de dashboarddata (JSON) naar dit pad")
    a = ap.parse_args()
    if a.bronnen:
        print(run_sources(a.bronnen))
        return
    try:
        kmi = json.loads(a.kmi)
    except ValueError:
        kmi = []
    code, text = run_models(a.modellen, a.datum, kmi)
    if code == 0 and a.dashboard:
        try:
            export_dashboard(a.modellen, a.dashboard, dt.date.fromisoformat(a.datum) if a.datum else default_day(), kmi)
            text += f"\n📊 Dashboard: {DASH_URL}"
        except Exception as e:  # het ochtendbericht gaat altijd voor
            print(f"DASHBOARD_MISLUKT: {e}", file=sys.stderr)
    print(text)
    sys.exit(code)


if __name__ == "__main__":
    main()
