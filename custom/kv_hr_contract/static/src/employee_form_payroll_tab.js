/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { EmployeeFormController } from "@hr/views/form_view";
import { onMounted } from "@odoo/owl";

const PAYROLL_TAB_NAME = "payroll_information";

patch(EmployeeFormController.prototype, {
    setup() {
        super.setup(...arguments);
        onMounted(() => {
            if (!this.props.context?.kv_focus_payroll_tab) {
                return;
            }
            const tab = this.rootRef.el?.querySelector(
                `.o_notebook_headers .nav-link[name="${PAYROLL_TAB_NAME}"]`
            );
            if (tab && !tab.classList.contains("active")) {
                tab.click();
            }
        });
    },
});