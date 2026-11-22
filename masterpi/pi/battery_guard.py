#!/usr/bin/env python3
"""battery_guard.py — battery guard for the MasterPi.

Why: running the battery completely flat is an unclean shutdown, and that is what kills SD cards.
Modelled on picarx-mcp/battery_guard.py, with the same 2-cell (2S Li-ion) thresholds.

  - Below WARN_MV (median of the last 3 readings) it beeps and logs; the state is written to
    /run/masterpi_battery_status, and the voltage is also visible in the API's /status.
    It does not beep at night (22:00–07:00).
  - Below CRIT_MV for CRIT_CONSEC readings in a row: motors stop, one long beep, sync, poweroff.
  - Under servo load the voltage sags by 0.2–0.4 V and recovers afterwards, so a single low
    reading is never acted on. Neither is an implausible reading (below MIN_VALID_MV): that is
    not battery data.
  - The log file is written only on state changes (to spare the SD card).

Dry run without shutting down ("--szimulal" = simulate):
    python3 battery_guard.py --szimulal 6500 [cycles]
"""
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime

# Location of the Hiwonder SDK on the factory image; override with MASTERPI_SDK if yours differs.
sys.path.append(os.environ.get('MASTERPI_SDK', os.path.expanduser('~/MasterPi')))
import HiwonderSDK.Board as Board  # noqa: E402

POLL_S = 20
WARN_MV = 7000
CRIT_MV = 6600
CRIT_CONSEC = 3
MIN_VALID_MV = 3000
BEEP_EVERY_S = 600
# The log lives next to this script (e.g. {PI_HOME}/masterpi_api/battery_guard.log).
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'battery_guard.log')
FLAG = '/run/masterpi_battery_status'


def log(msg):
    line = '%s %s' % (datetime.now().isoformat(timespec='seconds'), msg)
    print(line, flush=True)
    try:
        with open(LOG, 'a') as f:
            f.write(line + '\n')
    except OSError:
        pass


def beep(n=3, hossz=0.15):
    """Beep n times; hossz = length of one beep in seconds."""
    try:
        for _ in range(n):
            Board.setBuzzer(1)
            time.sleep(hossz)
            Board.setBuzzer(0)
            time.sleep(0.15)
    except Exception as e:
        log('beep error: %r' % (e,))


def ejjel():
    """ejjel = "at night": True between 22:00 and 07:00 (no warning beeps then)."""
    return not 7 <= datetime.now().hour < 22


def poweroff(proba):
    """Gentle shutdown. proba = dry run (log only, no poweroff)."""
    log('CRITICAL: gentle shutdown')
    for m in (1, 2, 3, 4):
        try:
            Board.setMotor(m, 0)
        except Exception:
            pass
    beep(1, 1.5)
    if proba:
        log('DRY RUN: poweroff would happen here')
        return
    subprocess.call(['sync'])
    subprocess.call(['systemctl', 'poweroff'])


def fut(szimulalt=None, ciklus=None):
    """Main loop ("fut" = run). szimulalt = simulated mV value (dry run), ciklus = number of cycles."""
    proba = szimulalt is not None
    log('START WARN=%d CRIT=%d poll=%ds%s' % (WARN_MV, CRIT_MV, POLL_S, ' DRY RUN' if proba else ''))
    utolsok, crit, allapot, utolso_beep, kor = [], 0, None, 0, 0   # last readings, crit count, state, last beep, round
    while ciklus is None or kor < ciklus:
        kor += 1
        try:
            mv = szimulalt if proba else int(Board.getBattery())
        except Exception as e:
            log('read error: %r' % (e,))
            time.sleep(POLL_S)
            continue
        if mv < MIN_VALID_MV:
            time.sleep(1 if proba else POLL_S)
            continue
        utolsok = (utolsok + [mv])[-3:]
        med = statistics.median(utolsok)
        crit = crit + 1 if mv <= CRIT_MV else 0
        uj = 'CRIT' if crit >= CRIT_CONSEC else ('WARN' if med <= WARN_MV else 'OK')   # uj = new state
        if uj != allapot:
            log('state: %s -> %s (%d mV, median %d)' % (allapot, uj, mv, med))
            allapot = uj
        if not proba:
            try:
                with open(FLAG, 'w') as f:
                    f.write('%d %s\n' % (mv, uj))
            except OSError:
                pass
        if uj == 'CRIT':
            poweroff(proba)
            return
        if uj == 'WARN' and not ejjel() and time.time() - utolso_beep >= BEEP_EVERY_S:
            beep()
            utolso_beep = time.time()
        time.sleep(1 if proba else POLL_S)


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[1] == '--szimulal':
        fut(int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 5)
    else:
        fut()
