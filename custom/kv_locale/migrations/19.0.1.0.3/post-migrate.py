# -*- coding: utf-8 -*-
"""Re-apply vi_VN numeric dates when upgrading to 19.0.1.0.3.

The 19.0.1.0.2 migration already ran on databases that stayed on that
version. This pass runs again so a drifted ``date_format`` (for example a
``%b`` / “thg” pattern) is rewritten on the next ``-u kv_locale``.
"""


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    env["res.lang"]._kv_apply_vi_vn_date_format()
