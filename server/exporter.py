"""Chat export. Builds a downloadable text artifact from history.

Pure functions, no I/O: the API layer passes the history/lorebook in and
returns the rendered string to the client, which triggers the browser
download. Supported scopes: the whole chat, model replies only, user
messages only. Supported formats: plain text, Markdown, JSON, HTML.
Role labels and headers follow the configured language (en/ru).
"""

import base64
import datetime
import html
import io
import json
import re
import uuid
import zipfile
from xml.sax.saxutils import escape as xml_escape

from . import locale_pack, stchat

SCOPES = ("full", "ai", "user")
FORMATS = ("txt", "md", "json", "html", "epub", "st")

_ROLE_LABEL = {
    "en": {"user": "You", "assistant": "Model"},
    "ru": {"user": "Вы", "assistant": "Модель"},
}
_TITLE = {
    "en": {
        "full": "Chat export",
        "ai": "Chat export — model replies only",
        "user": "Chat export — my messages only",
    },
    "ru": {
        "full": "Экспорт чата",
        "ai": "Экспорт чата — только ответы модели",
        "user": "Экспорт чата — только мои сообщения",
    },
}
_LB_HEADER = {
    "en": "Lorebook",
    "ru": "Лорбук",
}

for _code in locale_pack.LANGS:
    if _code in ("en", "ru"):
        continue
    _p = locale_pack.pack(_code)
    if _p:
        _ROLE_LABEL[_code] = {
            "user": _p.get("export_role_user", "You"),
            "assistant": _p.get("export_role_assistant", "Model"),
        }
        _TITLE[_code] = {
            "full": _p.get("export_title_full", "Chat export"),
            "ai": _p.get("export_title_ai", "Chat export — model replies only"),
            "user": _p.get("export_title_user", "Chat export — my messages only"),
        }
        _LB_HEADER[_code] = _p.get("export_lorebook", "Lorebook")


def _lang(cfg):
    return locale_pack.normalize((cfg or {}).get("lang", "en"))


def _filter(history, scope):
    if scope == "ai":
        return [m for m in history if m.get("role") == "assistant"]
    if scope == "user":
        return [m for m in history if m.get("role") == "user"]
    return list(history)


def _stamp(ts):
    """Epoch seconds -> 'YYYY-MM-DD HH:MM' local time (empty when missing)."""
    try:
        return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _safe_filename(name):
    name = re.sub(r"[^\w\u0400-\u04ff -]", "", str(name or "")).strip() or "chat"
    return name[:80]


def build_filename(profile_name, scope, fmt, when=None):
    """lorewick_<scope>_<date>.<ext> with the story name included."""
    when = when or datetime.date.today()
    date = when.strftime("%Y-%m-%d")
    base = f"{_safe_filename(profile_name)}_{scope}_{date}"
    ext = "jsonl" if fmt == "st" else fmt
    return f"lorewick_{base}.{ext}"


def _label_for(m, who):
    """Role label for one message; user turns use the frozen hero name if set."""
    if isinstance(m, dict) and m.get("role") == "user":
        hero = m.get("hero") if isinstance(m.get("hero"), dict) else None
        name = str((hero or {}).get("name") or "").strip()
        if name:
            return name
    return who.get((m or {}).get("role"), (m or {}).get("role", "?"))


def _header_lines(profile_name, scope, lang, count):
    who = {
        "user": _ROLE_LABEL[lang]["user"],
        "assistant": _ROLE_LABEL[lang]["assistant"],
    }
    lines = [_TITLE[lang][scope]]
    if profile_name:
        lines.append(f"{profile_name}")
    lines.append(
        f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} · {count} messages"
    )
    return lines, who


def _render_txt(msgs, who, profile_name, scope, lang, entries):
    out = ["\n".join(_header_lines(profile_name, scope, lang, len(msgs))[0]), ""]
    for m in msgs:
        label = _label_for(m, who)
        ts = _stamp(m.get("ts"))
        head = f"[{ts}] {label}:" if ts else f"{label}:"
        out.append(head)
        out.append(str(m.get("content", "")))
        out.append("")
    if entries:
        out.append("=" * 40)
        out.append(_LB_HEADER[lang])
        out.append("")
        for e in entries:
            out.append(f"## {e.get('title', '')}")
            keys = ", ".join(e.get("keys") or [])
            if keys:
                out.append(f"[{keys}]")
            out.append(str(e.get("content", "")))
            out.append("")
    return "\n".join(out).strip() + "\n"


def _render_md(msgs, who, profile_name, scope, lang, entries):
    head, _ = _header_lines(profile_name, scope, lang, len(msgs))
    out = [f"# {head[0]}", "", *[f"*{line}*  " for line in head[1:]], "", "---", ""]
    for m in msgs:
        label = _label_for(m, who)
        ts = _stamp(m.get("ts"))
        title = f"**{label}**" + (f" · {ts}" if ts else "")
        out.append(title)
        out.append("")
        out.append(str(m.get("content", "")))
        out.append("")
    if entries:
        out.append("---")
        out.append("")
        out.append(f"## {_LB_HEADER[lang]}")
        out.append("")
        for e in entries:
            out.append(f"### {e.get('title', '')}")
            keys = ", ".join(e.get("keys") or [])
            if keys:
                out.append(f"`{keys}`")
                out.append("")
            out.append(str(e.get("content", "")))
            out.append("")
    return "\n".join(out).strip() + "\n"


def _render_json(msgs, who, profile_name, scope, lang, entries):
    payload = {
        "app": "Lorewick",
        "exported": datetime.datetime.now().isoformat(timespec="seconds"),
        "profile": profile_name or None,
        "scope": scope,
        "count": len(msgs),
        "messages": [
            {
                "id": m.get("id"),
                "role": m.get("role"),
                "role_label": _label_for(m, who),
                "ts": m.get("ts"),
                "time": _stamp(m.get("ts")),
                "content": m.get("content", ""),
                **({k: m[k] for k in ("edited", "robot") if k in m}),
            }
            for m in msgs
        ],
    }
    if entries:
        payload["lorebook"] = [
            {
                "id": e.get("id"),
                "title": e.get("title"),
                "keys": e.get("keys") or [],
                "content": e.get("content", ""),
                "constant": bool(e.get("constant")),
                "tags": e.get("tags") or [],
            }
            for e in entries
        ]
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _render_html(msgs, who, profile_name, scope, lang, entries):
    head, _ = _header_lines(profile_name, scope, lang, len(msgs))
    e = html.escape
    parts = [
        "<!doctype html>",
        f'<html lang="{lang}">',
        "<head><meta charset='utf-8'>",
        f"<title>{e(head[0])}</title>",
        "<style>body{font-family:Georgia,serif;max-width:46em;margin:2em auto;padding:0 1em;"
        "background:#1e1e24;color:#ddd;line-height:1.55}h1{font-size:1.4em}"
        ".meta{color:#999;font-size:.85em;margin-bottom:2em}"
        ".msg{margin:0 0 1.2em;padding:.7em 1em;border-radius:.6em;white-space:pre-wrap}"
        ".user{background:#2c2c3a;border-left:3px solid #7a7aff}"
        ".assistant{background:#26262c;border-left:3px solid #b58ead}"
        ".who{font-size:.75em;color:#999;display:block;margin-bottom:.3em}"
        "hr{border:0;border-top:1px solid #444;margin:2em 0}</style></head><body>",
    ]
    parts.append(f"<h1>{e(head[0])}</h1>")
    parts.append(f"<div class='meta'>{e(' · '.join(head[1:]))}</div>")
    for m in msgs:
        role = m.get("role") if m.get("role") in ("user", "assistant") else "user"
        label = _label_for(m, who)
        ts = _stamp(m.get("ts"))
        who_line = e(label) + (f" · {e(ts)}" if ts else "")
        parts.append(
            f"<div class='msg {role}'><span class='who'>{who_line}</span>{e(str(m.get('content', '')))}</div>"
        )
    if entries:
        parts.append("<hr>")
        parts.append(f"<h1>{e(_LB_HEADER[lang])}</h1>")
        for entry in entries:
            parts.append(
                f"<div class='msg assistant'><span class='who'>{e(entry.get('title', ''))}</span>"
                f"{e(str(entry.get('content', '')))}</div>"
            )
    parts.append("</body></html>")
    return "\n".join(parts) + "\n"


def _xhtml_paragraphs(text):
    out = []
    for line in str(text or "").splitlines():
        out.append(f"<p>{xml_escape(line)}</p>")
    return "".join(out)


def _render_epub(msgs, who, profile_name, scope, lang, entries):
    """EPUB 3 archive (bytes): minimal OPF/nav/one XHTML chapter."""
    head, _ = _header_lines(profile_name, scope, lang, len(msgs))
    e = xml_escape
    title = head[0]
    meta_line = " · ".join(head[1:])
    lang_tag = lang if lang in locale_pack.LANGS else "en"
    identifier = "urn:uuid:" + str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"lorewick:{profile_name}:{title}:{scope}")
    )
    modified = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang_tag}" lang="{lang_tag}">',
        f'<head><meta charset="utf-8"/><title>{e(title)}</title>'
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>',
        "<body>",
        f"<h1>{e(title)}</h1>",
        f'<p class="meta">{e(meta_line)}</p>',
    ]
    for m in msgs:
        role = m.get("role") if m.get("role") in ("user", "assistant") else "user"
        label = _label_for(m, who)
        ts = _stamp(m.get("ts"))
        who_line = label + (f" · {ts}" if ts else "")
        parts.append(f'<div class="msg {role}">')
        parts.append(f'<p class="who">{e(who_line)}</p>')
        parts.append(_xhtml_paragraphs(m.get("content", "")))
        parts.append("</div>")
    if entries:
        parts.append(f"<h2>{e(_LB_HEADER[lang])}</h2>")
        for entry in entries:
            parts.append(f"<h3>{e(str(entry.get('title', '')))}</h3>")
            keys = ", ".join(str(k) for k in (entry.get("keys") or []))
            if keys:
                parts.append(f'<p class="keys">{e(keys)}</p>')
            parts.append(_xhtml_paragraphs(entry.get("content", "")))
    parts.append("</body></html>")
    text_xhtml = "\n".join(parts)

    nav = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{lang_tag}" lang="{lang_tag}">\n'
        f'<head><meta charset="utf-8"/><title>{e(title)}</title></head>\n'
        '<body><nav epub:type="toc" id="toc"><ol>'
        f'<li><a href="text.xhtml">{e(title)}</a></li>'
        "</ol></nav></body></html>"
    )
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        f'unique-identifier="bookid" xml:lang="{lang_tag}">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'<dc:identifier id="bookid">{e(identifier)}</dc:identifier>\n'
        f"<dc:title>{e(title)}</dc:title>\n"
        f"<dc:language>{lang_tag}</dc:language>\n"
        "<dc:creator>Lorewick</dc:creator>\n"
        f'<meta property="dcterms:modified">{modified}</meta>\n'
        "</metadata>\n"
        "<manifest>\n"
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n'
        '<item id="css" href="style.css" media-type="text/css"/>\n'
        '<item id="text" href="text.xhtml" media-type="application/xhtml+xml"/>\n'
        "</manifest>\n"
        '<spine><itemref idref="text"/></spine>\n'
        "</package>"
    )
    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles>\n'
        "</container>"
    )
    css = (
        "body{font-family:Georgia,'Times New Roman',serif;line-height:1.6;"
        "max-width:42em;margin:2em auto;padding:0 1.2em;color:#222;background:#fff}\n"
        "h1,h2,h3{font-family:Georgia,serif;line-height:1.25}\n"
        ".meta,.who,.keys{color:#777;font-size:.85em}\n"
        ".msg{margin:0 0 1.2em;padding:.2em 0 .2em 1em}\n"
        ".user{border-left:3px solid #7a7aff}\n"
        ".assistant{border-left:3px solid #b58ead}\n"
        "@media (prefers-color-scheme: dark){body{background:#1e1e24;color:#ddd}"
        ".meta,.who,.keys{color:#999}}\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        info = zipfile.ZipInfo("mimetype")
        info.compress_type = zipfile.ZIP_STORED
        z.writestr(info, "application/epub+zip")
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/nav.xhtml", nav)
        z.writestr("OEBPS/style.css", css)
        z.writestr("OEBPS/text.xhtml", text_xhtml)
    return buf.getvalue()


def build_export(history, entries, profile_name, scope="full", fmt="txt", cfg=None):
    """Render the export. Returns {filename, mime, content, count}.

    history/entries: lists of dicts (as stored). cfg: server config (lang).
    Raises ValueError on an unknown scope or format.
    """
    if scope not in SCOPES:
        raise ValueError(
            f"unknown scope: {scope} (expected one of {', '.join(SCOPES)})"
        )
    if fmt not in FORMATS:
        raise ValueError(
            f"unknown format: {fmt} (expected one of {', '.join(FORMATS)})"
        )
    lang = _lang(cfg)
    msgs = _filter(history or [], scope)
    who = _ROLE_LABEL[lang]
    result = {
        "filename": build_filename(profile_name, scope, fmt),
        "count": len(msgs),
    }
    if fmt == "epub":
        raw = _render_epub(msgs, who, profile_name, scope, lang, entries or [])
        result.update(
            mime="application/epub+zip",
            content=base64.b64encode(raw).decode("ascii"),
            encoding="base64",
        )
        return result
    if fmt == "st":
        content = stchat.export_jsonl(msgs, profile_name or "")
        mime = "application/x-ndjson; charset=utf-8"
    elif fmt == "json":
        content = _render_json(msgs, who, profile_name, scope, lang, entries or [])
        mime = "application/json; charset=utf-8"
    elif fmt == "md":
        content = _render_md(msgs, who, profile_name, scope, lang, entries or [])
        mime = "text/markdown; charset=utf-8"
    elif fmt == "html":
        content = _render_html(msgs, who, profile_name, scope, lang, entries or [])
        mime = "text/html; charset=utf-8"
    else:
        content = _render_txt(msgs, who, profile_name, scope, lang, entries or [])
        mime = "text/plain; charset=utf-8"
    result.update(mime=mime, content=content)
    return result
