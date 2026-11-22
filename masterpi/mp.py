#!/usr/bin/env python3
"""
mp.py — laptop-side command line for the MasterPi HTTP API (pi/masterpi_api.py, port 9040).

  python -X utf8 mp.py status
  python -X utf8 mp.py snap [out.jpg]                image (default: <temp>/masterpi/utolso.jpg, "utolso" = last)
  python -X utf8 mp.py move <v mm/s> <direction deg> [angular] [duration s]   (90 = forward)
  python -X utf8 mp.py go <cm> [elore|hatra|jobbra|balra]   calibrated distance (forward|back|right|left)
  python -X utf8 mp.py turn <deg> [jobbra|balra]            calibrated turn (right|left)
  python -X utf8 mp.py sonar                         ultrasonic distance (mm, median of 3 samples)
  python -X utf8 mp.py stop
  python -X utf8 mp.py kick                          EMERGENCY: stuck wheel (push + zero)
  python -X utf8 mp.py stopmod alap|ujrairas         stop routine (default|rewrite)
  python -X utf8 mp.py motor <1-4> <speed ±100> [s] [egyszer|harom|kick|nincs]
                                                     DIAGNOSTICS: one motor (wheels in the air!);
                                                     stop = once|three times|kick|none
  python -X utf8 mp.py servo <id> <pulse> [ms]
  python -X utf8 mp.py servos "<id:pulse,id:pulse,...>" [ms]
  python -X utf8 mp.py buzz [ms]
  python -X utf8 mp.py nomove on|off                 wheel lock on the Pi (/tmp/masterpi_nomove, over ssh)

Environment:
  MASTERPI_HOST     the robot's host name or IP (required, no default)
  MASTERPI_USER     ssh user for "nomove" (default: pi)
  MASTERPI_SSH_KEY  ssh private key for "nomove" (optional; without it ssh uses its own defaults/agent)
"""
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

PORT = 9040


def host():
    h = os.environ.get('MASTERPI_HOST', '').strip()
    if not h:
        sys.stderr.write('MASTERPI_HOST is not set: export MASTERPI_HOST=<robot host name or IP>\n')
        sys.exit(2)
    return h


def base():
    return 'http://%s:%d' % (host(), PORT)


def get(path, raw=False, timeout=8):
    r = urllib.request.urlopen(base() + path, timeout=timeout)
    d = r.read()
    return d if raw else json.loads(d.decode('utf-8'))


def post(path, obj, timeout=8):
    req = urllib.request.Request(base() + path, data=json.dumps(obj).encode('utf-8'),
                                 headers={'Content-Type': 'application/json'}, method='POST')
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return r.status, json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode('utf-8') or '{}')


# --- Calibration (example values measured on one unit with a tape; calibrate your own) ---
GO_V = 100.0             # mm/s ("mm/s" in SDK units; the real speed differs, hence the table below)
GO_CM_PER_S = {'elore': 37.0, 'hatra': 37.0, 'jobbra': 36.0, 'balra': 36.0}   # at GO_V: forward/back ~37, sideways ~36 cm/s
TURN_ANG = 0.3           # angular 0.3 for 1.0 s -> ~90 degrees (positive = clockwise = right)
TURN_DEG_PER_S = 90.0
TURN_SHORT_DEG = 45      # turns shorter than this overshoot (start-up kick: 20 deg commanded -> ~25) ...
TURN_SHORT_FACTOR = 0.8  # ... so their duration is scaled down
MAX_DUR = 2.0            # the Pi caps one move at 2 s -> longer moves are sent in chunks
# direction words: elore = forward, hatra = back, jobbra = right, balra = left (mecanum degrees)
DIRECTIONS = {'elore': 90, 'hatra': 270, 'jobbra': 0, 'balra': 180}


def main(a):
    if not a:
        print(__doc__)
        return 2
    cmd, rest = a[0], a[1:]
    if cmd == 'status':
        print(json.dumps(get('/status'), ensure_ascii=False))
    elif cmd == 'snap':
        out = rest[0] if rest else os.path.join(os.environ.get('TEMP') or tempfile.gettempdir(),
                                                'masterpi', 'utolso.jpg')
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        d = get('/snapshot', raw=True)
        with open(out, 'wb') as f:
            f.write(d)
        print('%s %d bytes' % (out, len(d)))
    elif cmd == 'move':
        v = float(rest[0]); d = float(rest[1])
        ang = float(rest[2]) if len(rest) > 2 else 0.0
        dur = float(rest[3]) if len(rest) > 3 else 0.5
        print(post('/move', {'velocity': v, 'direction': d, 'angular': ang, 'duration': dur},
                   timeout=dur + 6))
    elif cmd == 'go':
        cm = float(rest[0]); irany = rest[1] if len(rest) > 1 else 'elore'   # irany = direction
        d = DIRECTIONS[irany]
        dur = cm / GO_CM_PER_S[irany]
        while dur > MAX_DUR:
            print(post('/move', {'velocity': GO_V, 'direction': d, 'angular': 0, 'duration': MAX_DUR}, timeout=8))
            dur -= MAX_DUR
        print(post('/move', {'velocity': GO_V, 'direction': d, 'angular': 0, 'duration': round(dur, 3)}, timeout=8))
    elif cmd == 'turn':
        fok = float(rest[0]); irany = rest[1] if len(rest) > 1 else 'jobbra'   # fok = degrees
        ang = TURN_ANG if irany == 'jobbra' else -TURN_ANG
        dur = fok / TURN_DEG_PER_S
        if fok < TURN_SHORT_DEG:
            dur *= TURN_SHORT_FACTOR
        while dur > MAX_DUR:
            print(post('/move', {'velocity': 0, 'direction': 90, 'angular': ang, 'duration': MAX_DUR}, timeout=8))
            dur -= MAX_DUR
        print(post('/move', {'velocity': 0, 'direction': 90, 'angular': ang, 'duration': round(dur, 3)}, timeout=8))
    elif cmd == 'sonar':
        print(json.dumps(get('/sonar'), ensure_ascii=False))
    elif cmd == 'motor':
        dur = float(rest[2]) if len(rest) > 2 else 1.0
        print(post('/motor', {'id': int(rest[0]), 'speed': int(rest[1]), 'duration': dur,
                              'stop': rest[3] if len(rest) > 3 else 'egyszer'}, timeout=dur + 8))
    elif cmd == 'stopmod':
        print(post('/stopmod', {'mod': rest[0]}))
    elif cmd == 'kick':
        print(post('/kick', {}))   # emergency stop: push + zero
    elif cmd == 'stop':
        print(post('/stop', {}))
    elif cmd == 'servo':
        print(post('/servo', {'id': int(rest[0]), 'pulse': int(rest[1]),
                              'time': int(rest[2]) if len(rest) > 2 else 800}))
    elif cmd == 'servos':
        lst = [[int(x.split(':')[0]), int(x.split(':')[1])] for x in rest[0].split(',')]
        print(post('/servos', {'list': lst, 'time': int(rest[1]) if len(rest) > 1 else 800}))
    elif cmd == 'buzz':
        print(post('/buzzer', {'ms': int(rest[0]) if rest else 100}))
    elif cmd == 'nomove':
        sh = 'touch /tmp/masterpi_nomove' if rest and rest[0] == 'on' else 'rm -f /tmp/masterpi_nomove'
        ssh = ['ssh']
        key = os.environ.get('MASTERPI_SSH_KEY', '').strip()
        if key:
            ssh += ['-i', os.path.expanduser(key)]
        user = os.environ.get('MASTERPI_USER', 'pi').strip() or 'pi'
        ssh += ['-o', 'ConnectTimeout=6', '%s@%s' % (user, host()), sh]
        rc = subprocess.call(ssh, stdin=subprocess.DEVNULL)
        print('nomove', rest[0] if rest else '?', 'rc=%d' % rc)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
