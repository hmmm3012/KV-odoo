/** @odoo-module **/

import { Component, markup, onMounted, useRef, useState } from "@odoo/owl";
import { rpc } from "@web/core/network/rpc";
import { _t } from "@web/core/l10n/translation";
import { session } from "@web/session";
import { useService } from "@web/core/utils/hooks";
import { renderAssistantMarkdown as renderAssistantMarkdownHtml } from "./markdown";

const MAX_COMPOSER_HEIGHT = 192;

export class AttendanceChat extends Component {
    static template = "hr_attendance_chatbot.AttendanceChat";
    static props = {};

    setup() {
        const chatInfo = session.attendance_chatbot || {};
        this.notification = useService("notification");
        this.messagesRef = useRef("messages");
        this.draftRef = useRef("draft");
        this._scrollTimer = null;
        this.state = useState({
            open: false,
            enabled: Boolean(chatInfo.enabled),
            offlineReason: chatInfo.offline_reason || _t("Trợ lý không khả dụng."),
            messages: [],
            pendingProposals: [],
            draft: "",
            loading: false,
            busy: false,
            confirmingClear: false,
        });
        onMounted(() => {
            if (this.state.enabled) {
                void this.refreshHistory();
            }
        });
    }

    renderAssistantMarkdown(body) {
        return markup(renderAssistantMarkdownHtml(body ?? ""));
    }

    _applyHistory(data) {
        const messages = data.messages || [];
        const linked = new Set(
            messages.filter((m) => m.proposal).map((m) => m.proposal.id)
        );
        this.state.messages = messages;
        this.state.pendingProposals = (data.pending_proposals || []).filter(
            (p) => p.state === "pending" && !linked.has(p.id)
        );
    }

    async refreshHistory() {
        this.state.loading = true;
        try {
            const data = await rpc("/attendance_chatbot/history");
            this._applyHistory(data);
            this._scrollToBottom();
        } catch (error) {
            this.notification.add(error?.message || _t("Không tải được hội thoại."), {
                type: "danger",
            });
        } finally {
            this.state.loading = false;
        }
    }

    _scrollToBottom() {
        const el = this.messagesRef.el;
        if (el) {
            el.scrollTop = el.scrollHeight;
        }
    }

    onMessagesScroll() {
        const el = this.messagesRef.el;
        if (!el) {
            return;
        }
        el.classList.add("o_scrolling");
        if (this._scrollTimer) {
            clearTimeout(this._scrollTimer);
        }
        this._scrollTimer = setTimeout(() => {
            el.classList.remove("o_scrolling");
            this._scrollTimer = null;
        }, 800);
    }

    toggle() {
        this.state.open = !this.state.open;
        if (!this.state.open) {
            this.state.confirmingClear = false;
        }
        if (this.state.open && this.state.enabled) {
            void this.refreshHistory();
        }
    }

    onAskClear() {
        if (!this.state.messages.length || this.state.busy) {
            return;
        }
        this.state.confirmingClear = true;
    }

    onCancelClear() {
        this.state.confirmingClear = false;
    }

    async onClearMessages() {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            const data = await rpc("/attendance_chatbot/clear");
            this._applyHistory(data);
            this.state.confirmingClear = false;
            this._scrollToBottom();
        } catch (error) {
            this.notification.add(error?.message || _t("Không xoá được hội thoại."), {
                type: "danger",
            });
        } finally {
            this.state.busy = false;
        }
    }

    async onSend() {
        const text = (this.state.draft || "").trim();
        if (!text || this.state.busy) {
            return;
        }
        this.state.busy = true;
        this.state.draft = "";
        this._resetDraftHeight();
        try {
            const data = await rpc("/attendance_chatbot/message", { text });
            this._applyHistory(data);
            this._scrollToBottom();
        } catch (error) {
            this.notification.add(error?.message || _t("Gửi tin nhắn thất bại."), {
                type: "danger",
            });
        } finally {
            this.state.busy = false;
        }
    }

    onQuickAsk(text) {
        if (this.state.busy) {
            return;
        }
        this.state.draft = text;
        void this.onSend();
    }

    onDraftInput() {
        this._autoGrow();
    }

    _autoGrow() {
        const el = this.draftRef.el;
        if (!el) {
            return;
        }
        el.style.height = "auto";
        const height = Math.min(el.scrollHeight, MAX_COMPOSER_HEIGHT);
        el.style.height = `${height}px`;
        el.style.overflowY = el.scrollHeight > MAX_COMPOSER_HEIGHT ? "auto" : "hidden";
    }

    _resetDraftHeight() {
        const el = this.draftRef.el;
        if (el) {
            el.style.height = "";
            el.style.overflowY = "hidden";
        }
    }

    onKeydown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
            ev.preventDefault();
            void this.onSend();
        }
    }

    async onConfirm(proposalId) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            await rpc("/attendance_chatbot/confirm", { proposal_id: proposalId });
            await this.refreshHistory();
            this.notification.add(_t("Đã xác nhận thay đổi."), { type: "success" });
        } catch (error) {
            await this.refreshHistory();
            this.notification.add(error?.message || _t("Xác nhận thất bại."), {
                type: "danger",
            });
        } finally {
            this.state.busy = false;
        }
    }

    async onDismiss(proposalId) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            const data = await rpc("/attendance_chatbot/dismiss", { proposal_id: proposalId });
            this._applyHistory(data);
            this._scrollToBottom();
        } catch (error) {
            this.notification.add(error?.message || _t("Không hủy được đề xuất."), {
                type: "danger",
            });
        } finally {
            this.state.busy = false;
        }
    }
}
