/** @odoo-module **/

import { ListRenderer } from "@web/views/list/list_renderer";
import { patch } from "@web/core/utils/patch";

patch(ListRenderer.prototype, {
    /**
     * On the monthly rollup tab: click a readonly cell to open deduction detail
     * (editable manual A/B cells still enter inline edit).
     */
    async onCellClicked(record, column, ev) {
        const monthlyRoot = ev.target.closest(".o_hr_kpi_monthly_list");
        const deductionColumn =
            column.name &&
            [
                "rollup_a_percent",
                "rollup_b_percent",
                "group_c_percent",
                "group_d_percent",
                "group_e_percent",
                "group_f_percent",
                "total_deduction_percent",
                "kpi_remaining_percent",
            ].includes(column.name);
        if (
            monthlyRoot &&
            record.resModel === "hr.kpi.monthly.employee" &&
            ((this.isCellReadonly(column, record) || column.type === "button") &&
                (column.type === "button" || deductionColumn || column.name === "employee_id"))
        ) {
            if (ev.target.closest("button")) {
                return super.onCellClicked(record, column, ev);
            }
            const detailAction = await this.env.services.orm.call(
                "hr.kpi.monthly.employee",
                "action_open_month_deduction_detail",
                [[record.resId]]
            );
            await this.env.services.action.doAction(detailAction);
            return;
        }
        return super.onCellClicked(record, column, ev);
    },
});