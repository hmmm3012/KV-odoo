/** @odoo-module **/

import { describe, expect, test } from "@odoo/hoot";
import { patchWithCleanup } from "@web/../tests/web_test_helpers";
import { deserializeDate, parseDate, strftimeToLuxonFormat } from "@web/core/l10n/dates";
import { localization } from "@web/core/l10n/localization";

describe.current.tags("desktop");
describe("hr_employee_kv CCCD autofill RPC dates", () => {
    test("deserializeDate keeps 2003-12-30 (30/12/2003 on card)", () => {
        patchWithCleanup(localization, {
            dateFormat: strftimeToLuxonFormat("%d/%m/%y"),
            dateTimeFormat: `${strftimeToLuxonFormat("%d/%m/%y")} ${strftimeToLuxonFormat("%H:%M:%S")}`,
        });
        const iso = "2003-12-30";
        expect(deserializeDate(iso).toISODate()).toBe("2003-12-30");
        // parseDate(iso) wrongly maps 20031230 → 20/03/2030 under dd/MM/yy shorthand parsing.
        expect(parseDate(iso).toISODate()).not.toBe("2003-12-30");
    });
});