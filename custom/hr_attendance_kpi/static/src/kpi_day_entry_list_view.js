/** @odoo-module **/

import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";
import { ListRenderer } from "@web/views/list/list_renderer";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { onMounted, useEffect } from "@odoo/owl";

function recordAllowsDeductionPercent(record) {
    if (!record || record.resModel !== "hr.kpi.daily.line") {
        return false;
    }
    const group = record.data.group_code;
    return group === "A" || group === "B";
}

export class KpiDayEntryListRenderer extends ListRenderer {
    setup() {
        super.setup();
        useEffect(() => {
            this._decorateDeleteButtons();
        }, () => [this.props.list.records.length, this.props.activeActions?.delete]);
        onMounted(() => {
            const listRoot = this.tableRef?.el?.closest(".o_list_view");
            listRoot?.classList.add("o_kpi_day_entry_list");
            this._decorateDeleteButtons();
            this._ensureDeleteHelp(listRoot);
        });
    }

    _ensureDeleteHelp(listRoot) {
        if (!listRoot || listRoot.querySelector(".o_kpi_day_entry_delete_hint")) {
            return;
        }
        const readonly = this.props.list.context?.kpi_captain_readonly;
        if (readonly) {
            return;
        }
        const help = document.createElement("p");
        help.className = "text-muted small mb-2 o_kpi_day_entry_delete_hint";
        help.textContent = _t(
            "Chỉ nhóm A/B nhập % bị trừ. Để xóa một lỗi đã ghi, bấm Xóa ở cột cuối dòng."
        );
        const table = listRoot.querySelector(".o_list_renderer, .table-responsive, table.o_list_table");
        const anchor = table?.parentElement || listRoot.querySelector(".o_content") || listRoot;
        anchor.insertBefore(help, anchor.firstChild);
    }

    _decorateDeleteButtons() {
        const table = this.tableRef?.el;
        if (!table || !this.activeActions.delete) {
            return;
        }
        for (const btn of table.querySelectorAll(".o_list_record_remove button")) {
            if (btn.dataset.kpiDeleteDecorated) {
                continue;
            }
            btn.dataset.kpiDeleteDecorated = "1";
            btn.classList.add("btn", "btn-link", "btn-sm", "text-danger", "o_kpi_day_entry_remove");
            btn.setAttribute("title", _t("Xóa dòng KPI"));
            btn.setAttribute("aria-label", _t("Xóa dòng KPI"));
            if (!btn.querySelector(".o_kpi_day_entry_remove_label")) {
                const label = document.createElement("span");
                label.className = "o_kpi_day_entry_remove_label ms-1";
                label.textContent = _t("Xóa");
                btn.appendChild(label);
            }
        }
    }

    isCellReadonly(column, record) {
        if (column.name === "deduction_percent" && !recordAllowsDeductionPercent(record)) {
            return true;
        }
        return super.isCellReadonly(column, record);
    }

    getFormattedValue(column, record) {
        if (column.name === "deduction_percent" && !recordAllowsDeductionPercent(record)) {
            return "";
        }
        return super.getFormattedValue(column, record);
    }
}

export class KpiDayEntryListController extends ListController {
    setup() {
        super.setup();
        if (this.props.context?.kpi_captain_readonly) {
            this.activeActions = {
                ...this.activeActions,
                create: false,
                edit: false,
                delete: false,
            };
            this.editable = false;
        }
        onMounted(() => {
            const addBtn = this.rootRef?.el?.querySelector(".o_list_button_add");
            if (addBtn) {
                addBtn.textContent = _t("Thêm");
            }
        });
    }

    get display() {
        const display = super.display;
        if (!display.controlPanel) {
            return display;
        }
        return {
            ...display,
            controlPanel: {
                ...display.controlPanel,
                layoutActions: false,
            },
        };
    }
}

export const kpiDayEntryListView = {
    ...listView,
    searchMenuTypes: [],
    Controller: KpiDayEntryListController,
    Renderer: KpiDayEntryListRenderer,
};

registry.category("views").add("kpi_day_entry_list", kpiDayEntryListView);