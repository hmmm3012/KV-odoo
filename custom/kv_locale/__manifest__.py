# -*- coding: utf-8 -*-
{
    "name": "KV Locale",
    "version": "19.0.1.0.4",
    "summary": "Kiên Việt date display preferences",
    "author": "Kien Viet",
    "depends": ["base", "web"],
    "data": ["data/res_lang_date_format.xml"],
    "assets": {
        "web.assets_backend": [
            "kv_locale/static/src/numeric_dates.js",
        ],
        "web.assets_unit_tests": [
            "kv_locale/static/tests/numeric_dates.test.js",
        ],
    },
    "license": "LGPL-3",
    "installable": True,
    "application": False,
}