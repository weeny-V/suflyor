from suflyor_engine.core.silence import SilenceWatchdog


def test_watchdog_fires_once_after_timeout():
    w = SilenceWatchdog()
    w.reset(0.0)
    w.feed(-80, 1.0)
    assert not w.check(9.9) and w.check(10.1) and not w.check(15.0)


def test_watchdog_fires_without_feed():  # loopback is silent, no frames at all
    w = SilenceWatchdog()
    w.reset(0.0)
    assert w.check(10.5)


def test_watchdog_rearms_after_sound():
    w = SilenceWatchdog()
    w.reset(0.0)
    assert w.check(11)
    w.feed(-20, 12)
    assert not w.check(21)
    assert w.check(22.5)
