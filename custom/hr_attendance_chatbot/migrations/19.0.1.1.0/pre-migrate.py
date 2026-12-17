# -*- coding: utf-8 -*-

import logging

_logger = logging.getLogger(__name__)

TABLE = "hr_attendance_chat_proposal"
LEGACY_REQUIRED_COLUMNS = ("attendance_id", "method", "argument_json", "reason")


def _column_exists(cr, table, column):
    cr.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_name=%s AND column_name=%s",
        (table, column),
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    if not version:
        return
    for column in LEGACY_REQUIRED_COLUMNS:
        if not _column_exists(cr, TABLE, column):
            continue
        cr.execute(f'ALTER TABLE "{TABLE}" ALTER COLUMN "{column}" DROP NOT NULL')
        _logger.info("hr_attendance_chatbot: dropped NOT NULL on %s.%s", TABLE, column)
