"""Everything the tracker promises, checked against a real Postgres.

usage: run.py        about a minute; needs psql, Postgres tools and macOS
Starts a throwaway Postgres on 127.0.0.1:54351 and trackers on free ports, and
stops them all. ULTRA picks the compiler, PG_BIN the Postgres tools.
"""
import datetime, http.client, os, pathlib, re, shutil, socket, struct, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

here = pathlib.Path(__file__).resolve().parent
root = here.parent.parent
app = root / "examples/tracker"
ultra = os.environ.get("ULTRA", str(pathlib.Path.home() / ".local/share/ultralang/latest/bin/ultra"))
env = {"ULTRA_LIB_PATH": str(pathlib.Path(ultra).parent.parent / "lib"), **os.environ}
pg_bin = os.environ.get("PG_BIN")
psql_tool = f"{pg_bin}/psql" if pg_bin else "psql"
PG = 54351
passed, failed = 0, []


def ok(what, good, detail=""):
    global passed
    if good:
        passed += 1
        print("ok  ", what)
    else:
        failed.append(what)
        print("FAIL", what, "|", str(detail)[:400])


def run(*cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=env, **kw)
    return r.returncode, r.stdout + r.stderr


def sql(q, file=None):
    r = subprocess.run([psql_tool, "-h", "127.0.0.1", "-p", str(PG), "-U", "prime", "-d", "prime", "-XAtq",
                        "-v", "ON_ERROR_STOP=1", *(["-f", str(file)] if file else ["-c", q])],
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("psql: " + r.stderr)
    return r.stdout.strip()


# ---- Rules ----

def broken_copies(tmp):
    source = (app / "rules.ultra").read_text()
    out = []
    for line in (here / "broken.txt").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, rule, tx, edits = [x.strip() for x in line.split(" | ", 3)]
        head, start, rest = source.partition(f"\ntx {tx} ")
        body, end, tail = rest.partition("\n\n")
        for edit in edits.split(";"):
            old, _, new = edit.partition("=>")
            assert body.count(f"\n  {old}\n") == 1, f"{name}: {old}"
            body = body.replace(f"\n  {old}\n", f"\n  {new}\n" if new else "\n")
        whole = head + start + body + end + tail
        alone = "\n".join(l for l in whole.split("\n") if not l.startswith("inv ") or l.startswith(f"inv {rule} "))
        hits = []
        for kind, text in (("whole", whole), ("alone", alone)):
            f = tmp / f"{name}_{kind}.ultra"
            f.write_text(text)
            code, said = run(ultra, "check", f)
            m = re.search(r"invariant violated: (\w+)", said)
            hits.append(m[1] if code and m else None)
        trace = re.search(r"trace: (.*)", said)
        out.append((name, rule, hits, trace[1] if trace else said))
    return out


def build_app(tmp, name, change=None):
    """Build a copy, so the project folder stays as it is."""
    src = tmp / name
    shutil.copytree(app, src)
    shutil.copytree(root / "lib/prime", src / "lib/prime")
    if change:
        change(src)
    code, said = run(ultra, "build", src, "-o", tmp / f"{name}.bin")
    return tmp / f"{name}.bin" if code == 0 else said


def without_step_rule(src):
    f = src / "rules.ultra"
    old = "  guard to - desk == 1 || desk - to == 1\n"
    assert f.read_text().count(old) == 1
    f.write_text(f.read_text().replace(old, ""))


def without_step_rule_or_invariants(src):
    """`ultra build` checks too, so the invariants have to go to get a binary."""
    without_step_rule(src)
    f = src / "rules.ultra"
    f.write_text("\n".join(l for l in f.read_text().split("\n") if not l.startswith("inv ")))


def regenerate(tmp):
    code, said = run(ultra, "build", root / "tools/primegen", "-o", tmp / "primegen")
    if code:
        return False, said
    shutil.copytree(app / "schema", tmp / "schema")
    for f in tmp.glob("schema/*.ultra"):
        f.unlink()
    code, said = run(tmp / "primegen", tmp / "schema/tables.prime", tmp / "schema")
    files = lambda d: {str(f.relative_to(d)): f.read_text() for f in d.rglob("*") if f.is_file()}
    a, b = files(app / "schema"), files(tmp / "schema")
    differ = [n for n in sorted(a.keys() | b.keys()) if code or a.get(n) != b.get(n)]
    return not differ, said + " differ: " + ", ".join(differ)


# ---- A running tracker ----

class Tracker:
    def __init__(self, binary, tmp, name, pg_port=PG, start=app / "start.sh"):
        self.log = tmp / f"{name}.log"
        settings = {**env, "PGHOST": "127.0.0.1", "PGPORT": str(pg_port), "PGUSER": "prime", "PGDATABASE": "prime",
                    "TRACKER_FONTS": str(root / "site/assets/fonts")}
        self.p = subprocess.Popen([str(start), str(binary), "0"], stdin=subprocess.DEVNULL,
                                  stdout=self.log.open("w"), stderr=subprocess.STDOUT, env=settings)
        for _ in range(400):
            m = re.search(r"http://127\.0\.0\.1:(\d+)", self.log.read_text())
            if m:
                break
            time.sleep(0.05)
        else:
            raise SystemExit(f"{name} did not start: {self.log.read_text()}")
        self.port = int(m[1])
        self.home = f"http://127.0.0.1:{self.port}"

    def ask(self, method, path, form=None, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Origin": self.home} if method == "POST" and headers is None else dict(headers or {})
        if form is not None:
            body = urlencode(form)
            h["Content-Type"] = "application/x-www-form-urlencoded"
        c.request(method, path, body, h)
        r = c.getresponse()
        text = r.read().decode()
        c.close()
        return r.status, text, r.headers

    def get(self, path, headers=None):
        return self.ask("GET", path, headers=headers)

    def post(self, path, form, headers=None):
        return self.ask("POST", path, form, headers)

    def raw(self, data, hang_up_after=None):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        if hang_up_after is not None:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            s.sendall(data)
            if hang_up_after:
                s.recv(hang_up_after)
            s.close()
            return b""
        s.sendall(data)
        got = b""
        try:
            while chunk := s.recv(65536):
                got += chunk
        except (ConnectionResetError, TimeoutError):
            pass
        s.close()
        return got

    def footprint(self):
        out = subprocess.run(["footprint", "-p", str(self.p.pid), "-f", "bytes"], capture_output=True, text=True)
        return int(re.search(r"Footprint: (\d+) B", out.stdout)[1])

    def growth(self, method, path, forms, n):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        def go(k):
            for i in range(k):
                c.request(method, path, urlencode(forms[i % len(forms)]) if forms else None,
                          {"Origin": self.home} if forms else {})
                r = c.getresponse()
                r.read()
                assert r.status in (200, 303), r.status
        go(200)
        before = self.footprint()
        go(n)
        return (self.footprint() - before) // n

    def stop(self):
        self.p.terminate()
        self.p.wait()


def titles(html):
    return re.findall(r"<div class='what'><a href='[^']*'>(.*?)</a>", html)


def beneath(html):
    """Each issue in a list, with the titles drawn beneath it."""
    out, inside = {}, False
    for tag, title in re.findall(r"(<ul class='subs'|</ul>|<div class='what'><a href='[^']*'>(.*?)</a>)", html):
        if tag.startswith("<ul"):
            inside = True
        elif tag == "</ul>":
            inside = False
        elif inside:
            out[top].append(title)
        else:
            top = title
            out[top] = []
    return out


def details(html, title):
    """The words under one title in a list."""
    after = html.split(f">{title}</a>", 1)[1].split("</div>", 1)[0]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", after)).strip()


def everyday(t):
    ok("no projects yet", "No projects yet." in t.get("/")[1])
    s, _, h = t.post("/projects", {"name": "  Shed roof ", "issues": "Measure it\r\n\r\n Buy felt \r\nFit gutter"})
    ok("add a project with first issues", s == 303 and h["Location"] == "/projects/1?note=1", (s, h["Location"]))
    ok("psql: project and its issues", sql("select p.name, i.title, i.status, i.priority from issues i join projects p on p.key = i.project order by i.key")
       == "Shed roof|Measure it|1|2\nShed roof|Buy felt|1|2\nShed roof|Fit gutter|1|2", sql("table issues"))
    s, _, h = t.post("/projects/1/issues", {"title": "Find ladder", "level": 4})
    ok("add an issue", s == 303 and sql("select title, status, priority from issues where key = 4") == "Find ladder|1|4", s)
    s, _, _ = t.post("/issues/4", {"title": "Borrow ladder", "level": 3})
    ok("edit an issue; status untouched", s == 303 and sql("select title, status, priority from issues where key = 4") == "Borrow ladder|1|3", s)
    status = lambda: sql("select status from issues where key = 4")
    move = lambda a, b: t.post("/issues/4/move", {"from": a, "to": b})
    s, page, _ = move(1, 3)
    ok("open -> done is refused", s == 409 and "one step at a time" in page and status() == "1", (s, status()))
    walk = []
    for a, b in ((1, 2), (2, 1), (1, 2), (2, 3)):
        walk.append((move(a, b)[0], status()))
    ok("open -> doing -> open -> doing -> done", walk == [(303, "2"), (303, "1"), (303, "2"), (303, "3")], walk)
    ok("done -> open is refused", move(3, 1)[0] == 409 and status() == "3")
    ok("staying put is refused", move(3, 3)[0] == 409 and status() == "3")
    ok("a stale button is refused", move(1, 2)[0] == 409 and status() == "3")
    ok("done -> doing", move(3, 2)[0] == 303 and status() == "2")
    ok("impossible statuses are refused", [t.post("/issues/4/move", {"from": 2, "to": x})[0] for x in (0, 4, -1, "3 or 1=1", "")] == [400] * 5 and status() == "2")

    t.post("/projects/1/issues", {"title": "Paint", "level": 1})
    show = lambda q: titles(t.get("/projects/1" + q)[1])
    ok("all, most urgent first", show("") == ["Borrow ladder", "Measure it", "Buy felt", "Fit gutter", "Paint"], show(""))
    ok("filter by status", show("?status=2") == ["Borrow ladder"], show("?status=2"))
    ok("filter by priority", show("?priority=1") == ["Paint"], show("?priority=1"))
    ok("filter by both", show("?status=1&priority=2") == ["Measure it", "Buy felt", "Fit gutter"])
    ok("nothing matches", "No issues match." in t.get("/projects/1?status=3")[1])
    ok("bad filters are refused", [t.get("/projects/1" + q)[0] for q in ("?status=9", "?priority=x", "?page=0", "?page=-1", "?page=99999999999999999999")] == [400] * 5)
    ok("the filter survives a change", t.post("/issues/1", {"title": "Measure it", "level": 2, "status": 1, "priority": 2, "page": 1})[2]["Location"] == "/projects/1?status=1&priority=2&note=3")
    s, _, _ = t.post("/issues/5/remove", {})
    ok("remove an issue", s == 303 and sql("select count(*) from issues where key = 5") == "0", s)
    ok("removing it again is not found", t.post("/issues/5/remove", {})[0] == 404)

    sql("insert into projects (name) values ('Long list'); insert into issues (project, title, status, priority) select 2, 'n' || g, 1, 1 from generate_series(1, 51) g")
    one, two = t.get("/projects/2")[1], t.get("/projects/2?page=2")[1]
    ok("51 issues take two pages", len(titles(one)) == 50 and titles(two) == ["n51"] and ">Next<" in one and ">Next<" not in two)


def hostile_text(t):
    nasty = """<script>alert('x')</script> "quoted" & 'single' ünï ✓; drop table issues"""
    safe = "&lt;script&gt;alert(&#39;x&#39;)&lt;/script&gt; &quot;quoted&quot; &amp; &#39;single&#39; ünï ✓; drop table issues"
    t.post("/projects", {"name": nasty[:80], "issues": nasty})
    k = sql("select max(key) from projects")
    i = sql("select max(key) from issues")
    ok("psql: text saved exactly", sql(f"select title from issues where key = {i}") == nasty, sql(f"select title from issues where key = {i}"))
    pages = [t.get(p)[1] for p in ("/", f"/projects/{k}", f"/issues/{i}")]
    ok("markup is shown as text on every page", not any("<script" in x or 'title>"' in x for x in pages))
    ok("escaped in a heading and a link", safe in pages[1] and safe[:60] in pages[0])
    ok("escaped inside an attribute", f"value='{safe}'" in pages[2], pages[2])
    s, page, _ = t.post(f"/projects/{k}/issues", {"title": "'><script>" + "x" * 200, "level": 2})
    ok("a refused form gives the text back, escaped", s == 422 and "value='&#39;&gt;&lt;script&gt;xxx" in page and "<script" not in page, s)
    before = sql("select count(*) from issues")
    got = [t.post(f"/projects/{k}/issues", f)[0] for f in ({"title": "   ", "level": 1}, {"title": "x" * 201, "level": 1},
           {"title": b"\xff\xfe", "level": 1}, {"title": "a\0b", "level": 1}, {"title": "a\nb", "level": 1})]
    ok("empty, long, non-UTF-8, NUL and two-line titles are refused", got == [422] * 5, got)
    got = [t.post(f"/projects/{k}/issues", f)[0] for f in ({"title": "x"}, {"title": "x", "level": 5}, {"title": "x", "level": "1e1"})]
    ok("so is a project with unreadable first issues", t.post("/projects", {"name": "x", "issues": b"\xff"})[0] == 400)
    ok("missing and impossible priorities are refused", got == [400] * 3, got)
    ok("none of those were saved", sql("select count(*) from issues") == before)
    ok("200 characters is allowed, counted as characters", t.post(f"/projects/{k}/issues", {"title": "é" * 200, "level": 1})[0] == 303)


def strangers(t):
    count = lambda: sql("select count(*) from projects")
    before = count()
    form = {"name": "Nope"}
    cases = {
        "another site's Origin": {"Origin": "http://evil.example"},
        "Origin: null": {"Origin": "null"},
        "no Origin or Sec-Fetch-Site": {},
        "Sec-Fetch-Site: cross-site": {"Sec-Fetch-Site": "cross-site", "Origin": t.home},
        "Sec-Fetch-Site: same-site": {"Sec-Fetch-Site": "same-site"},
        "another port on this computer": {"Origin": "http://127.0.0.1:1"},
        "localhost page posting to 127.0.0.1": {"Origin": f"http://localhost:{t.port}"},
    }
    for what, h in cases.items():
        ok(f"POST refused: {what}", t.post("/projects", form, h)[0] == 403)
    ok("another domain pointed at this server is refused", t.post("/projects", form, {"Host": f"evil.example:{t.port}", "Origin": f"http://evil.example:{t.port}"})[0] == 421
       and t.get("/", {"Host": f"evil.example:{t.port}"})[0] == 421)
    two = t.raw(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{t.port}\r\n\r\n".encode()
                + f"GET / HTTP/1.1\r\nHost: evil.example:{t.port}\r\nConnection: close\r\n\r\n".encode())
    ok("a good first request does not vouch for the next", re.findall(rb"HTTP/1.1 (\d+)", two) == [b"200", b"421"], two[:80])
    ok("GET changes nothing", [t.get(p)[0] for p in ("/issues/1/remove", "/issues/1/move?from=1&to=2", "/projects/1/issues")] == [404] * 3)
    ok("other methods are refused", [t.ask(m, "/", headers={"Origin": t.home})[0] for m in ("DELETE", "PUT", "HEAD")] == [405] * 3)
    ok("nothing was added by any of them", count() == before)
    ok("Sec-Fetch-Site: same-origin is accepted", t.post("/projects", {"name": "Fine"}, {"Sec-Fetch-Site": "same-origin"})[0] == 303)
    ok("so is localhost, from its own pages", t.post("/projects", {"name": "Fine too"}, {"Host": f"localhost:{t.port}", "Origin": f"http://localhost:{t.port}"})[0] == 303)

    paths = ["/projects/0", "/projects/-1", "/projects/99999", "/projects/1x", "/projects/01", "/projects/99999999999999999999999",
             "/issues/0", "/issues/abc", "/issues/99999", "/issues/1/nope", "/issues/", "/projects/", "/projects", "//", "/x", "/issues/1%20", "/a/b/c/d/e/f/g/h/i/j/k/l"]
    got = [t.get(p)[0] for p in paths]
    ok("bad and unknown addresses are not found", got == [404] * len(paths), list(zip(paths, got)))
    ok("adding to a missing project is not found", t.post("/projects/99999/issues", {"title": "x", "level": 1})[0] == 404)
    ok("a body over 16 KB is refused", t.post("/projects", {"name": "x" * 17000})[0] == 413)
    head = f"POST /projects HTTP/1.1\r\nHost: 127.0.0.1:{t.port}\r\nOrigin: {t.home}\r\n".encode()
    big = t.raw(head + b"Content-Length: 200000\r\n\r\n" + b"x" * 70000)
    ok("a body over 64 KB is cut off", big == b"" or b" 413 " in big[:20], big[:60])
    ok("a chunked body is refused", b" 411 " in t.raw(head + b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n")[:20])
    ok("not HTTP at all", b" 400 " in t.raw(b"hello there\r\n\r\n")[:20])
    ok("still serving", t.get("/")[0] == 200)


def due_dates(t):
    t.post("/projects", {"name": "Dates"})
    k = sql("select max(key) from projects")
    add = lambda title, due: t.post(f"/projects/{k}/issues", {"title": title, "level": 2, "due": due})
    saved = lambda title: sql(f"select coalesce(to_char(due at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'), 'none') from issues where project = {k} and title = '{title}'")
    good = ["2027-03-01", "2028-02-29", "2000-02-29", "0001-01-01", "9999-12-31", "1969-12-31"]
    for d in good:
        add(f"on {d}", d)
    got = [saved(f"on {d}") for d in good]
    ok("due dates are saved as midnight UTC, leap days too", got == [f"{d} 00:00:00.000000" for d in good], got)
    page = t.get(f"/projects/{k}")[1]
    ok("and shown as the same day", details(page, "on 2028-02-29") == "Due 29 Feb 2028" and details(page, "on 2027-03-01") == "Due 1 Mar 2027"
       and all(f"<time datetime='{d}'>" in page for d in good), details(page, "on 2028-02-29"))
    key = sql(f"select key from issues where title = 'on 2028-02-29'")
    ok("and as the date field's value", "name='due' min='0001-01-01' max='9999-12-31' value='2028-02-29'" in t.get(f"/issues/{key}")[1])

    bad = ["2027-02-29", "2100-02-29", "2027-04-31", "2027-13-01", "2027-00-10", "2027-01-00", "0000-01-01", "01/03/2027", "2027-3-1",
           "20270301", "tomorrow", "2027-03-01T09:00", "2027-03-01T09:00:00Z", " 2027-03-01", "12027-03-01", "-001-01-01", "infinity", "'><b>x", "2027-03-0\0", b"\xff\xff"]
    before = sql("select count(*) from issues")
    got = [add("bad", d) for d in bad]
    ok("anything that isn't a real day is refused, with the reason", all(s == 422 and "real day, such as 2027-03-01" in page and "value='bad'" in page and "<b>" not in page for s, page, _ in got),
       [(d, s) for d, (s, _, _) in zip(bad, got) if s != 422])
    s, page, _ = t.post(f"/issues/{key}", {"title": "New title", "level": 3, "due": "2027-02-29"})
    ok("on the edit form too, and nothing is changed", s == 422 and "real day" in page and "New title" in page and saved("on 2028-02-29").startswith("2028-02-29") and sql("select count(*) from issues") == before, s)
    t.post(f"/issues/{key}", {"title": "Changed", "level": 2, "due": "2027-05-06"})
    ok("a due date can be changed", saved("Changed").startswith("2027-05-06"), saved("Changed"))
    t.post(f"/issues/{key}/move", {"from": 1, "to": 2})
    ok("moving an issue keeps it", saved("Changed").startswith("2027-05-06"), saved("Changed"))
    t.post(f"/issues/{key}", {"title": "Changed", "level": 2, "due": ""})
    ok("and cleared", saved("Changed") == "none" and details(t.get(f"/projects/{k}")[1], "Changed") == "")

    sql(f"update issues set status = 3 where title = 'on 1969-12-31'")
    today = datetime.date.fromisoformat(sql("select (now() at time zone 'UTC')::date"))
    for word, days in (("yesterday", -1), ("today", 0), ("tomorrow", 1)):
        add(word, (today + datetime.timedelta(days)).isoformat())
    page = t.get(f"/projects/{k}")[1]
    said = {x: details(page, x).split()[0] for x in ("yesterday", "today", "tomorrow", "on 1969-12-31")}
    ok("overdue starts the day after, and never for finished issues", said == {"yesterday": "Overdue:", "today": "Due", "tomorrow": "Due", "on 1969-12-31": "Due"}, said)


def subtasks(t):
    nasty = "<script>alert('x')</script> \"sub\" & 'task'"
    safe = "&lt;script&gt;alert(&#39;x&#39;)&lt;/script&gt; &quot;sub&quot; &amp; &#39;task&#39;"
    t.post("/projects", {"name": "Parts", "issues": "Whole\nAlone"})
    t.post("/projects", {"name": "Other parts", "issues": "Elsewhere"})
    here, there = sql("select max(key) - 1 || ',' || max(key) from projects").split(",")
    key = lambda title: sql("select key from issues where title = '%s'" % title.replace("'", "''"))
    whole, alone, other = key("Whole"), key("Alone"), key("Elsewhere")
    s, _, h = t.post(f"/issues/{whole}/subtasks", {"title": nasty, "level": 4, "due": "2028-02-29", "status": 1, "priority": 0, "page": 1})
    sub = key(nasty)
    ok("add a sub-task", s == 303 and h["Location"] == f"/issues/{whole}?status=1&note=6" and "Sub-task added." in t.get(h["Location"])[1], (s, h["Location"]))
    ok("psql: its parent, project, status and own priority and date", sql(f"select project, parent, status, priority, (due at time zone 'UTC')::date from issues where key = {sub}") == f"{here}|{whole}|1|4|2028-02-29")
    for title in ("Second", "Third"):
        t.post(f"/issues/{whole}/subtasks", {"title": title, "level": 1})
    for a, b in ((1, 2), (2, 3)):
        s, _, _ = t.post(f"/issues/{key('Second')}/move", {"from": a, "to": b})
    s2, _, _ = t.post(f"/issues/{key('Third')}/move", {"from": 1, "to": 3})
    ok("the same status rules apply to them", s == 303 and s2 == 409)

    page = t.get(f"/projects/{here}")[1]
    ok("listed beneath their parent, in the order added", beneath(page) == {"Whole": [safe, "Second", "Third"], "Alone": []}, beneath(page))
    ok("with progress on the parent", details(page, "Whole") == "1 of 3 done" and "1 of 3 done" in t.get(f"/issues/{whole}")[1], details(page, "Whole"))
    page = t.get(f"/projects/{here}?priority=4")[1]
    ok("a filter that finds only the sub-task names its parent", beneath(page) == {safe: []} and details(page, safe).startswith("Part of Whole Due 29 Feb 2028"), page)
    page = t.get(f"/projects/{here}?status=1")[1]
    ok("one that finds both keeps them together, and still counts them all", beneath(page) == {"Whole": [safe, "Third"], "Alone": []} and details(page, "Whole") == "1 of 3 done", beneath(page))
    t.post(f"/issues/{whole}", {"title": nasty + "!", "level": 2})
    pages = [t.get(p)[1] for p in (f"/projects/{here}?priority=4", f"/issues/{sub}", f"/issues/{whole}", f"/projects/{here}")]
    ok("markup in either title is text on every page", all(safe in x and "<script" not in x for x in pages) and f"Part of <a href='/issues/{whole}?priority=4'>{safe}!</a>" in pages[0])

    before = sql("select count(*) from issues")
    s, page, _ = t.post(f"/issues/{sub}/subtasks", {"title": "Too deep", "level": 1})
    ok("a sub-task of a sub-task is refused", s == 409 and "can’t have sub-tasks" in page and "/subtasks'" not in t.get(f"/issues/{sub}")[1], s)
    bad = [t.post(f"/issues/{whole}/subtasks", {"title": "x", "level": 1, **f})[0] for f in ({"title": " "}, {"title": "x" * 201}, {"due": "2027-02-29"}, {"level": 9}, {"level": ""})]
    ok("so are bad titles, dates and priorities", bad == [422, 422, 422, 400, 400], bad)
    ok("and a missing parent", t.post("/issues/99999/subtasks", {"title": "x", "level": 1})[0] == 404)
    s, _, _ = t.post(f"/issues/{whole}/subtasks", {"title": "x", "level": 1}, {"Origin": "http://evil.example"})
    ok("and another site", s == 403 and t.get(f"/issues/{whole}/subtasks")[0] == 404 and sql("select count(*) from issues") == before)
    # The parent is in the address and its project comes from the database, so a form can't mix two projects.
    t.post(f"/projects/{there}/issues", {"title": "Mixed up", "level": 1, "parent": whole})
    t.post(f"/issues/{other}/subtasks", {"title": "Also mixed", "level": 1, "project": here, "parent": whole})
    t.post(f"/issues/{sub}", {"title": nasty, "level": 4, "due": "2028-02-29", "project": there, "parent": other})
    ok("no form can put a sub-task in another project than its parent", sql("select count(*) from issues i join issues p on p.key = i.parent where p.project <> i.project or p.parent is not null") == "0"
       and sql(f"select coalesce(parent, 0) from issues where title = 'Mixed up'") == "0" and sql(f"select parent from issues where key = {sub}") == whole)

    s, page, _ = t.post(f"/issues/{whole}/remove", {})
    ok("an issue with sub-tasks can't be removed", s == 409 and "Remove them first" in page and key(nasty + "!") == whole and f"/issues/{whole}/remove'" not in page, s)
    for title in (nasty, "Second", "Third"):
        t.post(f"/issues/{key(title)}/remove", {})
    ok("until they are gone", t.post(f"/issues/{whole}/remove", {})[0] == 303 and key(nasty + "!") == "")

    # Everything a page needs, asked for in a fixed number of queries.
    sql(f"""insert into issues (project, title, status, priority, due) select {there}, 'top ' || g, 1, 4, now() from generate_series(1, 60) g;
           insert into issues (project, parent, title, status, priority, due) select {there}, i.key, 'sub ' || g, 1 + g % 3, 1, now() from issues i, generate_series(1, 4) g where i.title like 'top %'""")
    small, large = queries(t, f"/projects/{here}?status=1"), queries(t, f"/projects/{there}?status=1")
    ok("240 sub-tasks take as many queries as none", small <= large <= 5, (small, large))
    page = t.get(f"/projects/{there}")[1]
    ok("a page is 50 issues and all of their sub-tasks", len(beneath(page)) == 50 and len(titles(page)) == 250 and ">Next<" in page, (len(beneath(page)), len(titles(page))))
    sql(f"delete from issues where project = {there} and parent is not null; delete from issues where project = {there}")


def queries(t, path):
    log = t.db_log.read_text
    sql("alter system set log_statement = 'all'")
    sql("select pg_reload_conf()")
    time.sleep(0.2)
    before = log().count("execute <unnamed>: ")
    assert t.get(path)[0] == 200
    n = log().count("execute <unnamed>: ") - before
    sql("alter system reset log_statement")
    sql("select pg_reload_conf()")
    return n


def upgrade(tmp):
    """A database made before due dates and sub-tasks, brought up to date."""
    at = {**env, "PGHOST": "127.0.0.1", "PGPORT": str(PG), "PGUSER": "prime", "PGDATABASE": "older"}
    ask = lambda *cmd: subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=at)
    sql("create database older")
    first = tmp / "first"
    first.mkdir()
    (first / "tables.prime").write_text("\n".join(x for x in (app / "schema/tables.prime").read_text().split("\n") if "maybe" not in x))
    ask(tmp / "primegen", first / "tables.prime", first)
    ask(psql_tool, "-qf", first / "schema.sql", "-c", "insert into projects (name) values ('Old'); insert into issues (project, title, status, priority) values (1, 'Kept', 2, 3)")
    ask(tmp / "primegen", "adopt", first)
    done = ask(tmp / "primegen", "apply", app / "schema")
    row = ask(psql_tool, "-XAtc", "select title, status, priority, parent is null, due is null from issues").stdout.strip()
    ok("primegen brings an older database up to date and keeps its issues", done.returncode == 0 and "the tables match" in done.stdout and row == "Kept|2|3|t|t", (done.stdout, done.stderr, row))


def database_trouble(t):
    leaks = lambda page: [w for w in ("boom", "relation", "constraint", "54351", "ERROR", "connect") if w in page]
    sql("""create function boom() returns trigger language plpgsql as $$ begin
           if new.title = 'boom' then raise exception 'boom from a trigger'; end if; return new; end $$;
           create trigger boom before insert or update on issues for each row execute function boom()""")
    before = sql("select count(*) from projects"), sql("select count(*) from issues")
    s, page, _ = t.post("/projects", {"name": "Half made", "issues": "one\ntwo\nboom\nfour"})
    ok("a failure part way adds neither project nor issues", s == 503 and (sql("select count(*) from projects"), sql("select count(*) from issues")) == before, s)
    ok("the browser is not shown why", not leaks(page), leaks(page))
    ok("the log says why", "boom from a trigger" in t.log.read_text())
    s, page, _ = t.post("/issues/1", {"title": "boom", "level": 1})
    ok("a failed save says so and changes nothing", s == 503 and not leaks(page) and sql("select title from issues where key = 1") == "Measure it", s)
    ok("working again straight after", t.post("/projects", {"name": "Whole", "issues": "one"})[0] == 303)
    sql("select pg_terminate_backend(pid) from pg_stat_activity where pid <> pg_backend_pid() and datname = 'prime'")
    time.sleep(0.2)
    got = [t.get("/")[0] for _ in range(3)]
    ok("recovers when its connections are cut", got[1:] == [200, 200], got)
    print("     answers after the cut:", got)


def no_database(binary, tmp):
    t = Tracker(binary, tmp, "nodb", pg_port=54359)
    try:
        s, page, _ = t.get("/")
        ok("missing database: a plain 503 page", s == 503 and "The database isn’t answering" in page and "54359" not in page, s)
        ok("missing database: the reason is logged", "database: " in t.log.read_text(), t.log.read_text())
        ok("missing database: styles still load", t.get("/assets/tracker.css")[0] == 200)
        ok("missing database: still running", t.p.poll() is None)
    finally:
        t.stop()


def hang_ups(t):
    ask = lambda p: f"GET {p} HTTP/1.1\r\nHost: 127.0.0.1:{t.port}\r\n\r\n".encode()
    for _ in range(100):
        try:
            t.raw(ask("/assets/inter.woff2"), hang_up_after=100)
            t.raw(ask("/projects/2"), hang_up_after=0)
            t.raw(ask("/projects/2") + ask("/assets/inter.woff2") * 5, hang_up_after=0)
        except OSError:
            return


def main(tmp):
    started = time.time()
    with ThreadPoolExecutor(8) as pool:
        check = pool.submit(run, ultra, "check", app / "rules.ultra")
        unit = pool.submit(run, ultra, "test", app / "rules.ultra")
        broken = pool.submit(broken_copies, tmp)
        fresh = pool.submit(regenerate, tmp)
        built = pool.submit(build_app, tmp, "tracker")
        loose = pool.submit(build_app, tmp, "loose", without_step_rule_or_invariants)
        refused = pool.submit(build_app, tmp, "refused", without_step_rule)
        db = tmp / "db"
        code, said = run(root / "scripts/dev-db.sh", "start", PG, db)
        if code:
            raise SystemExit(said)
        trackers = []
        try:
            code, said = check.result()
            print("ultra check rules.ultra:", said.strip())
            ok("the status rules check completely", code == 0 and "exhaustive:true" in said, said)
            code, said = unit.result()
            print(said.strip())
            ok("rules tests", code == 0 and "3 passed, 0 failed" in said, said)
            for name, rule, hits, trace in broken.result():
                ok(f"broken copy caught: {name} ({rule}) {trace}", hits[0] and hits[1] == rule, (hits, trace))
            ok("schema/ is what primegen writes today", *fresh.result())

            sql("", app / "schema/schema.sql")
            binary = built.result()
            if isinstance(binary, str):
                raise SystemExit("building the tracker: " + binary)
            said = refused.result()
            ok("the tracker cannot even be built with the step rule missing", "invariant violated: one_step_at_a_time" in str(said), said)
            t = Tracker(binary, tmp, "main")
            trackers.append(t)
            listening = run("lsof", "-nP", "-a", "-p", t.p.pid, "-iTCP", "-sTCP:LISTEN")[1]
            print(listening.strip().splitlines()[-1])
            ok("listens on 127.0.0.1 and nowhere else", re.findall(r"TCP (\S+) \(LISTEN\)", listening) == [f"127.0.0.1:{t.port}"], listening)
            code, said = run(binary)
            ok("will not start without start.sh", code == 2 and "start.sh" in said, (code, said))
            missing = pool.submit(no_database, binary, tmp)
            everyday(t)
            hostile_text(t)
            strangers(t)
            t.db_log = db / "server.log"
            due_dates(t)
            subtasks(t)
            upgrade(tmp)
            database_trouble(t)
            missing.result()

            u = Tracker(loose.result(), tmp, "loose")
            trackers.append(u)
            s, _, _ = u.post("/issues/2/move", {"from": 1, "to": 3})
            ok("with the step rule taken out of MOVE, the handler allows a skip", s == 303 and sql("select status from issues where key = 2") == "3", s)

            hang_ups(t)
            ok("300 browsers hanging up mid-response do not stop it", t.p.poll() is None and t.get("/")[0] == 200, t.p.poll())
            plain = tmp / "start-without-trap.sh"
            script = (app / "start.sh").read_text()
            assert "\ntrap '' PIPE\n" in script
            plain.write_text(script.replace("\ntrap '' PIPE\n", "\n"))
            plain.chmod(0o755)
            v = Tracker(binary, tmp, "no_trap", start=plain)
            hang_ups(v)
            time.sleep(0.2)
            ok("without the trap the same thing kills it (so the test bites)", v.p.poll() in (-13, 141), v.p.poll())
            if v.p.poll() is None:
                v.stop()

            sql("truncate issues; insert into projects (name) values ('Memory')")
            k = sql("select max(key) from projects")
            sql(f"insert into issues (project, title, status, priority) select {k}, 'An issue of ordinary length ' || g, 1 + g % 3, 1 + g % 4 from generate_series(1, 10) g")
            i = sql("select min(key) from issues where status = 1")
            print("memory kept per request, over 2000 requests each:")
            for what, args in {
                "stylesheet": ("GET", "/assets/tracker.css", None),
                "project list": ("GET", "/", None),
                "10 issues": ("GET", f"/projects/{k}", None),
                "edit page": ("GET", f"/issues/{i}", None),
                "move": ("POST", f"/issues/{i}/move", [{"from": 1, "to": 2}, {"from": 2, "to": 1}]),
            }.items():
                print(f"     {what:14}{t.growth(*args, 2000):6} bytes")
        finally:
            for x in trackers:
                x.stop()
            print(run(root / "scripts/dev-db.sh", "stop", db)[1].strip())
    print(f"{passed} passed, {len(failed)} failed, {time.time() - started:.0f}s")
    for f in failed:
        print("  FAIL", f)
    return bool(failed)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="tracker-test-") as d:
        sys.exit(main(pathlib.Path(d)))
