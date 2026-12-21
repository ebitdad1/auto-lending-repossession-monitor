"""Write the site: index.html (from template.html) plus data.json beside it.

Usage: python build_site.py data/dashboard.json template.html site/   (directory -> index.html + data.json)
       python build_site.py data/dashboard.json template.html out.html  (single self-contained file)
"""
import sys, os, shutil
src, tpl, out = sys.argv[1:4]
html = open(tpl).read()
if out.endswith(".html"):
    open(out, "w").write(html.replace("__DATA__", open(src).read().replace("</", "<\\/")))
else:
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "index.html"), "w").write(html.replace("__DATA__", ""))
    shutil.copyfile(src, os.path.join(out, "data.json"))
    # per-bank / per-credit-union long history, bundled into 64 files per kind (id % 64); the page loads one bundle on demand
    import json, glob
    hist = os.path.join(os.path.dirname(src), "hist")
    shutil.rmtree(os.path.join(out, "hist"), ignore_errors=True)
    for kind in ("bank", "cu"):
        files = glob.glob(os.path.join(hist, kind, "*.json"))
        if not files: continue
        chunks = {}
        for f in files:
            k = os.path.basename(f)[:-5]
            try: chunks.setdefault(int(k) % 64, {})[k] = json.load(open(f))
            except ValueError: continue
        os.makedirs(os.path.join(out, "hist", kind), exist_ok=True)
        for c, d in chunks.items():
            json.dump(d, open(os.path.join(out, "hist", kind, f"{c}.json"), "w"), separators=(",", ":"))
print("wrote", out)
