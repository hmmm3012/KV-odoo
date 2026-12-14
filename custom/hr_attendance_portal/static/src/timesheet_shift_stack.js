/** @odoo-module **/

import { onWillDestroy, status } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { overlayService } from "@web/core/overlay/overlay_service";
import { dialogService } from "@web/core/dialog/dialog_service";
import { actionService } from "@web/webclient/actions/action_service";
import { FormController } from "@web/views/form/form_controller";

// kv-stack-pure:start
const STACKED_SHIFT_BUTTONS = new Set([
    "action_open_correction_wizard",
    "action_open_overtime_wizard",
    "action_deny_session",
    "action_open_undo_deny_wizard",
    "action_open_hr_overtime_wizard",
    "action_open_transfer_validating_wizard",
    "action_open_restore_wizard",
    "action_close_session",
    "action_reopen_session",
]);

function isStackedShiftButton(name) {
    return STACKED_SHIFT_BUTTONS.has(name);
}

function shouldKeepOpenShiftDialog(depth, className) {
    return depth > 0 && String(className || "").split(/\s+/).includes("kv-timesheet-shift-root");
}

function shouldReloadOpenShift(rootStillOpen, closingRoot) {
    return Boolean(rootStillOpen) && !closingRoot;
}
// kv-stack-pure:end

let keepShiftDepth = 0;
let suppressShiftReload = 0;
let rootClosing = false;
let shiftFormController = null;
const refreshers = new Set();
const pendingBinds = [];
const closers = new Map();

export function registerTimesheetRefresh(refresh) {
    refreshers.add(refresh);
    return () => refreshers.delete(refresh);
}

function refreshTimesheet() {
    if (suppressShiftReload) {
        return;
    }
    for (const refresh of [...refreshers]) {
        Promise.resolve()
            .then(() => refresh())
            .catch(() => {});
    }
}

export async function reloadOpenShiftForm() {
    if (!shouldReloadOpenShift(shiftRootOpen(), rootClosing || suppressShiftReload)) {
        return;
    }
    const controller = shiftFormController;
    if (!controller || status(controller) !== "mounted") {
        return;
    }
    const root = controller.model?.root;
    if (!root?.resId || typeof root.load !== "function") {
        return;
    }
    try {
        // The wizard steals the form's onClose, so model.load() from the button
        // never runs. Re-read this same record and paint the open panel again.
        await root.load();
        if (status(controller) === "mounted") {
            controller.render(true);
        }
    } catch {
        // The grid refresh still stands if this read fails.
    }
}

function shiftRootOpen() {
    return Boolean(document.querySelector(".o_dialog.kv-timesheet-shift-root"));
}

/**
 * The timesheet shift form is an action dialog. Odoo keeps a single dialog
 * slot, so a button on that form removes it before opening the next wizard.
 * While a stacked button is running, skip that removal. The dialog service
 * then stacks the wizard on the still-open form.
 */
export function dockTimesheetShiftDialog(options = {}) {
    const mark = () => {
        const forms = [...document.querySelectorAll(".o_dialog")].filter((el) =>
            el.querySelector(".o_form_view")
        );
        const dialog = forms.at(-1);
        if (!dialog) {
            return;
        }
        dialog.classList.add("kv-timesheet-shift-dialog");
        if (options.asRoot) {
            for (const el of forms) {
                el.classList.toggle("kv-timesheet-shift-root", el === dialog);
            }
            return;
        }
        if (!forms.some((el) => el.classList.contains("kv-timesheet-shift-root"))) {
            dialog.classList.add("kv-timesheet-shift-root");
        }
    };
    mark();
    window.requestAnimationFrame(mark);
}

export function dismissTimesheetShiftDialogs() {
    const open = [...closers.entries()].filter(
        ([entry]) =>
            !entry.removed && entry.el?.classList.contains("kv-timesheet-shift-dialog")
    );
    suppressShiftReload++;
    try {
        for (const [, close] of open.reverse()) {
            close();
        }
    } finally {
        suppressShiftReload--;
    }
}

function bindPendingDialogs() {
    const fresh = [...document.querySelectorAll(".o_dialog")].filter((el) => !el.dataset.kvShiftBound);
    const waiting = pendingBinds.filter((entry) => !entry.el && !entry.removed);
    if (!fresh.length || fresh.length !== waiting.length) {
        return;
    }
    waiting.forEach((entry, index) => {
        fresh[index].dataset.kvShiftBound = "1";
        entry.el = fresh[index];
    });
}

patch(overlayService, {
    start() {
        const service = super.start(...arguments);
        const add = service.add.bind(service);
        service.add = (component, props, options = {}) => {
            let running = false;
            const userOnRemove = options.onRemove;
            return add(component, props, {
                ...options,
                onRemove() {
                    if (running) {
                        return;
                    }
                    running = true;
                    try {
                        userOnRemove?.();
                    } finally {
                        running = false;
                    }
                },
            });
        };
        return service;
    },
});

patch(dialogService, {
    start() {
        const service = super.start(...arguments);
        const add = service.add.bind(service);
        service.add = (dialogClass, props, options = {}) => {
            const entry = { el: null, removed: false };
            pendingBinds.push(entry);
            const userOnClose = options.onClose;
            const remove = add(dialogClass, props, {
                ...options,
                onClose() {
                    const wasRoot = entry.el?.classList.contains("kv-timesheet-shift-root");
                    // A shift dialog can outlive the timesheet field that
                    // opened it. Its onClose then calls an ORM service bound
                    // to the destroyed component, which Odoo 19 rejects with
                    // "Component is destroyed". Odoo calls this callback
                    // without catching, so never let it reject.
                    Promise.resolve()
                        .then(() => userOnClose?.())
                        .catch(() => {});
                    if (wasRoot) {
                        refreshTimesheet();
                    }
                },
            });
            const close = () => {
                if (entry.removed) {
                    return;
                }
                bindPendingDialogs();
                if (keepShiftDepth > 0 && !entry.el && shiftRootOpen()) {
                    const root = document.querySelector(".o_dialog.kv-timesheet-shift-root");
                    const owned = [...closers.keys()].some((other) => other !== entry && other.el === root);
                    if (root && !owned) {
                        entry.el = root;
                    }
                }
                if (shouldKeepOpenShiftDialog(keepShiftDepth, entry.el?.className || "")) {
                    return;
                }
                entry.removed = true;
                closers.delete(entry);
                const wasRoot = Boolean(entry.el?.classList.contains("kv-timesheet-shift-root"));
                if (wasRoot) {
                    rootClosing = true;
                }
                try {
                    remove();
                } finally {
                    if (wasRoot) {
                        queueMicrotask(() => {
                            rootClosing = false;
                        });
                    }
                }
                if (shouldReloadOpenShift(shiftRootOpen(), wasRoot)) {
                    reloadOpenShiftForm();
                    refreshTimesheet();
                }
            };
            closers.set(entry, close);
            queueMicrotask(bindPendingDialogs);
            window.requestAnimationFrame(() => {
                bindPendingDialogs();
                window.requestAnimationFrame(bindPendingDialogs);
            });
            return close;
        };
        return service;
    },
});

patch(actionService, {
    start() {
        const service = super.start(...arguments);
        const doActionButton = service.doActionButton.bind(service);
        service.doActionButton = async function (params, options) {
            const stack = isStackedShiftButton(params?.name) && shiftRootOpen();
            if (stack) {
                keepShiftDepth++;
            }
            try {
                return await doActionButton(params, options);
            } finally {
                if (stack) {
                    dockTimesheetShiftDialog();
                    keepShiftDepth--;
                    const wizardOpen = document.querySelector(
                        ".o_dialog.kv-timesheet-shift-dialog:not(.kv-timesheet-shift-root)"
                    );
                    if (!wizardOpen) {
                        reloadOpenShiftForm();
                        refreshTimesheet();
                    }
                }
            }
        };
        return service;
    },
});

patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        const context = {
            ...(this.model?.config?.context || {}),
            ...(this.props.context || {}),
        };
        const fromTimesheet = this.props.resModel === "hr.attendance" && context.kv_timesheet_shift;
        if (!fromTimesheet) {
            return;
        }
        shiftFormController = this;
        onWillDestroy(() => {
            if (shiftFormController === this) {
                shiftFormController = null;
            }
        });
    },
});
