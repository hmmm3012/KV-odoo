# -*- coding: utf-8 -*-


def migrate(cr, version):
    if not version:
        return
    # Rows created before this release have no provenance data. Mark known
    # kiosk punches and leave personal-web rows as unknown so the upgrade
    # never back-flags historical attendance as scripted.
    cr.execute(
        "UPDATE hr_attendance_event SET client_channel = 'kiosk' WHERE source = 'kiosk'"
    )
    cr.execute(
        "UPDATE hr_attendance_event SET client_channel = 'unknown' WHERE client_channel IS NULL"
    )
