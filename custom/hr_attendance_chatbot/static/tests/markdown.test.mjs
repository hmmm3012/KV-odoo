import assert from "node:assert/strict";
import {
    renderAssistantMarkdown,
    renderMarkdown,
    stripTrailingEnvelope,
} from "../src/attendance_chat/markdown.js";

let passed = 0;
function test(name, fn) {
    fn();
    passed += 1;
    console.log(`ok - ${name}`);
}

test("renders bold, italic and inline code", () => {
    assert.equal(
        renderMarkdown("**đậm** và __cũng đậm__ và *nghiêng* và `mã`"),
        "<p><strong>đậm</strong> và <strong>cũng đậm</strong> và <em>nghiêng</em> và <code>mã</code></p>"
    );
});

test("renders paragraphs, line breaks, headings, lists and fenced code", () => {
    const html = renderMarkdown(
        "# Tiêu đề\n\nDòng một\nDòng hai\n\n- Mục A\n- Mục B\n\n1. Một\n2. Hai\n\n```js\nconst x = **1**;\n```"
    );
    assert.equal(
        html,
        [
            "<h1>Tiêu đề</h1>",
            "<p>Dòng một<br>Dòng hai</p>",
            "<ul><li>Mục A</li><li>Mục B</li></ul>",
            "<ol><li>Một</li><li>Hai</li></ol>",
            "<pre><code>const x = **1**;</code></pre>",
        ].join("")
    );
});

test("supports #, ## and ### headings", () => {
    assert.equal(
        renderMarkdown("# A\n## B\n### C"),
        "<h1>A</h1><h2>B</h2><h3>C</h3>"
    );
});

test("escapes raw HTML before rendering Markdown", () => {
    const html = renderMarkdown("<script>alert(1)</script> **<b>x</b>**");
    assert.ok(!html.includes("<script"));
    assert.ok(!html.includes("<b>"));
    assert.ok(html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
    assert.ok(html.includes("<strong>&lt;b&gt;x&lt;/b&gt;</strong>"));
});

test("renders http and https links only", () => {
    assert.equal(
        renderMarkdown("[Odoo](https://www.odoo.com?a=1&b=2)"),
        '<p><a href="https://www.odoo.com?a=1&amp;b=2" target="_blank" rel="noopener noreferrer">Odoo</a></p>'
    );
    assert.equal(
        renderMarkdown("http://example.com/path"),
        '<p><a href="http://example.com/path" target="_blank" rel="noopener noreferrer">http://example.com/path</a></p>'
    );
});

test("does not turn javascript: links into anchors", () => {
    const html = renderMarkdown("[bấm](javascript:alert(1))");
    assert.ok(!html.includes("<a "));
    assert.ok(!html.includes("href="));
    assert.ok(html.includes("javascript:alert(1)"));
});

test("does not parse Markdown inside code spans or fenced blocks", () => {
    assert.equal(
        renderMarkdown("`**không đậm**`\n\n```\n<script>x</script> **no**\n```"),
        "<p><code>**không đậm**</code></p><pre><code>&lt;script&gt;x&lt;/script&gt; **no**</code></pre>"
    );
});

test("escapes quotes in markdown link URLs", () => {
    const html = renderMarkdown('[x](https://example.com/"onmouseover="alert(1))');
    assert.ok(!html.includes('" onmouseover="'));
    assert.ok(html.includes("&quot;onmouseover=&quot;"));
});

test("renders a GitHub-style two-column pipe table", () => {
    assert.equal(
        renderMarkdown(
            "| Hạng mục | Giờ |\n| --- | --- |\n| Vào ca | 08:00 |\n| Ra ca | 17:30 |"
        ),
        [
            "<table>",
            "<thead><tr><th>Hạng mục</th><th>Giờ</th></tr></thead>",
            "<tbody><tr><td>Vào ca</td><td>08:00</td></tr>",
            "<tr><td>Ra ca</td><td>17:30</td></tr></tbody>",
            "</table>",
        ].join("")
    );
});

test("does not treat the table separator row as a body row", () => {
    const html = renderMarkdown("| A | B |\n| --- | --- |\n| 1 | 2 |");
    assert.ok(!html.includes("<td>---</td>"));
    assert.equal((html.match(/<tr>/g) || []).length, 2);
    assert.equal((html.match(/<td>/g) || []).length, 2);
});

test("renders inline emphasis and code inside table cells after escaping", () => {
    const html = renderMarkdown(
        "| Trạng thái | Ghi chú |\n| --- | --- |\n| **Đúng giờ** | *Không* trễ và `mã` <b>x</b> |"
    );
    assert.ok(html.includes("<td><strong>Đúng giờ</strong></td>"));
    assert.ok(html.includes("<td><em>Không</em> trễ và <code>mã</code> &lt;b&gt;x&lt;/b&gt;</td>"));
    assert.ok(!html.includes("<b>"));
});

test("leaves pipe text that is not a table as ordinary text", () => {
    assert.equal(
        renderMarkdown("a | b\nc | d"),
        "<p>a | b<br>c | d</p>"
    );
});

test("removes a trailing agent JSON envelope before rendering", () => {
    assert.equal(
        renderMarkdown('Bảng công hôm nay\n{"text": "xin chào"}'),
        "<p>Bảng công hôm nay</p>"
    );
    assert.equal(
        renderAssistantMarkdown(
            'Tổng kết\n{"context_summary": "abc", "text": "bị cắt'
        ),
        "<p>Tổng kết</p>"
    );
    assert.equal(stripTrailingEnvelope('Chỉ có văn bản'), "Chỉ có văn bản");
});

test("drops a trailing fence after the envelope cut and renders no pre", () => {
    const html = renderMarkdown(
        'Bảng công hôm nay\n```json\n{"text": "xin chào"}'
    );
    assert.equal(html, "<p>Bảng công hôm nay</p>");
    assert.ok(!html.includes("<pre"));
    assert.equal(
        renderMarkdown('Bảng công hôm nay\n```\n{"context_summary": "abc"}'),
        "<p>Bảng công hôm nay</p>"
    );
    assert.equal(
        stripTrailingEnvelope('Bảng công hôm nay\n```json\n{"text": "abc"}'),
        "Bảng công hôm nay"
    );
});

test("keeps a real code block that has content", () => {
    assert.equal(
        renderMarkdown('Xem mã\n```js\nconst x = 1;\n```\n{"text": "xong"}'),
        "<p>Xem mã</p><pre><code>const x = 1;</code></pre>"
    );
    assert.equal(
        renderMarkdown("```\n```"),
        ""
    );
});

test("renders bullet lists that use •, *, or an en dash", () => {
    assert.equal(
        renderMarkdown("• Nguyễn Văn A: 8,0 giờ\n• Trần Thị B: thiếu giờ ra"),
        "<ul><li>Nguyễn Văn A: 8,0 giờ</li><li>Trần Thị B: thiếu giờ ra</li></ul>"
    );
    assert.equal(
        renderMarkdown("* Mục A\n* Mục B"),
        "<ul><li>Mục A</li><li>Mục B</li></ul>"
    );
    assert.equal(
        renderMarkdown("– Việc một\n– Việc hai"),
        "<ul><li>Việc một</li><li>Việc hai</li></ul>"
    );
    assert.equal(renderMarkdown("**đậm** vẫn đậm"), "<p><strong>đậm</strong> vẫn đậm</p>");
});

test("escapes raw HTML inside bullet lists", () => {
    const html = renderMarkdown("• <script>alert(1)</script>\n• **<b>x</b>**");
    assert.ok(!html.includes("<script"));
    assert.ok(!html.includes("<b>"));
    assert.ok(html.includes("<li>&lt;script&gt;alert(1)&lt;/script&gt;</li>"));
    assert.ok(html.includes("<li><strong>&lt;b&gt;x&lt;/b&gt;</strong></li>"));
});

test("splits run-on semicolon and warning lists into bullets", () => {
    const html = renderMarkdown(
        "⚠ Tăng ca cần duyệt: Huỳnh Anh Pha 12,0 giờ; Nguyễn Hoàng Việt 12,0 giờ; Nguyễn Thanh Hoàng 8,0 giờ"
    );
    assert.ok(html.includes("<ul>"));
    assert.equal((html.match(/<li>/g) || []).length, 3);
    assert.ok(!html.includes("<script"));
});

test("replaces standalone proposal words in assistant text with đề xuất", () => {
    assert.equal(
        renderAssistantMarkdown("Proposal này có 2 proposals. PROPOSAL xong."),
        "<p>đề xuất này có 2 đề xuất. đề xuất xong.</p>"
    );
    assert.equal(
        renderAssistantMarkdown("**Proposal** và `proposals`"),
        "<p><strong>đề xuất</strong> và <code>đề xuất</code></p>"
    );
    assert.equal(
        renderMarkdown("proposal proposals Proposal PROPOSALS"),
        "<p>proposal proposals Proposal PROPOSALS</p>"
    );
});

console.log(`${passed} markdown tests passed`);
