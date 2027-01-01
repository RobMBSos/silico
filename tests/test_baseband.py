"""The baseband amplifier and the converter: what their studies read from the simulator's files."""

import math
import unittest
from unittest.mock import patch

from harness import adc, assistant, baseband, noise, projects, radar, studies


def lines(rows):
    return [" ".join(f"{v:.12e}" for v in row) for row in rows]


def decades(low, high, value):
    count = round(20 * math.log10(high / low))
    return [(f, value(f)) for f in (low * 10 ** (i / 20) for i in range(count + 1))]


class AmplifierTest(unittest.TestCase):
    def files(self, flicker=1e-6, white=3e-9, gain=5.0):
        level = lambda f: gain / math.sqrt(1 + (f / 5e7) ** 2)  # noqa: E731
        noisy = lambda f: math.sqrt(flicker**2 / f + white**2)  # noqa: E731
        # The output follows the input up to 20 mV to either side, then flattens.
        bent = lambda v: gain * max(-0.02, min(0.02, v))  # noqa: E731
        sweep = [(v, bent(v), -0.45e-3) for v in (i * 0.002 - 0.2 for i in range(201))]
        return [lines(decades(0.1, 1e10, level)), lines(decades(0.1, 1e6, noisy)), lines(sweep)]

    def test_it_reads_gain_noise_range_and_power(self):
        with patch.object(studies, "spice", return_value=self.files()) as run:
            readings, rows, deck = baseband.measure(400, 1, 400, 2)
        source = 4 * noise.BOLTZMANN * noise.KELVIN * 240
        self.assertAlmostEqual(readings[baseband.GAIN], 20 * math.log10(5), 3)
        self.assertAlmostEqual(readings[baseband.SLOW], 10 * math.log10((1e-12 + 9e-18) / source), 3)
        self.assertAlmostEqual(readings[baseband.NF], 10 * math.log10((1e-17 + 9e-18) / source), 3)
        self.assertAlmostEqual(readings[baseband.NOISE], 1000, 0)
        self.assertAlmostEqual(readings[baseband.POWER], 0.54, 6)
        self.assertAlmostEqual(readings[baseband.RANGE], 21, 6)
        self.assertAlmostEqual(readings[baseband.BAND], 50, -1)
        # The curve of the page covers the band of the chest, where the noise falls as the frequency rises.
        self.assertEqual((rows[0][0], rows[-1][0], len(rows)), (0.1, 10.0, 100))
        self.assertGreater(rows[0][1], 3 * rows[-1][1])
        self.assertIn("X1 p a t t sg13_lv_pmos w=400u l=1u ng=40", deck)
        self.assertIn("R3 p 0 2k", deck)
        self.assertEqual(run.call_args.args[1], ["gain", "spectrum", "sweep"])

    def test_its_limits_and_its_rank(self):
        with patch.object(studies, "spice", return_value=self.files()):
            result = studies.simulate("baseband", {"width": 400, "length": 1, "tail": 400, "load": 2})
        self.assertEqual(result["bench"], "baseband")
        self.assertEqual([("max" in r, "min" in r) for r in result["limits"]], [(True, False), (True, False), (False, True)])
        values = baseband.metrics(result["readings"])
        self.assertTrue(baseband.NEEDS <= values.keys())
        self.assertEqual(baseband.rank(values)[0], 0)
        # Too little gain is a miss, and of two versions that pass the quieter one at 1 Hz comes first.
        self.assertGreater(baseband.rank(values | {"bb_gain_db": 6})[0], 0)
        self.assertLess(baseband.rank(values | {"bb_nf1_db": 50}), baseband.rank(values))
        with patch.object(studies, "spice", return_value=[["1 2"], ["1 2"], ["1 2 3"]]), self.assertRaises(ValueError):
            baseband.measure(400, 1, 400, 2)


class ConverterTest(unittest.TestCase):
    def files(self, bend=0.0, before=0.5e-9, after=20e-9, late=None):
        """Waves of a converter whose answers bend by a part of the input squared, and flat noise."""
        waves = [(0.0, adc.REST, 0.0, -90e-6)]
        for k, level in enumerate(adc.inputs()):
            x = (level - adc.REST) / adc.FULL
            read = adc.FULL * (x + bend * x * x) + 0.004
            cross = k * adc.CYCLE + adc.TURN + read / adc.FULL * adc.CHARGE
            if late is not None and k == late:
                cross = (k + 1) * adc.CYCLE  # the comparator never answers in time
            waves += [(k * adc.CYCLE + adc.TURN - 1e-6, 0.5, 0.0, -90e-6), (cross - 1e-6, 0.55, 0.0, -90e-6)]
            waves += [(cross + 1e-6, 0.65, 1.2, -90e-6), ((k + 1) * adc.CYCLE - 1e-5, 0.9, 1.2, -90e-6)]
        sweep = [(v, 0.6 - 20 * (v - 0.6)) for v in (0.55 + i * 0.0001 for i in range(1001))]
        flat = lambda value: lines(decades(0.01, 1e9, lambda f: value))  # noqa: E731
        return [lines(waves), lines(sweep), flat(after), flat(before)]

    def bits(self, bits=14, **more):
        with patch.object(studies, "spice", return_value=self.files(**more)):
            return adc.measure(400, 1, 10, bits)[0]

    def test_a_straight_converter_is_left_with_its_noise_and_its_step(self):
        with patch.object(studies, "spice", return_value=self.files()) as run:
            readings, rows, decks = adc.measure(400, 1, 10, 14)
        self.assertEqual(run.call_args.kwargs, {"limit": 90})
        self.assertLess(readings[adc.LINE], 0.01)
        self.assertEqual(len(rows), adc.LEVELS)
        self.assertAlmostEqual(readings[adc.STEP], adc.FULL / 2**14 * 1e6, 6)
        self.assertAlmostEqual(readings[adc.CLOCK], 16.384, 6)
        self.assertAlmostEqual(readings[adc.POWER], 0.108, 3)
        # The same sum by hand: the comparator amplifies 20 times, so 20 nV after it is 1 nV before it.
        k, low = adc.FULL / adc.SWING, 1 / adc.RECORD
        amplifier = (0.5e-9) ** 2 * (adc.SPLIT - low)
        comparator = (1e-9) ** 2 * (adc.SPLIT - low) - amplifier
        slow = (2 + k) ** 2 * amplifier + k**2 * comparator
        resistors = 2 * 4 * noise.BOLTZMANN * noise.KELVIN * adc.RESISTOR / (2 * adc.CHARGE)
        once = k**2 * (1e-9) ** 2 * (1e9 - adc.SPLIT) + resistors
        total = slow + once / adc.AVERAGE + (adc.FULL / 2**14) ** 2 / 12
        self.assertAlmostEqual(readings[adc.SLOW], math.sqrt(slow) * 1e6, 3)
        self.assertAlmostEqual(readings[adc.ONCE], math.sqrt(once) * 1e6, 1)
        self.assertAlmostEqual(readings[adc.BITS], math.log2(adc.FULL / math.sqrt(12 * total)), 2)
        self.assertEqual(len(decks), 2)
        self.assertIn("X1 c1 sum tail 0 sg13_lv_nmos w=400u l=1u ng=80", decks[0])
        self.assertIn("Cl cout 0 10p", decks[1])

    def test_what_costs_bits(self):
        base = self.bits()[adc.BITS]
        # A bent answer, more slow noise and a coarser counter each cost bits. A finer counter gives some back.
        self.assertGreater(self.bits(bend=0.002)[adc.LINE], 40)
        self.assertLess(self.bits(bend=0.002)[adc.BITS], base - 1)
        self.assertLess(self.bits(before=2e-6, after=40e-6)[adc.BITS], base - 1)
        self.assertLess(self.bits(after=200e-9)[adc.BITS], base - 1)
        self.assertLess(self.bits(bits=10)[adc.BITS], 10)
        self.assertGreater(self.bits(bits=16)[adc.BITS], base)
        with self.assertRaises(ValueError):
            self.bits(late=3)

    def test_the_study_takes_whole_bits_and_is_judged(self):
        with patch.object(studies, "spice", return_value=self.files()):
            result = studies.simulate("adc", {"pair": 400, "length": 1, "load": 10, "bits": 14})
            with self.assertRaises(ValueError):
                studies.simulate("adc", {"pair": 400, "length": 1, "load": 10, "bits": 13.5})
        self.assertEqual((result["bench"], result["limits"][0]["min"]), ("adc", 12.0))
        values = adc.metrics(result["readings"])
        self.assertEqual(adc.rank(values)[0], 0)
        self.assertGreater(adc.rank({"bits": 11.0})[0], 0)
        self.assertLess(adc.rank({"bits": 13.0}), adc.rank({"bits": 12.5}))

    def test_it_counts_the_samples_that_the_radar_reads(self):
        self.assertEqual(adc.RATE, radar.RATE)
        self.assertAlmostEqual(adc.RECORD, radar.POINTS / radar.RATE, 0)
        self.assertEqual(adc.AVERAGE, 8)


class WiringTest(unittest.TestCase):
    def test_every_judged_study_says_how_it_is_judged(self):
        for bench in studies.JUDGED:
            with self.subTest(bench=bench):
                module = studies.judge(bench)
                self.assertTrue(module.NEEDS <= {key for key, *_ in module.LIMITS})
                self.assertTrue(set(module.WATCH) <= module.NEEDS)
                self.assertIn(bench, studies.PARAMS)
                self.assertIn(bench, assistant.MODELS)
        self.assertIsNone(studies.judge("vco"))

    def test_the_blocks_of_a_radar_find_their_tests(self):
        specs = {key: start for key, _, _, start, *_ in radar.SPECS}
        allowed = {"lna", "pa"} | set(studies.PARAMS)
        for lang in ("en", "es"):
            for block in ("baseband", "adc", "mixer"):
                with self.subTest(block=block, lang=lang):
                    found = projects.route(radar.brief(block, specs, lang), allowed)
                    self.assertEqual(found["candidates"], [block])
        # Other converters have no test here, and the amplifiers work at any carrier.
        self.assertNotIn("adc", projects.route("A 10-bit SAR ADC", allowed)["candidates"])
        self.assertEqual([radar.bench_for(b, 24.1) for b in ("baseband", "adc", "mixer")], ["baseband", "adc", ""])

    def test_slow_noise_of_the_amplifiers_reaches_the_plan(self):
        specs = {key: start for key, _, _, start, *_ in radar.SPECS}
        limits = radar.limits()
        self.assertEqual((limits["baseband.bb_nf1_db"], limits["baseband.bb_gain_db"], limits["adc.bits"]), (70.0, 12.0, 12.0))
        at_limits = radar.budget(specs, limits)["flicker"]
        quiet = radar.budget(specs, limits | {"baseband.bb_nf1_db": 50.0})["flicker"]
        # 20 dB less noise at 1 Hz is nearly 100 times less: what is left is the slow noise of the mixers.
        self.assertAlmostEqual(at_limits / quiet, (1e5 + 1e7 - 1) / (1e5 + 1e5 - 1), 6)
        self.assertEqual(radar.budget(specs, limits | {"baseband.bb_nf1_db": 50.0})["white"], radar.budget(specs, limits)["white"])


if __name__ == "__main__":
    unittest.main()
