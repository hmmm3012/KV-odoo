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

export function renderMarkdown(source) {
    const escaped = escapeHtml(source).replace(/\r\n?/g, "\n");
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
        html.push(`<pre><code>${codeLines.join("\n")}</code></pre>`);
        codeLines = [];
        inCodeBlock = false;
    };

    for (const line of lines) {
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

        const heading = line.match(/^\s{0,3}(#{1,3})\s+(.+?)\s*#*\s*$/);
        if (heading) {
            flushParagraph();
            closeList();
            const level = heading[1].length;
            html.push(`<h${level}>${renderInline(heading[2])}</h${level}>`);
            continue;
        }

        const unordered = line.match(/^\s*-\s+(.+)$/);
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
