"""Break the pool rules one at a time, on every connection, and require
`ultra check` to notice.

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
count = int(re.search(r"io POOL_SIZE \(\).*\n  return (\d+)", source)[1])


def break_copy(tx, edits, c):
    head, start, rest = source.partition(f"\ntx {tx}_{c} ")
    assert start, f"no transition {tx}_{c}"
    body, end, tail = rest.partition("\n\n")
    for edit in edits.split(";"):
        edit = edit.replace("{c}", str(c)).replace("{d}", str((c + 1) % count))
        old, _, new = edit.partition("=>")
        assert body.count(f"\n  {old}\n") == 1, f"{tx}_{c}: line not found: {old}"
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
    whole, _, out = run(outdir / f"{name}_{c}.ultra", text)
    only = "\n".join(l for l in text.split("\n")
                     if not l.startswith("inv ") or l.startswith(f"inv {rule}_{c} "))
    alone, trace, out2 = run(outdir / f"{name}_{c}_{rule}_only.ultra", only)
    ok = whole is not None and alone == f"{rule}_{c}"
    return ok, f"whole: {whole or out.strip()[:80]}; alone: {alone or out2.strip()[:80]}", trace


def main(outdir):
    clean = subprocess.run([ultra, "check", str(root / "lib/prime/pool.ultra")],
                           capture_output=True, text=True, env=env)
    print("unbroken:", (clean.stdout + clean.stderr).strip())
    if clean.returncode != 0 or "exhaustive:true" not in clean.stdout + clean.stderr:
        print("the unbroken pool must check completely first")
        return 1
    bad = total = 0
    with ThreadPoolExecutor(8) as pool:
        for line in (root / "tests/broken/mutations.txt").read_text().splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            name, rule, tx, edits = [p.strip() for p in line.split(" | ", 3)]
            jobs = [(name, rule, c, break_copy(tx, edits, c), outdir) for c in range(count)]
            results = list(pool.map(check, jobs))
            caught = sum(ok for ok, _, _ in results)
            total += count
            bad += count - caught
            print(f"{'caught' if caught == count else 'MISSED'} {caught}/{count}  {name:33} {rule}")
            print(f"            {results[0][2]}")
            for c, (ok, hit, _) in enumerate(results):
                if not ok:
                    print(f"            connection {c}: {hit}")
    print(f"{total - bad}/{total} broken copies caught")
    return bad != 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        path = pathlib.Path(sys.argv[1])
        path.mkdir(parents=True, exist_ok=True)
        sys.exit(main(path))
    with tempfile.TemporaryDirectory() as tmp:
        sys.exit(main(pathlib.Path(tmp)))
