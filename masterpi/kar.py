#!/usr/bin/env python3
"""
kar.py ("kar" = arm) — named poses for the MasterPi arm, sent through masterpi_api (slow moves).

  python -X utf8 kar.py nyit | zar | nyujt | vissza | alap | poz <name> | servo <id> <pulse> [ms]

  nyit = open the gripper, zar = close it, nyujt = reach out, vissza = pull back,
  alap = home pose, poz <name> = any pose from POZICIOK ("poses").

The servo map lives in KIOSZTAS ("assignment") and the pulses in POZICIOK; a pose or pulse set to
None is not calibrated yet and will not run. Hiwonder's default channel map:
1 = gripper, 2 = wrist rotation, 3 = wrist tilt, 4 = elbow, 5 = shoulder, 6 = base rotation.
Centre is 1500. Directions measured on one unit (check yours):
  gripper (1) higher = more open; shoulder (5) higher = leans FORWARD (and down);
  elbow (4) lower = gripper higher; base (6) higher = turns LEFT.

All pulse values below are EXAMPLE values measured on one unit; calibrate your own.
Needs MASTERPI_HOST (see mp.py).
"""
import sys
import time
from mp import post

# fogo = gripper, csuklo_forgat = wrist rotate, csuklo_dol = wrist tilt,
# konyok = elbow, vall = shoulder, talp = base
KIOSZTAS = {'fogo': 1, 'csuklo_forgat': 2, 'csuklo_dol': 3, 'konyok': 4, 'vall': 5, 'talp': 6}

# Pulses (example values measured on one unit; calibrate your own). None = not calibrated -> the command does not run.
FOGO_NYITVA = 1700   # gripper open (it opened at 1700)
FOGO_ZARVA = 1350    # gripper closed (it closed at 1300; 1350 leaves room for the object)
FOGO_SZELES = 2000   # gripper wide open: needed for a 3 cm cube; closed to 1450 it held the cube
TALP_EGYENES = 1475  # base pointing straight ahead (by eye: 1500 slightly left, 1450 too far right)
POZICIOK = {
    # alap ("home"): the factory boot pose, base straightened, gripper closed
    'alap':   [[1, FOGO_ZARVA], [3, 695], [4, 2413], [5, 782], [6, TALP_EGYENES]],
    # nyujt ("reach"): hand-over height. Shoulder higher = FORWARD; at 1150 the gripper is ~15 cm,
    # at 1300 ~12 cm above the table top. For a variable target use /ik.
    'nyujt':  [[1, FOGO_NYITVA], [3, 695], [4, 2413], [5, 1300], [6, TALP_EGYENES]],
    # vissza ("back"): pulled back while holding; tested with a 3 cm cube, it keeps it
    'vissza': [[1, 1450], [3, 695], [4, 2413], [5, 1150], [6, TALP_EGYENES]],
    # Grasp from a 9 cm high box (3 cm cube), robot nose ~2 cm from the box edge.
    # doboz_fole ("above the box"): approach / lift, above the cube
    'doboz_fole': [[1, 1900], [3, 950], [4, 2300], [5, 1350], [6, TALP_EGYENES]],
    # doboz_le ("down onto the box"): down around the cube, gripper untouched;
    # then `servo 1 1450` = grip, `servo 1 1900` = release (1750 is too little: the cube jams)
    'doboz_le':   [[3, 950], [4, 2300], [5, 1600], [6, TALP_EGYENES]],
}
LASSU_MS = 1500      # "lassu" = slow: default move time in ms


def servos(lst, ms=LASSU_MS):
    code, obj = post('/servos', {'list': lst, 'time': ms}, timeout=ms / 1000 + 6)
    print(code, obj)
    time.sleep(ms / 1000 + 0.2)
    return code == 200


def main(a):
    if not a:
        print(__doc__); return 2
    c = a[0]
    if c in ('nyit', 'zar'):
        p = FOGO_NYITVA if c == 'nyit' else FOGO_ZARVA
        if p is None:
            print('the gripper pulse is not calibrated yet'); return 1
        return 0 if servos([[KIOSZTAS['fogo'], p]], 1000) else 1
    if c in POZICIOK or (c == 'poz' and len(a) > 1 and a[1] in POZICIOK):
        name = c if c in POZICIOK else a[1]
        lst = POZICIOK[name]
        if lst is None:
            print('pose %s is not calibrated yet' % name); return 1
        return 0 if servos(lst) else 1
    if c == 'servo':
        return 0 if servos([[int(a[1]), int(a[2])]], int(a[3]) if len(a) > 3 else LASSU_MS) else 1
    print(__doc__); return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
