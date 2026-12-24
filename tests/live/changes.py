"""primegen apply, status and adopt against a real Postgres.

usage: changes.py <primegen>     gen.sh builds it and calls this
Starts a throwaway Postgres on 127.0.0.1:54391 and stops it. Every test has its
own database, so they run side by side.
"""
import os, pathlib, random, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor

here = pathlib.Path(__file__).resolve().parent
root = here.parent.parent
sys.path.insert(0, str(root / "tests/gen"))
import changes as offline
from changes import BASE, PEOPLE, WRITTEN, Project, picture, swap

gen = pathlib.Path(sys.argv[1]).resolve()
PORT = "54391"
PG = {"PGHOST": "127.0.0.1", "PGPORT": PORT, "PGUSER": "prime"}
SECRET = "not-a-real-password-7391"
results = []
said_all = []
lock = threading.Lock()


def ok(what, good, detail=""):
    with lock:
        results.append((what, bool(good), detail))


def run(*cmd, db=None, stdin=None, **extra):
    env = {k: v for k, v in offline.env.items() if not k.startswith("PG")}
    env.update(PG, **({"PGDATABASE": db} if db else {}), **extra)
    env = {k: v for k, v in env.items() if v is not None}
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=env, input=stdin)
    said = r.stdout + r.stderr
    if "primegen" in str(cmd[0]):
        with lock:
            said_all.append(said)
    return r.returncode, said


def sql(db, q):
    code, said = run("psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", q, db=db)
    if code:
        raise RuntimeError(f"{db}: {said}")
    return said.strip()


def dump(db):
    """Everything in a database but the key psql 18 makes up for each dump, and
    where the sequences are, which Postgres never undoes."""
    code, said = run("pg_dump", db=db)
    assert code == 0, said
    return re.sub(r"\\(un)?restrict .*|SELECT pg_catalog.setval.*", "", said)


CATALOG = """
select 'column', c.relname::text, a.attname::text, format_type(a.atttypid, a.atttypmod), a.attnotnull, a.attidentity::text, pg_get_expr(d.adbin, d.adrelid)
from pg_attribute a join pg_class c on c.oid = a.attrelid left join pg_attrdef d on d.adrelid = c.oid and d.adnum = a.attnum
where c.relnamespace = 'public'::regnamespace and c.relkind = 'r' and a.attnum > 0 and not a.attisdropped and c.relname <> 'prime_changes'
union all
select 'constraint', conrelid::regclass::text, contype::text, pg_get_constraintdef(oid), convalidated, '', '' from pg_constraint
where connamespace = 'public'::regnamespace and conrelid::regclass::text <> 'prime_changes' order by 1, 2, 3, 4"""


class Live(Project):
    def __init__(self, tmp, name, text=BASE, make=True):
        super().__init__(tmp, name)
        self.db = "t_" + name
        if make:
            code, said = run("createdb", self.db)
            assert code == 0, said
        if text:
            code, said = self.run(text)
            assert code == 0, said

    def cmd(self, verb, *args, program=gen, **extra):
        code, said = run(program, verb, self.out, *args, **{"PGDATABASE": self.db, **extra})
        return code, said.replace(str(self.dir) + "/", "")

    def apply(self, *args, **extra):
        return self.cmd("apply", *args, **extra)

    def add(self, name, text):
        (self.changes / name).write_text(text)

    def sql(self, q):
        return sql(self.db, q)

    def history(self):
        return self.sql("select string_agg(left(name, 4) || state, ' ' order by name collate \"C\") from prime_changes")


HEAD = lambda p: f"{p.db} on 127.0.0.1:{PORT}\n"


# ---- Written files do what the declaration says ----

def each_change(tmp, i, case):
    """The rows survive, and the tables end up as schema.sql would make them."""
    name, text, flags, label, _ = case
    p = Live(tmp, f"case{i}")
    code, said = p.apply()
    assert code == 0, said
    p.sql("insert into projects (name) values ('one'), ('two')")
    p.sql("insert into issues (project, title, due, points) select 1 + g % 2, 'title ' || g, case when g % 3 = 0 then now() end, 1 + g % 2 from generate_series(1, 30) g")
    old = {t: p.sql(f"select md5(string_agg(x::text, ',' order by key)) from (select key from {t}) x(key)") for t in ("projects", "issues")}
    p.run(text, *flags)
    file = p.changes / f"0002_{label}.sql"
    code, said = p.apply() if "--by-hand" in flags else (1, "WRITE BY HAND")
    unfinished = code == 1 and "WRITE BY HAND" in said
    if "--by-hand" in flags:
        done = re.sub(r"^-- WRITE BY HAND.*\n-- For example:\n", "", file.read_text(), flags=re.M)
        file.write_text(re.sub(r"^--   ", "", done, flags=re.M).replace("= ...", "= now()"))
    code, said = p.apply()
    fresh = Live(tmp, f"fresh{i}", text)
    c2, said2 = run("psql", "-Xq", "-v", "ON_ERROR_STOP=1", "-f", fresh.out / "schema.sql", db=fresh.db)
    want, got = sql(fresh.db, CATALOG), p.sql(CATALOG)
    kept = True
    for t, new in (("projects", "teams"), ("issues", "issues")):
        now = next((n for n in (t, new) if p.sql(f"select to_regclass('{n}') is not null") == "t"), None)
        if now:
            key = p.sql(f"select a.attname from pg_index i join pg_attribute a on a.attrelid = i.indrelid and a.attnum = i.indkey[0] where i.indrelid = '{now}'::regclass and i.indisprimary")
            kept = kept and old[t] == p.sql(f"select md5(string_agg(x::text, ',' order by k)) from (select \"{key}\" from \"{now}\") x(k)")
        else:
            kept = kept and "--allow-drop" in flags
    again = p.apply()
    ok(f"applied: {name}", unfinished and code == 0 and c2 == 0 and want == got and kept and "nothing to run; the tables match" in again[1],
       f"{unfinished} {said} {said2} kept={kept}\n{want}\n---\n{got}")


def values_survive(tmp):
    p = Live(tmp, "values")
    p.apply()
    p.sql("insert into projects (name) values ('a'); insert into issues (project, title, points) values (1, 'keep me', 7), (1, 'me too', 8)")
    p.run(swap(("  title text", "  headline text was title"), ("  points int", "  points int maybe\n  priority int starts 3\n  note text starts \"n/a\"")))
    code, said = p.apply()
    ok("values survive a rename, and new columns start as told", code == 0 and
       p.sql("select headline, points, priority, note from issues order by key") == "keep me|7|3|n/a\nme too|8|3|n/a", said)
    code, said = run("psql", "-XAtqc", "insert into issues (project, headline) values (1, 'x')", db=p.db)
    ok("starts is not left behind as a default", code != 0 and "null value in column" in said, said)
    p.run(swap(("table issues\n", "table tickets was issues\n"), ("  title text", "  headline text was title"),
               ("  points int", "  points int maybe\n  priority int starts 3\n  note text starts \"n/a\"")))
    p.apply()
    p.run(p.dir.joinpath("tables.prime").read_text() + "table issues\n  key int primary\n  ticket int references tickets\n")
    code, said = p.apply()
    ok("a new table can take a renamed table's old name", code == 0 and p.sql("select count(*) from tickets") == "2" and p.sql("select count(*) from issues") == "0", said)


def first_file_is_schema(tmp):
    a, b = Live(tmp, "first_a"), Live(tmp, "first_b")
    ok("status on an empty database", a.cmd("status") == (0, HEAD(a) + "waits    0001_create_tables.sql\n0 ran, 1 waiting\n") and a.sql("select count(*) from pg_class where relnamespace = 'public'::regnamespace") == "0")
    ok("apply on an empty database", a.apply() == (0, HEAD(a) + "ran      0001_create_tables.sql\n1 file ran; the tables match the declaration\n"))
    ok("apply again", a.apply() == (0, HEAD(a) + "nothing to run; the tables match the declaration\n"))
    code, said = a.cmd("status")
    ok("status afterwards", code == 0 and re.fullmatch(re.escape(HEAD(a)) + r"ran      0001_create_tables.sql  \d{4}-\d\d-\d\d \d\d:\d\d UTC\n1 ran, 0 waiting\n", said), said)
    run("psql", "-Xq", "-f", b.out / "schema.sql", db=b.db)
    a.sql("drop table prime_changes")
    ok("the first file and schema.sql make exactly the same database", dump(a.db) == dump(b.db))


def any_text(tmp):
    """Text after starts reaches the row unchanged, however Postgres reads backslashes."""
    rng = random.Random(7)
    bits = ["'", "''", "\\", "\\'", '"', ";", "--", "/*", "*/", "$$", "$1", "E'", "é", "😀", " ", "\t", "#", "x", "\n", "drop table issues;", "%s", "\\x27"]
    values = ["".join(rng.choice([b for b in bits if b != "\n"]) for _ in range(rng.randint(0, 12))) for _ in range(150)]
    for setting in ("on", "off"):
        p = Live(tmp, f"text_{setting}")
        p.sql(f"alter database {p.db} set standard_conforming_strings = {setting}")
        p.apply()
        p.sql("insert into projects (name) values ('a')")
        columns = "".join(f'  c{i} text starts "{v.replace(chr(34), chr(34) * 2)}"\n' for i, v in enumerate(values))
        p.run(swap(("  name text\n", "  name text\n" + columns)))
        code, said = p.apply()
        good = code == 0
        if good:
            got = p.sql("select string_agg(encode(convert_to(v, 'UTF8'), 'hex'), ',' order by i) from (select substr(k, 2)::int i, v from projects p, jsonb_each_text(to_jsonb(p)) j(k, v) where k ~ '^c[0-9]') x")
            good = got == ",".join(v.encode().hex() for v in values)
        ok(f"150 awkward texts arrive unchanged, standard_conforming_strings {setting}", good, said)


# ---- Failing, stopping and crashing ----

def failures(tmp):
    p = Live(tmp, "fails")
    p.add("0002_bad.sql", "create table extra (a int);\ninsert into projects (name) values ('x');\nselect 1/0;\ncreate table never (a int);\n")
    p.add("0003_next.sql", "create table later (a int);\n")
    code, said = p.apply()
    ok("a file that fails halfway stops the run", code == 1 and said == HEAD(p) + "ran      0001_create_tables.sql\nprimegen: 0002_bad.sql failed and was undone: division by zero (SQLSTATE 22012)\n", said)
    before = dump(p.db)
    ok("and leaves no trace", p.sql("select to_regclass('extra') is null and to_regclass('later') is null and not exists (select from projects)") == "t" and p.history() == "0001ran")
    code, said = p.apply()
    ok("trying again changes nothing", code == 1 and dump(p.db) == before, said)
    p.add("0002_bad.sql", "create table extra (a int);\n")
    code, said = p.apply()
    ok("mended, it runs, and so does the next", code == 0 and p.history() == "0001ran 0002ran 0003ran" and "2 files ran" in said, said)

    p = Live(tmp, "fails_first")
    p.add("0001_create_tables.sql", (p.changes / "0001_create_tables.sql").read_text() + "\nselect nope;\n")
    before = dump(p.db)
    code, said = p.apply()
    ok("a first file that fails leaves no trace, not even the history table", code == 1 and dump(p.db) == before, said)

    p = Live(tmp, "deferred")
    p.add("0002_x.sql", "create table a (k int primary key);\ncreate table b (k int references a deferrable initially deferred);\ninsert into b values (1);\n")
    code, said = p.apply()
    ok("a check that fails at commit undoes the file", code == 1 and "0002_x.sql failed and was undone" in said and "23503" in said and p.history() == "0001ran" and p.sql("select to_regclass('a') is null") == "t", said)

    p = Live(tmp, "exists")
    run("psql", "-Xq", "-f", p.out / "schema.sql", db=p.db)
    code, said = p.apply()
    ok("tables that exist already: points to adopt", code == 1 and "SQLSTATE 42P07" in said and "run primegen adopt schema\n" in said, said)

    p = Live(tmp, "killed")
    p.add("0002_slow.sql", "create table half (a int);\nselect pg_sleep(20);\n")
    p.apply_thread = threading.Thread(target=lambda: setattr(p, "answer", p.apply()))
    p.apply_thread.start()
    wait_for(p.db, "pg_sleep")
    p.sql("select pg_terminate_backend(pid) from pg_stat_activity where query like '%pg_sleep(20)%' and pid <> pg_backend_pid()")
    p.apply_thread.join()
    ok("the server ends the connection mid-file: undone", p.answer[0] == 1 and "failed and was undone" in p.answer[1] and p.history() == "0001ran" and p.sql("select to_regclass('half') is null") == "t", p.answer)


def wait_for(db, text, count=1):
    for _ in range(200):
        if int(sql("prime", f"select count(*) from pg_stat_activity where datname = '{db}' and query like '%{text}%' and state = 'active' and pid <> pg_backend_pid()")) >= count:
            return
        time.sleep(0.05)
    raise RuntimeError(f"{db}: never saw {text}")


def scripts(tmp):
    """Whatever may stand in a file, and what may not."""
    p = Live(tmp, "scripts")
    p.add("0002_mixed.sql", "-- commit;\nselect 1, null;\nselect * from generate_series(1, 5000);\nselect null;;\ndo $$ begin raise notice 'hi; commit;'; end $$;\n"
          "savepoint a; create table gone (a int); rollback to a; release a;\ncreate function f() returns int language sql begin atomic select 1; select 2; end;\n"
          "insert into projects (name) values ('commit; rollback;');\n/* rollback; */ create table \"end\" (a int)")
    p.add("0003_settings.sql", "create schema other; create temp table projects (a int); select pg_catalog.set_config('search_path', '', false); set role pg_monitor;\n")
    p.add("0004_after.sql", "insert into projects (name) values (current_user || current_setting('search_path'));\n")
    p.add("0005_large.sql", "insert into projects (name) values ('" + "x" * 5_000_000 + "');\n")
    code, said = p.apply()
    ok("files with rows, notices, savepoints, function bodies and 5 MB of SQL", code == 0 and p.history() == "0001ran 0002ran 0003ran 0004ran 0005ran", said)
    ok("settings, roles and temporary tables don't reach the next file",
       p.sql("select string_agg(left(name, 30), '|' order by key) from projects") == 'commit; rollback;|prime"$user", public|' + "x" * 30 and p.sql("select to_regclass('gone') is null") == "t", said)

    bad = [
        ("commit", "insert into projects (name) values ('x');\ncommit;\n", '0002_x.sql:2: "commit" would begin or end a transaction, and apply already runs each file in one. Take it out'),
        ("begin", "begin;\nselect 1;\ncommit;\n", '0002_x.sql:1: "begin" would begin'),
        ("rollback", "/* a */ select 1; ROLLBACK", '0002_x.sql:1: "rollback" would begin'),
        ("schema.sql itself", None, '"begin" would begin'),
        ("nothing", "-- just a thought\n", "0002_x.sql has no SQL in it"),
        ("an empty file", "", "0002_x.sql has no SQL in it"),
        ("a part left to write", "select 1;\n-- WRITE BY HAND: x\n", "0002_x.sql:2: this part is still to be written. Put the SQL there and delete the line that starts with -- WRITE BY HAND"),
        ("a late mark", "-- hello\n-- outside a transaction\nselect 1;\n", '0002_x.sql:2: "-- outside a transaction" only counts as the first line of the file'),
        ("two statements outside", "-- outside a transaction\nselect 1; select 2;\n", "0002_x.sql runs outside a transaction, so it must hold a single statement. Put the others in files of their own"),
    ]
    p = Live(tmp, "looked_at")
    before = dump(p.db)
    for what, text, message in bad:
        p.add("0002_x.sql", text if text is not None else (p.out / "schema.sql").read_text())
        code, said = p.apply()
        ok(f"refused before any file runs: {what}", code == 1 and message in said and "ran " not in said and dump(p.db) == before, said)

    p = Live(tmp, "refused_by_postgres")
    p.apply()
    before = dump(p.db)
    for what, text, message in (
        ("create index concurrently", "create index concurrently i on issues (title);", 'SQLSTATE 25001). Put that statement in a file of its own that starts with the line "-- outside a transaction"'),
        ("copy from stdin", "copy projects (name) from stdin;\n", "COPY is not supported"),
        ("a psql command", "\\set x 1\nselect 1;\n", "syntax error"),
        ("a zero byte", "select 1;\0", "zero byte"),
        ("a file that lets go of the lock", "insert into projects (name) values ('x'); select pg_advisory_unlock_all();", "it let go of the lock that keeps other primegens out"),
        ("a file that drops the history", "drop table prime_changes;", "failed and was undone")):
        p.add("0002_x.sql", text)
        code, said = p.apply()
        ok(f"refused and undone: {what}", code == 1 and message in said and dump(p.db) == before, said)
    p.add("0002_x.sql", "select '" + "x" * 17_000_000 + "'")
    code, said = p.apply()
    ok("refused and undone: over 16 MB", code == 1 and "16 MB" in said and dump(p.db) == before, said[:300])


def outside(tmp):
    p = Live(tmp, "outside")
    p.add("0002_i.sql", "-- outside a transaction\ncreate index concurrently by_title on issues (title);\n")
    p.add("0003_v.sql", "-- outside a transaction  \nvacuum projects")
    code, said = p.apply()
    ok("statements that can't run in a transaction", code == 0 and p.history() == "0001ran 0002ran 0003ran" and p.sql("select indisvalid from pg_index where indexrelid = 'by_title'::regclass") == "t", said)
    p.sql("insert into projects (name) values ('a'); insert into issues (project, title, points) values (1, 'same', 1), (1, 'same', 2)")
    p.add("0004_u.sql", "-- outside a transaction\ncreate unique index concurrently one_title on issues (title);\n")
    p.add("0005_t.sql", "create table later (a int);\n")
    code, said = p.apply()
    ask = ("Look at the database, then say how it ended:\n  primegen apply schema --done 0004    it finished, so go on\n  primegen apply schema --retry 0004   it did not, so run it again\n")
    ok("one that fails leaves a question", code == 1 and "0004_u.sql failed: could not create unique index" in said and ask in said and p.history() == "0001ran 0002ran 0003ran 0004started", said)
    asked = "0004_u.sql was started outside a transaction, and nothing says whether it finished. " + ask
    code, said = p.apply()
    ok("which blocks the next run", code == 1 and said == HEAD(p) + "primegen: " + asked and p.sql("select to_regclass('later') is null") == "t", said)
    code, said = p.cmd("status")
    ok("and which status shows", code == 1 and "started  0004_u.sql" in said and "waits    0005_t.sql" in said and asked in said, said)
    code, said = p.cmd("adopt")
    ok("adopt can't get around it", code == 1 and "already has a history" in said, said)
    for flag, number in (("--done", "0005"), ("--retry", "0003"), ("--done", "4"), ("--retry", "0004x")):
        code, said = p.apply(flag, number)
        ok(f"{flag} {number}: not the file that is waiting", code == 1 and "0004_u.sql is the file that is waiting to be told how it ended; give its number" in said and p.history().endswith("0004started"), said)
    code, said = p.apply("--retry", "0004")
    ok("--retry runs it again, and it fails again", code == 1 and "already exists" in said and p.history().endswith("0004started"), said)
    p.sql("drop index one_title; update issues set title = title || key")
    p.add("0004_u.sql", "-- outside a transaction\ncreate unique index concurrently one_title on issues (title, key);\n")
    code, said = p.apply("--done", "0004")
    ok("--done is refused once the file has changed", code == 1 and "has changed since it was started" in said, said)
    code, said = p.apply("--retry", "0004")
    ok("--retry runs the mended file, then the rest", code == 0 and p.history() == "0001ran 0002ran 0003ran 0004ran 0005ran" and p.cmd("status")[0] == 0, said)
    for flag in ("--done", "--retry"):
        code, said = p.apply(flag, "0005")
        ok(f"{flag} with nothing waiting", code == 1 and "no file is waiting to be told how it ended" in said, said)
    p.add("0006_two.sql", "-- outside a transaction\nselect 1/0")
    p.apply()
    code, said = p.apply("--done", "0006")
    ok("--done takes your word for it", code == 0 and "done     0006_two.sql" in said and p.history().endswith("0006ran"), said)
    p.add("0007_all.sql", "-- outside a transaction\ndiscard all")
    code, said = p.apply()
    ok("one that lets go of the lock is not recorded", code == 1 and "0007_all.sql finished, but that could not be recorded" in said and "--done 0007" in said and p.history().endswith("0007started"), said)
    code, said = p.apply("--done", "0007")
    ok("until you say so", code == 0 and p.history().endswith("0007ran"), said)
    p.add("0008_begin.sql", "-- outside a transaction\nbegin")
    code, said = p.apply()
    ok("one that opens a transaction is refused", code == 1 and "a transaction was left open" in said and p.history().endswith("0008started"), said)


def history(tmp):
    p = Live(tmp, "history")
    p.add("0002_a.sql", "create table a (k int);\n")
    p.add("0003_b.sql", "create table b (k int);\n")
    p.apply()
    before = dump(p.db)

    def refused(what, message, verbs=("apply", "status", "adopt")):
        for verb in verbs:
            code, said = p.cmd(verb)
            ok(f"{verb}: {what}", code == 1 and message in said and dump(p.db) == before, said)

    text = (p.changes / "0002_a.sql").read_text()
    p.add("0002_a.sql", text + " ")
    p.add("0004_c.sql", "create table c (k int);\n")
    refused("a file changed after it ran", "0002_a.sql has changed since it ran on this database. Put it back as it was, and make the change in a new file")
    code, said = p.cmd("status")
    ok("status marks it", "changed  0002_a.sql" in said and "waits    0004_c.sql" in said, said)
    p.add("0002_a.sql", text)
    (p.changes / "0003_b.sql").rename(p.changes / "0003_other.sql")
    refused("a file that ran is missing", "0003_b.sql has run on this database but is not in schema/changes. Put it back")
    ok("status marks that too", "missing  0003_b.sql" in p.cmd("status")[1])
    (p.changes / "0003_other.sql").rename(p.changes / "0003_b.sql")
    p.sql("delete from prime_changes where name = '0002_a.sql'")
    before = dump(p.db)
    refused("a file before one that ran", "0002_a.sql has not run on this database, but 0003_b.sql, which comes after it, has")
    p.sql("alter table prime_changes rename column sha256 to sum")
    before = dump(p.db)
    refused("a history table that isn't primegen's", 'table "prime_changes", column "sha256": missing from the database')
    (p.changes / "tables.saved").unlink()
    refused("a damaged folder", "tables.saved: this file is missing")

    p = Live(tmp, "empty_folder", text=None)
    code, said = p.apply()
    ok("no change files", code == 1 and said == "schema/changes: there are no change files here; run primegen <tables.prime> <outdir> first\n", said)

    p = Live(tmp, "drifted")
    p.apply()
    p.sql("alter table issues drop column title")
    code, said = p.apply()
    ok("the database was changed behind primegen's back", code == 1 and 'every change file has run, but the database does not match the declaration: table "issues", column "title": missing from the database' in said, said)


def schemas(tmp):
    p = Live(tmp, "schemas")
    p.sql(f"create schema \"My App\"; alter database {p.db} set search_path = 'My App', public")
    p.run(BASE + PEOPLE)
    code, said = p.apply()
    ok("tables and history go where search_path says", code == 0 and p.sql("select string_agg(tablename, ' ' order by tablename) from pg_tables where schemaname = 'My App'") == "issues people prime_changes projects"
       and "nothing to run" in p.apply()[1], said)
    p.sql(f"alter database {p.db} set search_path = 'nowhere'")
    code, said = p.apply()
    ok("a search_path that names nothing", code == 1 and "names no schema that exists" in said, said)


# ---- Several at once ----

def together(tmp):
    p = Live(tmp, "together")
    p.sql("create table log (file text)")
    for i in range(2, 9):
        p.add(f"000{i}_x.sql", f"insert into log values ('{i}');\nselect pg_sleep(0.05);\n")
    p.add("0009_i.sql", "-- outside a transaction\ncreate index concurrently by_file on log (file);\n")
    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(lambda _: p.apply(), range(6)))
    ran = sorted(re.findall(r"^ran      (\d+)", "".join(a[1] for a in answers), re.M))
    ok("six at once: every file runs exactly once", all(a[0] == 0 for a in answers) and ran == [f"000{i}" for i in range(1, 10)] and
       p.sql("select string_agg(file, '' order by file) from log") == "2345678" and any("waiting for another primegen" in a[1] for a in answers), answers)

    p = Live(tmp, "holder_dies")
    p.sql("create table log (file text)")
    p.add("0002_slow.sql", "insert into log values ('x');\nselect pg_sleep(1.5);\n")
    env = {**offline.env, **PG, "PGDATABASE": p.db}
    first = subprocess.Popen([gen, "apply", p.out], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_for(p.db, "pg_sleep")
    second = threading.Thread(target=lambda: setattr(p, "answer", p.apply()))
    second.start()
    time.sleep(0.4)
    first.send_signal(signal.SIGKILL)
    first.wait()
    second.join()
    ok("the one with the lock is killed: its file is undone and the next one runs it", p.answer[0] == 0 and "waiting for another" in p.answer[1] and p.sql("select count(*) from log") == "1" and p.history() == "0001ran 0002ran", p.answer)


# ---- Adopting ----

def adopting(tmp):
    tracker = root / "examples/tracker/schema"
    p = Live(tmp, "tracker", None)
    shutil.copytree(tracker / "changes", p.changes, dirs_exist_ok=True)
    files = sorted(f.name for f in p.changes.glob("*.sql"))
    before = {f.name: f.read_bytes() for f in p.changes.iterdir()}
    code, said = p.run((tracker / "tables.prime").read_text())
    ok("the tracker's change files lead to its declaration", code == 0 and {f.name: f.read_bytes() for f in p.changes.iterdir()} == before, said)
    run("psql", "-Xq", "-f", tracker / "schema.sql", db=p.db)
    run("psql", "-Xq", "-f", root / "examples/tracker/sample.sql", db=p.db)
    rows = p.sql("select count(*) from issues")
    ok("status before adopting", p.cmd("status")[1].endswith("".join(f"waits    {f}\n" for f in files) + f"0 ran, {len(files)} waiting\n"))
    code, said = p.cmd("adopt")
    ok("adopting the tracker's database", code == 0 and said == HEAD(p) + "".join(f"adopted  {f}\n" for f in files) + "nothing was run; the tables match the declaration\n" and p.history() == " ".join(f[:4] + "adopted" for f in files) and p.sql("select count(*) from issues") == rows != "0", said)
    p.run((tracker / "tables.prime").read_text() + "  seen time maybe\n")
    code, said = p.apply()
    ok("and then changing it", code == 0 and p.history() == " ".join(f[:4] + "adopted" for f in files) + f" {len(files) + 1:04}ran" and p.sql("select count(*) from issues where seen is null") == rows, said)
    code, said = p.cmd("adopt")
    ok("adopting twice", code == 1 and "already has a history of changes, so there is nothing to adopt" in said, said)

    for i, (what, change, message) in enumerate((
        ("no tables", None, 'table "projects": not found in the database'),
        ("a missing column", "alter table issues drop column due", 'table "issues", column "due": missing from the database'),
        ("another type", "alter table issues alter points type int", 'column "points": expected bigint, found integer'),
        ("a column that allows NULL", "alter table issues alter points drop not null", 'column "points": allows NULL, but is not declared maybe'),
        ("no reference", "alter table issues drop constraint issues_project_fkey", 'column "project": declared as a reference to "projects", but the database has no such reference'),
        ("no primary key", "alter table issues drop constraint issues_pkey", 'column "key": declared primary, but it is not the table\'s primary key'),
        ("an unnumbered key", "alter table issues alter key drop identity", 'column "key": Postgres does not number this primary key itself'),
        ("a required column that isn't declared", "alter table issues add extra int not null", 'column "extra": needs a value but is not declared'),
    )):
        q = Live(tmp, f"adopt{i}")
        if change:
            run("psql", "-Xq", "-f", q.out / "schema.sql", db=q.db)
            q.sql(change)
        before = dump(q.db)
        code, said = q.cmd("adopt")
        ok(f"adopt refuses {what}", code == 1 and "these tables do not match the declaration, so nothing was recorded" in said and message in said and dump(q.db) == before, said)
    q = Live(tmp, "adopt_extra")
    run("psql", "-Xq", "-f", q.out / "schema.sql", db=q.db)
    q.sql("alter table issues add extra int; create table unrelated (a int)")
    ok("adopt allows columns and tables that get in nobody's way", q.cmd("adopt")[0] == 0)


# ---- Connecting ----

def connecting(tmp):
    p = Live(tmp, "connecting")
    p.sql(f"create role prime_scram login password '{SECRET}'; grant all on schema public to prime_scram")
    code, said = p.apply(PGUSER="prime_scram", PGPASSWORD=SECRET)
    ok("a password login", code == 0, said)
    before = dump(p.db)
    for what, extra, message in (
        ("a wrong password", dict(PGUSER="prime_scram", PGPASSWORD=SECRET + "x"), "password authentication failed"),
        ("no password", dict(PGUSER="prime_scram"), "asks for a password, and none was given"),
        ("no user", dict(PGUSER=None), "set PGUSER and PGDATABASE to say which database to use"),
        ("no database", dict(PGDATABASE=None), "set PGUSER and PGDATABASE to say which database to use"),
        ("a bad port", dict(PGPORT="54391x"), "PGPORT must be a number from 1 to 65535"),
        ("a huge port", dict(PGPORT="99999999999999999999"), "PGPORT must be a number from 1 to 65535"),
        ("nobody listening", dict(PGPORT="54399"), "could not connect to the server"),
        ("a host name", dict(PGHOST="db.example"), "host must be an IPv4 address or localhost"),
        ("PGOPTIONS", dict(PGOPTIONS="-c search_path=other"), "PGOPTIONS, PGSERVICE and PGHOSTADDR are not supported"),
        ("PGSERVICE", dict(PGSERVICE="live"), "PGOPTIONS, PGSERVICE and PGHOSTADDR are not supported"),
        ("PGSSLMODE", dict(PGSSLMODE="require"), "PGSSLMODE asks for an encrypted connection"),
    ):
        code, said = p.cmd("status", **{"PGPASSWORD": SECRET, **extra} if what not in ("no password",) else extra)
        ok(f"connecting: {what}", code == 1 and message in said and dump(p.db) == before, said)
    files = b"".join(picture(p.dir).values())
    ok("the password is in no file", SECRET.encode() not in files)


# ---- The rules decide ----

def copy_of(tmp, name, *edits):
    """primegen built from a changed copy. Each edit is (file, old, new)."""
    src = pathlib.Path(tmp) / name
    shutil.copytree(root / "tools/primegen", src / "tools/primegen")
    shutil.copytree(root / "lib/prime", src / "lib/prime")
    for file, old, new in edits:
        f = src / "tools/primegen" / file
        text = f.read_text()
        assert old in text, (file, old)
        f.write_text(text.replace(old, new))
    code, said = run(offline.ultra, "build", src / "tools/primegen", "-o", src / "primegen")
    return (src / "primegen" if code == 0 else None), said


def rule(tx, first, new):
    text = (root / "tools/primegen/rules.ultra").read_text()
    body = re.search(rf"^tx {tx} .*?\n\n", text, re.S | re.M)[0]
    return "rules.ultra", body, body.replace(first, new, 1)


def blocked(tmp):
    """Builds where one rule always says no."""
    log = pathlib.Path(tmp) / "db/server.log"
    says_no = "the rules for changing a database refused the next step, so nothing more was done"

    def one(tx):
        head = re.search(rf"^tx {tx} .*\n", (root / "tools/primegen/rules.ultra").read_text(), re.M)[0]
        return tx, *copy_of(tmp, f"without_{tx}", rule(tx, head, head + "  guard 0 == 1\n"))

    def seen(p):
        # A record starts with the database's name; its other lines don't.
        return [r[len(p.db) + 1:] for r in re.split(r"\n(?=\w*\|LOG:|\w*\|ERROR:|\w*\|STATEMENT:)", log.read_text()) if r.startswith(p.db + "|")]

    def changes_in(records):
        return [w for w in ("create table", "marker_", "insert into", "update ", "delete from", "alter table")
                if any(w in r for r in records if not re.match(r"LOG:  (statement|execute <unnamed>): select", r))]

    p = Live(tmp, "allowed")
    p.apply()
    ok("the server's log does show what a normal run sends", changes_in(seen(p)) == ["create table", "insert into"], seen(p))

    with ThreadPoolExecutor(4) as pool:
        built = {tx: (b, said) for tx, b, said in pool.map(one, ("TAKE_LOCK", "STILL_LOCKED", "READ_HISTORY", "START_FILE", "KEEP_FILE", "NOTE_SAVED", "ADOPT", "SETTLE"))}
    for tx, (binary, said) in built.items():
        if not binary:
            ok(f"the copy without {tx} builds", False, said)
            continue
        p = Live(tmp, f"no_{tx.lower()}")
        p.add("0002_i.sql", "-- outside a transaction\ncreate index concurrently marker_two on issues (title);\n")
        if tx in ("NOTE_SAVED", "SETTLE"):
            p.apply() if tx == "SETTLE" else run(gen, "apply", p.out, db=p.db)
            p.add("0003_m.sql", "-- outside a transaction\ncreate index concurrently marker_three on issues (points, nope);\n")
            if tx == "SETTLE":
                p.apply()
        if tx == "ADOPT":
            run("psql", "-Xq", "-f", p.out / "schema.sql", db=p.db)
        before, start = dump(p.db), len(seen(p))
        code, said = p.cmd("adopt" if tx == "ADOPT" else "apply", *(["--retry", "0003"] if tx == "SETTLE" else []), program=binary)
        records = seen(p)[start:]
        sent = changes_in(records)
        if tx == "STILL_LOCKED":
            good = "the connection or its lock was lost" in said and not sent and dump(p.db) == before
        elif tx == "KEEP_FILE":  # the file ran, but could not be kept
            ran = next(i for i, r in enumerate(records) if "create table" in r)
            good = says_no in said and sent == ["create table"] and not any("commit" in r for r in records[ran + 1:]) and dump(p.db) == before
        elif tx == "NOTE_SAVED":  # only the note is there
            good = says_no in said and "marker_" not in sent and p.history() == "0001ran 0002ran 0003started"
        else:
            good = says_no in said and not sent and dump(p.db) == before
        ok(f"{tx} says no: {'the file never ran' if tx == 'NOTE_SAVED' else 'nothing was kept' if tx == 'KEEP_FILE' else 'nothing was sent'}", code == 1 and good, (code, said, sent, records[-6:]))

    binary, said = copy_of(tmp, "loose", rule("START_FILE", "  guard at == rule_turn\n", ""))
    ok("primegen can't even be built with a rule missing", binary is None and "invariant violated" in said, said)


def unseen_commit(tmp):
    """The look at the file's words is switched off, so only the check after it is left."""
    binary, said = copy_of(tmp, "blind", ("apply.ultra", "elif s.ends_tx > 0", "elif s.ends_tx > 999999"))
    if not binary:
        return ok("the blind copy builds", False, said)
    for i, text in enumerate(("create table a (k int);\ncommit;\n", "create table a (k int);\ncommit;\nbegin;\ncreate table b (k int);\n", "create table a (k int);\nrollback;\n", "create table a (k int);\nrollback and chain;\n")):
        p = Live(tmp, f"blind{i}")
        p.add("0002_x.sql", text)
        code, said = p.apply(program=binary)
        ok(f"a transaction ended by {' '.join(text.split(chr(10))[1:]).strip()[:20]!r} is noticed and not recorded",
           code == 1 and "0002_x.sql ended the transaction it was running in, so part of it may have been kept. It was not recorded." in said and p.history() == "0001ran", said)


def stops(tmp):
    """Stop apply and adopt before each thing they ask Postgres, then run them
    again. Nothing may run twice or be left out."""
    src = (root / "tools/primegen/apply.ultra").read_text()
    counted = re.sub(r"\bp\.(exec|prime_script|begin|commit|connect_at|prime_compare) ", r"step_\1 ", src)
    counted += """
state StepCount
reg step_count 0..500 0
tx STEP_ON () # @effects(state)
  step_count = step_count + 1
  1
io step_stop () # @effects(read,write,alloc,io,state)
  STEP_ON
  v:bytes = env_get "STOP_AT"
  if v != 0
    if bytes_len v == 3
      if (v[0] - '0') * 100 + (v[1] - '0') * 10 + v[2] - '0' == (reg_get step_count)
        exit 9
      end
    end
  end
  return 0
io step_exec (h, s, ps) # @effects(read,write,alloc,io,state,trap)
  step_stop
  return (p.exec h s ps)
io step_prime_script (h, s, alone) # @effects(read,write,alloc,io,state,trap)
  step_stop
  return (p.prime_script h s alone)
io step_begin (h) # @effects(read,write,alloc,io,state,trap)
  step_stop
  return (p.begin h)
io step_commit (h) # @effects(read,write,alloc,io,state,trap)
  step_stop
  return (p.commit h)
io step_connect_at (at) # @effects(read,write,alloc,io,state,trap)
  step_stop
  return (p.connect_at at)
io step_prime_compare (h, a, b) # @effects(read,write,alloc,io,state,trap)
  step_stop
  return (p.prime_compare h a b)
"""
    counted = counted.replace("io step_stop () # @effects(read,write,alloc,io,state)", "io step_stop () # @effects(read,write,alloc,io,state,trap)")
    counted = re.sub(r"(?m)^(io _\w+ \(.*\) # @effects\((?:read,write,alloc,io,state))\)", r"\1,trap)", counted)
    binary, said = copy_of(tmp, "steps", ("apply.ultra", src, counted))
    if not binary:
        return ok("the stopping copy builds", False, said)
    files = {"0002_a.sql": "insert into log values ('a');\ncreate table a (k int);\n", "0003_b.sql": "-- outside a transaction\ninsert into log values ('b')\n", "0004_c.sql": "insert into log values ('c');\n"}

    def project(name):
        p = Live(tmp, name)
        p.sql("create table log (file text)")
        for f, text in files.items():
            p.add(f, text)
        return p

    whole = project("steps_whole")
    assert whole.apply()[0] == 0
    want = whole.sql(CATALOG), whole.history()

    def one(step):
        p = project(f"steps{step}")
        code, first = p.apply(program=binary, STOP_AT=f"{step:03}")
        if code == 0:
            return "past the end", True, first
        done = p.sql("select count(*) from log where file = 'b'") == "1"
        again, said = p.apply()
        asked = again == 1 and "say how it ended" in said
        if asked:
            again, said = p.apply("--done" if done else "--retry", "0003")
        good = code == 9 and again == 0 and (p.sql(CATALOG), p.history()) == want and p.sql("select string_agg(file, '' order by file) from log") == "abc"
        return "asked" if asked else "went on", good, (step, first, said)

    with ThreadPoolExecutor(10) as pool:
        found = list(pool.map(one, range(1, 81)))
    kinds = [k for k, _, _ in found]
    # The first step past the end proves that every step was tried.
    ok(f"stopped before each of {kinds.count('went on') + kinds.count('asked')} steps, then run again: each file ran once",
       all(g for _, g, _ in found) and "past the end" in kinds and "asked" in kinds and kinds[kinds.index("past the end"):].count("went on") == 0, [f for f in found if not f[1]][:3] or kinds)

    def adopt_one(step):
        p = Live(tmp, f"adopting{step}")
        run("psql", "-Xq", "-f", p.out / "schema.sql", db=p.db)
        code, first = p.cmd("adopt", program=binary, STOP_AT=f"{step:03}")
        if code == 0:
            return "past the end", True, first
        code2, said = p.cmd("adopt")
        return "went on", code == 9 and code2 == 0 and p.history() == "0001adopted", (step, first, said)

    with ThreadPoolExecutor(10) as pool:
        found = list(pool.map(adopt_one, range(1, 31)))
    ok(f"the same for {[k for k, _, _ in found].count('went on')} steps of adopt", all(g for _, g, _ in found) and "past the end" in [k for k, _, _ in found], [f for f in found if not f[1]][:3])


def lost_commits(tmp):
    """The server gets a commit, but the connection drops before its answer."""
    def proxy(nth):
        srv = socket.create_server(("127.0.0.1", 0))

        def serve():
            client, _ = srv.accept()
            server = socket.create_connection(("127.0.0.1", int(PORT)))

            def back():
                try:
                    while data := server.recv(65536):
                        client.sendall(data)
                except OSError:
                    pass
            threading.Thread(target=back, daemon=True).start()
            seen = 0
            while data := client.recv(65536):
                seen += data.count(b"commit\0")
                if seen >= nth:
                    client.shutdown(socket.SHUT_WR)  # no answer reaches primegen
                    server.sendall(data)
                    time.sleep(0.3)
                    break
                server.sendall(data)
            client.close()
            server.close()
        t = threading.Thread(target=serve, daemon=True)
        t.start()
        return srv.getsockname()[1]

    def one(nth):
        p = Live(tmp, f"cut{nth}")
        p.sql("create table log (file text)")
        p.add("0002_a.sql", "insert into log values ('a');\n")
        p.add("0003_b.sql", "-- outside a transaction\ninsert into log values ('b')\n")
        code, first = p.apply(PGPORT=str(proxy(nth)))
        if code == 0:
            return "past the end", True, first
        # Messages that leave it open must be there when the file did run.
        honest = nth not in (2, 3) or "either ran completely or not at all; primegen status says which" in first
        done = p.sql("select count(*) from log where file = 'b'") == "1"
        again, said = p.apply()
        if again == 1 and "say how it ended" in said:
            again, said = p.apply("--done" if done else "--retry", "0003")
        return "cut", honest and again == 0 and p.sql("select string_agg(file, '' order by file) from log") == "ab" and p.history() == "0001ran 0002ran 0003ran", (nth, first, said)

    with ThreadPoolExecutor(6) as pool:
        found = list(pool.map(one, range(1, 7)))
    ok("the answer to each of 5 commits is lost, then run again: each file ran once", [k for k, _, _ in found] == ["cut"] * 5 + ["past the end"] and all(g for _, g, _ in found), found)


def main():
    with tempfile.TemporaryDirectory(prefix="primegen-apply.") as tmp:
        db = pathlib.Path(tmp) / "db"
        code, said = run("sh", root / "scripts/dev-db.sh", "start", PORT, db)
        if code:
            print(said)
            return 1
        try:
            sql("prime", "alter system set log_statement = 'all'")
            sql("prime", "alter system set log_line_prefix = '%d|'")
            sql("prime", "alter system set max_connections = 300")
            run("pg_ctl", "-D", db / "data", "-l", db / "server.log", "-w", "-m", "fast", "restart")
            jobs = [(f.__name__, f, (tmp,)) for f in (values_survive, first_file_is_schema, any_text, failures, scripts, outside, history, schemas, together, adopting, connecting, blocked, unseen_commit, stops, lost_commits)]
            jobs += [(c[0], each_change, (tmp, i, c)) for i, c in enumerate(WRITTEN)]
            with ThreadPoolExecutor(12) as pool:
                began = time.time()
                for name, job in [(n, pool.submit(f, *a)) for n, f, a in jobs]:
                    try:
                        job.result()
                    except Exception as e:
                        ok(f"{name} finished", False, repr(e))
            log = (db / "server.log").read_text()
            ok("the password was never said, and never sent in a query", not any(SECRET in s for s in said_all) and
               all(SECRET not in l or "create role prime_scram" in l for l in log.split("\n")))
        finally:
            run("sh", root / "scripts/dev-db.sh", "stop", db)
    for what, good, detail in results:
        print(f"ok   {what}" if good else f"FAIL {what} | {detail}")
    bad = sum(not g for _, g, _ in results)
    print(f"changes: passed {len(results) - bad}, failed {bad} in {time.time() - began:.0f}s")
    return bad != 0


if __name__ == "__main__":
    sys.exit(main())
