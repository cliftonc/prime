"""Compare what the site shows with the real thing.

usage: check.py <folder of outputs written by run.sh>

Every <figure class="code"> says where its text comes from:
  data-from="tests/docs/parts.ultra#find"  that part of the file, or all of it
  data-from="lib/prime/pool.ultra~"        a run of lines somewhere in the file
  data-output="name"                       what run.sh saved as name.txt
  data-recorded="scripts/verify.sh"        one past run; its list of checks must
                                           match the script and all have passed
The demo's recordings in site.js are made again and compared.
"""
import html, json, os, pathlib, re, subprocess, sys, tempfile

root = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "scripts"))
import check_broken

outputs = pathlib.Path(sys.argv[1])
passed = 0
bad = []


def same(what, want, got):
    global passed
    if want == got:
        passed += 1
        return
    bad.append(what)
    print(f"FAIL {what}\n  real:\n{want}\n  on the site:\n{got}")


def dedent(text):
    lines = text.rstrip("\n").split("\n")
    pad = min((len(l) - len(l.lstrip()) for l in lines if l.strip()), default=0)
    return "\n".join(l[pad:] for l in lines)


for page in sorted((root / "site").glob("*.html")):
    source = page.read_text()
    if "data-pending" in source:
        bad.append(f"{page.name}: unfinished placeholder")
        print("FAIL", bad[-1])
    for attrs, body in re.findall(r'<figure class="code"([^>]*)>.*?<code>(.*?)</code>', source, re.S):
        shown = html.unescape(re.sub(r"<[^>]+>", "", body))
        a = dict(re.findall(r'data-(\w+)="([^"]*)"', attrs))
        what = f"{page.name}: {a.get('from') or a.get('output') or a.get('recorded') or shown[:40]!r}"
        if "from" in a:
            name, _, part = a["from"].partition("#")
            text = (root / name.rstrip("~")).read_text()
            if name.endswith("~"):
                same(what, True, any(dedent(shown) == dedent("\n".join(text.split("\n")[i:i + shown.count("\n") + 1]))
                                     for i in range(text.count("\n") + 1)))
                continue
            if part:
                text = re.search(rf"^ *# \[{part}\n(.*?)^ *# {part}\]", text, re.S | re.M)[1]
            same(what, dedent(text), shown)
        elif "output" in a:
            same(what, (outputs / f"{a['output']}.txt").read_text().rstrip("\n"), shown)
        elif "recorded" in a:
            checks = re.findall(r"^(?:\[.*?\] && )?start (\S+)", (root / a["recorded"]).read_text(), re.M)
            checks = [c for c in checks if c != "reserved-names"]
            same(what, checks, re.findall(r"^ok +(\S+)", shown, re.M))
            same(what + " passed", f"{len(checks)} of {len(checks)} checks passed", re.search(r"\d+ of \d+ checks passed", shown)[0])
        else:
            bad.append(what)
            print("FAIL no source given for", what)

# setup.txt gives the same commands that start.sh runs, and names a real script.
setup = (root / "site/setup.txt").read_text()
steps = re.search(r"^# \[copy\n(.*?)^# copy\]", (root / "tests/docs/start.sh").read_text(), re.S | re.M)[1]
same("setup.txt: commands from start.sh", True, all(f"       {l}\n" in setup for l in steps.splitlines()))
same("setup.txt: scripts exist", True, all((root / f).is_file() for f in re.findall(r'\$PRIME/(scripts/[\w.-]+)', setup)))

# The demo: break the same rules again and expect the same words from the checker.
script = (root / "site/assets/site.js").read_text()
recorded = json.loads(re.search(r"/\* RECORDED \*/ (\{.*?\n\})", script, re.S)[1])
same("demo: unbroken pool", (outputs / "check-pool.txt").read_text().strip(), recorded["pass"])
edits = {}
for line in (root / "tests/broken/mutations.txt").read_text().splitlines():
    if line.strip() and not line.startswith("#"):
        name, rule, tx, edit = [p.strip() for p in line.split(" | ", 3)]
        edits[name] = tx, edit
with tempfile.TemporaryDirectory() as tmp:
    for name, shown in recorded["broken"].items():
        f = pathlib.Path(tmp) / f"{name}.ultra"
        f.write_text(check_broken.break_copy(*edits[name], 0))
        r = subprocess.run([check_broken.ultra, "check", str(f)], capture_output=True, text=True, env=check_broken.env)
        # The last line only names the temporary file.
        same(f"demo: {name}", (r.stdout + r.stderr).split("\n")[:2], shown.split("\n")[:2])

print(f"{passed} passed, {len(bad)} failed")
sys.exit(bool(bad))
