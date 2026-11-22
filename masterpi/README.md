# masterpi

A small controller for the **Hiwonder MasterPi** (mecanum-wheel car with a 5-servo arm and an arm camera,
Raspberry Pi 4). The robot keeps its **factory image** (Raspbian buster, Python 3.7, Hiwonder SDK in
`~/MasterPi` (the factory user's home), the factory `masterpi.service` with the camera streamer on :8080). On top of that:

- `pi/masterpi_api.py` — a stdlib-only JSON HTTP API on port **9040** (runs as root; FastMCP does not run on 3.7)
- `pi/battery_guard.py` — beeps on low battery and shuts the Pi down cleanly before the cells run flat
- `pi/*.service` — systemd templates for both
- `mp.py` — laptop-side CLI for the API; `kar.py` ("arm") — named arm poses on top of `mp.py`

File, command and pose names stay Hungarian (other scripts call them); every word is explained in the docstrings.
Short glossary: `kar` = arm, `fogó` = gripper, `csukló` = wrist, `könyök` = elbow, `váll` = shoulder, `talp` = base,
`elore/hatra/jobbra/balra` = forward/back/right/left, `nyit/zar` = open/close, `nyujt` = reach, `vissza` = back,
`alap` = home, `poz` = pose.

## Endpoints (`pi/masterpi_api.py`)

- `GET /status` — `temp_c`, `battery_mv`, `nomove`, `moving`, `last_cmd`, `last_t`, `uptime_s` (see below)
- `GET /snapshot` — JPEG from the factory streamer
- `GET /servos` — last **commanded** pulse of servos 1–6 (not a measured position; all 0 after boot)
- `GET /sonar` — ultrasonic distance, `mm` = median of 3 samples (`minta` = the samples)
- `POST /move {velocity, direction, angular, duration}` — mecanum move; direction 90 = forward, 270 = back,
  0 = right, 180 = left; `angular` > 0 = clockwise. Caps: 150 mm/s, |0.3| rad/s, 2 s; a watchdog always stops.
- `POST /stop`, `POST /kick` (emergency stop for a wheel that keeps spinning: small push back and forth, then zero)
- `POST /stopmod {mod: alap|ujrairas}` — stop routine: default triple zero, or "rewrite" (zero, tiny value, zero per
  motor; the default, it fixed a wheel that sometimes kept spinning)
- `POST /motor {id 1–4, speed ±100, duration ≤2, stop: egyszer|harom|kick|nincs}` — diagnostics, one motor
  (stop = once | three times | kick | none); wheels in the air
- `POST /servo {id 1–6, pulse 500–2500, time 100–3000 ms}`, `POST /servos {list: [[id, pulse], …], time}`
- `POST /ik {x, y, z, pitch, time}` — factory ArmIK target in cm (x right+, y forward+, z up+), 422 if unreachable
- `POST /buzzer {ms}`
- Wheel moves return **423** while `/tmp/masterpi_nomove` exists, **409** if another move is running.

**`uptime_s` is not time since power-on.** It is wall-clock seconds since the API *process* started: it resets on
every service restart (`Restart=on-failure`), and because it uses `time.time()` on a Pi without a real-time clock,
it can jump by hours when NTP sets the clock after boot. Unreliable; do not use it as power-on time.

## CLI (laptop)

```bash
export MASTERPI_HOST=<robot host name or IP>   # required, there is no default
export MASTERPI_USER=pi                        # ssh user for "nomove" (default: pi)
export MASTERPI_SSH_KEY=<path to private key>  # optional; otherwise ssh uses its defaults/agent

python -X utf8 mp.py status
python -X utf8 mp.py snap shot.jpg
python -X utf8 mp.py nomove on                 # lock the wheels (touches /tmp/masterpi_nomove over ssh)
python -X utf8 mp.py go 30 elore               # ~30 cm forward (calibrated, see below)
python -X utf8 mp.py turn 90 jobbra            # ~90 degrees right
python -X utf8 mp.py move 40 90 0 0.1          # raw move: v, direction, angular, seconds
python -X utf8 mp.py servos "3:695,4:2413,5:1300" 1500
python -X utf8 kar.py alap                     # home pose; also: nyit, zar, nyujt, vissza, poz doboz_fole
```

## Install on the Pi (templates use `{PI_HOME}` = the robot user's home)

```bash
ssh $MASTERPI_USER@$MASTERPI_HOST mkdir -p masterpi_api
scp pi/masterpi_api.py pi/battery_guard.py pi/*.service $MASTERPI_USER@$MASTERPI_HOST:masterpi_api/
# on the Pi:
cd ~/masterpi_api && sed -i "s#{PI_HOME}#$HOME#g" *.service
# the sed only fills in {PI_HOME}. In masterpi-api.service, ALSO uncomment the MASTERPI_BIND line by hand and
# write the Pi's LAN IP into it; without it the API listens on 127.0.0.1 and the laptop CLI cannot reach it.
sudo python3 battery_guard.py --szimulal 6500 5   # dry run ("simulate"): logs WARN/CRIT, no poweroff
sudo cp masterpi-api.service masterpi-battery-guard.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now masterpi-api masterpi-battery-guard
```

Battery thresholds (2S): warning beep below 7.0 V (median of 3 readings, silent 22:00–07:00), shutdown after
3 readings in a row below 6.6 V. Servo load sags the voltage by 0.2–0.4 V, so single readings are ignored.
`MASTERPI_SDK` overrides the SDK path if yours is not the factory one.

## Safety rules

- **The API has no authentication and runs as root: keep it on a trusted home network, never expose port 9040 to
  the internet.** It binds to `127.0.0.1` by default; set `MASTERPI_BIND` (in the service file) to the Pi's LAN IP
  so the laptop can reach it. A wildcard bind (`0.0.0.0`) prints a warning.
- **On a table, in a hand, on the charger: `mp.py nomove on`.** The flag lives in `/tmp`, so it is gone after a
  reboot: set it again after every boot.
- Take a picture before moving: someone may have carried the robot elsewhere.
- **Gentle shutdown before cutting power:** `ssh $MASTERPI_USER@$MASTERPI_HOST sudo shutdown -h now`, then wait
  until the green LED stays dark. Cutting power on a running Pi damages the SD card.
- **The arm collapses when unpowered; that is normal** (servos do not hold without power, the elbow gives way to
  the arm's weight). The factory boot routine raises it again. Move it to `kar.py alap` before shutdown so it falls
  less, and do not force joints by hand while powered.
- **Stall signal:** if two consecutive images show that the arm did not move although it got a command, the
  gripper is resting on something and the servos are straining: go back to the previous pose at once. A stalled
  servo heats up within minutes; if in doubt, power it off.
- Do not load the arm (elbow) below ~7.0 V.

## Servo map and directions (measured on one unit; check yours)

1 = gripper, 2 = wrist rotation, 3 = wrist tilt, 4 = elbow, 5 = shoulder, 6 = base. Centre 1500.

- shoulder (5) higher = leans **forward** (and down at the same time; for "forward only" lower the elbow too)
- gripper (1) higher = **more open**
- base (6) higher = turns **left**
- elbow (4) lower = gripper **higher** (about 50 pulse ≈ 1 cm at the gripper)

## Recipes (example values measured on one unit; calibrate your own)

**Movement calibration** (in `mp.py`): 100 "mm/s" for 1 s ≈ 37 cm forward/back, 36 cm sideways; angular 0.3 for
1 s ≈ 90° right; turns under 45° overshoot, so their time is scaled by 0.8. Very short moves are not linear:
`move 40 90 0 0.1` ≈ 2–3 cm, `0.3` ≈ 7–12 cm. Take a side image after every larger step.

**Depth comes from a second (side) camera, not from the arm camera.** The arm camera sits above the gripper:
close up it sees only the face of the object and never the gripper, and when the gripper turns down the object
leaves the frame. A second camera placed beside the arm (another robot, a webcam, ~60–70 cm away, tilted slightly
up) sees the gripper tip and the object relative to each other. After every step take a side image and decide from
the tip-to-object pixel distance (on that setup ~12 px ≈ 1 cm).

**Hand-over grasp (3 cm cube held out by hand):** gripper open 2000; shoulder 1750 + elbow 2200 + wrist tilt 950
brings the gripper to the cube; closing to 1450 holds it; pulled back (3=695, 4=2413, 5=1150) it still holds.
Give it back with the same motion and gripper 2000. Guide it with the side camera.

**Grasp and hang (an ornament with a wire hook onto a horizontal rod).** Setup: the ornament stands on a pedestal
in front of the robot so its neck is at gripper height; a horizontal rod is off to the left, above it.

1. Pre-grasp: `servos "3:1250,4:2385,5:1300"`, gripper 2000; turn the base until the ornament is centred in the
   arm camera (on that unit base ≈ 1410–1444).
2. Creep forward (`move 40 90 0 0.05`–`0.3`) until, on the side image, the gripper's rubber tips are exactly at the
   neck (+0–0.5 cm). Grip with the rubber tips, not the metal part (metal slips); 1 cm past the neck and the
   ornament tilts back when lifted.
3. `servo 1 1320` (tighter than for a cube), `servo 4 2200`. **Check:** the whole arc of the hook is inside the arm
   camera frame. If not: put it down, back off 1 cm, grip again.
4. `servo 4 2050` (lift), back `move 40 270 0 0.15` (clear the pedestal), base 1600 → 1740 → 1865 (towards the rod,
   with a few mm of margin). Order at the rod: a little up, then sideways, then down.
5. Lower: `servo 4 2215` → `2262`. **Check (occlusion rule, arm camera):** the rod passes IN FRONT of the middle of
   one hook leg and BEHIND the other → the hook is around the rod. Both legs in front (or both behind) → it is only
   beside the rod: raise, turn a little further, lower again. Valid only if both legs are well inside the frame.
6. Release: gripper 2000, back `move 40 270 0 0.12`, then `0.3`; wait ~6 s for the swinging to stop, take a check image.
