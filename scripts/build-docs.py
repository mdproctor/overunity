#!/usr/bin/env python3
"""Build two-page docs site matching the overunity landing page design.

Outputs:
  website/docs/index.html     — User Guide (Getting Started + Guides)
  website/docs/reference.html — Reference (all reference docs)

Both pages use ../style.css — same dark theme, same orange accent, same fonts.
"""
import os
import re
import html

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(REPO_ROOT, 'docs')
OUT_DIR = os.path.join(REPO_ROOT, 'website', 'docs')

# Explicit slug overrides for files whose basename would collide
SLUG_OVERRIDES = {
    'guides/self-healing.md': 'self-healing-guide',
}

GUIDE_DOCS = [
    (None,     'getting-started.md'),
    ('Guides', 'guides/add-dashboard.md'),
    (None,     'guides/add-storage.md'),
    (None,     'guides/multi-repo.md'),
    (None,     'guides/self-healing.md'),
]

REFERENCE_DOCS = [
    (None, 'reference/configuration.md'),
    (None, 'reference/pipeline-format.md'),
    (None, 'reference/providers.md'),
    (None, 'reference/backends.md'),
    (None, 'reference/events.md'),
    (None, 'reference/self-healing.md'),
    (None, 'reference/health-checks.md'),
    (None, 'reference/cache-policy.md'),
    (None, 'reference/architecture.md'),
]


def slugify(text):
    s = text.lower().strip()
    s = re.sub(r'[^\w\s-]', '', s)
    s = re.sub(r'[\s]+', '-', s)
    return s.strip('-')


def convert_inline(text, other_page):
    """Convert inline markdown to HTML. other_page = filename of the other docs page."""
    text = html.escape(text)
    text = re.sub(r'`([^`]+)`', r'<code>\1</code>', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'<em>\1</em>', text)

    def rewrite_link(m):
        label = m.group(1)
        url = m.group(2)
        if url.startswith('http'):
            return f'<a href="{url}" target="_blank" rel="noopener">{label}</a>'
        # .md links — rewrite to anchors, possibly cross-page
        if url.endswith('.md') or '.md#' in url:
            if '.md#' in url:
                path, anchor = url.split('#', 1)
            else:
                path = url
                anchor = None
            # strip leading ../ or docs/
            path = re.sub(r'^\.\./', '', path)
            path = path.lstrip('/')
            if anchor:
                return f'<a href="#{anchor}">{label}</a>'
            slug = SLUG_OVERRIDES.get(path, slugify(os.path.basename(path)[:-3]))
            return f'<a href="#{slug}">{label}</a>'
        return f'<a href="{url}">{label}</a>'

    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', rewrite_link, text)
    return text


def parse_table(lines, other_page):
    rows = []
    for line in lines:
        cells = [c.strip() for c in line.strip('|').split('|')]
        rows.append(cells)
    if len(rows) < 2:
        return ''
    header, body = rows[0], rows[2:]
    out = '<table>\n  <tr>'
    for c in header:
        out += f'<th>{convert_inline(c, other_page)}</th>'
    out += '</tr>\n'
    for row in body:
        out += '  <tr>'
        for c in row:
            out += f'<td>{convert_inline(c, other_page)}</td>'
        out += '</tr>\n'
    return out + '</table>\n'


def parse_markdown(md_text, file_slug, other_page):
    lines = md_text.split('\n')
    out, headings = [], []
    i = 0
    while i < len(lines):
        line = lines[i]

        if line.strip().startswith('```'):
            lang = line.strip()[3:].strip()
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith('```'):
                code_lines.append(lines[i])
                i += 1
            i += 1
            code = html.escape('\n'.join(code_lines))
            lang_class = f' class="language-{lang}"' if lang else ''
            out.append(f'<pre><code{lang_class}>{code}</code></pre>\n')
            continue

        if '|' in line and line.strip().startswith('|'):
            table_lines = []
            while i < len(lines) and '|' in lines[i] and lines[i].strip().startswith('|'):
                table_lines.append(lines[i])
                i += 1
            if len(table_lines) >= 2:
                out.append(parse_table(table_lines, other_page))
            continue

        m = re.match(r'^(#{1,4})\s+(.+)$', line)
        if m:
            level, text = len(m.group(1)), m.group(2)
            slug = file_slug if level == 1 else slugify(text)
            headings.append((level, text, slug))
            tag = f'h{level}'
            out.append(f'<{tag} id="{slug}">{convert_inline(text, other_page)}</{tag}>\n')
            i += 1
            continue

        if re.match(r'^[-*]\s', line.strip()):
            items = []
            while i < len(lines) and re.match(r'^[-*]\s', lines[i].strip()):
                items.append(lines[i].strip()[2:].strip())
                i += 1
            out.append('<ul>\n' + ''.join(f'  <li>{convert_inline(it, other_page)}</li>\n' for it in items) + '</ul>\n')
            continue

        if re.match(r'^\d+\.\s', line.strip()):
            items = []
            while i < len(lines) and re.match(r'^\d+\.\s', lines[i].strip()):
                items.append(re.sub(r'^\d+\.\s*', '', lines[i].strip()))
                i += 1
            out.append('<ol>\n' + ''.join(f'  <li>{convert_inline(it, other_page)}</li>\n' for it in items) + '</ol>\n')
            continue

        if re.match(r'^---+\s*$', line.strip()):
            i += 1
            continue

        if line.strip():
            para_lines = []
            while i < len(lines) and lines[i].strip() and not any([
                lines[i].strip().startswith('#'),
                lines[i].strip().startswith('```'),
                lines[i].strip().startswith('|') and '|' in lines[i],
                re.match(r'^[-*]\s', lines[i].strip()),
                re.match(r'^\d+\.\s', lines[i].strip()),
                re.match(r'^---+\s*$', lines[i].strip()),
            ]):
                para_lines.append(lines[i].strip())
                i += 1
            out.append(f'<p>{convert_inline(" ".join(para_lines), other_page)}</p>\n')
            continue

        i += 1

    return ''.join(out), headings


def load_docs(doc_list, other_page):
    """Load and parse a list of (label, filename) tuples."""
    result = []
    for section_label, filename in doc_list:
        filepath = os.path.join(DOCS_DIR, filename)
        if not os.path.exists(filepath):
            print(f'  skip {filename} (not found)')
            continue
        with open(filepath) as f:
            md = f.read()
        file_slug = SLUG_OVERRIDES.get(filename, slugify(os.path.basename(filename)[:-3]))
        content, headings = parse_markdown(md, file_slug, other_page)
        result.append((section_label, file_slug, headings, content))
        print(f'  {filename} → {len(headings)} headings')
    return result


def build_sidebar(docs, current_file, other_file):
    """Build sidebar with section labels and nav items."""
    out = ['<aside class="docs-sidebar">\n  <nav>\n    <ul>\n']
    in_section = False
    for section_label, file_slug, headings, _ in docs:
        if section_label:
            out.append(f'      <li class="section-label">{html.escape(section_label)}</li>\n')
            in_section = True
        for level, text, slug in headings:
            if level == 1:
                li_class = ' class="nav-child"' if in_section else ''
                out.append(f'      <li{li_class}><a href="#{slug}">{html.escape(text)}</a></li>\n')
    out.append('    </ul>\n  </nav>\n</aside>\n')
    return ''.join(out)


NAV_TEMPLATE = '''<header class="nav">
  <a href="../" class="nav-brand"><img src="../logo-nav.svg" alt="Overunity" class="nav-logo"> overunity</a>
  <ul class="nav-links">
    <li><a href="../#features">Features</a></li>
    <li><a href="index.html"{guide_active}>User Guide</a></li>
    <li><a href="reference.html"{ref_active}>Reference</a></li>
    <li><a href="https://github.com/mdproctor/overunity">GitHub</a></li>
  </ul>
  <button class="hamburger" onclick="document.querySelector('.docs-sidebar').classList.toggle('open')">&#9776;</button>
</header>'''

PAGE_TEMPLATE = '''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} — Overunity</title>
  <meta name="description" content="{description}">
  <link rel="stylesheet" href="../style.css">
  <style>
    /* docs layout — shared sidebar + scrollable content */
    .docs-layout {{
      display: flex;
      min-height: calc(100vh - 60px);
      margin-top: 60px;
    }}
    .docs-sidebar {{
      width: 240px;
      flex-shrink: 0;
      position: sticky;
      top: 60px;
      height: calc(100vh - 60px);
      overflow-y: auto;
      border-right: 1px solid var(--border);
      padding: 1.5rem 0;
    }}
    .docs-sidebar ul {{ list-style: none; padding: 0; margin: 0; }}
    .docs-sidebar li {{ margin: 0; }}
    .docs-sidebar a {{
      display: block;
      padding: 0.35rem 1.5rem;
      color: var(--text-secondary);
      font-size: 0.875rem;
      border-left: 2px solid transparent;
      transition: all 0.15s;
    }}
    .docs-sidebar a:hover, .docs-sidebar a.active {{
      color: var(--accent);
      border-left-color: var(--accent);
      background: rgba(240,136,62,0.06);
    }}
    .docs-sidebar .section-label {{
      padding: 1rem 1.5rem 0.4rem;
      font-size: 0.7rem;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--text-secondary);
    }}
    .docs-sidebar .nav-child a {{ padding-left: 1.5rem; }}
    .docs-content {{
      flex: 1;
      min-width: 0;
      padding: 2rem 3rem;
      max-width: 860px;
    }}
    .docs-content h1 {{
      font-size: 2rem;
      margin-bottom: 1rem;
      padding-bottom: 0.75rem;
      border-bottom: 1px solid var(--border);
    }}
    .docs-content h2 {{ font-size: 1.4rem; margin: 2rem 0 0.75rem; }}
    .docs-content h3 {{ font-size: 1.1rem; margin: 1.5rem 0 0.5rem; }}
    .docs-content h4 {{ font-size: 0.95rem; margin: 1.25rem 0 0.4rem; color: var(--text-secondary); }}
    .docs-content p {{ margin-bottom: 1rem; }}
    .docs-content ul, .docs-content ol {{ margin: 0.5rem 0 1rem 1.5rem; }}
    .docs-content li {{ margin-bottom: 0.3rem; }}
    .docs-content table {{
      border-collapse: collapse;
      width: 100%;
      margin: 1rem 0;
      font-size: 0.875rem;
    }}
    .docs-content th, .docs-content td {{
      text-align: left;
      padding: 0.5rem 0.75rem;
      border: 1px solid var(--border);
    }}
    .docs-content th {{
      background: var(--surface);
      font-weight: 600;
    }}
    .docs-content tr:nth-child(even) {{ background: rgba(255,255,255,0.02); }}
    @media (max-width: 768px) {{
      .docs-sidebar {{
        position: fixed;
        left: -260px;
        top: 60px;
        height: calc(100vh - 60px);
        background: var(--surface);
        z-index: 100;
        transition: left 0.25s;
        width: 240px;
      }}
      .docs-sidebar.open {{ left: 0; box-shadow: 4px 0 20px rgba(0,0,0,0.5); }}
      .docs-content {{ padding: 1.5rem 1.25rem; }}
    }}
  </style>
</head>
<body>

{nav}

<div class="docs-layout">
  {sidebar}
  <main class="docs-content">
    {body}
  </main>
</div>

<script>
(function() {{
  const links = document.querySelectorAll('.docs-sidebar a');
  const anchors = [];
  links.forEach(a => {{
    const href = a.getAttribute('href');
    if (href && href.startsWith('#')) {{
      const el = document.getElementById(href.slice(1));
      if (el) anchors.push({{ el, a }});
    }}
  }});
  function update() {{
    let current = anchors[0];
    const offset = window.scrollY + 80;
    for (const s of anchors) {{ if (s.el.offsetTop <= offset) current = s; }}
    links.forEach(l => l.classList.remove('active'));
    if (current) current.a.classList.add('active');
  }}
  window.addEventListener('scroll', update, {{ passive: true }});
  update();
}})();
</script>

</body>
</html>'''


def render_page(title, description, docs, current_file, other_file, is_guide):
    nav = NAV_TEMPLATE.format(
        guide_active=' class="active"' if is_guide else '',
        ref_active=' class="active"' if not is_guide else '',
    )
    sidebar = build_sidebar(docs, current_file, other_file)
    body = '\n'.join(content for _, _, _, content in docs)
    return PAGE_TEMPLATE.format(
        title=title,
        description=description,
        nav=nav,
        sidebar=sidebar,
        body=body,
    )


def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    print('Building User Guide...')
    guide_docs = load_docs(GUIDE_DOCS, other_page='reference.html')

    print('Building Reference...')
    ref_docs = load_docs(REFERENCE_DOCS, other_page='index.html')

    guide_html = render_page(
        title='User Guide',
        description='Getting started with overunity — setup, guides, and examples.',
        docs=guide_docs,
        current_file='index.html',
        other_file='reference.html',
        is_guide=True,
    )
    ref_html = render_page(
        title='Reference',
        description='Full overunity reference — configuration, providers, backends, architecture.',
        docs=ref_docs,
        current_file='reference.html',
        other_file='index.html',
        is_guide=False,
    )

    guide_out = os.path.join(OUT_DIR, 'index.html')
    ref_out = os.path.join(OUT_DIR, 'reference.html')
    with open(guide_out, 'w') as f:
        f.write(guide_html)
    with open(ref_out, 'w') as f:
        f.write(ref_html)
    print(f'\nWrote {guide_out}')
    print(f'Wrote {ref_out}')


if __name__ == '__main__':
    main()
