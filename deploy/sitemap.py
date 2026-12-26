"""sitemap.xml for the published site: the landing page, every page under docs/ and the app, each with the date of the
last commit that changed it. Written at every deploy, so a new guide is in it without a list to keep up, and a
crawler can tell which pages changed (Google ignored the hand-kept list: every date stayed at the day it was typed)."""
import datetime
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = "https://marcelfarres.github.io/lamina/"


def pages():
    """(address, source file) for every page the site serves."""
    yield BASE, ROOT / "docs" / "index.html"
    yield BASE + "app/", ROOT / "lamina3d" / "web" / "static" / "index.html"
    for f in sorted((ROOT / "docs").glob("*/index.html")):
        yield f"{BASE}{f.parent.name}/", f


def changed(f):
    """The day the last commit changed f, or today for a page not committed yet. pages.yml checks out the whole
    history; a shallow clone gives the head's day."""
    return subprocess.run(["git", "log", "-1", "--format=%cs", "--", str(f)], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip() or datetime.date.today().isoformat()


def sitemap():
    urls = "".join(f"  <url><loc>{loc}</loc><lastmod>{changed(f)}</lastmod></url>\n" for loc, f in pages())
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n'
