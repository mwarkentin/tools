"""Settings and helpers shared by the build scripts."""

from __future__ import annotations

import html
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

BASE_URL = "https://tools.michaelwarkentin.com"
SITE_NAME = "tools.michaelwarkentin.com"
REPO_URL = "https://github.com/mwarkentin/tools"
ROOT = Path(__file__).resolve().parent.parent
# The Stripe Payment Link for tips. While it's empty, pages have no tip link.
# Keep it the same as TIP_URL in footer.js.
TIP_URL = "https://buy.stripe.com/4gM7sL3xucbG0ADgcd3Je00"

# Pages the build generates. A tool can't use these filenames.
GENERATED_PAGES = {"index.html": "/", "colophon.html": "/colophon"}
# Counterscale page views, inlined into every page: tools and generated pages.
ANALYTICS = "analytics.js"
# A tool opts out of telemetry and analytics, and gets no trace of either,
# with <body data-no-telemetry>.
NO_TELEMETRY = re.compile(r"<body\b[^>]*\sdata-no-telemetry\b", re.IGNORECASE)
SCRIPT = re.compile(r"<script\b.*?</script>", re.IGNORECASE | re.DOTALL)


def opts_out(text: str) -> bool:
    """Whether the page's <body> has data-no-telemetry.

    Scripts are left out of the search, since the ones the build inlines
    mention the attribute in their comments.
    """
    return bool(NO_TELEMETRY.search(SCRIPT.sub("", text)))


def inline_script(text: str, marker: str, script: str, attrs: str = "") -> str:
    """Inline a script before </head>, or at the end, once.

    The tag is <script {marker}{attrs}>. A page that already has one, or
    that opts out with <body data-no-telemetry>, is left as it is. Inline
    rather than a file, so it runs without waiting for another request.
    """
    if f"<script {marker}" in text or opts_out(text):
        return text
    tag = f"<script {marker}{attrs}>\n{script.strip()}\n</script>\n"
    index = text.lower().find("</head>")
    if index == -1:
        return f"{text.rstrip()}\n{tag}"
    return f"{text[:index]}{tag}{text[index:]}"


def inject_analytics(text: str, root: Path | None = None) -> str:
    """Inline analytics.js into a page, unless it opts out."""
    script = ((root or ROOT) / ANALYTICS).read_text("utf-8")
    return inline_script(text, "data-analytics", script)


def tool_files(root: Path = ROOT) -> list[str]:
    """Every tool: the .html files at the top level of the repo."""
    return sorted(
        path.name
        for path in root.glob("*.html")
        if path.name not in GENERATED_PAGES
    )


def extract_title(text: str, fallback: str) -> str:
    match = re.search(r"<title>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
    return html.unescape(match.group(1).strip()) if match else fallback


def extract_meta_description(text: str) -> str:
    for tag in re.findall(r"<meta\b[^>]*>", text, re.IGNORECASE):
        if re.search(r"""name\s*=\s*["']description["']""", tag, re.IGNORECASE):
            match = re.search(r"""content\s*=\s*(["'])(.*?)\1""", tag, re.DOTALL)
            if match:
                return html.unescape(match.group(2).strip())
    return ""


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def format_date(value: datetime) -> str:
    return f"{value:%b} {value.day}, {value.year}"


# Icons and the manifest for the home page and colophon, so they can be added
# to a phone's home screen. The files are in static/ (see Home screen in
# site/README.md). Tools get the favicon and iOS icon without these tags,
# since browsers look for /favicon.ico and /apple-touch-icon.png themselves.
HOME_SCREEN = """<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="icon" href="/favicon.ico" sizes="48x48">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="apple-mobile-web-app-title" content="Tools">
<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#141414" media="(prefers-color-scheme: dark)">"""

PAGE_CSS = """
:root {
  color-scheme: light dark;
  --bg: #ffffff;
  --fg: #1b1b1b;
  --muted: #666666;
  --link: #0a5bc4;
  --rule: #e2e2e2;
  --panel: #f5f5f5;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #141414;
    --fg: #e6e6e6;
    --muted: #9a9a9a;
    --link: #78b4ff;
    --rule: #333333;
    --panel: #1f1f1f;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--fg);
  font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
.bar, main { max-width: 46rem; margin: 0 auto; padding: 0 16px; }
.bar {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.25rem 1rem;
  padding-top: 0.9rem;
  padding-bottom: 0.9rem;
}
.bar .home { font-weight: 600; color: var(--fg); text-decoration: none; }
.bar nav a { margin-left: 1rem; }
.bar nav a:first-child { margin-left: 0; }
header { border-bottom: 1px solid var(--rule); }
main { padding-bottom: 3rem; }
a { color: var(--link); }
h1 { font-size: 1.6rem; line-height: 1.25; margin: 1.5rem 0 0.75rem; overflow-wrap: anywhere; }
h2 { font-size: 1.2rem; margin: 2rem 0 0.5rem; }
code {
  background: var(--panel);
  border-radius: 4px;
  padding: 0.1em 0.35em;
  font-size: 0.9em;
  overflow-wrap: anywhere;
}
li { margin: 0.3rem 0; }
.muted { color: var(--muted); }
"""


def tip_link(source: str) -> str:
    """TIP_URL tagged with where the tip came from, so Stripe shows it on the payment.

    client_reference_id allows only letters, digits, dashes and underscores;
    Stripe drops anything else.
    """
    reference = re.sub(r"[^A-Za-z0-9_-]", "_", source)
    separator = "&" if "?" in TIP_URL else "?"
    return f"{TIP_URL}{separator}{urlencode({'client_reference_id': reference})}"


def render_page(
    title: str, body: str, *, extra_css: str = "", description: str = "", tip_source: str = ""
) -> str:
    """Wrap generated content in the shared page chrome, with analytics.

    tip_source labels the header's tip link, which appears once TIP_URL is set.
    """
    meta = (
        f'\n<meta name="description" content="{html.escape(description)}">'
        if description
        else ""
    )
    tip = (
        f'<a href="{html.escape(tip_link(tip_source or "tools"))}">Tip jar</a>'
        if TIP_URL
        else ""
    )
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">{meta}
<title>{html.escape(title)}</title>
{HOME_SCREEN}
<style>{PAGE_CSS}{extra_css}</style>
</head>
<body>
<header>
  <div class="bar">
    <a class="home" href="/">{SITE_NAME}</a>
    <nav><a href="/colophon">Colophon</a><a href="{REPO_URL}">GitHub</a>{tip}</nav>
  </div>
</header>
<main>
{body}
</main>
</body>
</html>
"""
    return inject_analytics(page)
