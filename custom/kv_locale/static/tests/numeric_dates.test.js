/** @odoo-module **/

import { describe, expect, test } from "@odoo/hoot";
import { patchWithCleanup } from "@web/../tests/web_test_helpers";
import { toLocaleDateString, toLocaleDateTimeString } from "@web/core/l10n/dates";
import { localization } from "@web/core/l10n/localization";
import "@kv_locale/numeric_dates";

describe("kv_locale Vietnamese web dates", () => {
    function withViFormats() {
        patchWithCleanup(localization, {
            dateFormat: "dd/MM/yyyy",
            timeFormat: "HH:mm:ss",
        });
        const previous = luxon.Settings.defaultLocale;
        luxon.Settings.defaultLocale = "vi-VN";
        return () => {
            luxon.Settings.defaultLocale = previous;
        };
    }

    test("current-year medium date is 24/09/2026, not 24 thg 9", () => {
        const restore = withViFormats();
        try {
            const value = luxon.DateTime.fromObject(
                { year: 2026, month: 9, day: 24 },
                { locale: "vi-VN" }
            );
            expect(toLocaleDateString(value)).toBe("24/09/2026");
        } finally {
            restore();
        }
    });

    test("datetime keeps the language clock format without a verbal month", () => {
        const restore = withViFormats();
        try {
            const value = luxon.DateTime.fromObject(
                { year: 2026, month: 9, day: 24, hour: 8, minute: 5, second: 9 },
                { locale: "vi-VN" }
            );
            expect(
                toLocaleDateTimeString(value, {
                    showDate: true,
                    showTime: true,
                    showSeconds: false,
                })
            ).toBe("24/09/2026 08:05");
        } finally {
            restore();
        }
    });

    test("English medium dates stay verbal", () => {
        patchWithCleanup(localization, {
            dateFormat: "MM/dd/yyyy",
            timeFormat: "hh:mm:ss a",
        });
        const previous = luxon.Settings.defaultLocale;
        luxon.Settings.defaultLocale = "en-US";
        try {
            const value = luxon.DateTime.fromObject(
                { year: 2026, month: 9, day: 24 },
                { locale: "en-US" }
            );
            const shown = toLocaleDateString(value);
            expect(shown.includes("Sep")).toBe(true);
            expect(shown.includes("thg")).toBe(false);
            expect(shown.includes("09/24/2026")).toBe(false);
        } finally {
            luxon.Settings.defaultLocale = previous;
        }
    });
});
