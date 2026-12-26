"""Every page search engines read keeps to what Google's results and Bing's site scan expect: one title of at most 70
characters, one meta description of 50 to 160 (Google cuts a longer one, Bing's live test calls it an error) and one
h1. The landing page, every guide under docs/ and the app."""
import html
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGES = sorted((ROOT / "docs").glob("**/index.html")) + [ROOT / "lamina3d/web/static/index.html"]


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_page_fits_search_results(path):
    page = path.read_text(encoding="utf-8")
    titles = [html.unescape(t) for t in re.findall(r"<title>(.*?)</title>", page, re.S)]
    descriptions = [html.unescape(d) for d in re.findall(r'<meta name="description" content="([^"]*)"', page)]
    assert len(titles) == 1 and len(titles[0]) <= 70, titles
    assert len(descriptions) == 1 and 50 <= len(descriptions[0]) <= 160, [(len(d), d) for d in descriptions]
    assert len(re.findall(r"<h1\b", page)) == 1


def test_sitemap_lists_every_page_with_its_date():
    """deploy/sitemap.py, which the site build runs: the landing page, the app and every page under docs/, each once,
    each dated by the last commit that changed it."""
    import datetime
    import importlib.util

    spec = importlib.util.spec_from_file_location("sitemap", ROOT / "deploy/sitemap.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    urls = re.findall(r"<url><loc>([^<]+)</loc><lastmod>([^<]+)</lastmod></url>", mod.sitemap())
    guides = {f"{mod.BASE}{p.parent.name}/" for p in (ROOT / "docs").glob("*/index.html")}
    assert sorted(loc for loc, _ in urls) == sorted({mod.BASE, mod.BASE + "app/"} | guides)
    for _, day in urls:
        datetime.date.fromisoformat(day)


def test_bing_notice_key_is_on_the_site():
    """The Pages workflow signs its list of changed pages with a key that Bing then reads from the site itself."""
    key = re.search(r"^ +KEY: (\w+)$", (ROOT / ".github/workflows/pages.yml").read_text(encoding="utf-8"), re.M)[1]
    assert (ROOT / f"docs/{key}.txt").read_text() == key
