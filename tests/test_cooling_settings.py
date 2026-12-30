"""Cooling, shrinkage, adaptive pressure advance and temperature limits through a whole sync."""

import json
import unittest
from unittest import mock

from spoolman_for_orcaslicer.catalog import Catalog
from spoolman_for_orcaslicer.config import CHOICES, SYNCED
from spoolman_for_orcaslicer.sync import Syncer
from spoolman_for_orcaslicer.values import canonical, decode_extra, encode_extra, same_setting

from .helpers import Base, FakeSpoolman, filament, spool, system

MODEL = "0.070,3.54,1000\n0.055,7.78,2000"
# setting -> (the system profile's value, the value a user saves in OrcaSlicer, that value in Spoolman)
SETTINGS = {
    "close_fan_the_first_x_layers": ("1", "3", "3"),
    "full_fan_speed_layer": ("0", "5", "5"),
    "fan_cooling_layer_time": ("60", "45.5", "45.5"),
    "slow_down_layer_time": ("6", "12", "12.0"),
    "reduce_fan_stop_start_freq": ("0", "1", "true"),
    "slow_down_for_layer_cooling": ("1", "0", "false"),
    "slow_down_min_speed": ("10", "15", "15.0"),
    "enable_overhang_bridge_fan": ("0", "1", "true"),
    "overhang_fan_threshold": ("50%", "25%", '"25%"'),
    "overhang_fan_speed": ("100", "80", "80"),
    "internal_bridge_fan_speed": ("70", "-1", "-1"),
    "filament_shrink": ("100%", "99.6%", "99.6"),
    "filament_shrinkage_compensation_z": ("100%", "99.8%", "99.8"),
    "adaptive_pressure_advance": ("0", "1", "true"),
    "adaptive_pressure_advance_model": ("0,0,0\n0,0,0", MODEL, json.dumps(MODEL)),
    "adaptive_pressure_advance_overhangs": ("1", "0", "false"),
    "adaptive_pressure_advance_bridges": ("0", "0.03", "0.03"),
    "temperature_vitrification": ("60", "55", "55"),
    "nozzle_temperature_range_low": ("190", "200", "200"),
    "nozzle_temperature_range_high": ("240", "230", "230"),
}


class CoolingBase(Base):
    """Two spools of filament 1 and one of filament 2, a preset for each spool."""

    def setUp(self):
        super().setUp()
        self.system = {k: json.dumps(v[0]) if "\n" in v[0] else v[0] for k, v in SETTINGS.items()}
        self.spoolman = FakeSpoolman([])
        first, second = filament(1, "SUNLU", "White", "PLA"), filament(2, "SUNLU", "Black", "PLA")
        self.spoolman.data = [
            {**spool(1, 1, remaining=400.0), "filament": first},
            {**spool(2, 1, remaining=900.0), "filament": json.loads(json.dumps(first))},
            {**spool(3, 2, remaining=700.0), "filament": second},
        ]

    def syncer(self):
        entry, config = system("Generic PLA @System", "Generic", "PLA", **self.system)
        catalog = Catalog([entry], lambda _name: dict(config))
        return Syncer(self.spoolman, catalog, self.profiles, self.state, per_spool=True)

    def name(self, spool_id):
        return json.loads(self.state.read_text(encoding="utf-8"))[f"spool:{spool_id}"]["name"]

    def preset(self, spool_id):
        return self.profile(self.name(spool_id))

    def values(self, setting):
        return [canonical(self.preset(sid)[setting]) for sid in (1, 2, 3)]

    def orca_saves(self, spool_id, **values):
        preset = {**self.preset(spool_id), **values}
        (self.files / f"{self.name(spool_id)}.json").write_text(json.dumps(preset), encoding="utf-8")

    def extra(self, spool_id=1):
        return self.spoolman.data[spool_id - 1]["filament"]["extra"]


class CoolingSettings(CoolingBase):
    def test_every_setting_reaches_the_other_spools_of_the_filament(self):
        self.syncer().sync()
        self.orca_saves(1, **{k: [saved] for k, (_, saved, _) in SETTINGS.items()})
        report = self.syncer().push_saved(self.name(1))
        self.assertEqual(report.errors, [])
        self.assertEqual(self.extra(), {f"orca_{k}": stored for k, (_, _, stored) in SETTINGS.items()})
        self.syncer().sync()
        for setting, (default, saved, _) in SETTINGS.items():
            with self.subTest(setting=setting):
                self.assertEqual(self.values(setting), [canonical(saved), canonical(saved), canonical(default)])
        self.assertFalse(self.syncer().sync().changed)

    def test_an_empty_field_keeps_the_profiles_value(self):
        self.syncer().sync()
        for setting, (default, _, _) in SETTINGS.items():
            with self.subTest(setting=setting):
                self.assertEqual(self.values(setting), [canonical(default)] * 3)
        self.assertEqual(self.spoolman.patches, [])

    def test_one_value_for_every_extruder_variant(self):
        # OrcaSlicer saves a profile's "1,1" as a list: with the same values it is no edit.
        self.system["enable_overhang_bridge_fan"] = "1,1"
        self.syncer().sync()
        self.orca_saves(1, enable_overhang_bridge_fan=["1", "1"])
        self.assertEqual(self.syncer().sync().kept, [])
        self.assertEqual(self.spoolman.patches, [])
        # One new value for all of them goes to Spoolman and to the filament's other spool.
        self.orca_saves(1, enable_overhang_bridge_fan=["0", "0"])
        self.assertEqual(self.syncer().sync().kept, [])
        self.assertEqual(self.extra(), {"orca_enable_overhang_bridge_fan": "false"})
        self.assertTrue(same_setting(self.preset(2)["enable_overhang_bridge_fan"], ["0"]))

    def test_shrinkage_typed_with_a_percent_sign(self):
        for data in self.spoolman.data:
            data["filament"]["extra"]["orca_filament_shrink"] = '"99.6%"'  # in a text field of another tool
        self.syncer().sync()
        self.assertEqual(self.preset(1)["filament_shrink"], ["99.6%"])


class UpgradeAddsSettings(CoolingBase):
    """Presets edited while the plugin didn't sync these settings yet."""

    def before_the_upgrade(self, **edits):
        """Sync with the older list of settings, then save slow_down_layer_time in the given spools' presets."""
        with mock.patch.dict(SYNCED):
            for setting in SETTINGS:
                del SYNCED[setting]
            self.syncer().sync()
            for sid, value in edits.items():
                self.orca_saves(int(sid[1:]), slow_down_layer_time=[value])
            self.assertFalse(self.syncer().sync().changed)
            self.assertEqual(self.spoolman.patches, [])

    def test_an_edit_made_before_stays_in_its_preset_and_is_named(self):
        self.before_the_upgrade(s1="12")
        report = self.syncer().sync()
        self.assertEqual((self.extra(), report.pushed), ({}, []))
        self.assertIn("Layer time", " ".join(report.unsure))
        self.assertEqual(self.values("slow_down_layer_time"), [12, 6, 6])

    def test_presets_nobody_edited_push_nothing(self):
        self.before_the_upgrade()
        report = self.syncer().sync()
        self.assertEqual((report.changed, report.pushed, self.spoolman.patches), (False, [], []))


class CoolingValues(unittest.TestCase):
    def test_overhang_threshold_is_stored_as_written(self):
        definition = {"field_type": "choice", "choices": CHOICES["overhang_fan_threshold"]}
        self.assertEqual(canonical(["50%"]), "50%")
        self.assertEqual(encode_extra(definition, ["50%"]), '"50%"')

    def test_adaptive_pa_model_keeps_its_lines(self):
        stored = encode_extra({"field_type": "text"}, [MODEL])
        self.assertEqual(canonical(decode_extra(stored)), MODEL)
