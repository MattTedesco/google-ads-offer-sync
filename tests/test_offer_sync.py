import contextlib
import copy
import io
import json
import runpy
import socket
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import offer_sync as sync


class OfferSyncTests(unittest.TestCase):
    def setUp(self):
        self.offers = sync.load_json(sync.EXAMPLES / "offers.json")
        self.dealer = sync.load_json(sync.EXAMPLES / "dealer.json")
        self.templates = sync.load_json(sync.EXAMPLES / "templates.json")
        self.as_of = date(2027, 1, 1)

    def plan(self, offers=None, templates=None):
        return sync.build_plan(
            self.offers if offers is None else offers,
            self.dealer,
            self.templates if templates is None else templates,
            self.as_of,
        )

    def test_full_sample_has_four_ads_for_three_models_and_newest_page(self):
        plan = self.plan()
        self.assertEqual(len(plan["ads"]), 4)
        self.assertEqual(len(plan["landing_pages"]["models"]), 3)
        summit = [ad for ad in plan["ads"] if ad["model"] == "Summit"]
        self.assertEqual([ad["year"] for ad in summit], ["2027", "2026"])
        self.assertEqual([ad["replacement_candidate"] for ad in summit], [True, False])
        self.assertEqual(plan["landing_pages"]["models"]["summit"]["year"], "2027")
        self.assertEqual(plan["warnings"], [])
        self.assertIn("Starting At $32,450", summit[0]["headlines"])
        for ad in plan["ads"]:
            self.assertTrue(3 <= len(ad["headlines"]) <= 15)
            self.assertTrue(2 <= len(ad["descriptions"]) <= 4)
            self.assertTrue(all(len(text) <= 30 for text in ad["headlines"]))
            self.assertTrue(all(len(text) <= 90 for text in ad["descriptions"]))

    def test_zero_apr_is_retained_for_older_year(self):
        self.assertEqual(sync.format_apr(0), "0%")
        self.assertEqual(sync.format_apr(0.029), "2.9%")
        self.assertEqual(sync.format_apr(0.1), "10%")
        self.assertEqual(sync.format_apr(1), "100%")
        self.assertTrue(sync.row_has_offer({"APR": 0}))
        older = next(ad for ad in self.plan()["ads"] if ad["year"] == "2026")
        self.assertIn("0% APR For 48 Months", older["headlines"])

    def test_missing_overlong_duplicate_assets_are_excluded_and_backfilled(self):
        variables = {"Model": "Summit", "APR": ""}
        actual = sync.generate_ad_copy([
            "{APR} APR", "Explore {Model}", "X" * 31, "Explore {Model}", "View Inventory"
        ], variables, 15, 30)
        self.assertEqual(actual, ["Explore Summit", "View Inventory"])
        self.assertNotIn("Savings", " ".join(self.plan()["ads"][0]["headlines"]))

    def test_expired_terms_and_disclaimers_are_removed_from_ads_and_page(self):
        offers = copy.deepcopy(self.offers)
        offers[0]["Lease_Offer_End_Date"] = "2026-12-31"
        plan = self.plan(offers=offers)
        summit = next(ad for ad in plan["ads"] if ad["model"] == "Summit")
        self.assertFalse(any("Lease" in text or "$329" in text for text in summit["headlines"] + summit["descriptions"]))
        page = plan["landing_pages"]["models"]["summit"]
        self.assertIsNone(page["lease"])
        self.assertNotIn("Lease_Disclaimer_Full", page["disclaimers"])
        self.assertIn("2027 Summit: expired Lease_Payment excluded", plan["warnings"])

    def test_expired_older_year_is_omitted_but_current_year_can_have_generic_copy(self):
        offers = copy.deepcopy(self.offers)
        offers[1]["APR_Offer_End_Date"] = "2026-12-31"
        plan = self.plan(offers=offers)
        self.assertEqual(len(plan["ads"]), 3)
        self.assertTrue(all(ad["year"] == "2027" for ad in plan["ads"]))

    def test_too_few_valid_assets_cannot_produce_replacement_candidate(self):
        templates = copy.deepcopy(self.templates)
        templates["fixed_descriptions"] = []
        templates["dynamic_descriptions"] = ["{Absent}"]
        plan = self.plan(templates=templates)
        self.assertEqual(plan["ads"], [])
        self.assertEqual(len(plan["warnings"]), 4)

    def test_bad_data_fails_before_plan_is_returned(self):
        for field, value in (("APR", 2.9), ("Lease_Payment", -1), ("Lease_Payment", 329.999), ("Lease_Term", 36.5), ("Lease_Offer_End_Date", "tomorrow")):
            with self.subTest(field=field):
                offers = copy.deepcopy(self.offers)
                offers[0][field] = value
                with self.assertRaises(ValueError):
                    self.plan(offers=offers)
        with self.assertRaises(ValueError):
            self.plan(offers=self.offers + [self.offers[0]])

    def test_cpo_rows_are_not_ads_or_page_offers(self):
        offers = self.offers + [{"Model": "Used", "Year": None, "Trim": "CPO"}]
        plan = self.plan(offers=offers)
        self.assertEqual(len(plan["ads"]), 4)
        self.assertNotIn("used", plan["landing_pages"]["models"])

    def test_lease_requires_numeric_total_due_and_preserves_zero(self):
        for value in (None, "", "   ", -1, "not-a-number"):
            with self.subTest(value=value):
                offers = copy.deepcopy(self.offers)
                offers[0]["Lease_Down"] = value
                with self.assertRaises(ValueError):
                    self.plan(offers=offers)
        offers = copy.deepcopy(self.offers)
        offers[0]["Lease_Down"] = 0
        plan = self.plan(offers=offers)
        self.assertEqual(plan["landing_pages"]["models"]["summit"]["lease"]["down_payment"], "$0")

    def test_import_and_default_run_do_not_mutate_files_or_use_network(self):
        with patch.object(socket, "socket", side_effect=AssertionError("network forbidden")), \
             patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden")), \
             patch.object(Path, "mkdir", side_effect=AssertionError("mkdir forbidden")), \
             patch.object(Path, "write_text", side_effect=AssertionError("write forbidden")):
            runpy.run_path(str(Path(sync.__file__)), run_name="safe_import")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(sync.main(["--as-of", "2027-01-01"]), 0)
            self.assertEqual(json.loads(output.getvalue())["mode"], "offline-review")

    def test_explicit_preview_writes_only_local_outputs_without_network(self):
        with tempfile.TemporaryDirectory() as temp_dir, \
             patch.object(socket, "socket", side_effect=AssertionError("network forbidden")), \
             patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden")), \
             contextlib.redirect_stdout(io.StringIO()):
            output_dir = Path(temp_dir) / "preview"
            result = sync.main(["--dry-run", "--as-of", "2027-01-01", "--output-dir", str(output_dir)])
            self.assertEqual(result, 0)
            self.assertEqual(sorted(path.name for path in output_dir.iterdir()), ["ad_plan.json", "landing_pages.json"])
            self.assertEqual(len(sync.load_json(output_dir / "ad_plan.json")["ads"]), 4)

    def test_invalid_inputs_return_failure_without_creating_output(self):
        with tempfile.TemporaryDirectory() as temp_dir, contextlib.redirect_stderr(io.StringIO()):
            output = Path(temp_dir) / "preview"
            self.assertEqual(sync.main(["--as-of", "bad-date", "--output-dir", str(output)]), 1)
            self.assertFalse(output.exists())

    def test_plan_is_deterministic(self):
        self.assertEqual(self.plan(), self.plan())


if __name__ == "__main__":
    unittest.main()
