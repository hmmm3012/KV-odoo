/** @odoo-module **/

import { listView } from "@web/views/list/list_view";
import { ListRenderer } from "@web/views/list/list_renderer";
import { registry } from "@web/core/registry";

export class KpiHubMonthlyListRenderer extends ListRenderer {
    /**
     * Related One2many on the hub form does not always honor the view domain;
     * hide employees without a positive monthly deduction total.
     */
    get records() {
        const records = super.records;
        if (this.props.list.resModel !== "hr.kpi.monthly.employee") {
            return records;
        }
        return records.filter((record) => {
            if (record.data.has_deduction) {
                return true;
            }
            const total = record.data.total_deduction_percent ?? 0;
            return total > 0;
        });
    }
}

export const kpiHubMonthlyListView = {
    ...listView,
    Renderer: KpiHubMonthlyListRenderer,
};

registry.category("views").add("kpi_hub_monthly_list", kpiHubMonthlyListView);