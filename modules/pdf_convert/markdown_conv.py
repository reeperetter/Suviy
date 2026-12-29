"""Markdown <-> PDF без сторонніх залежностей.

md_to_pdf: власний невеликий розбирач Markdown (CommonMark/GFM у межах типових README: заголовки,
абзаци, **жирний**/*курсив*/~~закреслений~~/`код`, посилання, зображення, списки (вкладені, нумеровані,
з чекбоксами), цитати, блоки коду, таблиці, лінії) -> HTML -> pymupdf.Story -> PDF.
pdf_to_md: PDF з текстом -> Markdown (заголовки за розміром шрифту, жирний/курсив, списки).
"""
import html
import os
import re
from collections import Counter

import pymupdf

_HR = re.compile(r"^ {0,3}([-*_])(?:\s*\1){2,}\s*$")
_ATX = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([\w+#.-]*)")
_ITEM = re.compile(r"^(\s*)([-+*]|\d{1,9}[.)])[ \t]+(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")
_RAW_BLOCK = re.compile(r"^ {0,3}</?(div|p|details|summary|br|img|table|center|span|a|h[1-6]|picture|source)\b", re.I)

CSS = """
body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.4; color: #1f2328; }
h1 { font-size: 21pt; margin-top: 14pt; margin-bottom: 6pt; border-bottom: 1px solid #d0d7de; padding-bottom: 3pt; }
h2 { font-size: 16pt; margin-top: 12pt; margin-bottom: 5pt; border-bottom: 1px solid #d0d7de; padding-bottom: 2pt; }
h3 { font-size: 13pt; margin-top: 10pt; margin-bottom: 4pt; }
h4 { font-size: 11.5pt; margin-top: 8pt; margin-bottom: 3pt; }
h5, h6 { font-size: 10.5pt; margin-top: 8pt; margin-bottom: 3pt; color: #57606a; }
p { margin-top: 0; margin-bottom: 7pt; }
a { color: #0969da; }
code { font-family: monospace; font-size: 9.5pt; background-color: #eff1f3; }
pre { font-family: monospace; font-size: 9pt; background-color: #f6f8fa; padding: 6pt; margin-bottom: 8pt; white-space: pre-wrap; }
pre code { background-color: #f6f8fa; }
blockquote { margin-left: 4pt; padding-left: 8pt; border-left: 3pt solid #d0d7de; color: #57606a; }
ul, ol { margin-top: 0; margin-bottom: 6pt; }
li { margin-bottom: 2pt; }
table { border-collapse: collapse; margin-bottom: 8pt; }
th, td { border: 1px solid #d0d7de; padding: 3pt 6pt; }
th { background-color: #f0f3f6; font-weight: bold; }
hr { border: none; border-top: 1px solid #d0d7de; margin-top: 8pt; margin-bottom: 8pt; }
img { max-width: 100%; }
"""


# ------------------------------------------------------------- inline --
def _inline(text, base_dir=None):
    """Рядкові елементи Markdown -> HTML (текст екранується; код і HTML-теги <br> зберігаються)."""
    stash = []

    def keep(s):
        stash.append(s)
        return f"\x00{len(stash) - 1}\x00"

    text = re.sub(r"(`+)(.+?)\1", lambda m: keep(f"<code>{html.escape(m.group(2).strip())}</code>"), text)
    text = re.sub(r"<br\s*/?>", lambda m: keep("<br/>"), text, flags=re.I)
    text = re.sub(r"<(https?://[^>\s]+)>", lambda m: keep(
        f'<a href="{html.escape(m.group(1))}">{html.escape(m.group(1))}</a>'), text)

    def image(m):
        alt, src = m.group(1), m.group(2).strip().split(" ")[0].strip("<>")
        path = os.path.join(base_dir, src) if base_dir and not re.match(r"^[a-z]+:", src) else None
        if path and os.path.isfile(path):
            return keep(f'<img src="{html.escape(src)}" alt="{html.escape(alt)}"/>')
        return keep(f"[{html.escape(alt or 'зображення')}]")

    text = re.sub(r"!\[([^\]]*)\]\(([^)]*)\)", image, text)
    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)",
                  lambda m: keep(f'<a href="{html.escape(m.group(2))}">') + m.group(1) + keep("</a>"), text)
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*\*(.+?)\*\*\*", r"<b><i>\1</i></b>", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w_])__(.+?)__(?![\w_])", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<i>\1</i>", text)
    text = re.sub(r"~~(.+?)~~", r"<s>\1</s>", text)
    return re.sub("\x00(\\d+)\x00", lambda m: stash[int(m.group(1))], text)


# -------------------------------------------------------------- blocks --
def _split_row(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def _blocks(lines, base_dir):
    out, i, n = [], 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        m = _FENCE.match(line)
        if m:
            fence = m.group(1)
            code = []
            i += 1
            while i < n and not re.match(rf"^ {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}\s*$", lines[i]):
                code.append(lines[i])
                i += 1
            i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(code))}</code></pre>")
            continue
        m = _ATX.match(line)
        if m:
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{_inline(m.group(2), base_dir)}</h{lvl}>")
            i += 1
            continue
        if _HR.match(line):
            out.append("<hr/>")
            i += 1
            continue
        if line.lstrip().startswith(">"):
            quote = []
            while i < n and lines[i].strip() and (lines[i].lstrip().startswith(">") or quote):
                quote.append(re.sub(r"^\s*> ?", "", lines[i]))
                i += 1
            out.append("<blockquote>" + "".join(_blocks(quote, base_dir)) + "</blockquote>")
            continue
        if "|" in line and i + 1 < n and _TABLE_SEP.match(lines[i + 1]) and "-" in lines[i + 1]:
            head = _split_row(line)
            aligns = []
            for c in _split_row(lines[i + 1]):
                aligns.append("center" if c.startswith(":") and c.endswith(":") else "right" if c.endswith(":") else "left")
            i += 2
            rows = []
            while i < n and lines[i].strip() and "|" in lines[i]:
                rows.append(_split_row(lines[i]))
                i += 1

            def cell(tag, v, k):
                al = aligns[k] if k < len(aligns) else "left"
                return f'<{tag} align="{al}">{_inline(v, base_dir)}</{tag}>'
            t = "<table><tr>" + "".join(cell("th", v, k) for k, v in enumerate(head)) + "</tr>"
            for r in rows:
                t += "<tr>" + "".join(cell("td", r[k] if k < len(r) else "", k) for k in range(len(head))) + "</tr>"
            out.append(t + "</table>")
            continue
        if _ITEM.match(line) and not _HR.match(line):
            i, block = _list(lines, i, base_dir)
            out.append(block)
            continue
        if _RAW_BLOCK.match(line):
            raw = []
            while i < n and lines[i].strip():
                raw.append(lines[i])
                i += 1
            out.append("\n".join(raw))
            continue
        para = [line]
        i += 1
        while i < n and lines[i].strip() and not (_ATX.match(lines[i]) or _FENCE.match(lines[i]) or _HR.match(lines[i])
                                                    or lines[i].lstrip().startswith(">")
                                                    or (_ITEM.match(lines[i]) and not lines[i].startswith("    "))):
            if re.match(r"^ {0,3}(=+|-+)\s*$", lines[i]):          # setext-заголовок
                lvl = 1 if lines[i].strip().startswith("=") else 2
                out.append(f"<h{lvl}>{_inline(' '.join(p.strip() for p in para), base_dir)}</h{lvl}>")
                para = None
                i += 1
                break
            para.append(lines[i])
            i += 1
        if para is not None:
            parts = []
            for k, p in enumerate(para):
                hard = p.endswith("  ") or p.endswith("\\")
                parts.append(_inline(p.strip().rstrip("\\"), base_dir) + ("<br/>" if hard and k < len(para) - 1 else ""))
            out.append("<p>" + " ".join(parts) + "</p>")
    return out


def _list(lines, i, base_dir):
    n = len(lines)
    m0 = _ITEM.match(lines[i])
    indent0 = len(m0.group(1).expandtabs(4))
    ordered = m0.group(2)[0].isdigit()
    start = int(re.match(r"\d+", m0.group(2)).group()) if ordered else 1
    items = []
    while i < n:
        m = _ITEM.match(lines[i])
        if not m or len(m.group(1).expandtabs(4)) != indent0 or m.group(2)[0].isdigit() != ordered or _HR.match(lines[i]):
            break
        body = [m.group(3)]
        i += 1
        while i < n:
            if not lines[i].strip():                  # порожній рядок: список триває, лише якщо далі відступ
                j = i
                while j < n and not lines[j].strip():
                    j += 1
                if j < n and len(lines[j]) - len(lines[j].lstrip()) > indent0 and not _ITEM.match(lines[j]) or \
                        (j < n and _ITEM.match(lines[j]) and len(_ITEM.match(lines[j]).group(1).expandtabs(4)) > indent0):
                    body.extend([""] * (j - i))
                    i = j
                    continue
                break
            mm = _ITEM.match(lines[i])
            ind = len(lines[i]) - len(lines[i].lstrip())
            if mm and len(mm.group(1).expandtabs(4)) <= indent0:
                break
            if ind <= indent0 and not mm and body[-1] == "":
                break
            body.append(lines[i][min(ind, indent0 + 2):] if ind > indent0 else lines[i])
            i += 1
        text = body[0]
        box = ""
        mt = re.match(r"^\[( |x|X)\]\s+(.*)$", text)
        if mt:
            box = "☑ " if mt.group(1) != " " else "☐ "
            text = mt.group(2)
        inner = _blocks([text] + body[1:], base_dir)
        if len(inner) >= 1 and inner[0].startswith("<p>"):          # «щільний» список: без відступів абзаців
            inner[0] = inner[0][3:-4]
        items.append("<li>" + box + "".join(inner) + "</li>")
    tag = "ol" if ordered else "ul"
    attr = f' start="{start}"' if ordered and start != 1 else ""
    return i, f"<{tag}{attr}>" + "".join(items) + f"</{tag}>"


def markdown_to_html(text, base_dir=None):
    text = text.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
    text = re.sub(r"\A---\n.*?\n---[ \t]*(\n|\Z)", "", text, count=1, flags=re.S)      # YAML front matter
    return "\n".join(_blocks(text.split("\n"), base_dir))


def md_to_pdf(src, out_path, **_):
    from modules.pdf_convert.converters import _read_text
    base = os.path.dirname(os.path.abspath(src))
    body = markdown_to_html(_read_text(src), base)
    if not body.strip():
        raise RuntimeError("Файл Markdown порожній.")
    story = pymupdf.Story(html=f"<body>{body}</body>", user_css=CSS, archive=pymupdf.Archive(base))
    writer = pymupdf.DocumentWriter(out_path)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (54, 54, -54, -54)
    more, pages = 1, 0
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
        pages += 1
        if pages > 2000:
            break
    writer.close()
    return [out_path]


# ---------------------------------------------------------- PDF -> MD --
_BULLET = re.compile(r"^\s*([•●○▪◦·\-–—*])\s+")
_NUM = re.compile(r"^\s*(\d{1,3})[.)]\s+")


def _line_md(spans):
    """Рядок зі спанів: **жирний** і *курсив* лише там, де весь рядок/фрагмент стилізований."""
    parts = []
    for s in spans:
        t = s["text"]
        if not t.strip():
            parts.append(t)
            continue
        bold = bool(s["flags"] & 16) or "bold" in s["font"].lower()
        ital = bool(s["flags"] & 2) or "italic" in s["font"].lower() or "oblique" in s["font"].lower()
        mono = bool(s["flags"] & 8) or "mono" in s["font"].lower() or "courier" in s["font"].lower()
        core = t.strip()
        lead, trail = t[:len(t) - len(t.lstrip())], t[len(t.rstrip()):]
        if mono:
            core = f"`{core}`"
        elif bold and ital:
            core = f"***{core}***"
        elif bold:
            core = f"**{core}**"
        elif ital:
            core = f"*{core}*"
        parts.append(lead + core + trail)
    return re.sub(r"\*\*\s*\*\*|(?<=\*\*)\s+(?=\*\*)", " ", "".join(parts)).strip()


def pdf_to_md(src, out_path, **_):
    with pymupdf.open(src) as doc:
        sizes = Counter()
        for page in doc:
            for b in page.get_text("dict", sort=True)["blocks"]:
                for ln in b.get("lines", []):
                    for s in ln["spans"]:
                        if s["text"].strip():
                            sizes[round(s["size"])] += len(s["text"])
        if not sizes:
            raise RuntimeError("У PDF немає текстового шару (схоже, це скан). Спершу розпізнайте його дією «Розпізнати текст».")
        body = sizes.most_common(1)[0][0]
        heads = sorted({k for k in sizes if k >= body * 1.15 and sizes[k] < sum(sizes.values()) * 0.25}, reverse=True)[:4]
        out = []
        for page in doc:
            items = []                                              # (y, markdown) - у порядку читання
            tabs = []
            try:
                tabs = [t for t in page.find_tables().tables if t.row_count >= 2 and t.col_count >= 2]
            except Exception:
                pass
            for t in tabs:
                rows = [[(c or "").replace("\n", " ").replace("|", "\\|").strip() for c in r] for r in t.extract()]
                md = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * len(rows[0])]
                md += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                items.append((t.bbox[1], "\n".join(md)))
            for b in page.get_text("dict", sort=True)["blocks"]:
                if any(pymupdf.Rect(b["bbox"]).intersects(pymupdf.Rect(t.bbox)) for t in tabs):
                    continue
                lines = [ln for ln in b.get("lines", []) if "".join(s["text"] for s in ln["spans"]).strip()]
                if not lines:
                    continue
                rows = []
                for ln in lines:
                    plain = "".join(s["text"] for s in ln["spans"]).strip()
                    size = round(max(s["size"] for s in ln["spans"] if s["text"].strip()))
                    if size in heads and len(plain) < 200:
                        rows.append(("h", heads.index(size) + 1, plain))
                    else:
                        rows.append(("t", 0, _line_md(ln["spans"])))
                para, res = [], []

                def flush():
                    if para:
                        res.append(" ".join(para))
                        para.clear()
                for kind, lvl, text in rows:
                    if kind == "h":
                        flush()
                        res.append("#" * lvl + " " + text)
                    elif _BULLET.match(text) and not text.startswith("**"):
                        flush()
                        res.append("- " + _BULLET.sub("", text))
                    elif _NUM.match(text):
                        flush()
                        res.append(text)
                    else:
                        para.append(text)
                flush()
                items.append((b["bbox"][1], "\n\n".join(res)))
            out.extend(md for _y, md in sorted(items, key=lambda it: it[0]))
        text = "\n\n".join(out)
        text = re.sub(r"(?m)^(- .*)\n\n(?=- )", r"\1\n", text)            # сусідні пункти списку - без порожніх рядків
        text = re.sub(r"(?m)^(\d+[.)] .*)\n\n(?=\d+[.)] )", r"\1\n", text)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text.strip() + "\n")
    return [out_path]
