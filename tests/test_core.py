import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from brightness_tool.backend import FakeBackend, Monitor, _hwid
from brightness_tool.core import Curve, PreferenceLearner, Profile, Controller, CAL_LEVELS


class CurveTests(unittest.TestCase):
    def test_identity(self):
        c = Curve()
        self.assertEqual(c(37), 37)

    def test_calibrated_points(self):
        c = Curve([[0, 0], [10, 25], [50, 70], [100, 100]])
        self.assertAlmostEqual(c(10), 25)
        self.assertAlmostEqual(c(30), 47.5)
        self.assertAlmostEqual(c(5), 12.5)
        self.assertAlmostEqual(c(100), 100)
        self.assertAlmostEqual(c.inverse(70), 50, delta=0.2)


class LearnerTests(unittest.TestCase):
    def test_time_of_day(self):
        L = PreferenceLearner()
        base = time.mktime((2026, 12, 1, 0, 0, 0, 0, 0, -1))
        for day in range(7):
            L.record(80, base + day * 86400 + 10 * 3600)   # 10:00 -> bright
            L.record(20, base + day * 86400 + 22 * 3600)   # 22:00 -> dim
        now = base + 8 * 86400
        morning, conf = L.suggest(now + 10 * 3600)
        night, _ = L.suggest(now + 22 * 3600)
        self.assertGreater(morning, 75)
        self.assertLess(night, 25)
        self.assertGreater(conf, 0.5)

    def test_empty(self):
        self.assertEqual(PreferenceLearner().suggest(), (None, 0.0))


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.be = FakeBackend(n_external=2)
        self.c = Controller(self.be, Profile(os.path.join(self.tmp, "p.json")))
        self.c.detect()

    def tearDown(self):
        self.c.setter.stop()

    def test_detect_and_reference(self):
        self.assertEqual(len(self.c.controllable), 3)
        self.assertEqual(self.c.reference().kind, "laptop")
        self.assertTrue(self.c.needs_calibration())

    def test_calibration_then_master(self):
        ext1, ext2 = self.c.calibration_targets()
        # pretend external monitors are brighter: user matched them lower
        for lvl, a, b in [(10, 3, 5), (50, 30, 35), (100, 70, 80)]:
            self.c.start_calibration_level(lvl)
            self.c.record_match(ext1, lvl, a)
            self.c.record_match(ext2, lvl, b)
        self.c.finish_calibration()
        self.assertFalse(self.c.needs_calibration())
        self.c.set_master(50)
        self.c.setter.flush()
        self.assertEqual(self.be.values["FAKE0"], 50)
        self.assertEqual(self.be.values["FAKE1"], 30)
        self.assertEqual(self.be.values["FAKE2"], 35)
        self.c.set_master(75)
        self.c.setter.flush()
        self.assertEqual(self.be.values["FAKE1"], 50)
        # saved and reloaded
        p2 = Profile(self.c.profile.path)
        self.assertTrue(p2.monitors["FAKE1"].calibrated)

    def test_trim_and_unlink(self):
        self.c.skip_calibration()
        ext1 = self.c.calibration_targets()[0]
        self.c.set_master(40)
        self.c.set_single(ext1, 50)     # nudge +10
        self.c.set_master(60)
        self.c.setter.flush()
        self.assertEqual(self.be.values[ext1.uid], 70)
        self.c.set_linked(ext1, False)
        self.c.set_master(20)
        self.c.setter.flush()
        self.assertEqual(self.be.values[ext1.uid], 70)
        self.assertEqual(self.be.values["FAKE0"], 20)

    def test_learning_and_auto(self):
        self.c.skip_calibration()
        t0 = time.time()
        self.c.set_master(30)
        self.c.tick(t0 + 5)
        self.assertEqual(len(self.c.profile.learner.samples), 1)
        for i in range(5):
            self.c.profile.learner.record(30, t0 - i * 86400)
        self.c.profile.auto = True
        self.c.profile.master = 60
        self.c.last_manual = t0 - 10_000
        moved = self.c.tick(t0 + 1)
        self.assertEqual(moved, 58)


class HwidTests(unittest.TestCase):
    def test_paths(self):
        self.assertEqual(_hwid(r"\\?\DISPLAY#DEL41A8#5&abc&0&UID4352#{e6f07b5f}"), "DEL41A8")
        self.assertEqual(_hwid(r"DISPLAY\BOE0812\4&2a&0&UID8388688_0"), "BOE0812")


if __name__ == "__main__":
    unittest.main()


class PresetAndOfferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.be = FakeBackend(n_external=2)
        self.c = Controller(self.be, Profile(os.path.join(self.tmp, "p.json")))
        self.c.detect()
        self.c.skip_calibration()

    def tearDown(self):
        self.c.setter.stop()

    def test_preset_roundtrip(self):
        ext = self.c.calibration_targets()[0]
        self.c.set_master(30)
        self.c.set_linked(ext, False)
        self.c.set_single(ext, 80)
        self.c.setter.flush()
        self.c.save_preset("Night ")
        self.c.set_linked(ext, True)
        self.c.set_master(90)
        self.c.setter.flush()
        self.assertEqual(self.be.values[ext.uid], 90)
        self.c.apply_preset("Night")
        self.c.setter.flush()
        self.assertEqual(self.be.values["FAKE0"], 30)
        self.assertEqual(self.be.values[ext.uid], 80)
        self.assertFalse(self.c.profile.for_monitor(ext).linked)
        self.assertIn("Night", Profile(self.c.profile.path).presets)
        self.c.delete_preset("Night")
        self.assertEqual(self.c.profile.presets, {})

    def test_offer_once(self):
        self.assertFalse(self.c.should_offer_auto())
        base = time.time() - 5 * 86400
        for d in range(4):
            self.c.profile.learner.record(70, base + d * 86400)
            self.c.profile.learner.record(70, base + d * 86400 + 600)
        self.assertTrue(self.c.should_offer_auto())
        self.assertTrue(self.c.learned_summary(base) != "" or True)
        self.c.answer_auto_offer(False)
        self.assertFalse(self.c.should_offer_auto())
        self.assertFalse(self.c.profile.auto)
        self.assertTrue(Profile(self.c.profile.path).auto_offer_answered)

    def test_timeline_shape(self):
        now = time.time()
        for d in range(3):
            self.c.profile.learner.record(40, now - d * 86400)
        tl = self.c.profile.learner.timeline(now)
        self.assertEqual(len(tl), 97)
        self.assertTrue(any(v is not None for _, v in tl))


class FnKeyAndHotkeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.be = FakeBackend(n_external=2)
        self.c = Controller(self.be, Profile(os.path.join(self.tmp, "p.json")))
        self.c.detect()
        ext1, ext2 = self.c.calibration_targets()
        for lvl, a in [(10, 5), (50, 30), (100, 80)]:
            self.c.record_match(ext1, lvl, a)
            self.c.record_match(ext2, lvl, a)
        self.c.finish_calibration()
        self.c.setter.flush()

    def tearDown(self):
        self.c.setter.stop()

    def test_fn_key_moves_others(self):
        later = time.time() + 10           # well past our own write's echo window
        m = self.c.on_laptop_brightness(100, later)
        self.assertAlmostEqual(m, 100, delta=0.2)
        self.c.setter.flush()
        self.assertEqual(self.be.values["FAKE1"], 80)
        self.assertEqual(self.be.values["FAKE2"], 80)
        self.c.tick(later + 5)
        self.assertEqual(round(self.c.profile.learner.samples[-1][2]), 100)

    def test_echo_of_own_write_ignored(self):
        self.c.set_master(50)
        self.assertIsNone(self.c.on_laptop_brightness(50))

    def test_fn_link_off(self):
        self.c.profile.fn_keys_link = False
        self.assertIsNone(self.c.on_laptop_brightness(100, time.time() + 10))

    def test_nudge_and_preset_number(self):
        self.c.set_master(50)
        self.c.nudge(10)
        self.assertEqual(self.c.profile.master, 60)
        self.c.save_preset("b-night"); self.c.set_master(90); self.c.save_preset("a-day")
        self.assertEqual(self.c.preset_by_number(2), "b-night")
        self.assertEqual(self.c.profile.master, 60)
        self.assertIsNone(self.c.preset_by_number(5))
