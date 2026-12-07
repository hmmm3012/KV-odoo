/** @odoo-module **/

import { localization } from "@web/core/l10n/localization";

/**
 * Odoo draws date fields with Luxon's medium locale format, not ``res.lang.date_format``.
 * For vi-VN that medium format is ``d MMM``, and the current year is omitted, so
 * 24 September 2026 is shown as "24 thg 9". ``%d/%m/%Y`` is already stored; this
 * patch makes the web client print that numeric format instead.
 */
const VERBAL_MONTHS = new Set(["short", "long", "narrow"]);
const originalToLocaleString = luxon.DateTime.prototype.toLocaleString;

function isVietnameseLocale(dateTime, opts) {
    const specified =
        (opts && opts.locale) || dateTime.locale || luxon.Settings.defaultLocale || "";
    const locale = String(specified).toLowerCase().replaceAll("_", "-");
    return locale === "vi" || locale.startsWith("vi-");
}

function usesVerbalMonth(formatOpts) {
    return Boolean(
        formatOpts &&
            typeof formatOpts === "object" &&
            formatOpts.day &&
            VERBAL_MONTHS.has(formatOpts.month)
    );
}

function readLocalization() {
    try {
        if (!localization.dateFormat) {
            return null;
        }
        return {
            dateFormat: localization.dateFormat,
            timeFormat: localization.timeFormat || "",
        };
    } catch {
        return null;
    }
}

function withoutSeconds(timeFormat) {
    return timeFormat.replace(":ss", "").replace(":s", "").replace(/\s+/g, " ").trim();
}

luxon.DateTime.prototype.toLocaleString = function kvNumericToLocaleString(formatOpts, opts) {
    if (!this.isValid || !usesVerbalMonth(formatOpts) || !isVietnameseLocale(this, opts)) {
        return originalToLocaleString.call(this, formatOpts, opts);
    }
    const formats = readLocalization();
    if (!formats) {
        return originalToLocaleString.call(this, formatOpts, opts);
    }
    let pattern = formats.dateFormat;
    if (formatOpts.hour || formatOpts.minute) {
        const timePattern = formatOpts.second
            ? formats.timeFormat
            : withoutSeconds(formats.timeFormat);
        if (timePattern) {
            pattern = `${pattern} ${timePattern}`.trim();
        }
    }
    return this.toFormat(pattern, { numberingSystem: "latn" });
};
