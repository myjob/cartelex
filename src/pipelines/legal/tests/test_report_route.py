"""Unit tests for :mod:`pipelines.legal.report_route` (pure, no DB)."""

import unittest

from pipelines.legal.report_route import combine_routes

_NOTIFICATION = [{"notifying_party": "A", "date": "1981"}]
_COMPLAINT = [{"complainant": "B", "date": "NA"}]
_INSPECTION = [{"basis": "unannounced inspections at the premises", "date": "1998"}]
_OWN_INITIATIVE = [{"basis": "decision to start own-initiative proceedings", "date": "1991"}]


def _leniency(triggered: object) -> list[dict]:
    """Build one leniency row."""
    return [{"applicant": "C", "date": "1999", "triggered_case": triggered}]


class TestCombineRoutes(unittest.TestCase):
    def test_single_routes(self):
        self.assertEqual(combine_routes(notification=_NOTIFICATION), "Notification")
        self.assertEqual(combine_routes(complaint=_COMPLAINT), "Complaint")
        self.assertEqual(combine_routes(commission=_INSPECTION), "Commission")
        self.assertEqual(combine_routes(leniency=_leniency("yes")), "Leniency")

    def test_nothing_found_is_na_not_commission(self):
        self.assertEqual(combine_routes(), "NA")

    def test_rows_without_any_value_do_not_count(self):
        blank = [{"complainant": "NA", "date": "NA"}, {"complainant": "", "date": None}]
        self.assertEqual(combine_routes(complaint=blank), "NA")

    def test_mixed_routes_keep_the_sheet_order(self):
        self.assertEqual(combine_routes(complaint=_COMPLAINT, notification=_NOTIFICATION), "Notification;Complaint")

    def test_inspection_after_another_route_is_not_own_initiative(self):
        for other in ({"complaint": _COMPLAINT}, {"notification": _NOTIFICATION}, {"leniency": _leniency("yes")}):
            with self.subTest(other=other):
                self.assertNotIn("Commission", combine_routes(commission=_INSPECTION, **other))

    def test_explicit_own_initiative_stays_beside_another_route(self):
        ex_officio = [{"basis": "opened the case ex officio", "date": "NA"}]
        own_motion = [{"basis": "initiated of its own motion proceedings", "date": "2010"}]
        for basis in (_OWN_INITIATIVE, ex_officio, own_motion):
            self.assertEqual(combine_routes(complaint=_COMPLAINT, commission=basis), "Complaint;Commission")

    def test_leniency_counts_only_if_it_triggered_the_case(self):
        for value in ("no", "NA", "", None):
            with self.subTest(value=value):
                self.assertEqual(combine_routes(leniency=_leniency(value)), "NA")
        for value in ("Yes", " yes ", True):
            with self.subTest(value=value):
                self.assertEqual(combine_routes(leniency=_leniency(value)), "Leniency")

    def test_later_cooperation_leaves_the_inspection_as_origin(self):
        self.assertEqual(combine_routes(commission=_INSPECTION, leniency=_leniency("no")), "Commission")


if __name__ == "__main__":
    unittest.main()
