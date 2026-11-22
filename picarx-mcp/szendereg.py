#!/usr/bin/env python3
"""szendereg.py — the listener's "half-asleep" mode (szendereg = to doze).

When the switch file /tmp/listen_szendereg exists, robot_listen_loop.py does NOT turn every heard
sentence and sound into an event, only those that
  - contain the agent's NAME (as the STT tends to spell it), or
  - are ALERTS (crying, screaming, a shout for help, doorbell, knocking, breaking glass, smoke alarm,
    siren...).
Everything else goes to stderr (/tmp/listen.err) and to /tmp/szendereg_elnyelt.log with a timestamp,
so it can be read later: nothing is lost, it just does not wake the agent. The soundscape
(/tmp/hangkep.json) keeps running in the background.

Switch:  touch /tmp/listen_szendereg  (on)  ·  rm /tmp/listen_szendereg  (off); no restart needed.
Tuning:  szendereg_config.json next to this file (reloaded when its mtime changes); keys:
         nev_minta (name regex), beszed_riaszto_minta (alert words in speech / STT tags),
         hang_riaszto_minta (alert labels in soundscape events, Hungarian or English label text).
         NOT in voice_config.json (that one holds a secret).

The module is STANDALONE (loads no key, opens no microphone), so it is testable on a laptop.
Listening must never crash because of it: any error -> "pass through" (as if there were no mode).
Default name pattern below matches "Claude" and its Hungarian mishearings; change it to your agent's name.
"""
import os, re, json, time

KAPCSOLO = "/tmp/listen_szendereg"
ELNYELT_LOG = "/tmp/szendereg_elnyelt.log"
CFG_UT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "szendereg_config.json")

ALAP = {
    # the agent's name as the STT spells it (Claude, Klód, Kló, Klaud; with suffixes too)
    "nev_minta": r"cl[aá]ude|kl[oó]d|kl[oó]\b|klaud",
    # alert words / STT sound tags in the TEXT (Hungarian + English)
    "beszed_riaszto_minta": r"sír|siras|sírás|sikol|kiált|kialt|segítség|segitseg|jaj\b|cseng|csörg|csorg|kopog|üveg|uveg|riaszt|füst|fust|tűz|tuz\b|robban|help\b|scream|cry|doorbell|knock|glass|alarm|smoke|fire\b",
    # alert labels in a soundscape event (Hungarian or English label text)
    "hang_riaszto_minta": r"sír|siras|sírás|sikol|kiált|cseng|csenget|kopog|üveg|uveg|riaszt|sziréna|szirena|füst|fust|robban|csattan|ugat|glass|scream|cry|shout|alarm|siren|doorbell|knock|smoke|explosion|gunshot|bark",
}

_cache = {"mtime": None, "cfg": dict(ALAP)}


def bekapcsolva():
    """True if the switch file exists."""
    try:
        return os.path.exists(KAPCSOLO)
    except Exception:
        return False


def _cfg():
    """The config file (if any) overrides ALAP; reloaded on mtime change. Any error -> ALAP."""
    try:
        if not os.path.exists(CFG_UT):
            if _cache["mtime"] is not None:
                _cache.update(mtime=None, cfg=dict(ALAP))
            return _cache["cfg"]
        mt = os.path.getmtime(CFG_UT)
        if mt != _cache["mtime"]:
            with open(CFG_UT, encoding="utf-8") as f:
                uj = json.load(f)
            cfg = dict(ALAP)
            for k in ALAP:
                if isinstance(uj.get(k), str) and uj[k].strip():
                    re.compile(uj[k], re.I)      # bad regex -> exception -> ALAP stays
                    cfg[k] = uj[k]
            _cache.update(mtime=mt, cfg=cfg)
    except Exception:
        _cache["cfg"] = dict(ALAP)
    return _cache["cfg"]


def _naplo(fajta, szoveg):
    try:
        with open(ELNYELT_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} | {fajta} | {szoveg}\n")
    except Exception:
        pass


def atenged(fajta, szoveg):
    """The gate. fajta: 'beszed' (recognised sentence, with tags) or 'hang' (soundscape event text).
    Returns (passes: bool, reason: str). No mode -> (True, 'no dozing').
    If it does not pass, the swallowed text is logged."""
    try:
        if not bekapcsolva():
            return True, "no dozing"
        cfg = _cfg()
        s = szoveg or ""
        if fajta == "beszed":
            if re.search(cfg["nev_minta"], s, re.I):
                return True, "my name"
            if re.search(cfg["beszed_riaszto_minta"], s, re.I):
                return True, "alert word/tag"
        elif fajta == "hang":
            if re.search(cfg["hang_riaszto_minta"], s, re.I):
                return True, "alert sound"
        else:
            return True, "unknown kind -> pass"
        _naplo(fajta, s)
        return False, "dozing: swallowed"
    except Exception as e:
        return True, f"szendereg error -> pass ({e})"


if __name__ == "__main__":
    import sys
    print("dozing:", "ON" if bekapcsolva() else "OFF", "| config:", CFG_UT if os.path.exists(CFG_UT) else "defaults")
    for arg in sys.argv[1:]:
        print(repr(arg), "->", atenged("beszed", arg))
