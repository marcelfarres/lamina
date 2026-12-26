"""Assemble the static site in _site/: the landing page (docs/) plus app/ — the UI and everything its Python needs to
run in the browser (lamina3d zipped, the bundled models, the pure-Python packages pinned to uv.lock). Publish it
anywhere that serves files: GitHub Pages, a Hugging Face static Space, `python -m http.server`."""
import json, os, pathlib, re, shutil, subprocess, zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
site = ROOT / "_site"; shutil.rmtree(site, ignore_errors=True)
shutil.copytree(ROOT / "docs", site)
app = site / "app"
shutil.copytree(ROOT / "lamina3d" / "web" / "static", app / "static")
shutil.move(app / "static" / "index.html", app / "index.html")        # app/index.html + app/static/… = the server's layout
# Bing Webmaster Tools ownership of /lamina/app/, added here rather than in lamina3d/web/static so self-hosted copies carry no
# one's verification tag (the landing page has its own, beside Google's, in docs/index.html)
(app / "index.html").write_text((app / "index.html").read_text(encoding="utf-8").replace(
    "</head>", '<meta name="msvalidate.01" content="F8EC4D714F52ECD10BD892D51E98CFD2"></head>', 1), encoding="utf-8")
for f in ("LICENSE", "NOTICE"):                                     # the licence travels with the copy
    shutil.copy(ROOT / f, app / f"{f}.txt")
shutil.copy(ROOT / "CHANGELOG.md", app / "changelog.md")              # what's new, beside the page that fetches it
from sitemap import sitemap                                           # deploy/sitemap.py, beside this script
(site / "sitemap.xml").write_text(sitemap(), encoding="utf-8")
py = app / "static" / "py"; py.mkdir()

with zipfile.ZipFile(py / "core.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for f in [ROOT / "lamina3d" / "__init__.py", *ROOT.glob("lamina3d/core/**/*.py"), *ROOT.glob("lamina3d/web/*.py")]:
        z.write(f, f.relative_to(ROOT))

ex = py / "examples"; ex.mkdir()
for f in ROOT.glob("examples/*.stl"):
    shutil.copy(f, ex)
(ex / "index.json").write_text(json.dumps(sorted(f.stem for f in ex.glob("*.stl"))))
shutil.copy(ROOT / "examples" / "presets.json", ex)          # what each example opens with

# the packages Pyodide does not ship, as wheels beside the page at the versions the tests ran, so that starting up
# neither resolves nor downloads anything from PyPI. Their own dependencies (numpy, pillow, pyparsing, fonttools,
# typing-extensions, charset-normalizer) are Pyodide's. rectpack has no wheel on PyPI, so build one; for the others
# take the pure-Python wheel (ezdxf also has compiled ones, which Pyodide cannot load).
lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
ver = lambda n: re.search(rf'^name = "{n}"\nversion = "([^"]+)"', lock, re.M).group(1)
pip = ["uv", "run", "--no-project", "--with", "pip", "python", "-m", "pip"]
# networkx as a wheel rather than Pyodide's package, which depends on matplotlib (7 MB the app never imports): the
# version Pyodide 314.0.8 ships, so only the download changes. Move it with PYODIDE in lamina3d/web/static/browser-worker.js.
NETWORKX = "3.6.1"
subprocess.run([*pip, "wheel", f"rectpack=={ver('rectpack')}", "--no-deps", "-q", "-w", str(py)], check=True)
subprocess.run([*pip, "download", *(f"{n}=={ver(n)}" for n in ("trimesh", "python-multipart", "ezdxf", "reportlab")),
                f"networkx=={NETWORKX}", "--no-deps", "--only-binary=:all:", "--platform", "any", "--python-version", "3.14", "-q", "-d", str(py)], check=True)
# at start-up: what the first slice imports. On first use: what only writes DXF and PDF/EPS files (browser-worker.js)
wheels = lambda *names: [w.name for n in names for w in py.glob(f"{n.replace('-', '_')}-*.whl")]
reqs = wheels("trimesh", "python-multipart", "rectpack", "networkx")
(py / "requirements.txt").write_text("\n".join(reqs) + "\n")
(py / "export-requirements.txt").write_text("\n".join(wheels("ezdxf", "reportlab")) + "\n")

# Counting visits to the published landing page only — never in the app people self-host, and never in the app at
# all unless its reader opts in (lamina3d/web/static/index.html asks first and defaults to off).
#
# GoatCounter sets no cookies, keeps no IP address and builds no cross-site profile, so under GDPR/ePrivacy it
# needs no consent banner: there is nothing stored on the reader's device to ask permission for. That matters here
# beyond the law — a consent banner on a page whose pitch is "your models never leave your machine" would be its
# own contradiction. The footer discloses what is counted anyway, because transparency is owed either way.
#
# Set COUNT_URL to the endpoint (https://<code>.goatcounter.com/count). Unset = no counting anywhere.
if count := os.environ.get("COUNT_URL"):
    # Worth pinning to a versioned script with Subresource Integrity once set up — GoatCounter publishes
    # count.vN.js with a published hash for exactly that. Do not guess the hash: a wrong one blocks the script.
    tag = f'<script data-goatcounter="{count}" async src="//gc.zgo.at/count.js"></script>'
    (site / "index.html").write_text(
        (site / "index.html").read_text(encoding="utf-8").replace("</head>", tag + "</head>", 1), encoding="utf-8")
    # The app gets the endpoint but not the script: it loads the script itself, beside a box that switches usage off.
    (app / "index.html").write_text(
        (app / "index.html").read_text(encoding="utf-8")
        .replace("</head>", f'<meta name="count-url" content="{count}"></head>', 1), encoding="utf-8")

# The "report a problem" dialog is one file, shared by the landing page and the app. It posts nowhere — it opens a
# prefilled email or the GitHub issue form — so there is nothing to configure and it behaves the same here as in a
# self-hosted copy.
shutil.copy(ROOT / "lamina3d" / "web" / "static" / "feedback.js", site / "feedback.js")

(site / "README.md").write_text("---\ntitle: Lamina\nemoji: 🪚\nsdk: static\napp_file: index.html\nlicense: agpl-3.0\n"
                                "short_description: Free laser and CNC slicer, Slicer for Fusion 360 alternative\n"   # 60 characters at most
                                "tags: [laser-cutting, cnc, papercraft, slicer-for-fusion-360, lamina3d, laser-slicer, 3d-printing, stl]\n---\n", encoding="utf-8")   # Hugging Face static Space
print(f"_site: {sum(f.stat().st_size for f in site.rglob('*') if f.is_file()) / 1e6:.1f} MB, app/static/py: {reqs}")
