"""A filament without settings gets those of its shared Orca: Profile."""

import json
from unittest import mock

from spoolman_for_orcaslicer.catalog import Catalog
from spoolman_for_orcaslicer.spoolman import SpoolmanError
from spoolman_for_orcaslicer.sync import Syncer

from .helpers import Base, FakeSpoolman, filament, spool, system

SHARED = {"orca_profile": json.dumps("PolyLite PETG")}


class FillNew(Base):
    def setUp(self):
        super().setUp()
        black = filament(1, "Polymaker", "PolyLite Black", "PETG")
        white = filament(2, "Polymaker", "PolyLite White", "PETG")
        black["extra"] = {**SHARED, "orca_nozzle_temperature": "235", "orca_other": "1"}
        white["extra"] = dict(SHARED)
        self.spoolman = FakeSpoolman([])
        self.spoolman.data = [{**spool(1, 1), "filament": black}, {**spool(2, 2), "filament": white}]

    def sync(self):
        entry, config = system("Generic PETG @System", "Generic", "PETG")
        catalog = Catalog([entry], lambda _name: dict(config))
        return Syncer(self.spoolman, catalog, self.profiles, self.state, per_spool=True).sync()

    def white(self):
        return self.spoolman.data[1]["filament"]["extra"]

    def test_blank_filament_is_filled_and_so_is_its_preset(self):
        report = self.sync()
        self.assertEqual(self.white()["orca_nozzle_temperature"], "235")
        self.assertNotIn("orca_other", self.white())
        self.assertTrue(any("copied from" in line for line in report.pushed))
        preset = next(p for p in self.files.glob("*.json") if "White" in p.name)
        self.assertIn("235", json.dumps(json.loads(preset.read_text(encoding="utf-8"))["nozzle_temperature"]))

    def test_unticked_checkboxes_still_count_as_blank(self):
        self.white()["orca_filament_wipe"] = "false"
        self.sync()
        self.assertEqual(self.white()["orca_nozzle_temperature"], "235")

    def test_own_settings_are_left_alone(self):
        self.white()["orca_filament_flow_ratio"] = "0.9"
        self.sync()
        self.assertNotIn("orca_nozzle_temperature", self.white())

    def test_no_profile_no_copy(self):
        self.white().clear()
        self.sync()
        self.assertEqual(self.white(), {})

    def test_the_donor_may_have_no_active_spool(self):
        black = self.spoolman.data[0]
        black["archived"] = True
        self.spoolman.filaments = lambda: [black["filament"]]
        self.sync()
        self.assertEqual(self.white()["orca_nozzle_temperature"], "235")

    def test_a_refused_copy_is_reported_and_the_sync_goes_on(self):
        with mock.patch.object(self.spoolman, "set_filament_extra", side_effect=SpoolmanError("refused")):
            report = self.sync()
        self.assertIn("refused", report.errors)
        self.assertEqual(len(report.created), 2)

    def test_an_odd_answer_for_the_filament_list(self):
        with mock.patch.object(self.spoolman, "request", return_value={}):
            self.assertRaises(SpoolmanError, self.spoolman.filaments)
