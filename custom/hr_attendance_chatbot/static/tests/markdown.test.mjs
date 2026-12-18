import assert from "node:assert/strict";
import { renderMarkdown } from "../src/attendance_chat/markdown.js";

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

console.log(`${passed} markdown tests passed`);
