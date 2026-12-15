/** @odoo-module **/

import { ImageField, imageField } from "@web/views/fields/image/image_field";
import { useFileViewer } from "@web/core/file_viewer/file_viewer_hook";
import { registry } from "@web/core/registry";

export class PunchPhotoField extends ImageField {
    static template = "hr_attendance_portal.PunchPhotoField";
    static props = {
        ...ImageField.props,
        restricted: { type: Boolean, optional: true },
    };

    setup() {
        super.setup();
        this.fileViewer = useFileViewer();
    }

    get restricted() {
        return Boolean(this.props.restricted);
    }

    get fromTimesheet() {
        return Boolean(this.props.record.context && this.props.record.context.kv_timesheet_shift);
    }

    get frameWidth() {
        return this.fromTimesheet ? 360 : this.props.width;
    }

    get frameHeight() {
        return this.fromTimesheet ? 270 : this.props.height;
    }

    get sizeStyle() {
        const width = this.frameWidth;
        const height = this.frameHeight;
        let style = "";
        if (width) {
            style += `max-width: ${width}px;`;
            if (!height) {
                style += "height: auto; max-height: 100%;";
            }
        }
        if (height) {
            style += `max-height: ${height}px;`;
            if (!width) {
                style += "width: auto; max-width: 100%;";
            }
        }
        if (this.fromTimesheet) {
            style += "width: 360px; height: 270px; object-fit: contain;";
        }
        return style;
    }

    onPunchPhotoClick() {
        if (
            this.restricted ||
            !this.props.record.data[this.props.name] ||
            !this.state.isValid
        ) {
            return;
        }
        const url = this.getUrl(this.props.previewImage || this.props.name);
        this.fileViewer.open({
            displayName: this.imgAlt || "Punch photo",
            downloadUrl: url,
            defaultSource: url,
            isImage: true,
            isViewable: true,
        });
    }
}

export const punchPhotoField = {
    ...imageField,
    component: PunchPhotoField,
    extractProps: (params) => ({
        ...imageField.extractProps(params),
        restricted: Boolean(params.options && params.options.restricted),
    }),
};

registry.category("fields").add("punch_photo", punchPhotoField);
