/** @odoo-module **/

const ESCAPE_MAP = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#x27;",
};

export function escapeHtml(value) {
    return String(value ?? "")
        .replace(/\u0000/g, "")
        .replace(/[&<>"']/g, (char) => ESCAPE_MAP[char]);
}

export function stripTrailingEnvelope(source) {
    const text = String(source ?? "");
    const marker = /\{"(?:text|context_summary)"/g;
    let cutIndex = -1;
    let match;
    while ((match = marker.exec(text)) !== null) {
        const previous = match.index > 0 ? text[match.index - 1] : "";
        if (!previous || /\s/.test(previous)) {
            cutIndex = match.index;
        }
    }
    if (cutIndex === -1) {
        return text;
    }
    const lines = text.slice(0, cutIndex).split("\n");
    while (lines.length) {
        const lastLine = lines[lines.length - 1];
        if (!lastLine.trim() || /^\s*```[^\s`]*\s*$/.test(lastLine)) {
            lines.pop();
        } else {
            break;
        }
    }
    return lines.join("\n").replace(/\s+$/, "");
}

function splitTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) {
        trimmed = trimmed.slice(1);
    }
    if (trimmed.endsWith("|")) {
        trimmed = trimmed.slice(0, -1);
    }
    return trimmed.split("|").map((cell) => cell.trim());
}

function isTableSeparator(line) {
    const trimmed = line.trim();
    if (!trimmed.includes("|") || !trimmed.includes("-")) {
        return false;
    }
    const cells = splitTableRow(trimmed);
    return cells.length > 0 && cells.every((cell) => /^:?-+:?$/.test(cell));
}

function applyEmphasis(escapedText) {
    return escapedText
        .replace(/\*\*([^\n]+?)\*\*/g, "<strong>$1</strong>")
        .replace(/__([^\n]+?)__/g, "<strong>$1</strong>")
        .replace(/\*([^\n*]+?)\*/g, "<em>$1</em>");
}

function renderInline(escapedText) {
    const tokens = [];
    const stash = (html) => {
        const key = `\u0000${tokens.length}\u0000`;
        tokens.push(html);
        return key;
    };
    const restore = (value) => {
        let output = value;
        for (let pass = 0; pass <= tokens.length; pass++) {
            const next = output.replace(
                /\u0000(\d+)\u0000/g,
                (_, index) => tokens[Number(index)] ?? ""
            );
            if (next === output) {
                break;
            }
            output = next;
        }
        return output;
    };

    let text = escapedText;

    // Inline code first so its contents are never parsed as Markdown.
    text = text.replace(/`([^`\n]+)`/g, (_, code) => stash(`<code>${code}</code>`));

    // Markdown links [label](https://...) and bare http(s) URLs.
    text = text.replace(
        /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<]+)/gi,
        (match, label, markdownUrl, bareUrl) => {
            let url = markdownUrl || bareUrl || "";
            let trailing = "";
            if (!markdownUrl) {
                const trailingMatch = url.match(/[),.;:!?]+$/);
                if (trailingMatch) {
                    trailing = trailingMatch[0];
                    url = url.slice(0, -trailing.length);
                }
            }
            if (!/^https?:\/\//i.test(url)) {
                return match;
            }
            const anchorLabel = markdownUrl ? applyEmphasis(label) : url;
            const link = `<a href="${url}" target="_blank" rel="noopener noreferrer">${anchorLabel}</a>`;
            return stash(link) + trailing;
        }
    );

    text = applyEmphasis(text);
    return restore(text);
}

function splitRunOnItems(source) {
    return String(source ?? "")
        .replace(/\r\n?/g, "\n")
        .split("\n")
        .map((line) => {
            const trimmed = line.trim();
            if (!trimmed) {
                return "";
            }
            const warningParts = trimmed.split(/(?=⚠)/).map((part) => part.trim()).filter(Boolean);
            if (warningParts.length > 1) {
                return warningParts.map((part) => (part.startsWith("- ") ? part : `- ${part}`)).join("\n");
            }
            const semi = trimmed.split(/\s*;\s*/).map((part) => part.trim()).filter(Boolean);
            if (semi.length >= 3 && semi.every((part) => part.length < 180)) {
                return semi.map((part) => (part.startsWith("- ") ? part : `- ${part}`)).join("\n");
            }
            return line;
        })
        .join("\n");
}

export function renderMarkdown(source) {
    const escaped = escapeHtml(splitRunOnItems(stripTrailingEnvelope(source))).replace(/\r\n?/g, "\n");
    const lines = escaped.split("\n");
    const html = [];
    let paragraph = [];
    let listType = null;
    let inCodeBlock = false;
    let codeLines = [];

    const flushParagraph = () => {
        if (paragraph.length) {
            html.push(`<p>${paragraph.map(renderInline).join("<br>")}</p>`);
            paragraph = [];
        }
    };
    const closeList = () => {
        if (listType) {
            html.push(`</${listType}>`);
            listType = null;
        }
    };
    const openList = (type) => {
        if (listType !== type) {
            closeList();
            html.push(`<${type}>`);
            listType = type;
        }
    };
    const flushCodeBlock = () => {
        const content = codeLines.join("\n");
        if (content.trim()) {
            html.push(`<pre><code>${content}</code></pre>`);
        }
        codeLines = [];
        inCodeBlock = false;
    };
    const renderTable = (headerLine, bodyLines) => {
        const headerCells = splitTableRow(headerLine);
        const columnCount = headerCells.length;
        const renderRow = (cells, tag) => {
            const renderedCells = [];
            for (let column = 0; column < columnCount; column++) {
                renderedCells.push(`<${tag}>${renderInline(cells[column] ?? "")}</${tag}>`);
            }
            return `<tr>${renderedCells.join("")}</tr>`;
        };
        const table = [`<table><thead>${renderRow(headerCells, "th")}</thead>`];
        if (bodyLines.length) {
            table.push(
                `<tbody>${bodyLines.map((cells) => renderRow(cells, "td")).join("")}</tbody>`
            );
        }
        table.push("</table>");
        return table.join("");
    };

    for (let index = 0; index < lines.length; index++) {
        const line = lines[index];
        if (/^\s*```/.test(line)) {
            if (inCodeBlock) {
                flushCodeBlock();
            } else {
                flushParagraph();
                closeList();
                inCodeBlock = true;
                codeLines = [];
            }
            continue;
        }
        if (inCodeBlock) {
            codeLines.push(line);
            continue;
        }
        if (!line.trim()) {
            flushParagraph();
            closeList();
            continue;
        }

        if (
            line.includes("|") &&
            index + 1 < lines.length &&
            isTableSeparator(lines[index + 1]) &&
            splitTableRow(line).length === splitTableRow(lines[index + 1]).length
        ) {
            flushParagraph();
            closeList();
            const bodyLines = [];
            let nextIndex = index + 2;
            while (nextIndex < lines.length) {
                const rowLine = lines[nextIndex];
                if (
                    !rowLine.trim() ||
                    !rowLine.includes("|") ||
                    /^\s*```/.test(rowLine)
                ) {
                    break;
                }
                bodyLines.push(splitTableRow(rowLine));
                nextIndex++;
            }
            html.push(renderTable(line, bodyLines));
            index = nextIndex - 1;
            continue;
        }

        const heading = line.match(/^\s{0,3}(#{1,3})\s+(.+?)\s*#*\s*$/);
        if (heading) {
            flushParagraph();
            closeList();
            const level = heading[1].length;
            html.push(`<h${level}>${renderInline(heading[2])}</h${level}>`);
            continue;
        }

        const unordered = line.match(/^\s*(?:[-*•–])\s+(.+)$/);
        if (unordered) {
            flushParagraph();
            openList("ul");
            html.push(`<li>${renderInline(unordered[1])}</li>`);
            continue;
        }

        const ordered = line.match(/^\s*\d+\.\s+(.+)$/);
        if (ordered) {
            flushParagraph();
            openList("ol");
            html.push(`<li>${renderInline(ordered[1])}</li>`);
            continue;
        }

        closeList();
        paragraph.push(line);
    }

    if (inCodeBlock) {
        flushCodeBlock();
    }
    flushParagraph();
    closeList();
    return html.join("");
}

export function renderAssistantMarkdown(source) {
    const text = stripTrailingEnvelope(source).replace(/\bproposals?\b/gi, "đề xuất");
    return renderMarkdown(text);
}
