"""Laptop test for the szendereg.py gate (opens no microphone, loads no key).
Run: cd picarx-mcp && python -m pytest tests/test_szendereg.py -q
(or without pytest: python -c "import tests.test_szendereg as T; T.run_all()")
The /tmp paths are redirected to a temporary folder."""
import os, sys, tempfile, importlib, pathlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import szendereg as SZ


def _setup(tmp_path, on=True):
    importlib.reload(SZ)
    SZ.KAPCSOLO = str(tmp_path / "listen_szendereg")
    SZ.ELNYELT_LOG = str(tmp_path / "swallowed.log")
    SZ.CFG_UT = str(tmp_path / "no_config.json")
    if on:
        open(SZ.KAPCSOLO, "w").close()


def test_off_passes_everything(tmp_path):
    _setup(tmp_path, on=False)
    assert SZ.atenged("beszed", "cough")[0] is True
    assert SZ.atenged("hang", "cricket 0.70")[0] is True


def test_name_passes(tmp_path):
    _setup(tmp_path)
    for s in ["Claude, come here", "klód, hallasz?", "[Owner] Klaud, what are you doing", "Kló"]:
        ok, why = SZ.atenged("beszed", s)
        assert ok, s
        assert why == "my name"


def test_background_swallowed_and_logged(tmp_path):
    _setup(tmp_path)
    assert SZ.atenged("beszed", "[cough]")[0] is False
    assert SZ.atenged("beszed", "What shall we cook tonight?")[0] is False
    with open(SZ.ELNYELT_LOG, encoding="utf-8") as f:
        lines = f.read().strip().splitlines()
    assert len(lines) == 2 and "cook" in lines[1]


def test_alert_word_passes(tmp_path):
    _setup(tmp_path)
    for s in ["[sírás]", "Help!", "[doorbell]", "someone is knocking", "Jaj!"]:
        assert SZ.atenged("beszed", s)[0], s


def test_sound_event(tmp_path):
    _setup(tmp_path)
    assert SZ.atenged("hang", "cricket 0.72")[0] is False
    assert SZ.atenged("hang", "cat 0.55")[0] is False
    assert SZ.atenged("hang", "Glass 0.61")[0] is True
    assert SZ.atenged("hang", "Smoke detector, smoke alarm 0.50")[0] is True
    assert SZ.atenged("hang", "Bark 0.80")[0] is True


def test_config_overrides_and_bad_regex_does_not_break(tmp_path):
    _setup(tmp_path)
    with open(SZ.CFG_UT, "w", encoding="utf-8") as f:
        f.write('{"nev_minta": "robby"}')
    assert SZ.atenged("beszed", "Robby, come")[0] is True
    assert SZ.atenged("beszed", "Claude, come")[0] is False
    with open(SZ.CFG_UT, "w", encoding="utf-8") as f:
        f.write('{"nev_minta": "(["}')
    os.utime(SZ.CFG_UT, None)
    assert SZ.atenged("beszed", "Claude, come")[0] is True   # bad regex -> defaults


def run_all():
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as d:
                fn(pathlib.Path(d)); n += 1; print("ok", name)
    print(n, "tests passed")


if __name__ == "__main__":
    run_all()
