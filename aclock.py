#!/usr/bin/env python3
"""AClock: a small 24-hour analog desktop clock widget.

The hour hand goes round once a day, with midnight (0) at the top and noon at
the bottom. The face also shows a tiny digital clock and the current moon phase.

The shaded band across the top is the real night where you are, worked out from
your latitude and longitude: it shrinks towards midsummer, grows towards
midwinter, and slides round the dial as solar midnight drifts away from clock
midnight. The darker core is the properly dark part, between civil dusk and
civil dawn; the lighter shoulders either side of it are twilight. Set your
place in ~/.config/aclock/config.json, or turn the whole thing off in the menu
for a plain 18:00 to 06:00 band.

Mouse and keys:
  drag with left button   move the clock (it snaps to screen corners and edges)
  scroll wheel            make it bigger or smaller
  drag the corner grip    resize (bottom-right, shows on hover)
  click the sun/moon icon switch light/dark mode (top-right, shows on hover)
  right-click             menu with all options
  D                       toggle light/dark
  Q or Esc                quit
  click the face          acknowledge an aurora alert and stop the flashing

Run with --test-alert to rehearse the aurora alert.
"""

import fcntl
import json
import math
import os
import signal
import sys
import threading
import time
import traceback
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

APP_NAME = "AClock"
CONFIG_DIR = os.path.join(GLib.get_user_config_dir(), "aclock")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
AUTOSTART_PATH = os.path.join(GLib.get_user_config_dir(), "autostart", "aclock.desktop")
ICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.svg")
LOCK_PATH = os.path.join(GLib.get_user_runtime_dir(), "aclock.lock")

MIN_SIZE = 110
MAX_SIZE = 900
SNAP_DISTANCE = 48  # px from a screen edge at which the clock snaps to it
SNAP_MARGIN = 8     # gap left between the clock and the screen edge
FLASH_SECONDS = 4   # how long a second launch lifts the clock above the windows

CLOCK_DEFAULTS = {
    "size": 220,
    "x": None,
    "y": None,
    "dark": True,
    "show_seconds": True,
    "on_top": False,
    # Where the clock is, for working out sunrise and sunset. Billings, MT.
    # Negative longitude is west, negative latitude is south.
    "latitude": 45.7833,
    "longitude": -108.5007,
    "real_night": True,
    # Aurora watch. Off the dial unless something is actually happening.
    "aurora_alerts": True,
    "aurora_probability": 25,   # chance in the corridor that earns a flash
    "aurora_reach_deg": 9,      # how far north to look: ~1000 km, see below
    "aurora_gate_kp": 4.0,      # below this, don't bother with the big file
    "aurora_poll_minutes": 10,
    # Each clock carries its own copy of all of the above, so a clone showing
    # another city keeps its own theme, size, corner and aurora watch.
    "name": "",             # city label under the date; blank hides the line
    "timezone": "",         # IANA name, e.g. Europe/Oslo; blank means this machine
    "hours": 24,            # 24 for the whole-day dial, 12 for an ordinary one
    "digital_hours": 24,    # the readout's own format, set separately
    "clone": False,         # marked on the face so the original is obvious
}

MAX_CLOCKS = 4

# Colours as (r, g, b, a) with 0..1 components.
THEMES = {
    "dark": {
        "face": (0.11, 0.12, 0.15, 0.92),
        "rim": (0.32, 0.35, 0.42, 1.0),
        "tick_major": (0.85, 0.87, 0.92, 1.0),
        "tick_minor": (0.50, 0.53, 0.60, 1.0),
        "number": (0.82, 0.84, 0.90, 1.0),
        "hour": (0.93, 0.94, 0.97, 1.0),
        "minute": (0.80, 0.83, 0.90, 1.0),
        "second": (0.95, 0.45, 0.30, 1.0),
        "digital": (0.70, 0.85, 1.00, 1.0),
        "night": (0.06, 0.07, 0.10, 0.85),
        "twilight": (0.06, 0.07, 0.10, 0.45),
        "aurora": (0.18, 0.95, 0.45, 0.30),
        "moon_lit": (0.95, 0.93, 0.82, 1.0),
        "moon_dark": (0.22, 0.24, 0.30, 1.0),
        "ui": (0.85, 0.87, 0.92, 0.85),
        "watermark": (0.85, 0.87, 0.92, 0.28),
    },
    "light": {
        "face": (0.97, 0.97, 0.95, 0.94),
        "rim": (0.62, 0.64, 0.68, 1.0),
        "tick_major": (0.15, 0.16, 0.20, 1.0),
        "tick_minor": (0.55, 0.57, 0.62, 1.0),
        "number": (0.20, 0.21, 0.26, 1.0),
        "hour": (0.10, 0.11, 0.14, 1.0),
        "minute": (0.22, 0.24, 0.30, 1.0),
        "second": (0.85, 0.25, 0.15, 1.0),
        "digital": (0.10, 0.35, 0.65, 1.0),
        "night": (0.80, 0.82, 0.88, 0.70),
        "twilight": (0.80, 0.82, 0.88, 0.37),
        "aurora": (0.10, 0.70, 0.33, 0.30),
        "moon_lit": (0.98, 0.96, 0.85, 1.0),
        "moon_dark": (0.35, 0.37, 0.44, 1.0),
        "ui": (0.20, 0.21, 0.26, 0.85),
        "watermark": (0.20, 0.21, 0.26, 0.28),
    },
}

FONT = "Ubuntu Sans"

# ---------------------------------------------------------------- moon phase

SYNODIC_MONTH = 29.530588853
# A known new moon: 2000-01-06 18:14 UTC.
REFERENCE_NEW_MOON = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)


def moon_phase(when=None):
    """Return the moon's age as a fraction of the cycle: 0 new, 0.5 full."""
    when = when or datetime.now(timezone.utc)
    days = (when - REFERENCE_NEW_MOON).total_seconds() / 86400.0
    return (days % SYNODIC_MONTH) / SYNODIC_MONTH


def moon_phase_name(phase):
    names = [
        "New moon", "Waxing crescent", "First quarter", "Waxing gibbous",
        "Full moon", "Waning gibbous", "Last quarter", "Waning crescent",
    ]
    return names[int((phase * 8) + 0.5) % 8]


def moon_illumination(phase):
    return (1 - math.cos(2 * math.pi * phase)) / 2


# ---------------------------------------------------------------- drawing


# ---------------------------------------------------------------- the sun
#
# Where the sun is, worked out rather than looked up: the clock has no network
# and this needs none. The standard sunrise equation, good to about a minute
# at our latitudes. Two heights below the horizon matter here:
#
#   -0.833 deg  sunrise and sunset. Half a sun-width, plus the bend the
#               atmosphere puts in the light, which is why the sun is already
#               below the horizon when you watch it touch it.
#   -6 deg      civil twilight: the end of usable daylight, roughly when the
#               street lights come on. This is the "dark" people mean.

J2000 = 2451545.0
OBLIQUITY = math.radians(23.4397)
SUNSET_ANGLE = math.radians(-0.833)
CIVIL_ANGLE = math.radians(-6.0)

ALWAYS_UP = "always_up"       # midnight sun: it never goes below that height
ALWAYS_DOWN = "always_down"   # polar night: it never climbs to it


def _julian_day(dt):
    """Julian day number for an aware UTC datetime."""
    a = (14 - dt.month) // 12
    y = dt.year + 4800 - a
    m = dt.month + 12 * a - 3
    jdn = (dt.day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100
           + y // 400 - 32045)
    return jdn + (dt.hour - 12) / 24 + dt.minute / 1440 + dt.second / 86400


def _from_julian(jd):
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(days=jd - 2440587.5)


def sun_events(day, lat, lon, angle=SUNSET_ANGLE):
    """When the sun crosses `angle` on `day`, as aware UTC datetimes.

    Returns (rising, setting), or ALWAYS_UP / ALWAYS_DOWN where it doesn't
    cross at all, which happens near the poles.
    """
    n = round(_julian_day(datetime(day.year, day.month, day.day, 12,
                                   tzinfo=timezone.utc)) - J2000 - 0.0008)
    mean_noon = n + 0.0008 - lon / 360.0

    # Where the sun is along its orbit, and how far that puts it off a circle.
    M = math.radians((357.5291 + 0.98560028 * mean_noon) % 360)
    centre = (1.9148 * math.sin(M) + 0.0200 * math.sin(2 * M)
              + 0.0003 * math.sin(3 * M))
    lam = math.radians((math.degrees(M) + centre + 180 + 102.9372) % 360)

    # Solar noon, which is not clock noon: it drifts through the year and with
    # how far you sit from the middle of your time zone.
    transit = (J2000 + mean_noon + 0.0053 * math.sin(M)
               - 0.0069 * math.sin(2 * lam))
    decl = math.asin(math.sin(lam) * math.sin(OBLIQUITY))

    phi = math.radians(lat)
    cos_w = ((math.sin(angle) - math.sin(phi) * math.sin(decl))
             / (math.cos(phi) * math.cos(decl)))
    if cos_w > 1:
        return ALWAYS_DOWN
    if cos_w < -1:
        return ALWAYS_UP
    w = math.degrees(math.acos(cos_w))
    return _from_julian(transit - w / 360.0), _from_julian(transit + w / 360.0)


def _local_hour(dt_utc, reference):
    """A UTC instant as hours past midnight in the clock's own time zone."""
    local = dt_utc.astimezone(reference.tzinfo)
    return local.hour + local.minute / 60 + local.second / 3600


_night_cache = {}


def night_arc(now, lat, lon):
    """The dark part of today, as hours past local midnight.

    Returns (sunset, dusk, dawn, sunrise) where dusk and dawn bound the part
    that is properly dark, or ALWAYS_UP (no night at all) or ALWAYS_DOWN (dark
    the whole way round). Worked out once a day and remembered, since it only
    changes at midnight.
    """
    key = (now.date(), round(lat, 4), round(lon, 4), now.utcoffset())
    if key in _night_cache:
        return _night_cache[key]

    day = now.date()
    horizon = sun_events(day, lat, lon, SUNSET_ANGLE)
    if horizon in (ALWAYS_UP, ALWAYS_DOWN):
        result = horizon
    else:
        rise, set_ = horizon
        civil = sun_events(day, lat, lon, CIVIL_ANGLE)
        if civil is ALWAYS_UP:
            # The sun sets but never gets 6 degrees down: twilight all night,
            # no properly dark core. Collapse it to nothing.
            dusk = dawn = (_local_hour(set_, now) + _local_hour(rise, now) + 24) / 2
        elif civil is ALWAYS_DOWN:
            dusk, dawn = _local_hour(set_, now), _local_hour(rise, now)
        else:
            civil_rise, civil_set = civil
            dusk, dawn = _local_hour(civil_set, now), _local_hour(civil_rise, now)
        result = (_local_hour(set_, now), dusk, dawn, _local_hour(rise, now))

    # Keyed by place as well as date, so several clocks in different cities
    # each keep their own answer. Trim rather than clear: the other clocks
    # would otherwise lose theirs every time one of them looked.
    if len(_night_cache) > 2 * MAX_CLOCKS:
        _night_cache.clear()
    _night_cache[key] = result
    return result


# ------------------------------------------------------------- the aurora
#
# NOAA publishes the OVATION model as a grid of "chance of seeing aurora" per
# degree of latitude and longitude, refreshed every few minutes and forecast
# 30 to 90 minutes out. That lead time is how long the solar wind takes to
# cross from the satellite at L1 to the Earth, so it is as much warning as
# anyone gets.
#
# Billings sits near 53 degrees geomagnetic latitude, so aurora directly
# overhead is a once-in-years event and waiting for it would mean never
# flashing. But NOAA notes a bright aurora can be seen from as much as 1000 km
# away without being overhead, which is about nine degrees of latitude. So the
# question this asks is not "is it above me" but "is the oval alight anywhere
# in the stretch of sky I can see to the north".
#
# The grid is nearly a megabyte, so it is only fetched when the much smaller
# Kp feed says the field is disturbed enough to be worth looking.

OVATION_URL = "https://services.swpc.noaa.gov/json/ovation_aurora_latest.json"
KP_URL = "https://services.swpc.noaa.gov/json/planetary_k_index_1m.json"
HTTP_TIMEOUT = 20
USER_AGENT = "AClock/1.0 (+https://hobochocolate.com)"
LONGITUDE_SPREAD = 3    # degrees either side: the view north is wide


# Several clocks may be watching at once. The feeds only refresh every few
# minutes, so one answer is shared between them rather than each fetching its
# own copy of a file that is nearly a megabyte.
_feed_cache = {}
_feed_lock = threading.Lock()
FEED_TTL = 240


def _fetch_json(url):
    """Fetch and parse, or return None. Never raises: this runs unattended."""
    now = time.monotonic()
    with _feed_lock:
        cached = _feed_cache.get(url)
        if cached is not None and now - cached[0] < FEED_TTL:
            return cached[1]
    payload = _fetch_json_uncached(url)
    if payload is not None:
        with _feed_lock:
            _feed_cache[url] = (time.monotonic(), payload)
    return payload


def _fetch_json_uncached(url):
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            if response.status != 200:
                return None
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return None


def latest_kp():
    """The most recent estimated Kp, or None if the feed can't be read."""
    rows = _fetch_json(KP_URL)
    if not isinstance(rows, list) or not rows:
        return None
    for row in reversed(rows):
        try:
            return float(row["estimated_kp"])
        except (KeyError, TypeError, ValueError):
            continue
    return None


def aurora_outlook(lat, lon, reach_deg):
    """Best chance of aurora in the sky to the north, as a percentage.

    Returns (best, overhead, observed_at) or None. `best` is the highest
    chance anywhere in the corridor from here to `reach_deg` north of here;
    `overhead` is the chance at this exact spot, which will usually be lower.
    """
    grid = _fetch_json(OVATION_URL)
    if not isinstance(grid, dict):
        return None
    cells = grid.get("coordinates")
    if not isinstance(cells, list) or not cells:
        return None

    east = round(lon) % 360          # the grid counts longitude 0..359 east
    south, north = round(lat), round(lat) + reach_deg
    best = overhead = 0
    for cell in cells:
        try:
            cell_lon, cell_lat, chance = cell
        except (TypeError, ValueError):
            continue
        if abs(((cell_lon - east + 180) % 360) - 180) > LONGITUDE_SPREAD:
            continue
        if not south <= cell_lat <= north:
            continue
        if chance > best:
            best = chance
        if cell_lat == south and chance > overhead:
            overhead = chance
    return best, overhead, grid.get("Observation Time")


def is_dark(now, place):
    """True when the sun is properly down where the clock is."""
    if place is None:
        return False
    arc = night_arc(now, *place)
    if arc == ALWAYS_DOWN:
        return True
    if arc == ALWAYS_UP:
        return False
    _sunset, dusk, dawn, _sunrise = arc
    hour = now.hour + now.minute / 60
    return ((hour - dusk) % 24) < ((dawn - dusk) % 24)


def set_rgba(cr, rgba):
    cr.set_source_rgba(*rgba)


def draw_moon(cr, cx, cy, r, phase, theme):
    """Draw the moon as seen from the northern hemisphere."""
    # Dark disc.
    set_rgba(cr, theme["moon_dark"])
    cr.arc(cx, cy, r, 0, 2 * math.pi)
    cr.fill()

    # Lit part: bounded by one limb and the terminator, an ellipse whose
    # horizontal half-width is r * cos(2 * pi * phase).
    k = math.cos(2 * math.pi * phase)
    waxing = phase < 0.5
    steps = 48
    pts = []
    for i in range(steps + 1):  # limb, top to bottom
        y = -r + 2 * r * i / steps
        w = math.sqrt(max(0.0, r * r - y * y))
        pts.append((w if waxing else -w, y))
    for i in range(steps, -1, -1):  # terminator, bottom to top
        y = -r + 2 * r * i / steps
        w = math.sqrt(max(0.0, r * r - y * y))
        pts.append((k * w if waxing else -k * w, y))
    cr.move_to(cx + pts[0][0], cy + pts[0][1])
    for x, y in pts[1:]:
        cr.line_to(cx + x, cy + y)
    cr.close_path()
    set_rgba(cr, theme["moon_lit"])
    cr.fill()

    # Thin outline so a new moon is still visible.
    cr.set_line_width(max(0.6, r * 0.06))
    set_rgba(cr, theme["tick_minor"])
    cr.arc(cx, cy, r, 0, 2 * math.pi)
    cr.stroke()


def draw_hand(cr, cx, cy, angle, length, tail, width, rgba):
    """angle in radians, 0 = straight up, clockwise."""
    dx, dy = math.sin(angle), -math.cos(angle)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_width(width)
    set_rgba(cr, rgba)
    cr.move_to(cx - dx * tail, cy - dy * tail)
    cr.line_to(cx + dx * length, cy + dy * length)
    cr.stroke()


def centered_text(cr, text, x, y, size, rgba, bold=False):
    cr.select_font_face(
        FONT, cairo.FONT_SLANT_NORMAL,
        cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL,
    )
    cr.set_font_size(size)
    ext = cr.text_extents(text)
    cr.move_to(x - ext.x_advance / 2, y - (ext.y_bearing + ext.height / 2))
    set_rgba(cr, rgba)
    cr.show_text(text)


def _hour_angle(h):
    """Cairo angle for an hour of the 24-hour dial, with 0 at the top."""
    return -math.pi / 2 + math.radians(h * 15)


def _band(cr, cx, cy, r_out, r_in, h_from, h_to, colour, whole=False):
    """Fill the ring between two hours, going forward and wrapping past midnight.

    Equal hours mean an empty segment, not a full circle, so the caller asks
    for the whole ring explicitly.
    """
    span = 24.0 if whole else (h_to - h_from) % 24
    if span < 1 / 3600:
        return
    a0, a1 = _hour_angle(h_from), _hour_angle(h_from + span)
    cr.new_path()
    cr.arc(cx, cy, r_out, a0, a1)
    cr.arc_negative(cx, cy, r_in, a1, a0)
    cr.close_path()
    set_rgba(cr, colour)
    cr.fill()


def draw_clock(cr, size, now, dark=True, show_seconds=True, hover=False,
               place=None, aurora=False, hours=24, digital_hours=24,
               name="", clone=False):
    """Draw the whole clock into a size x size area. Used by the window and tests.

    `hours` is 24 for the whole-day dial or 12 for an ordinary face. The night
    band only appears on the 24-hour dial: a winter night here runs to fifteen
    hours, which simply will not fit on a face that only holds twelve, and
    half of one is ambiguous anyway since you cannot tell 8am from 8pm.
    """
    theme = THEMES["dark" if dark else "light"]
    cx = cy = size / 2
    r = size / 2 - max(2, size * 0.02)

    # Face and rim.
    cr.arc(cx, cy, r, 0, 2 * math.pi)
    set_rgba(cr, theme["face"])
    cr.fill_preserve()
    cr.set_line_width(max(1.5, size * 0.012))
    set_rgba(cr, theme["rim"])
    cr.stroke()

    # Night shading. With a place to go on, this is the real night for today:
    # the darker core is between civil dusk and dawn, with the twilight either
    # side of it a shade lighter. It shrinks, grows and slides round the top of
    # the dial over the year. Without a place, fall back to a flat 18:00-06:00.
    band_outer = r * 0.97
    band_inner = r * 0.80
    arc = (night_arc(now, *place) if place else (18.0, 18.0, 6.0, 6.0)) \
        if hours == 24 else ALWAYS_UP

    if arc == ALWAYS_UP:
        pass                                    # midnight sun: no band at all
    elif arc == ALWAYS_DOWN:                    # polar night: dark all round
        _band(cr, cx, cy, band_outer, band_inner, 0.0, 24.0, theme["night"],
              whole=True)
    else:
        sunset, dusk, dawn, sunrise = arc
        _band(cr, cx, cy, band_outer, band_inner, sunset, dusk, theme["twilight"])
        _band(cr, cx, cy, band_outer, band_inner, dusk, dawn, theme["night"])
        _band(cr, cx, cy, band_outer, band_inner, dawn, sunrise, theme["twilight"])

    # Ticks. The 24-hour dial marks every hour with quarter-hour ticks between;
    # the 12-hour one marks every hour with a tick a minute, as a clock does.
    steps = 96 if hours == 24 else 60
    per_hour = steps // hours
    for i in range(steps):
        ang = 2 * math.pi * i / steps
        dx, dy = math.sin(ang), -math.cos(ang)
        if i % per_hour == 0:
            hour = i // per_hour
            quarter = hours // 4            # 6 on the long dial, 3 on the short
            inner = r * (0.84 if hour % 2 == 0 else 0.87)
            heavy = hour % quarter == 0
            cr.set_line_width(max(1.0, size * (0.012 if heavy else 0.007)))
            set_rgba(cr, theme["tick_major"])
        else:
            inner = r * 0.92
            cr.set_line_width(max(0.5, size * 0.003))
            set_rgba(cr, theme["tick_minor"])
        cr.move_to(cx + dx * inner, cy + dy * inner)
        cr.line_to(cx + dx * r * 0.96, cy + dy * r * 0.96)
        cr.stroke()

    # Numbers: every second hour on the crowded 24-hour dial, all twelve on
    # the other, where 0 is written 12 as people expect.
    num_r = r * 0.71
    num_size = max(6.0, size * (0.052 if hours == 24 else 0.062))
    marks = range(0, 24, 2) if hours == 24 else range(12)
    for hour in marks:
        ang = 2 * math.pi * hour / hours
        x = cx + math.sin(ang) * num_r
        y = cy - math.cos(ang) * num_r
        label = str(hour) if hours == 24 else str(hour or 12)
        bold = hour % (hours // 4) == 0
        centered_text(cr, label, x, y, num_size, theme["number"], bold=bold)

    # Moon phase in the upper part of the face.
    phase = moon_phase(now.astimezone(timezone.utc))
    draw_moon(cr, cx, cy - r * 0.36, r * 0.11, phase, theme)

    # Very small, faint maker's mark just below the moon.
    centered_text(cr, "HoboChocolate", cx, cy - r * 0.19, max(4.0, size * 0.026),
                  theme["watermark"])

    # Tiny digital clock in the lower part. Its format is set separately from
    # the dial's, so a 24-hour face can carry a 12-hour readout or the reverse.
    if digital_hours == 12:
        shape = "%I:%M:%S %p" if show_seconds else "%I:%M %p"
        digital = now.strftime(shape).lstrip("0")
    else:
        digital = now.strftime("%H:%M:%S" if show_seconds else "%H:%M")
    centered_text(cr, digital, cx, cy + r * 0.34, max(6.0, size * 0.058), theme["digital"])
    centered_text(cr, now.strftime("%a %d %b"), cx, cy + r * 0.46,
                  max(5.0, size * 0.038), theme["tick_minor"])

    # The city, under the date. Dropped on a small face, where there is no
    # room for it and it would only turn into a smudge.
    if name and size >= 170:
        centered_text(cr, name, cx, cy + r * 0.58, max(5.0, size * 0.034),
                      theme["number"])

    # Clones carry a small pip just under the hub, where nothing else sits,
    # so the original is always the one without it.
    if clone:
        cr.arc(cx, cy + r * 0.17, max(1.5, size * 0.011), 0, 2 * math.pi)
        set_rgba(cr, theme["tick_minor"])
        cr.fill()

    # Hands.
    secs = now.second + now.microsecond / 1e6
    mins = now.minute + secs / 60
    clock_hours = now.hour + mins / 60
    draw_hand(cr, cx, cy, 2 * math.pi * (clock_hours % hours) / hours,
              r * 0.52, r * 0.08, max(2.0, size * 0.028), theme["hour"])
    draw_hand(cr, cx, cy, 2 * math.pi * mins / 60, r * 0.80, r * 0.10,
              max(1.5, size * 0.016), theme["minute"])
    if show_seconds:
        draw_hand(cr, cx, cy, 2 * math.pi * secs / 60, r * 0.86, r * 0.14,
                  max(0.8, size * 0.006), theme["second"])
    cr.arc(cx, cy, max(2.0, size * 0.02), 0, 2 * math.pi)
    set_rgba(cr, theme["second"] if show_seconds else theme["hour"])
    cr.fill()

    if hover:
        draw_controls(cr, size, dark, theme)

    # Aurora alert: wash the whole face green. Last, so it sits over the
    # hands and the numbers and is unmistakable from across the room.
    if aurora:
        cr.new_path()
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        set_rgba(cr, theme["aurora"])
        cr.fill()


def control_rects(size):
    """Hit boxes (x, y, w, h) for the theme toggle and the resize grip."""
    s = max(14, size * 0.11)
    return {
        "toggle": (size - s - 2, 2, s, s),
        "grip": (size - s - 2, size - s - 2, s, s),
    }


def draw_controls(cr, size, dark, theme):
    rects = control_rects(size)
    x, y, w, h = rects["toggle"]
    cx, cy, rr = x + w / 2, y + h / 2, w * 0.28
    set_rgba(cr, theme["ui"])
    if dark:  # show a sun: click to go light
        cr.arc(cx, cy, rr * 0.6, 0, 2 * math.pi)
        cr.fill()
        cr.set_line_width(max(1.0, w * 0.07))
        for i in range(8):
            a = i * math.pi / 4
            cr.move_to(cx + math.cos(a) * rr * 0.95, cy + math.sin(a) * rr * 0.95)
            cr.line_to(cx + math.cos(a) * rr * 1.4, cy + math.sin(a) * rr * 1.4)
            cr.stroke()
    else:  # show a crescent: click to go dark
        cr.arc(cx, cy, rr * 1.1, 0, 2 * math.pi)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.arc(cx + rr * 0.55, cy - rr * 0.35, rr * 0.95, 0, 2 * math.pi)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_OVER)

    x, y, w, h = rects["grip"]
    cr.set_line_width(max(1.0, w * 0.08))
    set_rgba(cr, theme["ui"])
    for f in (0.3, 0.55, 0.8):
        cr.move_to(x + w, y + h * (1 - f))
        cr.line_to(x + w * (1 - f), y + h)
        cr.stroke()


# ---------------------------------------------------------------- config


def claim_single_instance():
    """Take the lock that says this process is *the* AClock.

    Returns the open lock file on success; the caller must keep a reference to
    it, because closing the file drops the lock. If another AClock already
    holds it, poke that one to show itself and return None.

    The clock normally sits below every window, so it is easy to forget it is
    running and start it again from the menu. Two of them would then sit on
    top of each other, both writing ~/.config/aclock/config.json, and whichever
    quit last would overwrite the other's position and size.
    """
    f = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.seek(0)
        pid = f.read().strip()
        f.close()
        # Check the pid really is an AClock before signalling it. Pids get
        # reused, and the default action for SIGUSR1 is to kill, so a stale
        # number here could take down somebody else's process.
        try:
            with open(f"/proc/{int(pid)}/cmdline", "rb") as proc:
                marker = os.path.basename(os.path.abspath(__file__)).encode()
                is_aclock = marker in proc.read()
            if is_aclock:
                os.kill(int(pid), signal.SIGUSR1)
        except (ValueError, OSError):
            pass  # gone, unreadable, or not ours: just stand down
        return None
    f.seek(0)
    f.truncate()
    f.write(f"{os.getpid()}\n")
    f.flush()
    return f


def clean_clock(spec):
    """One clock's settings, with anything missing or silly put right."""
    cfg = dict(CLOCK_DEFAULTS)
    if isinstance(spec, dict):
        cfg.update(spec)
    cfg["size"] = int(min(MAX_SIZE, max(MIN_SIZE, _as_number(cfg["size"], 220))))
    for key in ("hours", "digital_hours"):
        cfg[key] = 12 if _as_number(cfg[key], 24) == 12 else 24
    cfg["name"] = str(cfg.get("name") or "")[:24]
    cfg["timezone"] = str(cfg.get("timezone") or "")[:64]
    cfg["clone"] = bool(cfg.get("clone"))
    return cfg


def _as_number(value, fallback):
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def load_clocks():
    """Every clock in the config file, oldest format included.

    Before clones there was one clock and the file was its settings. Such a
    file is read as a single clock rather than thrown away.
    """
    raw = None
    try:
        with open(CONFIG_PATH) as f:
            raw = json.load(f)
    except (OSError, ValueError):
        pass

    if isinstance(raw, dict) and isinstance(raw.get("clocks"), list):
        specs = raw["clocks"]
    elif isinstance(raw, dict) and raw:
        specs = [raw]                       # the single-clock file from before
    else:
        specs = [{}]
    clocks = [clean_clock(spec) for spec in specs[:MAX_CLOCKS]
              if isinstance(spec, dict)]
    if not clocks:
        clocks = [clean_clock({})]
    clocks[0]["clone"] = False              # the first one is always the original
    return clocks


def save_clocks(specs):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"version": 2, "clocks": list(specs)}, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


# ---------------------------------------------------------------- window


def inside(rect, x, y):
    rx, ry, rw, rh = rect
    return rx <= x <= rx + rw and ry <= y <= ry + rh


class ClockWindow(Gtk.Window):
    def __init__(self, app, cfg):
        super().__init__(title=APP_NAME)
        self.app = app
        self.cfg = cfg
        self.hover = False
        self.snap_timer = None
        self.flash_timer = None

        # Aurora watch. `alerting` means conditions are met and unacknowledged;
        # `lit` is the brief green wash, switched on and off by the flasher.
        self.aurora_alerting = False
        self.aurora_acked = False
        self.aurora_lit = False
        self.aurora_best = None
        self.aurora_seen = None
        self.aurora_busy = False
        self.aurora_flash_timer = None

        self.set_decorated(False)
        self.set_app_paintable(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.stick()  # show on every workspace
        self.apply_layer()

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            self.set_visual(visual)

        # Keep the window square while resizing.
        hints = Gdk.Geometry()
        hints.min_width = hints.min_height = MIN_SIZE
        hints.max_width = hints.max_height = MAX_SIZE
        hints.min_aspect = hints.max_aspect = 1.0
        self.set_geometry_hints(
            None, hints,
            Gdk.WindowHints.MIN_SIZE | Gdk.WindowHints.MAX_SIZE | Gdk.WindowHints.ASPECT,
        )

        size = self.cfg["size"]
        self.set_default_size(size, size)
        self.resize(size, size)
        if self.cfg["x"] is not None and self.cfg["y"] is not None:
            self.move(self.cfg["x"], self.cfg["y"])
        else:
            self.place_in_corner("top-right")

        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
        )
        self.connect("draw", self.on_draw)
        self.connect("button-press-event", self.on_button_press)
        self.connect("scroll-event", self.on_scroll)
        self.connect("enter-notify-event", self.on_enter)
        self.connect("leave-notify-event", self.on_leave)
        self.connect("key-press-event", self.on_key)
        self.connect("configure-event", self.on_configure)
        self.connect("destroy", self.on_destroy)

        self.menu = self.build_menu()
        self.tick()
        self.start_aurora_watch()

    # ---- layout helpers

    def place(self):
        """Latitude and longitude for the night band, or None for a flat band."""
        if not self.cfg.get("real_night", True):
            return None
        lat, lon = self.cfg.get("latitude"), self.cfg.get("longitude")
        if lat is None or lon is None:
            return None
        try:
            lat, lon = float(lat), float(lon)
        except (TypeError, ValueError):
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return lat, lon

    def on_toggle_aurora(self, item):
        self.cfg["aurora_alerts"] = item.get_active()
        self.schedule_save()
        if not item.get_active() and self.aurora_alerting:
            self.end_aurora_alert()

    def on_toggle_real_night(self, item):
        self.cfg["real_night"] = item.get_active()
        self.schedule_save()
        self.tick()

    def sun_label(self):
        """Today's sun times for the menu, or why there aren't any."""
        place = self.place()
        if place is None:
            return "Night band: fixed 18:00 to 06:00"
        arc = night_arc(datetime.now().astimezone(), *place)
        if arc == ALWAYS_UP:
            return "The sun doesn't set today"
        if arc == ALWAYS_DOWN:
            return "The sun doesn't rise today"
        sunset, dusk, dawn, sunrise = arc

        def hm(h):
            h %= 24
            return f"{int(h):02d}:{int(round((h % 1) * 60)) % 60:02d}"

        return (f"Sunset {hm(sunset)}, sunrise {hm(sunrise)} "
                f"(dark {hm(dusk)} to {hm(dawn)})")

    # ---------------------------------------------------------- aurora

    def start_aurora_watch(self):
        """Kick off the polling loop. Safe to call whether or not it's on."""
        GLib.timeout_add_seconds(20, self.poll_aurora)   # a beat after startup

    def poll_aurora(self):
        """Decide whether to go and look, then reschedule. Never blocks."""
        minutes = max(2, int(self.cfg.get("aurora_poll_minutes", 10)))
        GLib.timeout_add_seconds(minutes * 60, self.poll_aurora)

        place = self.place()
        if (not self.cfg.get("aurora_alerts", True) or place is None
                or self.aurora_busy):
            return GLib.SOURCE_REMOVE
        # No point looking in daylight: the aurora may be there, but it isn't
        # going to be seen, and this saves a round trip every ten minutes.
        if not is_dark(datetime.now().astimezone(), place):
            return GLib.SOURCE_REMOVE

        self.aurora_busy = True
        threading.Thread(target=self._aurora_worker, args=(place,),
                         daemon=True).start()
        return GLib.SOURCE_REMOVE

    def _aurora_worker(self, place):
        """Runs off the main loop, so a slow network never freezes the clock."""
        result = None
        try:
            kp = latest_kp()
            gate = float(self.cfg.get("aurora_gate_kp", 4.0))
            # The grid is nearly a megabyte. Only reach for it when the field
            # is disturbed enough that the answer might be yes.
            if kp is not None and kp >= gate:
                result = aurora_outlook(
                    place[0], place[1],
                    int(self.cfg.get("aurora_reach_deg", 9)))
        except Exception:
            result = None
        GLib.idle_add(self._aurora_result, result)

    def _aurora_result(self, result):
        self.aurora_busy = False
        threshold = float(self.cfg.get("aurora_probability", 25))
        best = result[0] if result else 0
        self.aurora_best = best if result else None
        self.aurora_seen = result[2] if result else None

        if best >= threshold:
            if not self.aurora_acked and not self.aurora_alerting:
                self.begin_aurora_alert()
        else:
            # Quiet again: stand down and re-arm for the next one.
            self.aurora_acked = False
            if self.aurora_alerting:
                self.end_aurora_alert()
        return GLib.SOURCE_REMOVE

    def begin_aurora_alert(self):
        self.aurora_alerting = True
        # The clock normally sits under everything, where a flash would go
        # unseen. Lift it for as long as the alert stands.
        self.set_keep_below(False)
        self.set_keep_above(True)
        self.aurora_flash()

    def end_aurora_alert(self):
        self.aurora_alerting = False
        self.aurora_lit = False
        if self.aurora_flash_timer is not None:
            GLib.source_remove(self.aurora_flash_timer)
            self.aurora_flash_timer = None
        self.apply_layer()
        self.queue_draw()

    def aurora_flash(self):
        """Green for a moment, every thirty seconds, until acknowledged."""
        if not self.aurora_alerting:
            self.aurora_flash_timer = None
            return GLib.SOURCE_REMOVE
        self.aurora_lit = True
        self.queue_draw()
        GLib.timeout_add_seconds(2, self._aurora_unlight)
        self.aurora_flash_timer = GLib.timeout_add_seconds(30, self.aurora_flash)
        return GLib.SOURCE_REMOVE

    def _aurora_unlight(self):
        self.aurora_lit = False
        self.queue_draw()
        return GLib.SOURCE_REMOVE

    def acknowledge_aurora(self):
        """Seen it. Stay quiet until this episode passes and a new one starts."""
        self.aurora_acked = True
        self.end_aurora_alert()

    def aurora_label(self):
        if not self.cfg.get("aurora_alerts", True):
            return "Aurora watch is off"
        if self.place() is None:
            return "Aurora watch needs your latitude and longitude"
        if self.aurora_best is None:
            return "Aurora: quiet, or not checked yet"
        return f"Aurora: {self.aurora_best:.0f}% chance in the sky to the north"

    def apply_layer(self):
        self.set_keep_above(self.cfg["on_top"])
        self.set_keep_below(not self.cfg["on_top"])

    def flash_to_front(self, *_args):
        """Somebody launched AClock while it was already running.

        Rather than start a second clock, lift this one above the windows for
        a few seconds so they can see where it is, then put it back.
        """
        self.set_keep_below(False)
        self.set_keep_above(True)
        self.present()
        if self.flash_timer is not None:
            GLib.source_remove(self.flash_timer)
        self.flash_timer = GLib.timeout_add_seconds(FLASH_SECONDS, self.end_flash)
        return GLib.SOURCE_CONTINUE  # stay subscribed to the signal

    def end_flash(self):
        self.flash_timer = None
        self.apply_layer()
        return GLib.SOURCE_REMOVE

    def workarea(self):
        display = Gdk.Display.get_default()
        gdk_win = self.get_window()
        if gdk_win is not None:
            monitor = display.get_monitor_at_window(gdk_win)
        else:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
        return monitor.get_workarea()

    def local_now(self):
        """The time to show, in this clock's own time zone.

        A clock labelled Reykjavik showing Montana's time would be wrong, and
        so would its night band, which is worked out against whatever zone
        this returns. Blank, or a name the system doesn't know, means the
        machine's own time.
        """
        zone = self.cfg.get("timezone", "")
        if zone:
            try:
                return datetime.now(ZoneInfo(zone))
            except Exception:
                pass
        return datetime.now().astimezone()

    # ---------------------------------------------------- the city dialog

    # Abbreviations are offsets, not places, and several mean two different
    # things depending on which side of the world you are on. So these are
    # only ever suggested, never quietly substituted.
    ZONE_HINTS = {
        "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles",
        "pacific": "America/Los_Angeles",
        "mst": "America/Denver", "mdt": "America/Denver",
        "mountain": "America/Denver",
        "cst": "America/Chicago", "cdt": "America/Chicago",
        "central": "America/Chicago",
        "est": "America/New_York", "edt": "America/New_York",
        "eastern": "America/New_York",
        "akst": "America/Anchorage", "hst": "Pacific/Honolulu",
        "gmt": "Etc/GMT", "utc": "UTC", "bst": "Europe/London",
        "cet": "Europe/Paris", "cest": "Europe/Paris",
        "ist": "Asia/Kolkata", "jst": "Asia/Tokyo", "aest": "Australia/Sydney",
    }

    @staticmethod
    def zone_hint(typed):
        """A complaint about an abbreviation, or None if it isn't one.

        Some of these, MST and EST among them, really are zone names the
        system will accept. They are the wrong answer all the same: they are
        frozen offsets that never move, so a clock set to MST would be right
        today and an hour out from March to November. Steer to the real place.
        """
        key = typed.strip().lower().replace(" standard time", "") \
                                   .replace(" daylight time", "").replace(" time", "")
        if key in ("utc", "gmt"):
            return None            # fixed on purpose, and sometimes wanted
        suggestion = ClockWindow.ZONE_HINTS.get(key)
        if not suggestion:
            return None
        return (f"{typed.strip()!r} is an offset, not a place, so it would "
                f"never move for daylight saving. Use {suggestion} instead "
                f"\u2014 start typing it and the list will find it.")

    @staticmethod
    def known_zones():
        """Every time zone this machine knows, best-guess order.

        The machine's own zone first, then the Americas, then the rest. Six
        hundred names alphabetically is a long scroll when the one you want
        is almost always close to home.
        """
        try:
            zones = sorted(available_timezones())
        except Exception:
            return []
        home = []
        try:
            with open("/etc/timezone") as f:
                guess = f.read().strip()
            if guess in zones:
                home = [guess]
        except OSError:
            pass
        return home + [z for z in zones if z not in home]

    @staticmethod
    def zone_matcher(completion, key, tree_iter, store):
        """Match anywhere in the name, so "denver" finds America/Denver.

        The built-in completion only matches from the start, which is useless
        here: nobody types "America/" first.
        """
        value = store[tree_iter][0]
        return key in value.lower().replace("_", " ") or key in value.lower()

    def zone_chooser(self, value):
        """A dropdown of every known zone that you can also type into."""
        zones = self.known_zones()
        if not zones:
            entry = Gtk.Entry(text=str(value), width_chars=26,
                              placeholder_text="Europe/Oslo")
            return entry, entry

        combo = Gtk.ComboBoxText.new_with_entry()
        for zone in zones:
            combo.append_text(zone)
        entry = combo.get_child()
        entry.set_text(str(value))
        entry.set_width_chars(26)
        entry.set_placeholder_text("type a city, or pick from the list")

        store = Gtk.ListStore(str)
        for zone in zones:
            store.append([zone])
        completion = Gtk.EntryCompletion()
        completion.set_model(store)
        completion.set_text_column(0)
        completion.set_match_func(self.zone_matcher, store)
        completion.set_minimum_key_length(2)
        entry.set_completion(completion)
        return combo, entry

    def city_dialog(self, title, name="", lat="", lon="", zone=""):
        """Ask for a city, its coordinates and its zone.

        Returns (name, lat, lon, zone) or None if cancelled.
        """
        dialog = Gtk.Dialog(title=title, transient_for=self, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)

        grid = Gtk.Grid(row_spacing=6, column_spacing=8, margin=12)
        fields = {}
        rows = (("City", "name", str(name), "Reykjavik"),
                ("Latitude", "lat", str(lat), "64.15     north is positive"),
                ("Longitude", "lon", str(lon), "-21.94    west is negative"))
        for row, (label, key, value, hint) in enumerate(rows):
            grid.attach(Gtk.Label(label=label, halign=Gtk.Align.END), 0, row, 1, 1)
            entry = Gtk.Entry(text=value, placeholder_text=hint, width_chars=26)
            entry.set_activates_default(True)
            grid.attach(entry, 1, row, 1, 1)
            fields[key] = entry

        # The zone is a list rather than a box to type a name into. Nobody
        # knows offhand that Pacific time is spelled America/Los_Angeles.
        zone_row = len(rows)
        grid.attach(Gtk.Label(label="Time zone", halign=Gtk.Align.END),
                    0, zone_row, 1, 1)
        chooser, zone_entry = self.zone_chooser(zone)
        zone_entry.set_activates_default(True)
        grid.attach(chooser, 1, zone_row, 1, 1)
        fields["zone"] = zone_entry

        hint = Gtk.Label(halign=Gtk.Align.START)
        hint.set_markup("<small>Leave empty to use this machine's time. "
                        "Type a city to search the list.</small>")
        grid.attach(hint, 1, zone_row + 1, 1, 1)

        warning = Gtk.Label(label="")
        warning.set_line_wrap(True)
        grid.attach(warning, 0, zone_row + 2, 2, 1)
        dialog.get_content_area().add(grid)
        dialog.show_all()

        try:
            while True:
                if dialog.run() != Gtk.ResponseType.OK:
                    return None
                values, complaint = self.read_city_fields(fields)
                if values is not None:
                    return values
                warning.set_markup(
                    "<small>\u26a0 " + GLib.markup_escape_text(complaint) + "</small>")
        finally:
            dialog.destroy()

    @staticmethod
    def read_city_fields(fields):
        """Pull the four values out.

        Returns (values, None) when they hold up, or (None, complaint) naming
        the field at fault. Saying which one is wrong beats a general grumble
        that leaves you guessing which box to look at.
        """
        text = {k: e.get_text().strip() for k, e in fields.items()}

        numbers = {}
        for key, label, limit in (("lat", "Latitude", 90), ("lon", "Longitude", 180)):
            if not text[key]:
                return None, f"{label} is empty."
            try:
                numbers[key] = float(text[key].replace(",", "."))
            except ValueError:
                return None, (f"{label} should be a plain number like "
                              f"{'45.78' if limit == 90 else '-108.5'}, "
                              f"not {text[key]!r}.")
            if not -limit <= numbers[key] <= limit:
                return None, f"{label} must be between -{limit} and {limit}."

        zone = text["zone"][:64]
        if zone:
            steer = ClockWindow.zone_hint(zone)
            if steer:
                return None, steer
            try:
                ZoneInfo(zone)
            except Exception:
                return None, (f"{zone!r} isn't a time zone name. Pick one from "
                              "the list, or leave it empty to use this "
                              "machine's time.")
        return (text["name"][:24], numbers["lat"], numbers["lon"], zone), None

    def ask_for_new_clock(self):
        if len(self.app.windows) >= MAX_CLOCKS:
            self.say(f"{MAX_CLOCKS} clocks is the limit. Close one first.")
            return
        answer = self.city_dialog("Add another clock")
        if answer is None:
            return
        # If building the window goes wrong, say so on screen. A traceback on
        # stderr is no use to somebody who started the clock from the menu,
        # and a button that silently does nothing is the worst of both.
        try:
            if self.app.new_clock(*answer) is None:
                self.say("Couldn't add the clock. There may already be "
                         f"{MAX_CLOCKS} of them.")
        except Exception as problem:
            traceback.print_exc()
            self.say(f"Couldn't add the clock:\n\n{problem!r}")

    def ask_to_edit_clock(self):
        answer = self.city_dialog("This clock's city", self.cfg["name"],
                                  self.cfg["latitude"], self.cfg["longitude"],
                                  self.cfg.get("timezone", ""))
        if answer is None:
            return
        (self.cfg["name"], self.cfg["latitude"],
         self.cfg["longitude"], self.cfg["timezone"]) = answer
        _night_cache.clear()        # the old place's sunrise no longer applies
        self.schedule_save()
        self.tick()

    def say(self, message):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.INFO,
                                   buttons=Gtk.ButtonsType.OK, text=message)
        dialog.run()
        dialog.destroy()

    def nearest_corner(self):
        """Which quarter of the screen this clock is sitting in."""
        x, y = self.get_position()
        w, h = self.get_size()
        wa = self.workarea()
        side = "left" if x + w / 2 < wa.x + wa.width / 2 else "right"
        half = "top" if y + h / 2 < wa.y + wa.height / 2 else "bottom"
        return f"{half}-{side}"

    def place_in_corner(self, corner):
        wa = self.workarea()
        w, h = self.get_size()
        x = wa.x + SNAP_MARGIN if "left" in corner else wa.x + wa.width - w - SNAP_MARGIN
        y = wa.y + SNAP_MARGIN if "top" in corner else wa.y + wa.height - h - SNAP_MARGIN
        self.move(x, y)
        self.remember_position(x, y)

    def snap(self):
        """Pull the clock to a screen edge or corner if it was dropped close to one."""
        self.snap_timer = None
        x, y = self.get_position()
        w, h = self.get_size()
        wa = self.workarea()
        left, top = wa.x + SNAP_MARGIN, wa.y + SNAP_MARGIN
        right = wa.x + wa.width - w - SNAP_MARGIN
        bottom = wa.y + wa.height - h - SNAP_MARGIN
        nx, ny = x, y
        if abs(x - left) <= SNAP_DISTANCE:
            nx = left
        elif abs(x - right) <= SNAP_DISTANCE:
            nx = right
        if abs(y - top) <= SNAP_DISTANCE:
            ny = top
        elif abs(y - bottom) <= SNAP_DISTANCE:
            ny = bottom

        # Clocks snap to each other as well as to the screen, which is how
        # you tile two or three of them into a row or a block.
        for other in self.app.windows:
            if other is self:
                continue
            ox, oy = other.get_position()
            ow, oh = other.get_size()
            overlap_y = (y < oy + oh + SNAP_DISTANCE) and (oy < y + h + SNAP_DISTANCE)
            overlap_x = (x < ox + ow + SNAP_DISTANCE) and (ox < x + w + SNAP_DISTANCE)
            if overlap_y:
                if abs(x - (ox + ow)) <= SNAP_DISTANCE:
                    nx, ny = ox + ow, oy          # butt up on its right
                elif abs((x + w) - ox) <= SNAP_DISTANCE:
                    nx, ny = ox - w, oy           # butt up on its left
            if overlap_x and (nx, ny) == (x, y):
                if abs(y - (oy + oh)) <= SNAP_DISTANCE:
                    nx, ny = ox, oy + oh          # sit underneath it
                elif abs((y + h) - oy) <= SNAP_DISTANCE:
                    nx, ny = ox, oy - h           # sit on top of it
        # Keep it fully on screen.
        nx = min(max(nx, wa.x), wa.x + wa.width - w)
        ny = min(max(ny, wa.y), wa.y + wa.height - h)
        if (nx, ny) != (x, y):
            self.move(nx, ny)
        self.remember_position(nx, ny)
        return False

    def remember_position(self, x, y):
        self.cfg["x"], self.cfg["y"] = int(x), int(y)
        self.schedule_save()

    def schedule_save(self):
        self.app.schedule_save()

    def set_clock_size(self, size):
        size = int(min(MAX_SIZE, max(MIN_SIZE, size)))
        if size == self.cfg["size"]:
            return
        # Grow or shrink around whichever corner the clock is nearest to, so a
        # clock parked in the bottom-right stays there.
        x, y = self.get_position()
        old = self.cfg["size"]
        wa = self.workarea()
        if x + old / 2 > wa.x + wa.width / 2:
            x -= size - old
        if y + old / 2 > wa.y + wa.height / 2:
            y -= size - old
        self.cfg["size"] = size
        self.resize(size, size)
        self.move(int(x), int(y))
        self.schedule_snap()

    def schedule_snap(self):
        if self.snap_timer:
            GLib.source_remove(self.snap_timer)
        self.snap_timer = GLib.timeout_add(350, self.snap)

    # ---- menu

    def build_menu(self):
        menu = Gtk.Menu()

        self.dark_item = Gtk.CheckMenuItem(label="Dark mode")
        self.dark_item.set_active(self.cfg["dark"])
        self.dark_item.connect("toggled", lambda i: self.set_dark(i.get_active()))
        menu.append(self.dark_item)

        sec = Gtk.CheckMenuItem(label="Show seconds")
        sec.set_active(self.cfg["show_seconds"])
        sec.connect("toggled", self.on_toggle_seconds)
        menu.append(sec)

        self.face12 = Gtk.CheckMenuItem(label="12-hour face")
        self.face12.set_active(self.cfg["hours"] == 12)
        self.face12.connect("toggled", self.on_toggle_face_hours)
        menu.append(self.face12)

        self.digital12 = Gtk.CheckMenuItem(label="12-hour readout")
        self.digital12.set_active(self.cfg["digital_hours"] == 12)
        self.digital12.connect("toggled", self.on_toggle_digital_hours)
        menu.append(self.digital12)

        self.aurora_item = Gtk.CheckMenuItem(label="Watch for the aurora")
        self.aurora_item.set_active(self.cfg.get("aurora_alerts", True))
        self.aurora_item.connect("toggled", self.on_toggle_aurora)
        menu.append(self.aurora_item)

        self.night_item = Gtk.CheckMenuItem(label="Night band follows the sun")
        self.night_item.set_active(self.cfg.get("real_night", True))
        self.night_item.connect("toggled", self.on_toggle_real_night)
        menu.append(self.night_item)

        top = Gtk.CheckMenuItem(label="Always on top")
        top.set_active(self.cfg["on_top"])
        top.connect("toggled", self.on_toggle_on_top)
        menu.append(top)

        menu.append(Gtk.SeparatorMenuItem())

        size_item = Gtk.MenuItem(label="Size")
        size_menu = Gtk.Menu()
        for label, px in (("Small", 150), ("Medium", 220), ("Large", 320), ("Huge", 480)):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda _i, p=px: self.set_clock_size(p))
            size_menu.append(item)
        size_item.set_submenu(size_menu)
        menu.append(size_item)

        corner_item = Gtk.MenuItem(label="Move to corner")
        corner_menu = Gtk.Menu()
        for label, key in (("Top left", "top-left"), ("Top right", "top-right"),
                           ("Bottom left", "bottom-left"), ("Bottom right", "bottom-right")):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda _i, k=key: self.place_in_corner(k))
            corner_menu.append(item)
        corner_item.set_submenu(corner_menu)
        menu.append(corner_item)

        auto = Gtk.CheckMenuItem(label="Start at login")
        auto.set_active(os.path.exists(AUTOSTART_PATH))
        auto.connect("toggled", self.on_toggle_autostart)
        menu.append(auto)

        menu.append(Gtk.SeparatorMenuItem())
        self.moon_item = Gtk.MenuItem(label="")
        self.moon_item.set_sensitive(False)
        menu.append(self.moon_item)

        self.sun_item = Gtk.MenuItem(label="")
        self.sun_item.set_sensitive(False)
        menu.append(self.sun_item)

        self.aurora_status = Gtk.MenuItem(label="")
        self.aurora_status.set_sensitive(False)
        menu.append(self.aurora_status)

        menu.append(Gtk.SeparatorMenuItem())

        self.add_item = Gtk.MenuItem(label="Add another clock\u2026")
        self.add_item.connect("activate", lambda _i: self.ask_for_new_clock())
        menu.append(self.add_item)

        self.edit_item = Gtk.MenuItem(label="Set this clock's city\u2026")
        self.edit_item.connect("activate", lambda _i: self.ask_to_edit_clock())
        menu.append(self.edit_item)

        self.close_item = Gtk.MenuItem(label="Close this clock")
        self.close_item.connect("activate", lambda _i: self.destroy())
        menu.append(self.close_item)

        menu.append(Gtk.SeparatorMenuItem())

        quit_item = Gtk.MenuItem(label="Quit all clocks")
        quit_item.connect("activate", lambda _i: self.app.quit_all())
        menu.append(quit_item)
        menu.show_all()
        return menu

    def set_dark(self, dark):
        self.cfg["dark"] = bool(dark)
        if self.dark_item.get_active() != self.cfg["dark"]:
            self.dark_item.set_active(self.cfg["dark"])
        self.schedule_save()
        self.queue_draw()

    def on_toggle_face_hours(self, item):
        self.cfg["hours"] = 12 if item.get_active() else 24
        self.schedule_save()
        self.tick()

    def on_toggle_digital_hours(self, item):
        self.cfg["digital_hours"] = 12 if item.get_active() else 24
        self.schedule_save()
        self.tick()

    def on_toggle_seconds(self, item):
        self.cfg["show_seconds"] = item.get_active()
        self.schedule_save()
        self.tick()

    def on_toggle_on_top(self, item):
        self.cfg["on_top"] = item.get_active()
        self.apply_layer()
        self.schedule_save()

    def on_toggle_autostart(self, item):
        if item.get_active():
            os.makedirs(os.path.dirname(AUTOSTART_PATH), exist_ok=True)
            with open(AUTOSTART_PATH, "w") as f:
                f.write(
                    "[Desktop Entry]\nType=Application\nName=AClock\n"
                    "Comment=24-hour analog clock widget\n"
                    f"Exec=/usr/bin/env python3 {os.path.abspath(__file__)}\n"
                    f"Icon={ICON_PATH}\n"
                    "StartupNotify=false\nX-GNOME-Autostart-enabled=true\n"
                )
        elif os.path.exists(AUTOSTART_PATH):
            os.remove(AUTOSTART_PATH)

    # ---- events

    def tick(self):
        self.queue_draw()
        now = datetime.now()
        if self.cfg["show_seconds"]:
            delay = 1000 - now.microsecond // 1000
        else:
            delay = (60 - now.second) * 1000 - now.microsecond // 1000
        GLib.timeout_add(max(20, delay), self.tick)
        return False

    def on_draw(self, _widget, cr):
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        size = min(self.get_allocated_width(), self.get_allocated_height())
        draw_clock(cr, size, self.local_now(), self.cfg["dark"],
                   self.cfg["show_seconds"], self.hover, place=self.place(),
                   aurora=self.aurora_lit, hours=self.cfg["hours"],
                   digital_hours=self.cfg["digital_hours"],
                   name=self.cfg["name"], clone=self.cfg["clone"])
        return False

    def on_button_press(self, _widget, event):
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return False
        size = self.get_allocated_width()
        rects = control_rects(size)
        if event.button == 1:
            # While the aurora alert is up, a click on the face means "seen
            # it" rather than the start of a drag. The controls still work.
            if (self.aurora_alerting
                    and not (self.hover and (inside(rects["toggle"], event.x, event.y)
                                             or inside(rects["grip"], event.x, event.y)))):
                self.acknowledge_aurora()
                return True
            if self.hover and inside(rects["toggle"], event.x, event.y):
                self.set_dark(not self.cfg["dark"])
            elif self.hover and inside(rects["grip"], event.x, event.y):
                self.begin_resize_drag(Gdk.WindowEdge.SOUTH_EAST, event.button,
                                       int(event.x_root), int(event.y_root), event.time)
            else:
                self.begin_move_drag(event.button, int(event.x_root),
                                     int(event.y_root), event.time)
            return True
        if event.button == 3:
            phase = moon_phase()
            self.moon_item.set_label(
                f"{moon_phase_name(phase)} ({moon_illumination(phase) * 100:.0f}% lit)")
            self.sun_item.set_label(self.sun_label())
            self.aurora_status.set_label(self.aurora_label())
            self.menu.popup_at_pointer(event)
            return True
        return False

    def on_scroll(self, _widget, event):
        step = max(6, int(self.cfg["size"] * 0.06))
        if event.direction == Gdk.ScrollDirection.UP:
            self.set_clock_size(self.cfg["size"] + step)
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self.set_clock_size(self.cfg["size"] - step)
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            _ok, _dx, dy = event.get_scroll_deltas()
            if dy:
                self.set_clock_size(self.cfg["size"] - dy * step)
        return True

    def on_enter(self, *_args):
        self.hover = True
        self.queue_draw()

    def on_leave(self, _widget, event):
        if event.detail != Gdk.NotifyType.INFERIOR:
            self.hover = False
            self.queue_draw()

    def on_key(self, _widget, event):
        key = Gdk.keyval_name(event.keyval).lower()
        if key == "d":
            self.set_dark(not self.cfg["dark"])
        elif key in ("q", "escape"):
            self.close()
        elif key in ("plus", "equal", "kp_add"):
            self.set_clock_size(self.cfg["size"] + 20)
        elif key in ("minus", "kp_subtract"):
            self.set_clock_size(self.cfg["size"] - 20)
        return True

    def on_configure(self, _widget, event):
        # Fires during moves and resizes; snap once things settle.
        size = min(event.width, event.height)
        if size != self.cfg["size"]:
            self.cfg["size"] = int(size)
        self.schedule_snap()
        return False

    def on_destroy(self, *_args):
        self.app.forget(self)


# ------------------------------------------------------------------- app


class ClockApp:
    """Owns every clock window and the one config file they share.

    One process, several windows. That keeps the single-instance lock
    meaningful, lets the clocks snap to each other, and lets them share one
    trip to NOAA between them rather than one each.
    """

    def __init__(self):
        self.windows = []
        self.save_timer = None

    def start(self):
        for cfg in load_clocks():
            self.open_window(cfg)

    def open_window(self, cfg):
        window = ClockWindow(self, cfg)
        self.windows.append(window)
        window.show_all()
        return window

    def specs(self):
        return [w.cfg for w in self.windows]

    # ---- adding and removing

    def free_corner(self):
        """A corner no clock is sitting in, or None once they are all taken."""
        taken = set()
        for w in self.windows:
            try:
                taken.add(w.nearest_corner())
            except Exception:
                pass
        for corner in ("top-left", "top-right", "bottom-left", "bottom-right"):
            if corner not in taken:
                return corner
        return None

    def new_clock(self, name, lat, lon, zone=""):
        """Add a clone. Copies the first clock's look, not its place or city."""
        if len(self.windows) >= MAX_CLOCKS:
            return None
        base = dict(self.windows[0].cfg) if self.windows else dict(CLOCK_DEFAULTS)
        spec = clean_clock({
            **base,
            "name": name,
            "latitude": lat,
            "longitude": lon,
            "timezone": zone,
            "clone": True,
            "aurora_alerts": False,   # the original does the watching
            "x": None, "y": None,
        })
        window = self.open_window(spec)
        corner = self.free_corner() or "bottom-right"
        GLib.idle_add(window.place_in_corner, corner)
        # Clocks sit below every window, so a new one lands behind whatever is
        # already open and looks for all the world like nothing happened.
        # Lift it for a few seconds so you can see where it went.
        GLib.idle_add(self._announce, window)
        self.schedule_save()
        return window

    @staticmethod
    def _announce(window):
        """Show a newly made clock once.

        flash_to_front is also a signal handler, so it returns SOURCE_CONTINUE;
        handed straight to idle_add that would spin forever re-flashing.
        """
        window.flash_to_front()
        return GLib.SOURCE_REMOVE

    def flash_to_front(self, *_args):
        """A second launch: show where all of them are, not just the first."""
        for window in list(self.windows):
            window.flash_to_front()
        return GLib.SOURCE_CONTINUE

    def forget(self, window):
        """A clock was closed. Save what is left; quit when none remain."""
        if window in self.windows:
            self.windows.remove(window)
        if not self.windows:
            self.flush_save()
            Gtk.main_quit()
        else:
            self.flush_save()

    def quit_all(self):
        self.flush_save()
        for window in list(self.windows):
            window.destroy()
        Gtk.main_quit()

    # ---- saving

    def schedule_save(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
        self.save_timer = GLib.timeout_add(500, self.flush_save)

    def flush_save(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
        self.save_timer = None
        try:
            save_clocks(self.specs())
        except OSError:
            pass            # a clock that cannot save its place still tells the time
        return False


def render_png(path, size=300, dark=True, when=None, place=None):
    """Write a still image of the clock, for previews and tests."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    draw_clock(cr, size, when or datetime.now().astimezone(), dark, True,
               hover=True, place=place)
    surface.write_to_png(path)


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--png":
        render_png(sys.argv[2], dark="--light" not in sys.argv)
        return
    lock = claim_single_instance()
    if lock is None:
        print("AClock is already running.", file=sys.stderr)
        return

    app = ClockApp()
    app.start()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, app.flash_to_front)
    if "--test-alert" in sys.argv:
        # Rehearse the aurora alert without waiting months for a real storm.
        first = app.windows[0]
        first.aurora_best = 42
        GLib.timeout_add_seconds(2, first.begin_aurora_alert)
    Gtk.main()
    lock.close()


if __name__ == "__main__":
    main()
