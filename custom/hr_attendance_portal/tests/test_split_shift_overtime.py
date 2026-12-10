# -*- coding: utf-8 -*-

from datetime import datetime, timedelta

import pytz

from odoo.tests.common import TransactionCase, new_test_user, tagged

from .common import AttendancePortalMixin

PORTAL_TZ = pytz.timezone("Asia/Ho_Chi_Minh")


@tagged("post_install", "-at_install")
class TestSplitShiftOvertime(AttendancePortalMixin, TransactionCase):
    """Daily overtime for two shifts that are not one continuous punch."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.attendance_standard_hours = 12.0
        cls.company.attendance_overtime_cap_hours = 4.0
        cls.captain = new_test_user(
            cls.env,
            login="split_shift_captain",
            groups="hr_attendance_portal.group_hr_attendance_site_captain",
        )
        cls.captain.hr_authorized_department_ids = cls.department
        cls.other = cls.env["hr.employee"].create({
            "name": "Other Split Employee",
            "emp_code": "KV-PORTAL-SPLIT",
            "pin": "2468",
            "attendance_portal_enabled": True,
            "company_id": cls.company.id,
            "department_id": cls.department.id,
        })

    def _ict(self, year, month, day, hour, minute=0):
        local = PORTAL_TZ.localize(datetime(year, month, day, hour, minute))
        return local.astimezone(pytz.UTC).replace(tzinfo=None)

    def _recent_ict(self, days_ago, hour, minute=0):
        local = datetime.now(PORTAL_TZ) - timedelta(days=days_ago)
        local = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return local.astimezone(pytz.UTC).replace(tzinfo=None)

    def _shift(self, start, end, employee=None):
        return self.env["hr.attendance"].create({
            "employee_id": (employee or self.employee).id,
            "check_in": start,
            "check_out": end,
        })

    def test_two_seven_hour_shifts_count_two_hours_overtime(self):
        """7h + 7h on one local day is 2h overtime against a 12h standard.

        Each shift alone is under the standard, so the old per-shift rule
        stored zero overtime.
        """
        morning = self._shift(
            self._ict(2026, 6, 15, 6, 0),
            self._ict(2026, 6, 15, 13, 0),
        )
        self.assertEqual(morning.overtime_candidate_hours, 0)
        self.assertAlmostEqual(morning.recognized_regular_hours, 7, places=4)
        self.assertEqual(morning.overtime_state, "not_required")

        afternoon = self._shift(
            self._ict(2026, 6, 15, 14, 0),
            self._ict(2026, 6, 15, 21, 0),
        )
        self.assertAlmostEqual(morning.recognized_regular_hours, 7, places=4)
        self.assertEqual(morning.overtime_candidate_hours, 0)
        self.assertEqual(morning.overtime_state, "not_required")
        self.assertAlmostEqual(afternoon.recognized_regular_hours, 5, places=4)
        self.assertAlmostEqual(afternoon.overtime_candidate_hours, 2, places=4)
        self.assertEqual(afternoon.overtime_state, "pending_captain")
        self.assertAlmostEqual(
            morning.overtime_candidate_hours + afternoon.overtime_candidate_hours,
            2,
            places=4,
        )
        self.assertAlmostEqual(
            morning.recognized_regular_hours + afternoon.recognized_regular_hours,
            12,
            places=4,
        )

        # Another employee's same hours are their own day, not added on top.
        other_morning = self._shift(
            self._ict(2026, 6, 15, 6, 0),
            self._ict(2026, 6, 15, 13, 0),
            employee=self.other,
        )
        other_afternoon = self._shift(
            self._ict(2026, 6, 15, 14, 0),
            self._ict(2026, 6, 15, 21, 0),
            employee=self.other,
        )
        self.assertAlmostEqual(
            morning.overtime_candidate_hours + afternoon.overtime_candidate_hours,
            2,
            places=4,
        )
        self.assertAlmostEqual(other_afternoon.overtime_candidate_hours, 2, places=4)
        self.assertEqual(other_morning.overtime_candidate_hours, 0)

    def test_shift_already_over_standard_does_not_inflate_the_day(self):
        """14h already has 2h overtime; a later 7h makes the day's candidate 9h.

        The 2h already stored on the long shift is not counted again. Approving
        the later shift does not give it a second full day of regular hours.
        The per-shift approval cap still applies, and the later shift is not
        treated as a forgotten checkout.
        """
        long_shift = self._shift(
            self._recent_ict(2, 0, 30),
            self._recent_ict(2, 14, 30),
        )
        self.assertAlmostEqual(long_shift.recognized_regular_hours, 12, places=4)
        self.assertAlmostEqual(long_shift.overtime_candidate_hours, 2, places=4)
        self.assertEqual(long_shift.overtime_state, "pending_captain")

        later = self._shift(
            self._recent_ict(2, 15, 0),
            self._recent_ict(2, 22, 0),
        )
        self.assertAlmostEqual(long_shift.recognized_regular_hours, 12, places=4)
        self.assertAlmostEqual(long_shift.overtime_candidate_hours, 2, places=4)
        self.assertAlmostEqual(later.recognized_regular_hours, 0, places=4)
        self.assertAlmostEqual(later.overtime_candidate_hours, 7, places=4)
        self.assertEqual(later.exception_code, "excessive_duration")
        self.assertAlmostEqual(
            long_shift.overtime_candidate_hours + later.overtime_candidate_hours,
            9,
            places=4,
        )
        self.assertAlmostEqual(
            long_shift.recognized_regular_hours + later.recognized_regular_hours,
            12,
            places=4,
        )

        long_shift.with_user(self.captain).action_captain_overtime(2, "long shift")
        later.with_user(self.captain).action_captain_overtime(4, "second shift")
        self.assertAlmostEqual(long_shift.payroll_regular_hours, 12, places=4)
        self.assertAlmostEqual(long_shift.payroll_overtime_hours, 2, places=4)
        self.assertAlmostEqual(later.payroll_regular_hours, 0, places=4)
        self.assertAlmostEqual(later.payroll_overtime_hours, 4, places=4)
        self.assertAlmostEqual(later.overtime_candidate_hours, 7, places=4)
        self.assertAlmostEqual(
            long_shift.payroll_regular_hours + later.payroll_regular_hours,
            12,
            places=4,
        )
        self.assertAlmostEqual(
            long_shift.payroll_overtime_hours + later.payroll_overtime_hours,
            6,
            places=4,
        )

    def test_single_continuous_shift_keeps_the_same_result(self):
        """One punch still compares its own duration with the daily standard."""
        short = self._shift(
            self._ict(2026, 6, 17, 6, 0),
            self._ict(2026, 6, 17, 13, 0),
        )
        self.assertAlmostEqual(short.recognized_regular_hours, 7, places=4)
        self.assertEqual(short.overtime_candidate_hours, 0)
        self.assertEqual(short.overtime_state, "not_required")

        long_shift = self._shift(
            self._ict(2026, 6, 18, 6, 0),
            self._ict(2026, 6, 18, 20, 0),
        )
        self.assertAlmostEqual(long_shift.recognized_regular_hours, 12, places=4)
        self.assertAlmostEqual(long_shift.overtime_candidate_hours, 2, places=4)
        self.assertEqual(long_shift.payroll_overtime_hours, 0)
        self.assertEqual(long_shift.overtime_state, "pending_captain")

        overnight = self._shift(
            self._ict(2026, 6, 21, 18, 0),
            self._ict(2026, 6, 22, 8, 0),
        )
        self.assertAlmostEqual(overnight.recognized_regular_hours, 12, places=4)
        self.assertAlmostEqual(overnight.overtime_candidate_hours, 2, places=4)

    def test_local_midnight_starts_a_new_day(self):
        """Two 7h shifts on either side of midnight ICT are not one 14h day.

        Both check-ins fall on the same UTC date, so a UTC day bucket would
        wrongly produce 2h of overtime.
        """
        evening = self._shift(
            self._ict(2026, 6, 19, 16, 30),
            self._ict(2026, 6, 19, 23, 30),
        )
        after_midnight = self._shift(
            self._ict(2026, 6, 20, 0, 30),
            self._ict(2026, 6, 20, 7, 30),
        )
        self.assertEqual(evening.check_in.date(), after_midnight.check_in.date())
        self.assertEqual(evening.overtime_candidate_hours, 0)
        self.assertEqual(after_midnight.overtime_candidate_hours, 0)
        self.assertAlmostEqual(evening.recognized_regular_hours, 7, places=4)
        self.assertAlmostEqual(after_midnight.recognized_regular_hours, 7, places=4)
        self.assertEqual(evening.overtime_state, "not_required")
        self.assertEqual(after_midnight.overtime_state, "not_required")
