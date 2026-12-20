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
print("wrote", out)
