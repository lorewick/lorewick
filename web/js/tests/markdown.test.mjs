/* P1-04: markdown.js unit tests — the escape-first contract.
   Run: node --test web/js/tests/ */

import test from "node:test";
import assert from "node:assert/strict";
import { esc, renderMarkdown, renderPlain } from "../markdown.js";

test("esc escapes every dangerous character", () => {
  assert.equal(esc(`<script>"&'`), "&lt;script&gt;&quot;&amp;&#39;");
});

test("esc survives null/undefined", () => {
  assert.equal(esc(null), "");
  assert.equal(esc(undefined), "");
});

test("raw HTML in model output is never emitted", () => {
  const out = renderMarkdown('<img src=x onerror="alert(1)">');
  assert.ok(!out.includes("<img"), "no raw <img> tag");
  // the words remain as inert escaped text — never as a live tag/attribute
  assert.ok(out.includes("&lt;img"), "escaped instead");
  assert.ok(!/<[^>]*(img|script|onerror)[^>]*>/i.test(out.replace(/<\/?p>/g, "")),
    "no live tag with img/script/onerror");
});

test("<script> tag is escaped, not executed", () => {
  const out = renderMarkdown("line\n<script>alert(1)</script>\nmore");
  assert.ok(!out.includes("<script"), "no script tag");
  assert.ok(out.includes("&lt;script&gt;"), "escaped");
});

test("links are not produced (no anchors ever)", () => {
  const out = renderMarkdown('[click](http://evil.com) http://x.com');
  assert.ok(!out.includes("<a"), "no anchor tags");
});

test("paragraphs and line breaks", () => {
  const out = renderMarkdown("first line\nsecond line\n\nnew para");
  assert.match(out, /<p>first line<br>second line<\/p>/);
  assert.match(out, /<p>new para<\/p>/);
  assert.equal(out.match(/<p>/g).length, 2);
});

test("bold and emphasis", () => {
  const out = renderMarkdown("**strong** and *em* and __also strong__");
  assert.match(out, /<strong>strong<\/strong>/);
  assert.match(out, /<em>em<\/em>/);
  assert.match(out, /<strong>also strong<\/strong>/);
});

test("inline code is protected from emphasis", () => {
  const out = renderMarkdown("use `a*b` here");
  assert.match(out, /<code>a\*b<\/code>/);
});

test("fenced code block escapes its content", () => {
  const out = renderMarkdown("```\n<b>raw</b>\n```");
  assert.match(out, /<pre><code>&lt;b&gt;raw&lt;\/b&gt;<\/code><\/pre>/);
});

test("unterminated fence still renders as code", () => {
  const out = renderMarkdown("```\nno closing fence");
  assert.match(out, /<pre><code>no closing fence<\/code><\/pre>/);
});

test("unordered and ordered lists", () => {
  const ul = renderMarkdown("- one\n- two");
  assert.match(ul, /<ul><li>one<\/li><li>two<\/li><\/ul>/);
  const ol = renderMarkdown("1. first\n2. second");
  assert.match(ol, /<ol><li>first<\/li><li>second<\/li><\/ol>/);
});

test("blockquote", () => {
  const out = renderMarkdown("> quoted <text>");
  assert.match(out, /<blockquote>quoted &lt;text&gt;<\/blockquote>/);
});

test("hr separator", () => {
  assert.match(renderMarkdown("a\n\n---\n\nb"), /<hr>/);
});

test("empty input renders empty", () => {
  assert.equal(renderMarkdown(""), "");
  assert.equal(renderMarkdown(null), "");
});

test("renderPlain escapes everything, keeps line breaks", () => {
  const out = renderPlain('<b>a</b>\nb');
  assert.equal(out, "&lt;b&gt;a&lt;/b&gt;<br>b");
});
