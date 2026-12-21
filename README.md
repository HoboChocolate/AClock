# AClock

A small 24-hour analog clock widget for the Linux Mint (Cinnamon) desktop.

The hour hand goes round once a day, with midnight (0) at the top and noon at the bottom. The shaded band across the top of the dial is the real night where you are, worked out from your latitude and longitude, so it shrinks and grows through the year. Up to four clocks can run at once, each on its own city. Inside the face there is a tiny digital clock, the date, and the current moon phase.

| Dark | Light |
| --- | --- |
| ![dark](screenshots/dark.png) | ![light](screenshots/light.png) |

## Run it

```bash
python3 aclock.py
```

It needs only what Linux Mint already ships (Python 3, GTK 3, PyGObject and pycairo).

## Put it in the menu

```bash
./install.sh
```

That adds AClock to the app menu under Accessories, with its own icon, so you can start it from there whenever you need it.

The clock sits below your windows, so it is easy to forget it is already running. Click the menu entry a second time and it won't start another clock — the one you already have lifts above your windows for a few seconds so you can see where it is, then settles back down.

To take it out of the menu again (this also stops it starting at login):

```bash
./install.sh --uninstall
```

## Using it

- **Move:** drag it with the left mouse button. If you drop it near a screen edge or corner, it snaps there.
- **Resize:** scroll the mouse wheel over it, drag the grip in the bottom-right corner, or press `+` / `-`.
- **Light/dark:** click the sun or moon icon in the top-right corner, or press `D`.
- **Right-click menu:** dark mode, show seconds, always on top, preset sizes, move to a corner, start at login, today's moon phase, and quit.
- **Quit:** `Q`, `Esc`, or Quit in the menu.

The two icons in the corners only show while the mouse is over the clock. The clock sits below normal windows unless you tick "Always on top". Settings and position are saved in `~/.config/aclock/config.json`.

## Night follows the sun

The band across the top of the dial is the real night where you are, not a
fixed 18:00 to 06:00. It is worked out on the spot from your latitude and
longitude, so nothing is fetched and it works offline.

The darker core is the properly dark part, between the end of civil twilight in
the evening and its start in the morning. The lighter shoulders either side are
twilight itself, when the sun is down but the sky isn't finished with it.

Over a year in Billings the band runs from about 8 hours at midsummer to about
15 hours at midwinter. It also slides round the dial, because solar midnight is
not clock midnight: daylight saving moves it an hour, and sitting west of the
middle of your time zone moves it further.

Right-click the clock and the menu shows today's times. To set your own place,
edit `~/.config/aclock/config.json`:

```json
"latitude": 45.7833,
"longitude": -108.5007
```

South of the equator is a negative latitude, west of Greenwich a negative
longitude. "Night band follows the sun" in the menu turns it off, which gives
the plain 18:00 to 06:00 band back. Far enough north or south the band fills
the whole dial through polar night, and disappears under the midnight sun.

## Twelve or twenty-four

Two separate switches in the right-click menu. **12-hour face** turns the dial
into an ordinary clock, numbered 12 round to 11. **12-hour readout** changes
only the little digital clock, so you can have a 24-hour dial with a familiar
`6:18 PM` underneath it, or the other way round.

The night band only appears on the 24-hour dial. It is not an oversight: a
night here runs to fifteen hours in December, which will not fit on a face
that holds twelve, and half a night is ambiguous anyway, since 8 on a 12-hour
dial is both morning and evening. The 12-hour face is a plain clock.

## More than one clock

Up to four, each on its own city, each with its own everything: theme, size,
corner, face format, night band and aurora watch. Right-click and choose
**Add another clock**, then give it a name, a latitude, a longitude and a time
zone. Clones are marked with a small pip under the centre, so the original is
always the one without.

The time zone is what makes it a world clock rather than four copies of your
own: a clock labelled Reykjavik shows Reykjavik's time, and its night band is
Reykjavik's night. Leave it blank and the clock uses this machine's time.

The zone is a dropdown of every zone the machine knows, with your own at the
top. You can type into it to search: "denver" finds America/Denver without
your having to know it lives under America. Abbreviations like PST are
refused, with a pointer to the right name. They are offsets rather than
places, and the ones the system does accept, MST and EST among them, are
frozen: a clock set to MST would be right today and an hour out from March to
November.

| City | Latitude | Longitude | Time zone |
| --- | --- | --- | --- |
| Billings | 45.7833 | -108.5007 | America/Denver |
| Reykjavik | 64.15 | -21.94 | Atlantic/Reykjavik |
| Oslo | 59.91 | 10.75 | Europe/Oslo |
| Sydney | -33.87 | 151.21 | Australia/Sydney |

Each clock goes to a free corner when it opens. Drag one near another and they
snap edge to edge, so you can tile them into a row or a block; drag one near a
screen edge and it snaps there as before. **Close this clock** shuts one;
closing the last one quits, and **Quit all clocks** does the lot.

New clocks come with the aurora watch off, since the original is already
doing it, but you can turn it on for any of them. They share one trip to NOAA
between them, so four watching clocks cost the same traffic as one.

## Watching for the aurora

When the northern lights are likely, the whole face flashes green for a couple
of seconds every thirty seconds, and the clock lifts above your windows so you
can actually see it. Click the face to say you've seen it and the flashing
stops. It won't nag again until the sky quietens down and a fresh episode
starts.

Billings sits near 53 degrees geomagnetic latitude, so aurora directly overhead
is a once-in-years event. Waiting for that would mean never flashing. NOAA
notes a bright aurora can be seen from as much as 1000 km away without being
overhead, so what this actually asks is whether the auroral oval is alight
anywhere in the stretch of sky you can see to the north — about nine degrees of
latitude.

The data is NOAA's OVATION model, which forecasts 30 to 90 minutes ahead. That
lead time is how long the solar wind takes to cross from the satellite at L1 to
the Earth, which is as much warning as anyone gets. The grid is nearly a
megabyte, so it is only fetched when the much smaller Kp feed says the field is
disturbed enough to be worth looking, and only ever after dark where you are.
On a quiet night that is a few kilobytes every ten minutes.

To rehearse the alert without waiting for a storm:

```bash
python3 aclock.py --test-alert
```

Settings in `~/.config/aclock/config.json`:

| setting | default | what it does |
| --- | --- | --- |
| `aurora_alerts` | `true` | the whole feature; also in the right-click menu |
| `aurora_probability` | `25` | chance in the corridor that earns a flash |
| `aurora_reach_deg` | `9` | how far north to look, in degrees |
| `aurora_gate_kp` | `4.0` | below this Kp, don't fetch the big grid |
| `aurora_poll_minutes` | `10` | how often to check, after dark only |

Raise `aurora_probability` if it cries wolf, lower it if you miss one. The
right-click menu shows the current reading so you can see what it's seeing.

This is the only part of AClock that touches the network. If it can't reach
NOAA it stays quiet and the clock carries on as normal.

## License

MIT. See [LICENSE](LICENSE).
