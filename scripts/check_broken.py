"""Break the pool rules one at a time, on every connection, and primegen's rules
for changing a database, and require `ultra check` to notice.

A mistake often breaks several rules, and the checker reports only the first it
meets. So each broken copy is checked twice: as it is, which must fail, and
with every other rule removed, which must fail on the rule named for it.

usage: check_broken.py [outdir]     keeps the broken copies there if given
Uses the binary in $ULTRA, or ~/.local/share/ultralang/latest/bin/ultra.
"""
import os, pathlib, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

root = pathlib.Path(__file__).resolve().parent.parent
home = pathlib.Path.home() / ".local/share/ultralang/latest"
ultra = os.environ.get("ULTRA", str(home / "bin/ultra"))
env = {"ULTRA_LIB_PATH": str(pathlib.Path(ultra).parent.parent / "lib"), **os.environ}
source = (root / "lib/prime/pool.ultra").read_text()
changes = (root / "tools/primegen/rules.ultra").read_text()
count = int(re.search(r"io POOL_SIZE \(\).*\n  return (\d+)", source)[1])


def break_copy(tx, edits, c, text=source):
    """Connection c of the pool, or, if c is None, a text without connections."""
    if c is not None:
        tx = f"{tx}_{c}"
        edits = edits.replace("{c}", str(c)).replace("{d}", str((c + 1) % count))
    head, start, rest = text.partition(f"\ntx {tx} ")
    assert start, f"no transition {tx}"
    body, end, tail = rest.partition("\n\n")
    for edit in edits.split(";"):
        old, _, new = edit.partition("=>")
        assert body.count(f"\n  {old}\n") == 1, f"{tx}: line not found: {old}"
        body = body.replace(f"\n  {old}\n", f"\n  {new}\n" if new else "\n")
    return head + start + body + end + tail


def run(f, text):
    f.write_text(text)
    r = subprocess.run([ultra, "check", str(f)], capture_output=True, text=True, env=env)
    out = r.stdout + r.stderr
    f.with_suffix(".txt").write_text(out)
    hit = re.search(r"invariant violated: (\w+)", out)
    trace = re.search(r"trace: (.*)", out)
    return (hit[1] if r.returncode != 0 and hit else None), trace[1] if trace else "", out


def check(job):
    name, rule, c, text, outdir = job
    if c is not None:
        rule = f"{rule}_{c}"
    whole, _, out = run(outdir / f"{name}_{c}.ultra", text)
    only = "\n".join(l for l in text.split("\n")
                     if not l.startswith("inv ") or l.startswith(f"inv {rule} "))
    alone, trace, out2 = run(outdir / f"{name}_{c}_{rule}_only.ultra", only)
    ok = whole is not None and alone == rule
    return ok, f"whole: {whole or out.strip()[:80]}; alone: {alone or out2.strip()[:80]}", trace


def try_all(pool, listed, copies, text, outdir):
    """Break each copy as the file says. Returns how many were caught and tried."""
    caught = tried = 0
    for line in (root / "tests/broken" / listed).read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, rule, tx, edits = [p.strip() for p in line.split(" | ", 3)]
        jobs = [(name, rule, c, break_copy(tx, edits, c, text), outdir) for c in copies]
        results = list(pool.map(check, jobs))
        hits = sum(ok for ok, _, _ in results)
        caught += hits
        tried += len(copies)
        print(f"{'caught' if hits == len(copies) else 'MISSED'} {hits}/{len(copies)}  {name:33} {rule}")
        print(f"            {results[0][2]}")
        for c, (ok, hit, _) in zip(copies, results):
            if not ok:
                print(f"            {'' if c is None else f'connection {c}: '}{hit}")
    return caught, tried


def main(outdir):
    for name in ("lib/prime/pool.ultra", "tools/primegen/rules.ultra"):
        clean = subprocess.run([ultra, "check", str(root / name)], capture_output=True, text=True, env=env)
        print(f"unbroken {name}:", (clean.stdout + clean.stderr).strip())
        if clean.returncode != 0 or "exhaustive:true" not in clean.stdout + clean.stderr:
            print("the unbroken rules must check completely first")
            return 1
    with ThreadPoolExecutor(8) as pool:
        a = try_all(pool, "mutations.txt", range(count), source, outdir)
        b = try_all(pool, "changes.txt", [None], changes, outdir)
    print(f"{a[0] + b[0]}/{a[1] + b[1]} broken copies caught")
    return a[0] != a[1] or b[0] != b[1]


if __name__ == "__main__":
    if len(sys.argv) > 1:
        path = pathlib.Path(sys.argv[1])
        path.mkdir(parents=True, exist_ok=True)
        sys.exit(main(path))
    with tempfile.TemporaryDirectory() as tmp:
        sys.exit(main(pathlib.Path(tmp)))
