# AClock

A small 24-hour analog clock widget for the Linux Mint (Cinnamon) desktop.

The hour hand goes round once a day, with midnight (0) at the top and noon at the bottom. The shaded band across the top of the dial marks night, 18:00 to 06:00. Inside the face there is a tiny digital clock, the date, and the current moon phase.

| Dark | Light |
| --- | --- |
| ![dark](screenshots/dark.png) | ![light](screenshots/light.png) |

## Run it

```bash
python3 aclock.py
```

It needs only what Linux Mint already ships (Python 3, GTK 3, PyGObject and pycairo). Run `./install.sh` once to add it to the app menu.

## Using it

- **Move:** drag it with the left mouse button. If you drop it near a screen edge or corner, it snaps there.
- **Resize:** scroll the mouse wheel over it, drag the grip in the bottom-right corner, or press `+` / `-`.
- **Light/dark:** click the sun or moon icon in the top-right corner, or press `D`.
- **Right-click menu:** dark mode, show seconds, always on top, preset sizes, move to a corner, start at login, today's moon phase, and quit.
- **Quit:** `Q`, `Esc`, or Quit in the menu.

The two icons in the corners only show while the mouse is over the clock. The clock sits below normal windows unless you tick "Always on top". Settings and position are saved in `~/.config/aclock/config.json`.
