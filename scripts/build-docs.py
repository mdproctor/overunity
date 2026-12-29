#!/usr/bin/env python3
"""Convert docs/*.md to website/docs/index.html.

Reads markdown files from docs/, converts to HTML, wraps in the website
layout (nav, sidebar, content), and writes website/docs/index.html.
Uses only Python stdlib — no external dependencies.
"""
import os
import re
import html

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(REPO_ROOT, 'docs')
OUTPUT = os.path.join(REPO_ROOT, 'website', 'docs', 'index.html')

# Explicit slug overrides for files whose basename would collide
SLUG_OVERRIDES = {
    'guides/self-healing.md': 'self-healing-guide',
}

# (label, path) tuples — label None means no section header above it
DOC_ORDER = [
    (None,        'getting-started.md'),
    ('Guides',    'guides/add-dashboard.md'),
    (None,        'guides/add-storage.md'),
    (None,        'guides/multi-repo.md'),
    (None,        'guides/self-healing.md'),
    ('Reference', 'reference/configuration.md'),
    (None,        'reference/pipeline-format.md'),
    (None,        'reference/providers.md'),
    (None,        'reference/backends.md'),
    (None,        'reference/events.md'),
    (None,        'reference/self-healing.md'),
    (None,        'reference/health-checks.md'),
    (None,        'reference/cache-policy.md'),
    (None,        'reference/architecture.md'),
]


def slugify(text):
    s = text.lower().strip()
    s = re.sub(r'[^\w\s-]', '', s)
    s = re.sub(r'[\s]+', '-', s)
    s = s.strip('-')
    return s


def convert_inline(text):
    text = html.escape(text)
    text = re.sub(r'`([^`]+)`', r'<code>\1</code>', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'<em>\1</em>', text)
    # links: [text](url) — rewrite .md links to anchors
    def rewrite_link(m):
        label = m.group(1)
        url = m.group(2)
        if url.endswith('.md'):
            base = url[:-3]
            url = '#' + slugify(base.split('/')[-1])
        elif '.md#' in url:
            url = '#' + url.split('#', 1)[1]
        return f'<a href="{url}">{label}</a>'
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', rewrite_link, text)
    return text


def parse_table(lines):
    rows = []
    for line in lines:
        cells = [c.strip() for c in line.strip('|').split('|')]
        rows.append(cells)
    if len(rows) < 2:
        return ''
    # skip separator row (row[1])
    header = rows[0]
    body = rows[2:] if len(rows) > 2 else []
    out = '<table>\n  <tr>'
    for c in header:
        out += f'<th>{convert_inline(c)}</th>'
    out += '</tr>\n'
    for row in body:
        out += '  <tr>'
        for c in row:
            out += f'<td>{convert_inline(c)}</td>'
        out += '</tr>\n'
    out += '</table>\n'
    return out


def parse_markdown(md_text, file_slug):
    lines = md_text.split('\n')
    out = []
    headings = []
    i = 0

    while i < len(lines):
        line = lines[i]

        # code block
        if line.strip().startswith('```'):
            lang = line.strip()[3:].strip()
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith('```'):
                code_lines.append(lines[i])
                i += 1
            i += 1  # skip closing ```
            code = html.escape('\n'.join(code_lines))
            out.append(f'<pre><code>{code}</code></pre>\n')
            continue

        # table
        if '|' in line and line.strip().startswith('|'):
            table_lines = []
            while i < len(lines) and '|' in lines[i] and lines[i].strip().startswith('|'):
                table_lines.append(lines[i])
                i += 1
            if len(table_lines) >= 2:
                out.append(parse_table(table_lines))
            continue

        # heading
        m = re.match(r'^(#{1,4})\s+(.+)$', line)
        if m:
            level = len(m.group(1))
            text = m.group(2)
            slug = slugify(text)
            # for h1 use file slug to avoid collisions
            if level == 1:
                slug = file_slug
            tag = f'h{level}'
            headings.append((level, text, slug))
            out.append(f'<{tag} id="{slug}">{convert_inline(text)}</{tag}>\n')
            i += 1
            continue

        # unordered list
        if re.match(r'^[-*]\s', line.strip()):
            items = []
            while i < len(lines) and re.match(r'^[-*]\s', lines[i].strip()):
                items.append(lines[i].strip()[2:].strip())
                i += 1
            out.append('<ul>\n')
            for item in items:
                out.append(f'  <li>{convert_inline(item)}</li>\n')
            out.append('</ul>\n')
            continue

        # ordered list
        if re.match(r'^\d+\.\s', line.strip()):
            items = []
            while i < len(lines) and re.match(r'^\d+\.\s', lines[i].strip()):
                item_text = re.sub(r'^\d+\.\s*', '', lines[i].strip())
                items.append(item_text)
                i += 1
            out.append('<ol>\n')
            for item in items:
                out.append(f'  <li>{convert_inline(item)}</li>\n')
            out.append('</ol>\n')
            continue

        # horizontal rule
        if re.match(r'^---+\s*$', line.strip()):
            i += 1
            continue

        # paragraph
        if line.strip():
            para_lines = []
            while i < len(lines) and lines[i].strip() and not lines[i].strip().startswith('#') and not lines[i].strip().startswith('```') and not (lines[i].strip().startswith('|') and '|' in lines[i]) and not re.match(r'^[-*]\s', lines[i].strip()) and not re.match(r'^\d+\.\s', lines[i].strip()) and not re.match(r'^---+\s*$', lines[i].strip()):
                para_lines.append(lines[i].strip())
                i += 1
            text = ' '.join(para_lines)
            out.append(f'<p>{convert_inline(text)}</p>\n')
            continue

        i += 1

    return ''.join(out), headings


def build_sidebar(all_headings):
    out = []
    out.append('<aside class="docs-sidebar">\n  <nav>\n    <ul>\n')
    in_section = False
    for section_label, file_slug, headings in all_headings:
        if section_label:
            out.append(f'      <li class="section-label">{html.escape(section_label)}</li>\n')
            in_section = True
        for level, text, slug in headings:
            if level == 1:
                li_class = ' class="nav-child"' if in_section else ''
                out.append(f'      <li{li_class}><a href="#{slug}">{html.escape(text)}</a></li>\n')
    out.append('    </ul>\n  </nav>\n</aside>\n')
    return ''.join(out)


def main():
    all_content = []
    all_headings = []

    pending_label = None
    for entry in DOC_ORDER:
        section_label, filename = entry
        filepath = os.path.join(DOCS_DIR, filename)
        if not os.path.exists(filepath):
            print(f'  skip {filename} (not found)')
            continue
        with open(filepath, 'r') as f:
            md = f.read()
        # Use the base filename for the slug, with overrides for collision cases
        file_slug = SLUG_OVERRIDES.get(filename, slugify(os.path.basename(filename)[:-3]))
        content, headings = parse_markdown(md, file_slug)
        all_content.append(content)
        # Carry the section label only on the first file of each section
        effective_label = section_label if section_label else pending_label
        all_headings.append((section_label, file_slug, headings))
        pending_label = None
        print(f'  {filename} → {len(headings)} headings')

    sidebar = build_sidebar(all_headings)
    body = '\n'.join(all_content)

    page = f'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Documentation — Overunity</title>
  <meta name="description" content="Overunity documentation — configuration, providers, backends, self-healing, architecture.">
  <link rel="stylesheet" href="../style.css">
</head>
<body>

<!-- NAV -->
<header class="nav">
  <a href="../" class="nav-brand"><img src="../logo-nav.svg" alt="Overunity" class="nav-logo"> overunity</a>
  <ul class="nav-links">
    <li><a href="../#features">Features</a></li>
    <li><a href="./" class="active">Docs</a></li>
    <li><a href="https://github.com/mdproctor/overunity">GitHub</a></li>
  </ul>
  <button class="hamburger" onclick="document.querySelector('.docs-sidebar').classList.toggle('open')">&#9776;</button>
</header>

<div class="docs-layout">

  <!-- SIDEBAR -->
  {sidebar}
  <!-- CONTENT -->
  <main class="docs-content">

    {body}
  </main>

</div>

<!-- SCROLL SPY -->
<script>
(function() {{
  const links = document.querySelectorAll('.docs-sidebar nav a');
  const sections = [];

  links.forEach(link => {{
    const id = link.getAttribute('href');
    if (id && id.startsWith('#')) {{
      const el = document.getElementById(id.slice(1));
      if (el) sections.push({{ el, link }});
    }}
  }});

  function update() {{
    let current = sections[0];
    const offset = window.scrollY + 100;

    for (const s of sections) {{
      if (s.el.offsetTop <= offset) current = s;
    }}

    links.forEach(l => l.classList.remove('active'));
    if (current) current.link.classList.add('active');
  }}

  window.addEventListener('scroll', update, {{ passive: true }});
  update();
}})();
</script>

</body>
</html>'''

    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    with open(OUTPUT, 'w') as f:
        f.write(page)
    print(f'\nWrote {OUTPUT}')


if __name__ == '__main__':
    main()
