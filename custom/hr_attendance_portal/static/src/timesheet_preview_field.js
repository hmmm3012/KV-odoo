/** @odoo-module **/

import { Component, useEffect, useRef } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import {
    dismissTimesheetShiftDialogs,
    dockTimesheetShiftDialog,
    registerTimesheetRefresh,
    reloadOpenShiftForm,
} from "./timesheet_shift_stack";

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
        if (event.target.closest(
            "a, button, input, textarea, select, label, .kv-drag-handle, .kv-day-turn, .kv-day-empty"
        )) {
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

function replaceAllowanceSummary(root, html) {
    const parser = new DOMParser();
    const doc = parser.parseFromString(html, "text/html");
    const next = doc.querySelector(".kv-allowance-summary");
    const current = root.querySelector(".kv-allowance-summary");
    if (next && current) {
        current.replaceWith(document.importNode(next, true));
    }
}

function resolveAllowanceWorkDate(getWorkDate, gridEl) {
    const raw = (typeof getWorkDate === "function" && getWorkDate()) || gridEl?.dataset.date;
    if (!raw) {
        return false;
    }
    if (typeof raw === "string") {
        return raw.slice(0, 10);
    }
    if (typeof raw === "object" && raw.toISODate) {
        return raw.toISODate();
    }
    return String(raw).slice(0, 10);
}

function uniqueAllowanceLines(rawLines) {
    const byEmployee = new Map();
    for (const line of rawLines) {
        const employeeId = Number(line.employee_id || 0);
        if (!employeeId) {
            continue;
        }
        byEmployee.set(employeeId, {
            employee_id: employeeId,
            allowance_type: line.allowance_type || false,
        });
    }
    return [...byEmployee.values()];
}

function appendAllowanceStaleNotice(nameCell) {
    if (!nameCell || nameCell.querySelector(".kv-allowance-stale")) {
        return;
    }
    nameCell.appendChild(document.createTextNode(" "));
    const notice = document.createElement("span");
    notice.className = "kv-allowance-stale";
    notice.textContent = "không có ca làm việc";
    nameCell.appendChild(notice);
}

const ALLOWANCE_EMPTY_ROW_MESSAGE =
    "Chưa có nhân viên. Dùng ô tìm kiếm phía trên để thêm.";

function ensureAllowanceEmptyRow(tbody) {
    if (!tbody || tbody.querySelector(".kv-allowance-row")) {
        return;
    }
    if (tbody.querySelector(".kv-allowance-empty-row")) {
        return;
    }
    const row = document.createElement("tr");
    row.className = "kv-allowance-empty-row";
    const cell = document.createElement("td");
    cell.colSpan = 3;
    cell.textContent = ALLOWANCE_EMPTY_ROW_MESSAGE;
    row.appendChild(cell);
    tbody.appendChild(row);
}

function appendAllowanceRowRemoveButton(row) {
    if (!row) {
        return;
    }
    let actionsCell = row.querySelector(".kv-allowance-row-actions");
    if (!actionsCell) {
        actionsCell = document.createElement("td");
        actionsCell.className = "kv-allowance-row-actions";
        row.appendChild(actionsCell);
    }
    if (actionsCell.querySelector(".kv-allowance-row-remove")) {
        return;
    }
    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn btn-link btn-sm kv-allowance-row-remove";
    removeBtn.textContent = "Xóa";
    removeBtn.setAttribute("aria-label", "Xóa nhân viên khỏi danh sách");
    actionsCell.appendChild(removeBtn);
}

function enableAllowanceEditor(root, {
    getWorkDate,
    onSave,
    onSearchEmployees,
    onCheckHours,
    onGetDefaultConfig,
    onSaveDefaultConfig,
}) {
    const summary = root.querySelector(".kv-allowance-summary");
    if (!root.querySelector(".kv-allowance-grid") && !summary) {
        return () => {};
    }

    let saving = false;
    let searchTimer = null;
    const removedPersistedIds = new Set();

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

    const markStaleRows = async (rows) => {
        if (!onCheckHours || !rows.length) {
            return;
        }
        const currentGrid = grid();
        if (!currentGrid) {
            return;
        }
        const departmentId = Number(currentGrid.dataset.departmentId || 0);
        const date = resolveAllowanceWorkDate(getWorkDate, currentGrid);
        const employeeIds = rows
            .map((row) => Number(row.dataset.employeeId || 0))
            .filter((employeeId) => employeeId > 0);
        if (!departmentId || !date || !employeeIds.length) {
            return;
        }
        try {
            const staleIds = new Set(
                (await onCheckHours(departmentId, date, employeeIds)).map(Number)
            );
            for (const row of rows) {
                const employeeId = Number(row.dataset.employeeId || 0);
                if (staleIds.has(employeeId)) {
                    appendAllowanceStaleNotice(row.querySelector(".kv-allowance-name"));
                }
            }
        } catch (_error) {
            /* Stale hint is optional; saving still works without it. */
        }
    };

    const ensureRow = async (employee) => {
        const currentGrid = grid();
        if (!currentGrid) {
            return null;
        }
        const existing = scrollToRow(employee.id);
        if (existing) {
            removedPersistedIds.delete(employee.id);
            await markStaleRows([existing]);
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
        appendAllowanceRowRemoveButton(row);
        tbody.appendChild(row);
        await markStaleRows([row]);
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
        const suggestItem = event.target.closest(".kv-allowance-suggest-item");
        if (suggestItem) {
            event.preventDefault();
            await ensureRow({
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
            if (saving || !onGetDefaultConfig) {
                return;
            }
            const currentGrid = grid();
            const departmentId = Number(currentGrid?.dataset.departmentId || 0);
            if (!departmentId) {
                setStatus("Thiếu bãi xe.", true);
                return;
            }
            saving = true;
            applyButton.disabled = true;
            setStatus("Đang áp dụng mặc định…");
            try {
                const lines = await onGetDefaultConfig(departmentId);
                for (const line of lines) {
                    for (const employee of line.employees || []) {
                        const employeeId = Number(employee.employee_id || 0);
                        if (!employeeId) {
                            continue;
                        }
                        const activeGrid = grid();
                        let row = activeGrid?.querySelector(
                            `.kv-allowance-row[data-employee-id="${employeeId}"]`
                        );
                        if (!row) {
                            row = await ensureRow({
                                id: employeeId,
                                name: employee.employee_name || "",
                            });
                        }
                        const select = row?.querySelector("select");
                        if (select && !select.value) {
                            select.value = line.allowance_type;
                        }
                    }
                }
                setStatus("Đã áp dụng mặc định (chưa lưu)");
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

        const removeButton = event.target.closest(".kv-allowance-row-remove");
        if (removeButton) {
            event.preventDefault();
            const row = removeButton.closest(".kv-allowance-row");
            const tbody = row?.closest("tbody");
            if (!row || !tbody) {
                return;
            }
            const employeeId = Number(row.dataset.employeeId || 0);
            if (row.dataset.persisted === "1" && employeeId > 0) {
                removedPersistedIds.add(employeeId);
            } else if (employeeId > 0) {
                removedPersistedIds.delete(employeeId);
            }
            row.remove();
            ensureAllowanceEmptyRow(tbody);
            setStatus("");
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
        const date = resolveAllowanceWorkDate(getWorkDate, currentGrid);
        const lines = uniqueAllowanceLines(
            Array.from(currentGrid.querySelectorAll(".kv-allowance-row")).map((row) => ({
                employee_id: Number(row.dataset.employeeId),
                allowance_type: row.querySelector("select")?.value || false,
            }))
        );
        for (const employeeId of removedPersistedIds) {
            if (!lines.some((line) => line.employee_id === employeeId)) {
                lines.push({ employee_id: employeeId, allowance_type: false });
            }
        }
        if (!departmentId || !date) {
            setStatus("Thiếu bãi xe hoặc ngày.", true);
            return;
        }
        saving = true;
        saveButton.disabled = true;
        setStatus("Đang lưu…");
        try {
            const result = await onSave({
                departmentId,
                date,
                lines,
                dateFrom: currentGrid.dataset.dateFrom || false,
                dateTo: currentGrid.dataset.dateTo || false,
            });
            const form = root.closest(".o_form_view");
            const summaryHost = form?.querySelector(".kv-allowance-summary")?.parentElement;
            if (result && typeof result === "object") {
                if (result.grid_html) {
                    replaceAllowanceGrid(root, result.grid_html);
                }
                if (result.summary_html && summaryHost) {
                    replaceAllowanceSummary(summaryHost, result.summary_html);
                }
            } else if (typeof result === "string" && result && summaryHost) {
                replaceAllowanceSummary(summaryHost, result);
            }
            removedPersistedIds.clear();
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

function enableMonthlyAllowanceEditor(root, { onSave, onRenderSummary }) {
    const table = root.querySelector(".kv-timesheet");
    if (!table) {
        return () => {};
    }
    let statusTimer = null;
    const setStatus = (message, isError = false) => {
        const statusEl = root.querySelector(".kv-timesheet-allowance-status");
        if (!statusEl) {
            return;
        }
        statusEl.textContent = message || "";
        statusEl.classList.toggle("is-error", Boolean(isError));
        window.clearTimeout(statusTimer);
        if (message && !isError) {
            statusTimer = window.setTimeout(() => {
                if (statusEl.textContent === message) {
                    statusEl.textContent = "";
                }
            }, 2500);
        }
    };
    const onChange = async (event) => {
        const select = event.target.closest(".kv-timesheet-monthly-allowance");
        if (!select || !table.contains(select)) {
            return;
        }
        if (select.dataset.saving === "1") {
            select.value = select.dataset.current || "";
            return;
        }
        const departmentId = Number(
            root.querySelector(".kv-timesheet-wrap")?.dataset.departmentId || 0
        );
        const employeeId = Number(select.dataset.employeeId || 0);
        const month = select.dataset.month || "";
        const previous = select.dataset.current || "";
        const next = select.value || "";
        if (!departmentId || !employeeId || !month) {
            select.value = previous;
            return;
        }
        select.dataset.saving = "1";
        select.disabled = true;
        setStatus("Đang lưu…");
        try {
            const result = await onSave(departmentId, month, employeeId, next || false);
            const saved = (result && result.allowance_type) || "";
            select.dataset.current = saved;
            select.value = saved;
            select.closest("td")?.classList.toggle("has-allowance", Boolean(saved));
            setStatus("Đã lưu");
            const form = root.closest(".o_form_view");
            const summaryEl = form?.querySelector(".kv-allowance-summary");
            if (onRenderSummary && summaryEl) {
                const dateFrom = summaryEl.dataset.dateFrom;
                const dateTo = summaryEl.dataset.dateTo;
                if (dateFrom && dateTo) {
                    try {
                        const html = await onRenderSummary(
                            departmentId,
                            dateFrom,
                            dateTo
                        );
                        if (html && summaryEl.isConnected) {
                            replaceAllowanceSummary(form, html);
                        }
                    } catch (_error) {
                        /* Summary refresh is best-effort after a saved cell. */
                    }
                }
            }
        } catch (error) {
            select.value = previous;
            setStatus(
                error?.data?.message || error?.message || "Không lưu được phụ cấp.",
                true
            );
        } finally {
            delete select.dataset.saving;
            select.disabled = false;
        }
    };
    table.addEventListener("change", onChange);
    return () => {
        table.removeEventListener("change", onChange);
        window.clearTimeout(statusTimer);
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

const MAX_TIMESHEET_DAYS = 62;

function many2oneId(value) {
    if (!value) {
        return 0;
    }
    if (Array.isArray(value)) {
        return Number(value[0] || 0);
    }
    if (typeof value === "object") {
        return Number(value.id || value.resId || 0);
    }
    return Number(value) || 0;
}

function dateKey(value) {
    if (!value) {
        return "";
    }
    if (typeof value === "string") {
        return value.slice(0, 10);
    }
    if (typeof value.toISODate === "function") {
        return value.toISODate();
    }
    if (typeof value.toFormat === "function") {
        return value.toFormat("yyyy-MM-dd");
    }
    return String(value).slice(0, 10);
}

function timesheetFilterKey(record) {
    const data = record?.data || {};
    const departmentId = many2oneId(data.department_id);
    const dateFrom = dateKey(data.date_from);
    const dateTo = dateKey(data.date_to);
    if (!departmentId || !dateFrom || !dateTo || dateFrom > dateTo) {
        return "";
    }
    const start = Date.parse(`${dateFrom}T00:00:00Z`);
    const end = Date.parse(`${dateTo}T00:00:00Z`);
    const days = Math.round((end - start) / 86400000) + 1;
    if (!Number.isFinite(days) || days < 1 || days > MAX_TIMESHEET_DAYS) {
        return "";
    }
    return `${departmentId}|${dateFrom}|${dateTo}`;
}

async function ensureTimesheetSaved(record) {
    if (!record) {
        return 0;
    }
    if (!record.resId || record.dirty) {
        const saved = await record.save();
        if (!saved) {
            return 0;
        }
    }
    return record.resId || 0;
}

function showHourHint(root, message) {
    const meta = root.querySelector(".kv-timesheet-meta");
    if (!meta) {
        return;
    }
    let hint = meta.querySelector(".kv-hour-hint");
    if (!hint) {
        hint = document.createElement("p");
        hint.className = "kv-hour-hint";
        hint.setAttribute("role", "status");
        meta.appendChild(hint);
    }
    hint.textContent = message;
    window.clearTimeout(hint._kvTimer);
    hint._kvTimer = window.setTimeout(() => {
        hint.textContent = "";
    }, 2500);
}

function enableHourPanel(root, deps) {
    const table = root.querySelector(".kv-timesheet");
    if (!table) {
        return () => {};
    }

    let panel = null;
    let busy = false;

    const closePanel = () => {
        panel?.remove();
        panel = null;
    };

    const refreshSheet = async () => {
        try {
            const record = deps.getRecord();
            const refreshGrid = async () => {
                if (!record?.resId) {
                    return;
                }
                await deps.orm.call(record.resModel, "action_preview", [[record.resId]]);
                await record.load();
            };
            await Promise.all([refreshGrid(), reloadOpenShiftForm()]);
        } catch {
            // A docked shift dialog can outlive the timesheet field (tab
            // switch, menu navigation). Odoo 19 then rejects service calls
            // with "Component is destroyed". This runs from a dialog onClose
            // that nobody awaits, so the rejection must be swallowed here.
        }
    };
    const unregisterRefresh = registerTimesheetRefresh(refreshSheet);

    const openShift = async (turnId) => {
        if (busy) {
            return;
        }
        busy = true;
        try {
            const record = deps.getRecord();
            const resId = await ensureTimesheetSaved(record);
            if (!resId) {
                showHourHint(root, "Bảng công chưa sẵn sàng.");
                return;
            }
            const action = await deps.orm.call(
                "hr.attendance.timesheet.wizard",
                "hour_cell_form_action",
                [[resId], turnId]
            );
            closePanel();
            dismissTimesheetShiftDialogs();
            await deps.actionService.doAction(action, {
                onClose: () => refreshSheet(),
            });
            dockTimesheetShiftDialog({ asRoot: true });
        } catch (error) {
            showHourHint(root, error?.data?.message || error?.message || "Không mở được ca.");
        } finally {
            busy = false;
        }
    };

    const renderList = (host, payload) => {
        host.replaceChildren();
        const list = document.createElement("ul");
        list.className = "kv-hour-turn-list";
        for (const turn of payload.turns) {
            const item = document.createElement("li");
            const button = document.createElement("button");
            button.type = "button";
            button.className = "kv-hour-turn-pick";
            const end = turn.check_out || "chưa ra";
            const hours = turn.cell_hours ? `${turn.cell_hours} giờ` : "0 giờ";
            const denied = turn.session_state === "denied" ? " · Từ chối" : "";
            button.textContent = `${turn.check_in || "—"} – ${end} · ${hours}${denied}`;
            button.addEventListener("click", () => openShift(turn.id));
            item.appendChild(button);
            list.appendChild(item);
        }
        host.appendChild(list);
    };

    const ensurePanel = () => {
        if (panel) {
            return panel;
        }
        panel = document.createElement("div");
        panel.className = "kv-hour-panel-backdrop";
        const sheet = document.createElement("aside");
        sheet.className = "kv-hour-panel";
        sheet.setAttribute("role", "dialog");
        sheet.setAttribute("aria-modal", "true");
        sheet.setAttribute("aria-label", "Các ca trong ô");
        const header = document.createElement("header");
        header.className = "kv-hour-panel-header";
        const title = document.createElement("h3");
        title.textContent = "Các ca trong ô";
        const close = document.createElement("button");
        close.type = "button";
        close.className = "btn btn-secondary btn-sm kv-hour-panel-close";
        close.textContent = "Đóng";
        close.addEventListener("click", closePanel);
        header.appendChild(title);
        header.appendChild(close);
        const who = document.createElement("p");
        who.className = "kv-hour-panel-who";
        const body = document.createElement("div");
        body.className = "kv-hour-panel-body";
        sheet.appendChild(header);
        sheet.appendChild(who);
        sheet.appendChild(body);
        panel.appendChild(sheet);
        panel.addEventListener("click", (event) => {
            if (event.target === panel) {
                closePanel();
            }
        });
        document.body.appendChild(panel);
        close.focus();
        return panel;
    };

    const openCell = async (nextEmployeeId, nextWorkDate) => {
        const record = deps.getRecord();
        const resId = await ensureTimesheetSaved(record);
        if (!resId) {
            showHourHint(root, "Bảng công chưa sẵn sàng.");
            return;
        }
        let payload;
        try {
            payload = await deps.orm.call(
                "hr.attendance.timesheet.wizard",
                "get_hour_cell",
                [[resId], nextEmployeeId, nextWorkDate]
            );
        } catch (error) {
            showHourHint(root, error?.data?.message || error?.message || "Không mở được ca.");
            return;
        }
        const turns = payload.turns || [];
        if (!turns.length) {
            showHourHint(root, "Ô này không có ca.");
            return;
        }
        if (turns.length === 1) {
            await openShift(turns[0].id);
            return;
        }
        ensurePanel();
        const who = panel.querySelector(".kv-hour-panel-who");
        if (who) {
            who.textContent = `${payload.employee_name || ""} · ${payload.work_date_label || ""}`;
        }
        renderList(panel.querySelector(".kv-hour-panel-body"), payload);
    };

    const onClick = (event) => {
        const cell = event.target.closest("tr.kv-person td.kv-day-turn, tr.kv-person td.kv-day-empty");
        if (!cell || !table.contains(cell)) {
            return;
        }
        event.preventDefault();
        event.stopPropagation();
        if (!cell.classList.contains("kv-day-turn")) {
            showHourHint(root, "Ô này không có ca.");
            return;
        }
        const row = cell.closest("tr.kv-person");
        const nextEmployeeId = Number(row?.dataset.employeeId || 0);
        const nextWorkDate = cell.dataset.workDate;
        if (!nextEmployeeId || !nextWorkDate) {
            showHourHint(root, "Ô này không có ca.");
            return;
        }
        openCell(nextEmployeeId, nextWorkDate);
    };

    const onKeyDown = (event) => {
        if (event.key === "Escape" && panel) {
            if (event.target.closest(".o_dialog, .modal") && !panel.contains(event.target)) {
                return;
            }
            event.preventDefault();
            closePanel();
            return;
        }
        if (event.key !== "Enter" && event.key !== " ") {
            return;
        }
        const cell = event.target.closest("tr.kv-person td.kv-day-turn");
        if (!cell || event.target !== cell) {
            return;
        }
        event.preventDefault();
        onClick(event);
    };

    table.addEventListener("click", onClick);
    document.addEventListener("keydown", onKeyDown);

    return () => {
        unregisterRefresh();
        table.removeEventListener("click", onClick);
        document.removeEventListener("keydown", onKeyDown);
        closePanel();
    };
}

export class TimesheetPreviewField extends Component {
    static template = "hr_attendance_portal.TimesheetPreviewField";
    static props = { ...standardFieldProps };

    setup() {
        this.rootRef = useRef("root");
        this.orm = useService("orm");
        this.action = useService("action");
        useEffect(
            () => {
                if (this.props.name !== "preview_html") {
                    return;
                }
                const key = timesheetFilterKey(this.props.record);
                if (!key) {
                    return;
                }
                let cancelled = false;
                (async () => {
                    const record = this.props.record;
                    try {
                        const resId = await ensureTimesheetSaved(record);
                        if (cancelled || !resId || timesheetFilterKey(record) !== key) {
                            return;
                        }
                        await this.orm.call(record.resModel, "action_preview", [[resId]]);
                        if (cancelled || timesheetFilterKey(this.props.record) !== key) {
                            return;
                        }
                        await this.props.record.load();
                    } catch {
                        // Keep the last good grid. An incomplete range never starts this load.
                    }
                })();
                return () => {
                    cancelled = true;
                };
            },
            () => [this.props.name === "preview_html" ? timesheetFilterKey(this.props.record) : ""]
        );
        useEffect(
            () => {
                const root = this.rootRef.el;
                if (!root) {
                    return;
                }
                const htmlValue = this.props.record.data[this.props.name];
                root.replaceChildren();
                if (htmlValue && String(htmlValue).trim()) {
                    root.innerHTML = String(htmlValue);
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
                const matrixScroll = root.querySelector(".kv-allowance-matrix-scroll");
                if (matrixScroll) {
                    cleanups.push(enableDragScroll(matrixScroll));
                }
                cleanups.push(
                    enableMonthlyAllowanceEditor(root, {
                        onSave: (departmentId, month, employeeId, allowanceType) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "save_monthly_allowance",
                                [departmentId, month, employeeId, allowanceType]
                            ),
                        onRenderSummary: (departmentId, dateFrom, dateTo) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "render_allowance_summary",
                                [departmentId, dateFrom, dateTo]
                            ),
                    })
                );
                cleanups.push(
                    enableAllowanceEditor(root, {
                        getWorkDate: () => this.props.record.data.allowance_date,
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
                        onCheckHours: (departmentId, workDate, employeeIds) =>
                            this.orm.call(
                                "hr.attendance.timesheet.wizard",
                                "allowance_employees_without_hours",
                                [departmentId, workDate, employeeIds]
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
                                throw new Error("Bảng công chưa sẵn sàng.");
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
                cleanups.push(
                    enableHourPanel(root, {
                        orm: this.orm,
                        actionService: this.action,
                        getRecord: () => this.props.record,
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
}

export const timesheetPreviewField = {
    component: TimesheetPreviewField,
    displayName: _t("Timesheet Preview"),
    supportedTypes: ["html"],
};

registry.category("fields").add("kv_timesheet_preview", timesheetPreviewField);
