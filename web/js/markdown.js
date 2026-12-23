/* Lorewick — safe markdown renderer for story replies.

   Escape-first design: every character is HTML-escaped BEFORE any markup is
   applied, and only a fixed set of tags is ever emitted (p, br, strong, em,
   code, pre, blockquote, ul, ol, li, hr). No links, no images, no raw HTML —
   model output can never inject scripts or navigation into the page.

   Supports what literary prose actually uses: paragraphs, *emphasis*,
   **strong**, > quotes, - lists, `code`, ``` blocks, --- separators. */

export function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function renderMarkdown(src) {
  const lines = String(src ?? "")
    .replace(/\r\n?/g, "\n")
    .split("\n");
  const out = [];
  let para = []; // collected paragraph lines
  let list = null; // {type: "ul"|"ol", items: []}
  let quote = []; // collected blockquote lines
  let code = null; // code block lines (inside ```)

  const flushPara = () => {
    if (para.length) {
      out.push("<p>" + inline(para.map(esc).join("<br>")) + "</p>");
      para = [];
    }
  };
  const flushList = () => {
    if (list) {
      out.push(
        `<${list.type}>` +
          list.items.map((it) => "<li>" + inline(esc(it)) + "</li>").join("") +
          `</${list.type}>`,
      );
      list = null;
    }
  };
  const flushQuote = () => {
    if (quote.length) {
      out.push("<blockquote>" + inline(quote.map(esc).join("<br>")) + "</blockquote>");
      quote = [];
    }
  };
  const flushAll = () => {
    flushPara();
    flushList();
    flushQuote();
  };

  for (const raw of lines) {
    const line = raw; // escaping happens inside inline(), blocks match raw
    // fenced code block
    if (/^\s*```/.test(line)) {
      if (code === null) {
        flushAll();
        code = [];
      } else {
        out.push("<pre><code>" + esc(code.join("\n")) + "</code></pre>");
        code = null;
      }
      continue;
    }
    if (code !== null) {
      code.push(line);
      continue;
    }

    const t = line.trim();
    if (!t) {
      flushAll();
      continue;
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(t)) {
      flushAll();
      out.push("<hr>");
      continue;
    }
    if (t.startsWith("&gt;") || t.startsWith(">")) {
      flushPara();
      flushList();
      quote.push(t.replace(/^>\s?/, ""));
      continue;
    }
    const mUl = match(/^[-*+]\s+(.*)$/, t);
    const mOl = match(/^(\d+)[.)]\s+(.*)$/, t);
    if (mUl || mOl) {
      flushPara();
      flushQuote();
      const type = mUl ? "ul" : "ol";
      const item = mUl ? mUl[1] : mOl[2];
      if (!list || list.type !== type) {
        flushList();
        list = { type, items: [] };
      }
      list.items.push(item);
      continue;
    }
    flushList();
    flushQuote();
    para.push(line);
  }
  if (code !== null) {
    // unterminated fence — render what we have
    out.push("<pre><code>" + esc(code.join("\n")) + "</code></pre>");
  }
  flushAll();
  return out.join("\n");
}

function match(re, s) {
  const m = s.match(re);
  return m;
}

// Inline pass on ALREADY-ESCAPED text: only fixed tags are produced.
function inline(s) {
  // protect `code` spans from the emphasis rules
  const codes = [];
  s = s.replace(/`([^`]+)`/g, (_, c) => {
    codes.push(c);
    // Private-use sentinel: never appears in normal user/model prose, and
    // unlike \u0000 it is not a control character (ESLint no-control-regex).
    return "\uE000" + (codes.length - 1) + "\uE000";
  });
  s = s
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/__([^_]+)__/g, "<strong>$1</strong>")
    .replace(/\*([^*\n]+)\*/g, "<em>$1</em>")
    .replace(/(^|[\s(])_([^_\n]+)_(?=[\s.,!?;:)]|$)/g, "$1<em>$2</em>");
  s = s.replace(/\uE000(\d+)\uE000/g, (_, i) => "<code>" + codes[+i] + "</code>");
  return s;
}

/* Plain-text variant for user messages and previews (no markup at all). */
export function renderPlain(src) {
  return esc(src).replace(/\n/g, "<br>");
}
