/** @odoo-module **/

import { Component, markup, useEffect, useRef } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

function enableDragScroll(element) {
    let pointerId = null;
    let startX = 0;
    let startY = 0;
    let scrollLeft = 0;
    let scrollTop = 0;
    let dragging = false;
    let moved = false;

    const onPointerDown = (event) => {
        if (event.pointerType === "mouse" && event.button !== 0) {
            return;
        }
        if (event.target.closest("a, button, input, textarea, select, label, .kv-drag-handle")) {
            return;
        }
        pointerId = event.pointerId;
        startX = event.clientX;
        startY = event.clientY;
        scrollLeft = element.scrollLeft;
        scrollTop = element.scrollTop;
        dragging = true;
        moved = false;
        element.classList.add("is-dragging");
        element.setPointerCapture?.(pointerId);
    };

    const onPointerMove = (event) => {
        if (!dragging || event.pointerId !== pointerId) {
            return;
        }
        const deltaX = event.clientX - startX;
        const deltaY = event.clientY - startY;
        if (!moved && Math.abs(deltaX) + Math.abs(deltaY) < 3) {
            return;
        }
        moved = true;
        element.scrollLeft = scrollLeft - deltaX;
        element.scrollTop = scrollTop - deltaY;
        event.preventDefault();
    };

    const onPointerUp = (event) => {
        if (event.pointerId !== pointerId) {
            return;
        }
        dragging = false;
        pointerId = null;
        element.classList.remove("is-dragging");
    };

    const onClickCapture = (event) => {
        if (!moved) {
            return;
        }
        event.preventDefault();
        event.stopPropagation();
        moved = false;
    };

    element.addEventListener("pointerdown", onPointerDown);
    element.addEventListener("pointermove", onPointerMove);
    element.addEventListener("pointerup", onPointerUp);
    element.addEventListener("pointercancel", onPointerUp);
    element.addEventListener("click", onClickCapture, true);

    return () => {
        element.removeEventListener("pointerdown", onPointerDown);
        element.removeEventListener("pointermove", onPointerMove);
        element.removeEventListener("pointerup", onPointerUp);
        element.removeEventListener("pointercancel", onPointerUp);
        element.removeEventListener("click", onClickCapture, true);
        element.classList.remove("is-dragging");
    };
}

function sectionPersonRows(tbody, section) {
    return Array.from(tbody.querySelectorAll(`tr.kv-person[data-section="${section}"]`));
}

function renumberSection(tbody, section) {
    sectionPersonRows(tbody, section).forEach((row, index) => {
        const indexEl = row.querySelector(".kv-row-index");
        if (indexEl) {
            indexEl.textContent = String(index + 1);
        }
    });
}

function rowFromPoint(clientX, clientY, section) {
    const stack = document.elementsFromPoint?.(clientX, clientY) || [];
    for (const el of stack) {
        const row = el.closest?.("tr.kv-person");
        if (row && row.dataset.section === section) {
            return row;
        }
    }
    const fallback = document.elementFromPoint(clientX, clientY)?.closest?.("tr.kv-person");
    if (fallback && fallback.dataset.section === section) {
        return fallback;
    }
    return null;
}

function parseAllowanceOptions(grid) {
    try {
        return JSON.parse(grid.dataset.allowanceOptions || "[]");
    } catch {
        return [];
    }
}

function buildAllowanceSelect(name, options, value = "") {
    const select = document.createElement("select");
    select.className = "form-select form-select-sm";
    select.setAttribute("aria-label", name);
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = "—";
    select.appendChild(empty);
    for (const option of options) {
        const item = document.createElement("option");
        item.value = option.value;
        item.textContent = option.label;
        if (option.value === value) {
            item.selected = true;
        }
        select.appendChild(item);
    }
    return select;
}

function replaceAllowanceGrid(root, html) {
    const parser = new DOMParser();
    const doc = parser.parseFromString(html, "text/html");
    const next = doc.querySelector(".kv-allowance-grid");
    const current = root.querySelector(".kv-allowance-grid");
    if (next && current) {
        current.replaceWith(document.importNode(next, true));
    }
}

function enableAllowanceEditor(root, {
    onSave,
    onOpenDay,
    onSearchEmployees,
    onApplyDefaults,
    onGetDefaultConfig,
    onSaveDefaultConfig,
}) {
    const summary = root.querySelector(".kv-allowance-summary");
    if (!root.querySelector(".kv-allowance-grid") && !summary) {
        return () => {};
    }

    let saving = false;
    let searchTimer = null;

    const grid = () => root.querySelector(".kv-allowance-grid");

    const setStatus = (message, isError = false) => {
        const statusEl = root.querySelector(".kv-allowance-status");
        if (!statusEl) {
            return;
        }
        statusEl.textContent = message || "";
        statusEl.classList.toggle("is-error", Boolean(isError));
    };

    const hideSuggest = () => {
        const host = grid()?.querySelector(".kv-allowance-suggest");
        if (host) {
            host.hidden = true;
            host.replaceChildren();
        }
    };

    const scrollToRow = (employeeId) => {
        const row = grid()?.querySelector(
            `.kv-allowance-row[data-employee-id="${employeeId}"]`
        );
        if (!row) {
            return null;
        }
        row.scrollIntoView({ block: "nearest" });
        row.querySelector("select")?.focus();
        return row;
    };

    const ensureRow = (employee) => {
        const currentGrid = grid();
        if (!currentGrid) {
            return null;
        }
        const existing = scrollToRow(employee.id);
        if (existing) {
            return existing;
        }
        const tbody = currentGrid.querySelector(".kv-allowance-table tbody");
        if (!tbody) {
            return null;
        }
        tbody.querySelector(".kv-allowance-empty-row")?.remove();
        const row = document.createElement("tr");
        row.className = "kv-allowance-row";
        row.dataset.employeeId = String(employee.id);
        const nameCell = document.createElement("td");
        nameCell.className = "kv-allowance-name";
        nameCell.textContent = employee.name;
        const selectCell = document.createElement("td");
        selectCell.appendChild(
            buildAllowanceSelect(employee.name, parseAllowanceOptions(currentGrid))
        );
        row.appendChild(nameCell);
        row.appendChild(selectCell);
        tbody.appendChild(row);
        row.scrollIntoView({ block: "nearest" });
        row.querySelector("select")?.focus();
        return row;
    };

    const renderSuggest = (items) => {
        const host = grid()?.querySelector(".kv-allowance-suggest");
        if (!host) {
            return;
        }
        host.replaceChildren();
        if (!items.length) {
            host.hidden = true;
            return;
        }
        for (const item of items) {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "kv-allowance-suggest-item";
            const code = item.emp_code ? ` (${item.emp_code})` : "";
            button.textContent = `${item.name}${code}`;
            button.dataset.employeeId = String(item.id);
            button.dataset.employeeName = item.name;
            host.appendChild(button);
        }
        host.hidden = false;
    };

    const bindEmployeeSuggest = (wrap, input, departmentId) => {
        let timer = null;
        let suggestHost = wrap.querySelector(".kv-allowance-suggest");
        if (!suggestHost) {
            suggestHost = document.createElement("div");
            suggestHost.className = "kv-allowance-suggest";
            suggestHost.hidden = true;
            wrap.appendChild(suggestHost);
        }
        const hide = () => {
            suggestHost.hidden = true;
            suggestHost.replaceChildren();
        };
        const pick = (item) => {
            input.dataset.employeeId = String(item.id);
            input.value = item.name;
            hide();
        };
        const show = (items) => {
            suggestHost.replaceChildren();
            if (!items.length) {
                hide();
                return;
            }
            for (const item of items) {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "kv-allowance-suggest-item";
                const code = item.emp_code ? ` (${item.emp_code})` : "";
                button.textContent = `${item.name}${code}`;
                button.addEventListener("mousedown", (event) => {
                    event.preventDefault();
                    pick(item);
                });
                suggestHost.appendChild(button);
            }
            suggestHost.hidden = false;
        };
        input.addEventListener("input", () => {
            input.dataset.employeeId = "";
            const term = input.value.trim();
            window.clearTimeout(timer);
            if (term.length < 1) {
                hide();
                return;
            }
            timer = window.setTimeout(async () => {
                try {
                    const items = await onSearchEmployees(departmentId, term);
                    show(items);
                } catch {
                    hide();
                }
            }, 220);
        });
        input.addEventListener("blur", () => {
            window.setTimeout(hide, 150);
        });
        return hide;
    };

    const openDefaultModal = async () => {
        const currentGrid = grid();
        const departmentId = Number(currentGrid?.dataset.departmentId || 0);
        if (!departmentId || !onGetDefaultConfig || !onSearchEmployees) {
            return;
        }
        const lines = await onGetDefaultConfig(departmentId);
        const overlay = document.createElement("div");
        overlay.className = "kv-allowance-modal-backdrop";
        const modal = document.createElement("div");
        modal.className = "kv-allowance-modal";
        modal.innerHTML = "<h3>Cài mặc định bãi</h3>";
        const table = document.createElement("table");
        table.className = "kv-allowance-default-table";
        const body = document.createElement("tbody");
        /** @type {{ line: object, input: HTMLInputElement, hideSuggest: () => void }[]} */
        const rowState = [];

        const addEmployeeRow = (line, employee, typeCell) => {
            const row = document.createElement("tr");
            row.dataset.allowanceType = line.allowance_type;
            const emptyTypeCell = document.createElement("td");
            const inputCell = document.createElement("td");
            const wrap = document.createElement("div");
            wrap.className = "kv-allowance-search-wrap";
            const input = document.createElement("input");
            input.type = "search";
            input.className = "form-control form-control-sm";
            input.placeholder = "Tìm nhân viên…";
            input.value = employee?.employee_name || "";
            input.dataset.allowanceType = line.allowance_type;
            input.dataset.employeeId = employee?.employee_id
                ? String(employee.employee_id)
                : "";
            wrap.appendChild(input);
            inputCell.appendChild(wrap);
            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "btn btn-link btn-sm kv-allowance-default-remove";
            removeBtn.textContent = "Xóa";
            inputCell.appendChild(removeBtn);
            row.appendChild(typeCell || emptyTypeCell);
            row.appendChild(inputCell);
            const typeKey = line.allowance_type;
            const rowsOfType = body.querySelectorAll(
                `tr[data-allowance-type="${CSS.escape(typeKey)}"]`
            );
            if (rowsOfType.length > 0) {
                rowsOfType[rowsOfType.length - 1].after(row);
            } else {
                body.appendChild(row);
            }
            const hideSuggest = bindEmployeeSuggest(wrap, input, departmentId);
            rowState.push({ line, input, hideSuggest });
            removeBtn.addEventListener("click", () => {
                const sameTypeRows = body.querySelectorAll(
                    `tr[data-allowance-type="${CSS.escape(typeKey)}"]`
                );
                if (sameTypeRows.length <= 1) {
                    input.value = "";
                    input.dataset.employeeId = "";
                    return;
                }
                row.remove();
                hideSuggest();
                const idx = rowState.findIndex((entry) => entry.input === input);
                if (idx >= 0) {
                    rowState.splice(idx, 1);
                }
            });
        };

        for (const line of lines) {
            let typeCell = null;
            for (const employee of line.employees || [{ employee_id: false, employee_name: "" }]) {
                if (!typeCell) {
                    typeCell = document.createElement("td");
                    typeCell.className = "kv-allowance-default-type";
                    typeCell.textContent = line.label;
                    const addBtn = document.createElement("button");
                    addBtn.type = "button";
                    addBtn.className = "btn btn-link btn-sm kv-allowance-default-add";
                    addBtn.textContent = "+ Thêm";
                    addBtn.addEventListener("click", () => {
                        addEmployeeRow(line, { employee_id: false, employee_name: "" }, null);
                    });
                    typeCell.appendChild(document.createElement("br"));
                    typeCell.appendChild(addBtn);
                }
                addEmployeeRow(line, employee, typeCell);
                typeCell = null;
            }
        }
        table.appendChild(body);
        modal.appendChild(table);
        const actions = document.createElement("div");
        actions.className = "kv-allowance-modal-actions";
        const saveBtn = document.createElement("button");
        saveBtn.type = "button";
        saveBtn.className = "btn btn-primary btn-sm";
        saveBtn.textContent = "Lưu mặc định";
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "btn btn-secondary btn-sm";
        cancelBtn.textContent = "Đóng";
        actions.appendChild(saveBtn);
        actions.appendChild(cancelBtn);
        modal.appendChild(actions);
        overlay.appendChild(modal);
        root.appendChild(overlay);

        const close = () => overlay.remove();

        cancelBtn.addEventListener("click", close);
        overlay.addEventListener("click", (event) => {
            if (event.target === overlay) {
                close();
            }
        });

        saveBtn.addEventListener("click", async () => {
            saveBtn.disabled = true;
            try {
                const payload = rowState.map(({ line, input }) => ({
                    allowance_type: line.allowance_type,
                    employee_id: Number(input.dataset.employeeId || 0) || false,
                }));
                await onSaveDefaultConfig(departmentId, payload);
                setStatus("Đã lưu mặc định bãi");
                close();
            } catch (error) {
                setStatus(
                    error?.data?.message || error?.message || "Không lưu được mặc định.",
                    true
                );
            } finally {
                saveBtn.disabled = false;
            }
        });
    };

    const onInput = (event) => {
        const search = event.target.closest(".kv-allowance-search");
        if (!search || !onSearchEmployees) {
            return;
        }
        const departmentId = Number(grid()?.dataset.departmentId || 0);
        if (!departmentId) {
            return;
        }
        const term = search.value.trim();
        window.clearTimeout(searchTimer);
        if (term.length < 1) {
            hideSuggest();
            return;
        }
        searchTimer = window.setTimeout(async () => {
            try {
                const items = await onSearchEmployees(departmentId, term);
                renderSuggest(items);
            } catch (error) {
                hideSuggest();
                setStatus(
                    error?.data?.message || error?.message || "Không tìm được nhân viên.",
                    true
                );
            }
        }, 220);
    };

    const onClick = async (event) => {
        const openButton = event.target.closest(".kv-allowance-open-day");
        if (openButton) {
            event.preventDefault();
            event.stopPropagation();
            const date = openButton.dataset.date;
            if (date) {
                await onOpenDay(date);
            }
            return;
        }

        const suggestItem = event.target.closest(".kv-allowance-suggest-item");
        if (suggestItem) {
            event.preventDefault();
            ensureRow({
                id: Number(suggestItem.dataset.employeeId),
                name: suggestItem.dataset.employeeName,
            });
            const search = grid()?.querySelector(".kv-allowance-search");
            if (search) {
                search.value = "";
            }
            hideSuggest();
            return;
        }

        const applyButton = event.target.closest(".kv-allowance-apply-defaults");
        if (applyButton) {
            event.preventDefault();
            if (saving || !onApplyDefaults) {
                return;
            }
            const currentGrid = grid();
            const departmentId = Number(currentGrid?.dataset.departmentId || 0);
            const date = currentGrid?.dataset.date;
            if (!departmentId || !date) {
                setStatus("Thiếu bãi xe hoặc ngày.", true);
                return;
            }
            saving = true;
            applyButton.disabled = true;
            setStatus("Đang áp dụng mặc định…");
            try {
                const html = await onApplyDefaults({
                    departmentId,
                    date,
                    dateFrom: currentGrid.dataset.dateFrom || false,
                    dateTo: currentGrid.dataset.dateTo || false,
                });
                if (typeof html === "string" && html) {
                    replaceAllowanceGrid(root, html);
                }
                setStatus("Đã áp dụng mặc định");
            } catch (error) {
                setStatus(
                    error?.data?.message || error?.message || "Không áp dụng được mặc định.",
                    true
                );
            } finally {
                saving = false;
                applyButton.disabled = false;
            }
            return;
        }

        const editDefaults = event.target.closest(".kv-allowance-edit-defaults");
        if (editDefaults) {
            event.preventDefault();
            await openDefaultModal();
            return;
        }

        const saveButton = event.target.closest(".kv-allowance-save");
        const currentGrid = grid();
        if (!saveButton || saving || !currentGrid) {
            return;
        }
        event.preventDefault();
        event.stopPropagation();
        const departmentId = Number(currentGrid.dataset.departmentId || 0);
        const date = currentGrid.dataset.date;
        const lines = Array.from(currentGrid.querySelectorAll(".kv-allowance-row")).map((row) => ({
            employee_id: Number(row.dataset.employeeId),
            allowance_type: row.querySelector("select")?.value || false,
        }));
        if (!departmentId || !date) {
            setStatus("Thiếu bãi xe hoặc ngày.", true);
            return;
        }
        saving = true;
        saveButton.disabled = true;
        setStatus("Đang lưu…");
        try {
            await onSave({
                departmentId,
                date,
                lines,
                dateFrom: currentGrid.dataset.dateFrom || false,
                dateTo: currentGrid.dataset.dateTo || false,
            });
            setStatus("Đã lưu");
        } catch (error) {
            setStatus(error?.data?.message || error?.message || "Không lưu được phụ cấp.", true);
        } finally {
            saving = false;
            saveButton.disabled = false;
        }
    };

    const onDocumentClick = (event) => {
        if (!event.target.closest(".kv-allowance-search-wrap")) {
            hideSuggest();
        }
    };

    root.addEventListener("click", onClick);
    root.addEventListener("input", onInput);
    document.addEventListener("click", onDocumentClick);
    return () => {
        root.removeEventListener("click", onClick);
        root.removeEventListener("input", onInput);
        document.removeEventListener("click", onDocumentClick);
        window.clearTimeout(searchTimer);
    };
}

function enableRowReorder(root, { onReorder, onReset }) {
    const wrap = root.querySelector(".kv-timesheet-wrap");
    const tbody = root.querySelector(".kv-timesheet tbody");
    if (!wrap || !tbody) {
        return () => {};
    }

    const departmentId = Number(wrap.dataset.departmentId || 0);
    let dragRow = null;
    let pointerId = null;
    let moved = false;
    let saving = false;

    const setStatus = (message, isError = false) => {
        const statusEl = root.querySelector(".kv-timesheet-order-status");
        if (!statusEl) {
            return;
        }
        statusEl.textContent = message || "";
        statusEl.classList.toggle("is-error", Boolean(isError));
    };

    const finishReorder = async () => {
        if (!dragRow) {
            return;
        }
        const section = dragRow.dataset.section;
        const row = dragRow;
        row.classList.remove("is-row-dragging");
        tbody.querySelectorAll(".kv-person.is-drop-target").forEach((item) => {
            item.classList.remove("is-drop-target");
        });
        dragRow = null;
        pointerId = null;

        if (!moved || !section) {
            return;
        }
        renumberSection(tbody, section);
        const employeeIds = sectionPersonRows(tbody, section)
            .map((item) => Number(item.dataset.employeeId))
            .filter((employeeId) => employeeId > 0);
        if (!departmentId || !employeeIds.length || saving) {
            setStatus(
                departmentId ? "Không lưu được thứ tự." : "Thiếu bãi xe trên bảng công.",
                true
            );
            return;
        }
        saving = true;
        setStatus("Đang lưu thứ tự…");
        try {
            await onReorder(departmentId, employeeIds);
            setStatus("Đã lưu thứ tự");
        } catch (error) {
            setStatus(
                error?.data?.message || error?.message || "Không lưu được thứ tự.",
                true
            );
        } finally {
            saving = false;
        }
    };

    const onPointerDown = (event) => {
        if (event.pointerType === "mouse" && event.button !== 0) {
            return;
        }
        const handle = event.target.closest(".kv-drag-handle");
        if (!handle) {
            return;
        }
        const row = handle.closest("tr.kv-person");
        if (!row) {
            return;
        }
        event.preventDefault();
        event.stopPropagation();
        dragRow = row;
        pointerId = event.pointerId;
        moved = false;
        row.classList.add("is-row-dragging");
        handle.setPointerCapture?.(event.pointerId);
    };

    const onPointerMove = (event) => {
        if (!dragRow || event.pointerId !== pointerId) {
            return;
        }
        event.preventDefault();
        const section = dragRow.dataset.section;
        const target = rowFromPoint(event.clientX, event.clientY, section);
        if (!target || target === dragRow) {
            return;
        }
        const rect = target.getBoundingClientRect();
        const before = event.clientY < rect.top + rect.height / 2;
        const reference = before ? target : target.nextSibling;
        if (reference === dragRow || dragRow.nextSibling === reference) {
            return;
        }
        tbody.querySelectorAll(".kv-person.is-drop-target").forEach((item) => {
            item.classList.remove("is-drop-target");
        });
        target.classList.add("is-drop-target");
        tbody.insertBefore(dragRow, reference);
        moved = true;
        renumberSection(tbody, section);
    };

    const onPointerUp = (event) => {
        if (event.pointerId !== pointerId) {
            return;
        }
        finishReorder();
    };

    const onResetClick = async (event) => {
        const button = event.target.closest(".kv-timesheet-reset-order");
        if (!button || saving) {
            return;
        }
        saving = true;
        setStatus("Đang đặt lại thứ tự…");
        try {
            await onReset();
            setStatus("Đã đặt lại thứ tự A→Z");
        } catch (error) {
            setStatus(
                error?.data?.message || error?.message || "Không đặt lại được thứ tự.",
                true
            );
        } finally {
            saving = false;
        }
    };

    tbody.addEventListener("pointerdown", onPointerDown);
    tbody.addEventListener("pointermove", onPointerMove);
    tbody.addEventListener("pointerup", onPointerUp);
    tbody.addEventListener("pointercancel", onPointerUp);
    root.addEventListener("click", onResetClick);

    return () => {
        tbody.removeEventListener("pointerdown", onPointerDown);
        tbody.removeEventListener("pointermove", onPointerMove);
        tbody.removeEventListener("pointerup", onPointerUp);
        tbody.removeEventListener("pointercancel", onPointerUp);
        root.removeEventListener("click", onResetClick);
        if (dragRow) {
            dragRow.classList.remove("is-row-dragging");
        }
        dragRow = null;
    };
}

export class TimesheetPreviewField extends Component {
    static template = "hr_attendance_portal.TimesheetPreviewField";
    static props = { ...standardFieldProps };

    setup() {
        this.rootRef = useRef("root");
        this.orm = useService("orm");
        useEffect(
            () => {
                const root = this.rootRef.el;
                if (!root) {
                    return;
                }
                const scroller = root.querySelector(".kv-timesheet-scroll");
                const cleanups = [];
                if (scroller) {
                    // Keep horizontal scrolling inside this box so sticky left columns work.
                    scroller.style.width = "100%";
                    scroller.style.maxWidth = "100%";
                    scroller.style.minWidth = "0";
                    cleanups.push(enableDragScroll(scroller));
                }
                const summaryEl = root.querySelector(".kv-allowance-summary");
                if (summaryEl?.dataset.departmentId && summaryEl.dataset.dateFrom && summaryEl.dataset.dateTo) {
                    let cancelled = false;
                    this.orm.call(
                        "hr.attendance.timesheet.wizard",
                        "render_allowance_summary",
                        [
                            Number(summaryEl.dataset.departmentId),
                            summaryEl.dataset.dateFrom,
                            summaryEl.dataset.dateTo,
                        ]
                    ).then((html) => {
                        if (cancelled || !root.isConnected || typeof html !== "string" || !html) {
                            return;
                        }
                        const host = root.querySelector(".kv-allowance-summary");
                        if (!host) {
                            return;
                        }
                        host.insertAdjacentHTML("beforebegin", html);
                        host.remove();
                    }).catch(() => {});
                    cleanups.push(() => {
                        cancelled = true;
                    });
                }
                cleanups.push(
                    enableAllowanceEditor(root, {
                        onSave: (payload) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "save_daily_allowances",
                                [
                                    payload.departmentId,
                                    payload.date,
                                    payload.lines,
                                    payload.dateFrom,
                                    payload.dateTo,
                                ]
                            ),
                        onSearchEmployees: (departmentId, term) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "search_allowance_employees",
                                [departmentId, term]
                            ),
                        onApplyDefaults: (payload) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "apply_daily_allowance_defaults",
                                [
                                    payload.departmentId,
                                    payload.date,
                                    payload.dateFrom,
                                    payload.dateTo,
                                    true,
                                ]
                            ),
                        onGetDefaultConfig: (departmentId) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "get_allowance_default_config",
                                [departmentId]
                            ),
                        onSaveDefaultConfig: (departmentId, lines) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "save_allowance_defaults",
                                [departmentId, lines]
                            ),
                        onOpenDay: async (date) => {
                            await this.props.record.update({ allowance_date: date });
                            const form = root.closest(".o_form_view");
                            const tab = form?.querySelector(
                                '.o_notebook .nav-link[name="timesheet"]'
                            );
                            tab?.click();
                            window.setTimeout(() => {
                                form?.querySelector(".kv-allowance-grid")?.scrollIntoView({
                                    block: "start",
                                });
                            }, 60);
                        },
                    })
                );
                cleanups.push(
                    enableRowReorder(root, {
                        onReorder: (departmentId, employeeIds) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "save_row_order",
                                [departmentId, employeeIds]
                            ),
                        onReset: async () => {
                            const record = this.props.record;
                            if (!record.resId) {
                                throw new Error("Hãy xem bảng công trước.");
                            }
                            await this.orm.call(
                                record.resModel,
                                "action_reset_row_order",
                                [[record.resId]]
                            );
                            await record.load();
                        },
                    })
                );
                return () => {
                    cleanups.forEach((cleanup) => cleanup?.());
                };
            },
            () => [this.props.record.data[this.props.name], this.props.record.resId]
        );
    }

    get hasPreview() {
        const value = this.props.record.data[this.props.name];
        return Boolean(value && String(value).trim());
    }

    get html() {
        const value = this.props.record.data[this.props.name];
        return value ? markup(value) : markup("");
    }
}

export const timesheetPreviewField = {
    component: TimesheetPreviewField,
    displayName: _t("Timesheet Preview"),
    supportedTypes: ["html"],
};

registry.category("fields").add("kv_timesheet_preview", timesheetPreviewField);
