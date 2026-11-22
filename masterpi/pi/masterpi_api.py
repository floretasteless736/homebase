#!/usr/bin/env python3
"""
masterpi_api.py — a minimal HTTP controller for the Hiwonder MasterPi (mecanum car + 5-servo arm).

Why HTTP and not MCP on the Pi: the MasterPi factory image runs Raspbian buster with Python 3.7,
where FastMCP does not run. So the Pi runs a stdlib-only JSON API (this file, as root, because the
HiwonderSDK Board.py needs /dev/mem), and the client side lives on the laptop (../mp.py, ../kar.py).
Same idea as the PiCar-X server: small, separately callable operations with safety ceilings.

Routes (all JSON, except /snapshot):
  GET  /status                      CPU temperature, battery (if the SDK provides it), last command, nomove flag
  GET  /snapshot                    JPEG from the factory MJPG streamer of masterpi.service (port 8080)
  GET  /servos                      the last COMMANDED pulse of PWM servos 1–6 (not the real position; 0 after boot)
  GET  /sonar                       ultrasonic distance in mm (median of 3 samples)
  POST /move   {velocity, direction, angular, duration}   mecanum move, STOP after `duration` s
  POST /stop                        immediate stop
  POST /kick                        emergency stop for a wheel that keeps spinning (small push back and forth, then zero)
  POST /stopmod {mod}               choose the stop routine: "alap" (default triple zero) | "ujrairas" (rewrite)
  POST /motor  {id, speed, duration, stop}   DIAGNOSTICS: one motor (1–4), |speed| <= 100, <= 2 s;
                                    stop: egyszer|harom|kick|nincs (once|three times|kick|none)
  POST /servo  {id, pulse, time}    one PWM servo (1–6), pulse 500–2500, time 100–3000 ms
  POST /servos {"list":[[id,pulse],...], "time":ms}
  POST /ik     {x, y, z, pitch, time}   inverse-kinematics target in cm (needs the factory ArmIK)
  POST /buzzer {ms}
Safety:
  - if /tmp/masterpi_nomove exists, every wheel movement is refused with 423 (on a table, in hand, on the charger)
  - velocity <= MAX_V mm/s, |angular| <= MAX_ANG, duration <= MAX_DUR s; a watchdog timer always sends STOP
  - one movement at a time (lock)
"""
import json
import os
import sys
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Location of the Hiwonder SDK on the factory image; override with MASTERPI_SDK if yours differs.
sys.path.append(os.environ.get('MASTERPI_SDK', os.path.expanduser('~/MasterPi')))
import HiwonderSDK.Board as Board          # noqa: E402
import HiwonderSDK.mecanum as mecanum      # noqa: E402
try:
    import HiwonderSDK.Sonar as Sonar      # noqa: E402  (I2C ultrasonic sensor, mm)
    SONAR = Sonar.Sonar()
except Exception as _e:
    SONAR = None
    sys.stderr.write('Sonar not loaded: %r' % (_e,) + chr(10))
try:
    from ArmIK.ArmMoveIK import ArmIK      # noqa: E402
    AK = ArmIK()
except Exception as _e:                    # everything else must work without the arm IK
    AK = None
    sys.stderr.write('ArmIK not loaded: %r' % (_e,) + chr(10))

PORT = 9040
MAX_V = 150          # mm/s
MAX_ANG = 0.3        # rad/s (the unit of the SDK's angular_rate)
MAX_DUR = 2.0        # s
NOMOVE_FLAG = '/tmp/masterpi_nomove'   # lives in /tmp, so it is lost on reboot: set it again after boot
SNAPSHOT_URL = 'http://127.0.0.1:8080/?action=snapshot'

chassis = mecanum.MecanumChassis()
move_lock = threading.Lock()
# 'started' is the wall-clock time when THIS PROCESS started (see uptime_s in /status).
state = {'last_cmd': None, 'last_t': None, 'moving': False, 'started': time.time()}

# Stop routine. 'alap' ("default") = the old triple zero; 'ujrairas' ("rewrite") = zero + a tiny
# value + zero, per motor with a pause. 'ujrairas' is the default: with the wheels in the air the old
# routine failed 3 times out of 20, the new one 0 out of 30. Switch back: POST /stopmod {"mod": "alap"}.
STOP_MOD = {'mod': 'ujrairas'}


def stop_all():
    if STOP_MOD['mod'] == 'ujrairas':
        return stop_ujrairas()
    # One wheel (rear right) kept turning after a single zero, even after repeated /stop calls;
    # so the zero is sent three times, 30 ms apart, to every motor (against lost I2C commands).
    for _ in range(3):
        try:
            chassis.set_velocity(0, 0, 0)
        except Exception:
            pass
        for m in (1, 2, 3, 4):
            try:
                Board.setMotor(m, 0)
            except Exception:
                pass
        time.sleep(0.03)
    state['moving'] = False


def stop_ujrairas():
    """Stop by rewriting the output ("ujrairas" = rewrite).

    Observed on one unit: the rear-right motor (4) only kept spinning when all four stopped at the
    same moment (2 of 10 times, also with the wheels in the air); stopped alone from speed 100 it
    stopped 10/10. Hypothesis: the board receives the zero but does not refresh its output, and a
    repeated zero is no longer a change. So: zero, then a tiny value that causes no motion, then zero
    again, 5 ms apart per motor (at 25 the wheel does not even start; 3 certainly does not move it).
    """
    try:
        chassis.set_velocity(0, 0, 0)
    except Exception:
        pass
    for _round in range(2):
        for m in (4, 3, 2, 1):
            try:
                Board.setMotor(m, 0); time.sleep(0.005)
                Board.setMotor(m, 3); time.sleep(0.005)
                Board.setMotor(m, 0); time.sleep(0.005)
            except Exception:
                pass
        time.sleep(0.03)
    state['moving'] = False


def kick_stop():
    # Emergency stop: a small push forward and back, then zero. This is what stopped a stuck wheel.
    for m in (1, 2, 3, 4):
        try:
            Board.setMotor(m, 15); time.sleep(0.05)
            Board.setMotor(m, -15); time.sleep(0.05)
            Board.setMotor(m, 0)
        except Exception:
            pass
    stop_all()


def cpu_temp():
    try:
        with open('/sys/class/thermal/thermal_zone0/temp') as f:
            return round(int(f.read().strip()) / 1000.0, 1)
    except Exception:
        return None


def battery_mv():
    fn = getattr(Board, 'getBattery', None)
    if fn is None:
        return None
    try:
        return int(fn())
    except Exception:
        return None


def do_move(velocity, direction, angular, duration):
    """Mecanum move. direction in degrees: 90 = forward, 270 = back, 0 = right, 180 = left.
    angular > 0 turns clockwise (right)."""
    if os.path.exists(NOMOVE_FLAG):
        return 423, {'error': 'wheel movement disabled (/tmp/masterpi_nomove exists)'}
    velocity = max(0.0, min(float(velocity), MAX_V))
    angular = max(-MAX_ANG, min(float(angular), MAX_ANG))
    duration = max(0.0, min(float(duration), MAX_DUR))
    direction = float(direction) % 360.0
    if not move_lock.acquire(blocking=False):
        return 409, {'error': 'a movement is already running'}
    try:
        state.update(last_cmd='move v=%s dir=%s ang=%s dur=%s' % (velocity, direction, angular, duration),
                     last_t=time.time(), moving=True)
        chassis.set_velocity(velocity, direction, angular)
        # watchdog: STOP even if this thread dies in the meantime
        t = threading.Timer(duration + 0.3, stop_all)
        t.daemon = True
        t.start()
        time.sleep(duration)
        stop_all()
        t.cancel()
        time.sleep(0.5)   # settle, so the next /snapshot is not motion-blurred
        return 200, {'ok': True, 'velocity': velocity, 'direction': direction,
                     'angular': angular, 'duration': duration}
    except Exception as e:
        stop_all()
        return 500, {'error': repr(e)}
    finally:
        move_lock.release()


def do_motor(mid, speed, duration, stop_mod):
    """DIAGNOSTICS (written to chase a wheel that kept spinning): ONE motor, briefly, with a chosen stop.
    stop_mod: 'egyszer' (once) = a single setMotor(m, 0); 'harom' (three) = stop_all();
    'kick' = kick_stop(); 'nincs' (none) = no stop (the watchdog stops it after 3 s).
    Lift the wheels off the ground before using this."""
    if os.path.exists(NOMOVE_FLAG):
        return 423, {'error': 'wheel movement disabled (/tmp/masterpi_nomove exists)'}
    mid = int(mid)
    if mid < 1 or mid > 4:
        return 400, {'error': 'motor id must be 1–4'}
    speed = max(-100, min(int(speed), 100))   # up to 100, because the fault showed up at 100
    duration = max(0.1, min(float(duration), 2.0))
    if stop_mod not in ('egyszer', 'harom', 'kick', 'nincs'):
        return 400, {'error': 'stop: egyszer|harom|kick|nincs (once|three|kick|none)'}
    if not move_lock.acquire(blocking=False):
        return 409, {'error': 'a movement is already running'}
    try:
        state.update(last_cmd='motor %d speed=%d dur=%s stop=%s' % (mid, speed, duration, stop_mod),
                     last_t=time.time(), moving=True)
        t = threading.Timer(duration + 3.0, stop_all)   # safety net in every mode
        t.daemon = True
        t.start()
        Board.setMotor(mid, speed)
        time.sleep(duration)
        if stop_mod == 'egyszer':
            Board.setMotor(mid, 0)
            state['moving'] = False
        elif stop_mod == 'harom':
            stop_all()
        elif stop_mod == 'kick':
            kick_stop()
        if stop_mod != 'nincs':
            t.cancel()
        return 200, {'ok': True, 'motor': mid, 'speed': speed, 'duration': duration, 'stop': stop_mod}
    except Exception as e:
        stop_all()
        return 500, {'error': repr(e)}
    finally:
        move_lock.release()


def do_servo(sid, pulse, tms):
    sid = int(sid)
    if sid < 1 or sid > 6:
        return 400, {'error': 'servo id must be 1–6'}
    pulse = max(500, min(int(pulse), 2500))
    tms = max(100, min(int(tms), 3000))
    Board.setPWMServoPulse(sid, pulse, tms)
    state.update(last_cmd='servo %d -> %d (%d ms)' % (sid, pulse, tms), last_t=time.time())
    return 200, {'ok': True, 'id': sid, 'pulse': pulse, 'time': tms}


class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # short one-line log to stderr
        sys.stderr.write('%s %s\n' % (time.strftime('%H:%M:%S'), fmt % args))

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/servos':
            # the last commanded pulse, NOT a measured position (all 0 right after boot)
            self._json(200, {'ok': True, 'pulses': {str(i): Board.getPWMServoPulse(i) for i in range(1, 7)}})
        elif self.path == '/sonar':
            if SONAR is None:
                self._json(503, {'ok': False, 'error': 'no sonar'})
            else:
                try:
                    vals = []
                    for _ in range(3):
                        vals.append(int(SONAR.getDistance())); time.sleep(0.05)
                    vals.sort()
                    # 'minta' = samples (key name kept for existing clients)
                    self._json(200, {'ok': True, 'mm': vals[1], 'minta': vals})
                except Exception as e:
                    self._json(500, {'ok': False, 'error': repr(e)})
        elif self.path == '/status':
            self._json(200, {
                'ok': True, 'temp_c': cpu_temp(), 'battery_mv': battery_mv(),
                'nomove': os.path.exists(NOMOVE_FLAG), 'moving': state['moving'],
                'last_cmd': state['last_cmd'], 'last_t': state['last_t'],
                # uptime_s: wall-clock seconds since THIS API PROCESS started, not since power-on.
                # It resets whenever the service restarts (Restart=on-failure), and it can jump by
                # hours if NTP corrects the clock after boot (the Pi has no RTC; time.time() is used,
                # not a monotonic clock). Unreliable: do not use it as power-on time.
                'uptime_s': int(time.time() - state['started']),
            })
        elif self.path == '/snapshot':
            try:
                data = urllib.request.urlopen(SNAPSHOT_URL, timeout=6).read()
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._json(502, {'error': 'snapshot: %r' % (e,)})
        else:
            self._json(404, {'error': 'no such route'})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        try:
            body = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
        except Exception:
            return self._json(400, {'error': 'bad JSON'})
        try:
            if self.path == '/move':
                code, obj = do_move(body.get('velocity', 60), body.get('direction', 90),
                                    body.get('angular', 0), body.get('duration', 0.5))
            elif self.path == '/motor':
                code, obj = do_motor(body.get('id'), body.get('speed', 25), body.get('duration', 1.0),
                                     body.get('stop', 'egyszer'))
            elif self.path == '/stopmod':
                mod = body.get('mod', 'alap')
                if mod not in ('alap', 'ujrairas'):
                    code, obj = 400, {'error': 'mod: alap|ujrairas (default|rewrite)'}
                else:
                    STOP_MOD['mod'] = mod
                    code, obj = 200, {'ok': True, 'stopmod': mod}
            elif self.path == '/kick':
                kick_stop()
                state.update(last_cmd='kick', last_t=time.time())
                code, obj = 200, {'ok': True, 'kick': True}
            elif self.path == '/stop':
                stop_all()
                state.update(last_cmd='stop', last_t=time.time())
                code, obj = 200, {'ok': True}
            elif self.path == '/servo':
                code, obj = do_servo(body.get('id'), body.get('pulse', 1500), body.get('time', 800))
            elif self.path == '/servos':
                tms = int(body.get('time', 800))
                done = []
                for sid, pulse in body.get('list', []):
                    c, o = do_servo(sid, pulse, tms)
                    done.append(o)
                code, obj = 200, {'ok': True, 'done': done}
            elif self.path == '/ik':
                # IK target in cm: x (right +), y (forward +), z (up +); pitch in degrees (0 = horizontal gripper)
                if AK is None:
                    code, obj = 503, {'error': 'ArmIK not available'}
                else:
                    x, y, z = float(body.get('x', 0)), float(body.get('y', 8)), float(body.get('z', 18))
                    pitch = float(body.get('pitch', 0)); tms = max(300, min(int(body.get('time', 1500)), 4000))
                    r = AK.setPitchRangeMoving((x, y, z), pitch, -90, 90, tms)
                    state.update(last_cmd='ik (%s,%s,%s) p=%s' % (x, y, z, pitch), last_t=time.time())
                    if r:
                        time.sleep(tms / 1000.0)
                        code, obj = 200, {'ok': True, 'result': str(r)}
                    else:
                        code, obj = 422, {'error': 'IK: target not reachable'}
            elif self.path == '/buzzer':
                ms = max(20, min(int(body.get('ms', 100)), 500))
                Board.setBuzzer(1)
                time.sleep(ms / 1000.0)
                Board.setBuzzer(0)
                code, obj = 200, {'ok': True, 'ms': ms}
            else:
                code, obj = 404, {'error': 'no such route'}
        except Exception as e:
            traceback.print_exc()
            stop_all()
            code, obj = 500, {'error': repr(e)}
        self._json(code, obj)


if __name__ == '__main__':
    stop_all()
    # NO authentication, runs as root: bind to this Pi only by default. To reach it from the laptop, set
    # MASTERPI_BIND to the Pi's LAN IP (home network only); a wildcard bind (0.0.0.0) prints a warning.
    bind = os.environ.get('MASTERPI_BIND', '127.0.0.1')
    if bind in ('0.0.0.0', '::', ''):
        sys.stderr.write('WARNING: masterpi_api bound to all interfaces; it has no authentication\n')
    srv = ThreadingHTTPServer((bind, PORT), H)
    sys.stderr.write('masterpi_api on %s:%d\n' % (bind, PORT))
    try:
        srv.serve_forever()
    finally:
        stop_all()
