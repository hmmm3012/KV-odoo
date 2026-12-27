/** @odoo-module **/

import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

/**
 * KPI day entries are opened in a standalone list (not an x2many). Odoo 19
 * only renders the row trash icon for x2many lists, so add an explicit
 * per-row delete button that unlinks and reloads the dialog list in place.
 */
export class KpiRowDeleteField extends Component {
    static template = "hr_attendance_kpi.KpiRowDeleteField";
    static props = { ...standardFieldProps };

    get deleteLabel() {
        return _t("Xóa");
    }

    async onClickDelete() {
        const record = this.props.record;
        if (!record.resId) {
            return;
        }
        try {
            await this.env.services.orm.unlink("hr.kpi.daily.line", [record.resId]);
            await record.model.load();
        } catch (error) {
            this.env.services.notification.add(
                (error && error.data && error.data.message) ||
                    (error && error.message) ||
                    _t("Không xóa được dòng KPI."),
                { type: "danger" }
            );
        }
    }
}

export const kpiRowDeleteField = {
    component: KpiRowDeleteField,
    supportedTypes: ["char"],
};

registry.category("fields").add("kpi_row_delete", kpiRowDeleteField);
