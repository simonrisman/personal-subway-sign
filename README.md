# Personal subway sign

A wall display for a Raspberry Pi. It shows a clock, the next trains at a stop you choose, and a few door-to-door cards (transit or drive). The subway feed is free and needs no key. The commute cards use Google Routes, and only during the hours you set.

The example is Manhattan-bound N and W trains at 30 Av, plus two sample transit cards and a drive to the airport. None of that is fixed. `config.yaml` is the file you change.

## Parts

- Raspberry Pi 4B
- microSD card and a power supply
- A monitor. A small portable screen is enough.
- A cable from the Pi’s micro-HDMI port to that monitor
- A keyboard, only for the first setup
- Raspberry Pi OS with the desktop
- A Google Maps key with the Routes API enabled, if you want the commute cards. The train board runs without it.

## Where to change things

Open `config.yaml`. The comments mark each knob.

**The stop.** `subway.station_name` is the name on screen. `subway.service_lines` is the letters drawn next to it. `subway.directions` is which platform’s trains appear. Each direction has a `label` and a `stop_ids` list. The realtime feed wants the platform id, not the parent station id. At 30 Av the parent is `R04`, Manhattan-bound is `R04S`, and the other platform is `R04N`. Look up any other station in the MTA’s `stops.txt`.

**One direction or both.** The example lists only Manhattan-bound. A second direction is already in the file, commented out. Uncomment that block to show both. Keep each platform in its own block.

**The commute cards.** Each item under `destinations` is one card. `label` and `detail` are the two lines of text. `address` is the place Google routes to. `mode` is `transit` or `drive`. The origin for every card is `home.address`.

**The schedule.** Under `refresh`:

- `subway_seconds` is how often the train feed is downloaded. It runs overnight.
- `routes_seconds` is the default gap between Google calls for a transit card.
- `quiet_start` and `quiet_end` are the hours with no Google calls. The last commute times stay on screen.
- A card can set its own `refresh_seconds`. The airport drive in the example is `1800` (30 minutes). Leave it off and the card uses `routes_seconds` (5 minutes).

Five-minute transit cards, a 30-minute drive, and quiet hours from midnight to 9:00 AM land a little past Google’s free transit allowance and inside the free driving allowance. Calling all of them around the clock costs several times that. A drive request must not send a departure time: a timestamp already in the past is rejected.

After any edit:

```bash
sudo systemctl restart wallsign
```

## Setup

On the Pi, as the user who logs into the desktop, not as root:

```bash
git clone https://github.com/simonrisman/personal-subway-sign.git
cd personal-subway-sign
cp .env.example .env
```

Put the Routes key in `.env` as `GOOGLE_MAPS_API_KEY`. Leave it blank to run the train board only. Then:

```bash
bash install.sh
sudo reboot
```

`install.sh` installs Python, Chromium, and a systemd service, turns off screen blanking, and opens the page in a kiosk on login. The service listens on port 8080 of the local network. Do not forward that port.

Logs:

```bash
journalctl -u wallsign -f
```

`python app.py --print-subway` prints the trains for the platforms in `config.yaml`, which is the quick way to check that a stop id is the direction you wanted.
