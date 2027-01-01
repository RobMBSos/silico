import cmath
import math
import os
import unittest
from itertools import pairwise
from unittest.mock import patch

from harness import mixer, noise, projects, studies

DEFAULT = {k: v for k, _, v, *_ in studies.PARAMS["mixer"]}


class MixerTest(unittest.TestCase):
    def test_ideal_commutator(self):
        # A square commutator with one closed switch per side. In each state
        # the output sees (Rs + Ron) in parallel with the baseband resistor.
        heat = 4 * noise.BOLTZMANN * noise.KELVIN
        r = 30
        divider = mixer.LOAD / (mixer.LOAD + mixer.RF + r)
        seen = (mixer.RF + r) * divider
        half = 2048
        sign = [1] * half + [-1] * half
        loss, white, corner = mixer.response(
            [x * mixer.RF * divider for x in sign],
            [seen] * len(sign),
            [r * divider] * len(sign),
            [heat / r] * half + [0] * half,
            [0] * len(sign),
        )
        self.assertAlmostEqual(10 ** (-loss / 20) / divider, 2 / math.pi, places=6)
        self.assertAlmostEqual(white / (2 * heat * seen), 1)
        self.assertEqual(corner, 0)

    def test_flicker_bound_adds_amplitudes_within_each_switch(self):
        loss, white, corner = mixer.response(
            [25, -25], [0, 0], [1, -2], [1e-20, 2e-20], [4e-18, 9e-18]
        )
        self.assertAlmostEqual(loss, 20 * math.log10(2))
        self.assertAlmostEqual(white * corner / (4 * ((2e-9 + 2 * 3e-9) / 2) ** 2), 1)

    def test_inputs_and_routing(self):
        for text in ("Active mixer", "Gilbert cell mixer", "5.875 GHz mixer"):
            self.assertFalse(projects.classify(text)[1])
        self.assertEqual(projects.classify("5.8 GHz passive NMOS mixer")[1], "mixer")
        with patch.object(studies, "spice") as run:
            for change in ({"cap": True}, {"extra": 0}, {"bias": 0.71}, {"width": "24"},
                           {"swing": math.nan}, {"cap": 0.49}, {"width": 65}):
                with self.assertRaises(ValueError):
                    studies.simulate("mixer", {**DEFAULT, **change})
            run.assert_not_called()
        with self.assertRaises(ValueError):
            mixer.impulses(["0 0", "1e-12 0.001"], [1e-12])

    @unittest.skipUnless(os.environ.get("TEST_EDA") == "1", "needs the simulator image")
    def test_ihp_and_independent_tone(self):
        result = studies.simulate("mixer", DEFAULT)
        values = mixer.metrics(result["readings"])
        self.assertTrue(0 < values["corner_khz"] < 100)
        self.assertTrue(0 < values["loss_db"] < 8)
        self.assertTrue(0.1 < values["drive"] < 5)
        self.assertTrue(1 < values["output"] < 1000)
        self.assertAlmostEqual(result["rows"][9][1], values["output"])
        self.assertGreater(result["rows"][0][1], result["rows"][-1][1])

        # Mix a 1 mV peak differential tone directly and read a full beat.
        # 10 MHz is well inside the passband and avoids a one-second transient.
        deck = mixer.circuit(**DEFAULT).replace("R1 cm", "R1 s").replace("R2 cm", "R2 r")
        deck += "V1 s cm SIN(0 0.5m 5.81g)\nV2 r cm SIN(0 -0.5m 5.81g)\n"
        deck += noise.control("tran 1p 110n 9.99n 1p", "wrdata tone v(p,n)")
        (lines,) = studies.spice(deck, ["tone"])
        rows = [tuple(map(float, line.split())) for line in lines]
        beat = sum(
            (u - t) * v * cmath.exp(1j * math.tau * 1e7 * t)
            for (t, v), (u, _) in pairwise(rows) if t >= 10e-9
        )
        loss = -20 * math.log10(2 * abs(beat) / 100e-9 / 1e-3)
        self.assertAlmostEqual(loss, values["loss_db"], delta=0.1)

    @unittest.skipUnless(os.environ.get("TEST_EDA") == "1", "needs the simulator image")
    def test_white_noise_near_thermal_value_at_slowest_setting(self):
        values = dict(width=12, swing=0.6, bias=0.6, cap=2)
        readings = studies.simulate("mixer", values)["readings"]
        # Independent check on scale: a small DC current gives the mean output
        # resistance. LO pumping and the biased channels can shift it from 4kTR.
        deck = mixer.circuit(**values) + "Ibb n p 1u\n"
        deck += noise.control("tran 0.5p 15n 9.99n 0.5p", "wrdata dc v(p,n)")
        (lines,) = studies.spice(deck, ["dc"])
        rows = [tuple(map(float, line.split())) for line in lines]
        area = sum((u - t) * (v + w) / 2 for (t, v), (u, w) in pairwise(rows) if t >= 10e-9)
        resistance = area / 5e-9 / 1e-6
        thermal = math.sqrt(4 * noise.BOLTZMANN * noise.KELVIN * resistance) * 1e9
        self.assertAlmostEqual(readings["White output noise (nV/√Hz)"] / thermal, 1, delta=0.05)
