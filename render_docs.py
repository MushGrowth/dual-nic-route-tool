"""Render the bilingual README files as offline HTML (requires Markdown)."""

from html import escape
from pathlib import Path

import markdown
from markdown.extensions.toc import TocExtension, slugify_unicode


def menu(tokens):
    if not tokens:
        return ""
    return "<ul>" + "".join(
        f'<li><a href="#{escape(token["id"], quote=True)}">'
        f'{escape(token["name"])}</a>{menu(token["children"])}</li>'
        for token in tokens
    ) + "</ul>"


def render(source, language, title, contents):
    parser = markdown.Markdown(extensions=[
        "fenced_code", "tables", TocExtension(slugify=slugify_unicode)
    ])
    body = parser.convert(source.read_text(encoding="utf-8"))
    for name in ("README", "README_EN"):
        body = body.replace(f'href="{name}.md"', f'href="{name}.html"')
    document = f"""<!doctype html>
<html lang="{language}">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title>
<style>
:root {{ color-scheme: light; scroll-behavior: smooth; }}
body {{ margin:0; color:#16283b; background:#f2f6fa; font:16px/1.7 system-ui,sans-serif; }}
aside {{ position:fixed; inset:0 auto 0 0; width:16rem; box-sizing:border-box;
         background:#102d48; color:#fff; padding:1rem; overflow:auto; }}
summary {{ cursor:pointer; font-weight:700; }}
nav ul {{ list-style:none; padding-left:.9rem; margin:.35rem 0; }}
nav a {{ display:block; color:#d8eafc; border-radius:4px; padding:.15rem .35rem;
         text-decoration:none; overflow-wrap:anywhere; }}
nav a:hover,nav a[aria-current] {{ color:white; background:#275779; }}
main {{ box-sizing:border-box; margin-left:16rem; padding:1rem clamp(1rem,5vw,4rem) 4rem;
        max-width:75rem; overflow-wrap:anywhere; }}
h1,h2,h3 {{ line-height:1.25; scroll-margin-top:1rem; }}
a {{ color:#135586; }}
code,pre {{ background:#e3ebf3; border-radius:4px; }}
code {{ padding:.1em .25em; }}
pre {{ padding:1rem; overflow:auto; }}
pre code {{ padding:0; }}
table {{ border-collapse:collapse; width:100%; }}
td,th {{ padding:.55rem .7rem; border:1px solid #b1c4d6; text-align:left; }}
th {{ background:#dce9f3; }}
@media(max-width:760px) {{
 aside {{ position:sticky; top:0; width:auto; max-height:42vh; z-index:1; }}
 main {{ margin-left:0; }}
 html {{ scroll-padding-top:43vh; }}
}}
@media(prefers-reduced-motion:reduce) {{ :root {{ scroll-behavior:auto; }} }}
</style>
<aside><details open><summary>{escape(contents)}</summary>
<nav aria-label="{escape(contents, quote=True)}">{menu(parser.toc_tokens)}</nav></details></aside>
<main>
{body}
</main>
<script>
const links = [...document.querySelectorAll('nav a')];
const headings = links.map(link => document.getElementById(decodeURIComponent(link.hash.slice(1))));
const sidebar = document.querySelector('aside');
const narrow = matchMedia('(max-width:760px)');
if (narrow.matches) sidebar.querySelector('details').open = false;
function highlight() {{
  const top = (narrow.matches ? sidebar.getBoundingClientRect().bottom : 0) + 28;
  let active = 0;
  headings.forEach((heading, index) => {{
    if (heading.getBoundingClientRect().top <= top) active = index;
  }});
  if (innerHeight + scrollY >= document.documentElement.scrollHeight - 2 && scrollY > 0) {{
    active = headings.length - 1;
  }}
  links.forEach((link, index) => {{
    if (index === active) link.setAttribute('aria-current', 'location');
    else link.removeAttribute('aria-current');
  }});
}}
addEventListener('scroll', highlight, {{passive:true}});
addEventListener('resize', highlight);
sidebar.querySelector('details').addEventListener('toggle', highlight);
highlight();
</script>
</html>
"""
    source.with_suffix(".html").write_text(document, encoding="utf-8")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    render(root / "README.md", "zh-CN", "双网卡路由配置工具", "目录")
    render(root / "README_EN.md", "en", "Dual NIC Route Tool", "Contents")
