"""What primegen writes when a declaration changes, and what it refuses.
No database needed; tests/live/changes.py runs the results on one.

usage: changes.py <primegen>     run.sh builds it and calls this
"""
import hashlib, os, pathlib, re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

here = pathlib.Path(__file__).resolve().parent
root = here.parent.parent
gen = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "primegen").resolve()
ultra = os.environ.get("ULTRA", str(pathlib.Path.home() / ".local/share/ultralang/latest/bin/ultra"))
env = {"ULTRA_LIB_PATH": str(pathlib.Path(ultra).parent.parent / "lib"), **os.environ}
passed = failed = 0


def ok(what, good, detail=""):
    global passed, failed
    if good:
        passed += 1
        print("ok  ", what)
    else:
        failed += 1
        print("FAIL", what, "|", detail)


def same(what, want, got):
    ok(what, want == got, f"\n--- expected\n{want}\n--- actual\n{got}")


def run(*cmd, **extra):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env={**env, **extra})
    return r.returncode, r.stdout + r.stderr


def picture(folder):
    return {str(f.relative_to(folder)): f.read_bytes() for f in sorted(folder.rglob("*")) if f.is_file()}


class Project:
    """A folder with a declaration and primegen's output for it."""
    def __init__(self, tmp, name):
        self.dir = pathlib.Path(tmp) / name
        self.dir.mkdir()
        self.out = self.dir / "schema"
        self.changes = self.out / "changes"
        self.saved = self.changes / "tables.saved"

    def run(self, text, *flags, program=gen, **extra):
        (self.dir / "tables.prime").write_text(text)
        code, said = run(program, self.dir / "tables.prime", self.out, *flags, **extra)
        return code, said.replace(str(self.dir) + "/", "")

    def files(self):
        return sorted(f.name for f in self.changes.glob("*.sql"))

    def sql(self, name):
        text = (self.changes / name).read_text()
        return text.split("in one transaction.\n", 1)[1].strip()


BASE = """table projects
  key int primary
  name text
table issues
  key int primary
  project int references projects
  title text
  due time maybe
  points int
"""


def swap(*pairs, text=BASE):
    for old, new in pairs:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


PEOPLE = "table people as Person\n  key int primary\n  name text\n"

# name, declaration after BASE, flags, file name, SQL
WRITTEN = [
    ("a new table", BASE + PEOPLE, [], "create_people",
     'create table "people" (\n  "key" bigint not null generated always as identity primary key,\n  "name" text not null\n);'),
    ("new tables, in the order they need", BASE + "table a\n  key int primary\n  b int references b\ntable b\n  key int primary\n  n int\n", [], "change_tables",
     'create table "b" (\n  "key" bigint not null generated always as identity primary key,\n  "n" bigint not null\n);\n\n'
     'create table "a" (\n  "key" bigint not null generated always as identity primary key,\n  "b" bigint not null references "b" ("key")\n);'),
    ("a maybe column", swap(("  points int", "  points int\n  note text maybe")), [], "add_issues_note",
     'alter table "issues" add column "note" text;'),
    ("a maybe column that starts with a value", swap(("  points int", "  points int\n  done bool maybe starts false")), [], "add_issues_done",
     'alter table "issues" add column "done" boolean default false;\nalter table "issues" alter column "done" drop default;'),
    ("a required int", swap(("  points int", "  points int\n  priority int starts -7")), [], "add_issues_priority",
     'alter table "issues" add column "priority" bigint not null default -7;\nalter table "issues" alter column "priority" drop default;'),
    ("a required bool", swap(("  points int", "  points int\n  done bool starts true")), [], "add_issues_done",
     'alter table "issues" add column "done" boolean not null default true;\nalter table "issues" alter column "done" drop default;'),
    ("a required text", swap(("  points int", "  points int\n  note text starts \"it's; # \"\"so\"\" --\"")), [], "add_issues_note",
     'alter table "issues" add column "note" text not null default \'it\'\'s; # "so" --\';\nalter table "issues" alter column "note" drop default;'),
    ("text with a backslash", swap(("  points int", "  points int\n  note text starts \"\\'; drop table issues; --\"")), [], "add_issues_note",
     'alter table "issues" add column "note" text not null default E\'\\\\\'\'; drop table issues; --\';\nalter table "issues" alter column "note" drop default;'),
    ("empty text", swap(("  points int", "  points int\n  note text starts \"\"")), [], "add_issues_note",
     'alter table "issues" add column "note" text not null default \'\';\nalter table "issues" alter column "note" drop default;'),
    ("a required time, now", swap(("  points int", "  points int\n  made time starts now")), [], "add_issues_made",
     'alter table "issues" add column "made" timestamptz not null default now();\nalter table "issues" alter column "made" drop default;'),
    ("a required time", swap(("  points int", "  points int\n  made time starts 2026-12-24T06:31:35+01:00")), [], "add_issues_made",
     'alter table "issues" add column "made" timestamptz not null default \'2026-12-24T05:31:35.000000Z\';\nalter table "issues" alter column "made" drop default;'),
    ("a new reference to a new table", swap(("  points int", "  points int\n  owner int maybe references people")) + PEOPLE, [], "change_tables",
     'create table "people" (\n  "key" bigint not null generated always as identity primary key,\n  "name" text not null\n);\n\n'
     'alter table "issues" add column "owner" bigint references "people" ("key");'),
    ("a new reference to its own table", swap(("  points int", "  points int\n  parent int maybe references issues")), [], "add_issues_parent",
     'alter table "issues" add column "parent" bigint references "issues" ("key");'),
    ("required to maybe", swap(("  points int", "  points int maybe")), [], "maybe_issues_points",
     'alter table "issues" alter column "points" drop not null;'),
    ("a renamed column", swap(("  title text", "  headline text was title")), [], "rename_issues_headline",
     'alter table "issues" rename column "title" to "headline";'),
    ("a renamed key", swap(("table issues\n  key int primary", "table issues\n  id int primary was key")), [], "rename_issues_id",
     'alter table "issues" rename column "key" to "id";'),
    ("a column renamed and made maybe", swap(("  title text", "  headline text maybe was title")), [], "change_issues",
     'alter table "issues" rename column "title" to "headline";\n\nalter table "issues" alter column "headline" drop not null;'),
    ("a renamed table that another references",
     swap(("table projects\n", "table teams was projects\n"), ("references projects", "references teams")), [], "rename_projects_to_teams",
     'alter table "projects" rename to "teams";'),
    ("a table renamed with its key and a reference to both, beside a new one",
     swap(("table projects\n  key int primary", "table teams was projects\n  id int primary was key"),
          ("project int references projects", "team int references teams was project"),
          ("  points int", "  points int\n  second int maybe references teams")), [], "change_tables",
     'alter table "projects" rename to "teams";\n\nalter table "teams" rename column "key" to "id";\n\n'
     'alter table "issues" rename column "project" to "team";\n\nalter table "issues" add column "second" bigint references "teams" ("id");'),
    ("a dropped column", swap(("  points int\n", "")), ["--allow-drop"], "drop_issues_points",
     '-- This deletes data.\nalter table "issues" drop column "points";'),
    ("a dropped reference column", swap(("  project int references projects\n", "")), ["--allow-drop"], "drop_issues_project",
     '-- This deletes data.\nalter table "issues" drop column "project";'),
    ("a dropped table", BASE.split("table issues")[0], ["--allow-drop"], "drop_issues", '-- This deletes data.\ndrop table "issues";'),
    ("every old table dropped, the referencing one first", PEOPLE, ["--allow-drop"], "change_tables",
     'create table "people" (\n  "key" bigint not null generated always as identity primary key,\n  "name" text not null\n);\n\n'
     '-- This deletes data.\ndrop table "issues";\n\n-- This deletes data.\ndrop table "projects";'),
    ("a type, by hand", swap(("  points int", "  points text")), ["--by-hand"], "change_issues_points",
     '-- WRITE BY HAND: "issues"."points" changes type.\n-- For example:\n--   alter table "issues" alter column "points" type text using "points"::text;'),
    ("maybe to required, by hand", swap(("due time maybe", "due time starts now")), ["--by-hand"], "change_issues_due",
     '-- WRITE BY HAND: "issues"."due" must now always have a value, and rows without one may exist.\n-- For example:\n'
     '--   update "issues" set "due" = ... where "due" is null;\n--   alter table "issues" alter column "due" set not null;'),
    ("a lost reference, by hand, beside a new column", swap(("int references projects", "int"), ("  points int", "  points int\n  note text maybe")), ["--by-hand"], "change_issues",
     'alter table "issues" add column "note" text;\n\n-- WRITE BY HAND: "issues"."project" no longer references another table.\n-- For example:\n'
     '--   alter table "issues" drop constraint "issues_project_fkey";'),
    ("a gained reference, by hand", swap(("  points int", "  points int references projects")), ["--by-hand"], "change_issues_points",
     '-- WRITE BY HAND: "issues"."points" now references another table, and rows that don\'t may exist.\n-- For example:\n'
     '--   alter table "issues" add foreign key ("points") references "projects" ("key");'),
    ("renamed and changing type, by hand", swap(("  points int", "  score text was points")), ["--by-hand"], "change_issues",
     'alter table "issues" rename column "points" to "score";\n\n-- WRITE BY HAND: "issues"."score" changes type.\n-- For example:\n'
     '--   alter table "issues" alter column "score" type text using "score"::text;'),
]

HAND = ". primegen can't write that safely. Add --by-hand, and it writes everything else and marks the place for you to fill in"
NEW = " is new, and rows that already exist need a value for it. Add one, such as "
# name, declaration after BASE, flags, message
REFUSED = [
    ("a required column with no value", swap(("  points int", "  points int\n  size int")), [], f'10: "issues"."size"{NEW}starts 0, or mark the column maybe'),
    ("a required text with no value", swap(("  points int", "  points int\n  note text")), [], f'10: "issues"."note"{NEW}starts "", or mark the column maybe'),
    ("a required bool with no value", swap(("  points int", "  points int\n  done bool")), [], f'10: "issues"."done"{NEW}starts false, or mark the column maybe'),
    ("a required time with no value", swap(("  points int", "  points int\n  made time")), [], f'10: "issues"."made"{NEW}starts now, or mark the column maybe'),
    ("a required reference with no value", swap(("  points int", "  points int\n  other int references projects")), [],
     f'10: "issues"."other"{NEW}starts 1, the key of a row that exists, or mark the column maybe'),
    ("a dropped column", swap(("  points int\n", "")), [],
     '4: "issues"."points" is no longer declared. If it has a new name, add: was points. To delete it and everything in it, run primegen again with --allow-drop'),
    ("a rename without its hint", swap(("  title text", "  headline text maybe")), [],
     '4: "issues"."title" is no longer declared. If it has a new name, add: was title. To delete it and everything in it, run primegen again with --allow-drop'),
    ("a dropped table", BASE.split("table issues")[0], [],
     ' the table "issues" is no longer declared. If it has a new name, add to that table\'s line: was issues. To delete it and everything in it, run primegen again with --allow-drop'),
    ("a changed type", swap(("  points int", "  points text")), ["--allow-drop"], f'9: "issues"."points" changes type{HAND}'),
    ("a renamed column of another type", swap(("  points int", "  score text was points")), [], f'9: "issues"."score" changes type{HAND}'),
    ("maybe to required", swap(("due time maybe", "due time")), [], f'8: "issues"."due" must now always have a value, and rows without one may exist{HAND}'),
    ("a dropped reference", swap(("int references projects", "int")), [], f'6: "issues"."project" no longer references another table{HAND}'),
    ("a new reference on an old column", swap(("  points int", "  points int references projects")), [],
     f'9: "issues"."points" now references another table, and rows that don\'t may exist{HAND}'),
    ("a reference to another table", swap(("references projects", "references people")) + PEOPLE, [], f'6: "issues"."project" references a different table{HAND}'),
    ("another primary key", swap(("table issues\n  key int primary", "table issues\n  key int"), ("  points int", "  points int primary")), [],
     f'9: "issues"."points" becomes the primary key{HAND}'),
    ("a new column as primary key", swap(("table issues\n  key int primary", "table issues\n  key int"), ("  points int", "  points int\n  id int primary")), [],
     f'10: "issues"."id" becomes the primary key{HAND}'),
    ("was names nothing", swap(("  title text", "  headline text was titel")), ["--allow-drop"],
     '7: "headline" was "titel", but when the last change file was written there was no column with that name'),
    ("was names no table", swap(("table issues", "table tickets was isues")), ["--allow-drop"],
     '4: "tickets" was "isues", but when the last change file was written there was no table with that name'),
    ("renamed, with a new column under the old name", swap(("  title text", "  headline text was title\n  title text starts \"\"")), [],
     '7: "headline" was "title", but both are declared, so primegen can\'t tell which one keeps the data. Rename in one run, then add the new one in the next'),
    ("a table renamed, with a new one under the old name", swap(("table issues\n", "table tickets was issues\n")) + "table issues\n  key int primary\n  n int\n", [],
     '4: "tickets" was "issues", but both are declared, so primegen can\'t tell which one keeps the data. Rename in one run, then add the new one in the next'),
    ("two columns swap names", swap(("  title text", "  title text was points"), ("  points int", "  points int was title")), [],
     '7: "title" was "points", but the last change file already had both, so this can\'t be a rename. Remove the was, or make the change in two runs'),
    ("a column renamed over one that goes", swap(("  points int\n", ""), ("due time maybe", "due time maybe was title"), ("  title text\n", "")), ["--allow-drop"],
     '7: "due" was "title", but the last change file already had both, so this can\'t be a rename. Remove the was, or make the change in two runs'),
    ("two columns that were one", swap(("  title text", "  a text was title\n  b text was title")), [], '8: two names say they were "title"'),
    ("two tables that were one", swap(("table issues\n", "table a was issues\n")) + "table b was issues\n  key int primary\n  n int\n", [], '10: two names say they were "issues"'),
]


def written(tmp, i, case):
    name, text, flags, label, sql = case
    p = Project(tmp, f"written{i}")
    p.run(BASE)
    old = p.sql("0001_create_tables.sql")
    code, said = p.run(text, *flags)
    file = f"0002_{label}.sql"
    good = code == 0 and p.files() == ["0001_create_tables.sql", file] and f"primegen: wrote schema/changes/{file}" in said
    if not good:
        return name, False, f"{said} {p.files() if p.changes.exists() else ''}"
    got, before = p.sql(file), picture(p.out)
    # Used hints and flags are harmless, and the same input gives the same bytes.
    again = p.run(text, *flags)[0] == 0 and picture(p.out) == before
    twin = Project(tmp, f"twin{i}")
    twin.run(BASE)
    twin.run(text, *flags)
    return name, got == sql and again and picture(twin.out) == before and p.sql("0001_create_tables.sql") == old, f"again {again}\n--- expected\n{sql}\n--- actual\n{got}"


def refused(tmp, i, case):
    name, text, flags, message = case
    p = Project(tmp, f"refused{i}")
    p.run(BASE)
    before = picture(p.out)
    code, said = p.run(text, *flags)
    return name, code == 1 and said == f"tables.prime:{message}\n" and picture(p.out) == before, said


def folder(tmp):
    """A changes folder that isn't as primegen left it."""
    p = Project(tmp, "folder")
    p.run(BASE)
    p.run(BASE + PEOPLE)
    good = p.dir / "good"
    shutil.copytree(p.out, good)
    more = BASE + PEOPLE + "  age int maybe\n"
    saved, first, second = (good / "changes" / n for n in ("tables.saved", "0001_create_tables.sql", "0002_create_people.sql"))
    other = 'schema/changes/tables.saved: this file was edited, merged or cut short, so primegen can\'t trust it. Restore this folder as it is on one branch, then run primegen again on your declaration'

    def damage(what, message, change, text=more):
        shutil.rmtree(p.out)
        shutil.copytree(good, p.out)
        change(p.changes)
        before = picture(p.out)
        code, said = p.run(text)
        ok(f"folder: {what}", code == 1 and said == message + "\n" and picture(p.out) == before, said)

    damage("the saved copy is missing", "schema/changes/tables.saved: this file is missing, so primegen can't tell what changed since the last change file. Restore it from version control",
           lambda c: (c / "tables.saved").unlink())
    damage("the saved copy was edited", other, lambda c: (c / "tables.saved").write_text(saved.read_text().replace("name text", "title text")))
    damage("the saved copy was cut short", other, lambda c: (c / "tables.saved").write_bytes(saved.read_bytes()[:-30]))
    damage("the saved copy is empty", other, lambda c: (c / "tables.saved").write_text(""))
    damage("something was added to the saved copy", other, lambda c: (c / "tables.saved").write_text(saved.read_text() + "table x\n"))
    damage("the saved copy has merge marks", other,
           lambda c: (c / "tables.saved").write_text(re.sub(r"(# after.*\n)", r"<<<<<<< ours\n\1=======\n\1>>>>>>> theirs\n", saved.read_text())))
    damage("two branches made file 2", "schema/changes: 0002_add_x.sql and 0002_create_people.sql have the same number, so their order is unknown. If two branches both changed the tables, "
           "restore this folder as it is on the branch whose file ran first, then run primegen again on the merged declaration",
           lambda c: (c / "0002_add_x.sql").write_text("select 1;"))
    damage("a file is missing", "schema/changes: expected number 1 next, but found 0002_create_people.sql. Restore the missing file, or give the new one the next number",
           lambda c: (c / first.name).unlink())
    damage("a number was skipped", "schema/changes: expected number 3 next, but found 0004_x.sql. Restore the missing file, or give the new one the next number",
           lambda c: (c / "0004_x.sql").write_text("select 1;"))
    damage("the last file is missing", 'schema/changes/tables.saved: the change file this was written with is missing or was renamed; restore "0002_create_people.sql"',
           lambda c: (c / second.name).unlink())
    damage("the last file was renamed", 'schema/changes/tables.saved: the change file this was written with is missing or was renamed; restore "0002_create_people.sql"',
           lambda c: (c / second.name).rename(c / "0002_people.sql"))
    for name in ("3_x.sql", "0003.sql", "0003_x y.sql", "0003_x.SQL", "extra.sql", "0003_é.sql"):
        damage(f"a file called {name}", f'schema/changes: a change file needs a name such as 0002_add_issues_due.sql, not "{name}"', lambda c: (c / name).write_text("select 1;"))

    shutil.rmtree(p.out)
    shutil.copytree(good, p.out)
    (p.changes / "0003_index.sql").write_text("create index on issues (title);\n")
    (p.changes / "README.md").write_text("notes")
    (p.changes / ".0009_swap.sql").write_text("an editor's")
    p.run(more)
    ok("folder: your own file is kept, and the next one follows it",
       p.files()[-2:] == ["0003_index.sql", "0004_add_people_age.sql"] and (p.changes / "0003_index.sql").read_text().startswith("create index"), p.files())
    (p.changes / "0004_add_people_age.sql").write_text("-- mine\nselect 1;\n")
    before = picture(p.out)
    code, said = p.run(more)
    ok("folder: a change file you edited is left alone", code == 0 and picture(p.out) == before, said)


def older_project(tmp):
    """A folder primegen made before it wrote change files."""
    p = Project(tmp, "older")
    p.run(BASE)
    shutil.rmtree(p.changes)
    code, said = p.run(BASE)
    ok("older project: the first change file, and how to adopt", code == 0 and p.files() == ["0001_create_tables.sql"] and "if a database already has these tables, run primegen adopt schema" in said, said)
    shutil.rmtree(p.changes)
    before = picture(p.out)
    code, said = p.run(BASE + PEOPLE)
    ok("older project: refuses if the tables changed too", code == 1 and picture(p.out) == before and said ==
       "schema/schema.sql: this was made from other tables, and there is no changes folder that says what they were. Put the old declaration back and run primegen once, "
       "then make your change. If no database has the old tables, delete this file instead\n", said)


def nothing_to_do(tmp):
    p = Project(tmp, "same")
    p.run(BASE)
    before = p.files(), p.saved.read_bytes()
    tables = BASE.split("table ")
    for what, text in (
        ("columns in another order", swap(("  title text\n", ""), ("  points int\n", "  points int\n  title text\n"))),
        ("tables in another order", "table " + tables[2] + "table " + tables[1]),
        ("another struct name", swap(("table issues\n", "table issues as Bug\n"))),
        ("comments", "# hello\n" + BASE + "# bye"),
        ("hints that were never used", swap(("  points int", "  points int starts 5 was score"), ("table issues\n", "table issues was bugs\n"))),
        ("the by-hand flag", BASE)):
        code, said = p.run(text, *(["--by-hand"] if "flag" in what else []))
        ok(f"no change file for {what}", code == 0 and (p.files(), p.saved.read_bytes()) == before and "wrote" not in said, said)

    p = Project(tmp, "leftover")
    p.run(BASE)
    p.run(swap(("  title text", "  headline text was title")))
    text = swap(("  title text", "  headline text was title\n  title text maybe"))
    code, said = p.run(text)
    ok("a used hint is harmless when its old name returns", code == 0 and p.sql(p.files()[-1]) == 'alter table "issues" add column "title" text;', said)
    code, said = p.run(swap(("  title text", "  headline text was title")))
    ok("and when that one goes again, it is a drop, not a rename", code == 1 and '"issues"."title" is no longer declared' in said, said)
    p = Project(tmp, "fresh")
    code, said = p.run(swap(("  title text", "  headline text starts \"x\" was title"), ("table issues", "table bugs was issues")))
    ok("hints mean nothing in the first file", code == 0 and p.files() == ["0001_create_tables.sql"] and "default" not in p.sql(p.files()[0]), said)


def odd_paths(tmp):
    d = pathlib.Path(tmp) / "odd"
    d.mkdir()
    bad = d / "a\ndrop table issues;.prime"
    bad.write_text(BASE)
    code, said = run(gen, bad, d / "out")
    ok("a new line in a path can't end a comment", code == 1 and not (d / "out").exists() and "control characters" in said, said)
    for args in (["apply"], ["status", d, "x"], ["adopt", d, "--allow-drop"], ["apply", d, "--done"], ["apply", d, "--again", "0001"], [bad, d, "--force"]):
        code, said = run(gen, *args)
        ok(f"usage: {' '.join(str(a).split('/')[-1][:12] for a in args)!r}", code == 2 and said.startswith("usage:"), said)


def stops(tmp):
    """Stop primegen before each file operation, run it again, and expect what an
    uninterrupted run gives."""
    src = pathlib.Path(tmp) / "stopping"
    shutil.copytree(root / "tools/primegen", src / "tools/primegen")
    shutil.copytree(root / "lib/prime", src / "lib/prime")
    f = src / "tools/primegen/emit.ultra"
    text = f.read_text()
    for old, step in (("    if file_write tmp body < 0\n", "i"), ("    if path_rename tmp one < 0\n", "100 + i"), ("        if path_rename tmp saved < 0\n", "200"),
                      ("      path_remove (joined path w)\n", "300")):
        assert text.count(old) == 1, old
        indent = old[:len(old) - len(old.lstrip())]
        text = text.replace(old, f"{indent}stop_here ({step})\n{old}")
    text += """
io stop_here (step) # @effects(read,write,alloc,io,trap)
  v:bytes = env_get "STOP_AT"
  if v != 0
    if parse_i64 (bytes_ptr v) (bytes_len v) == step
      exit 9
    end
  end
  return 0
"""
    f.write_text(text)
    binary = src / "primegen"
    code, said = run(ultra, "build", src / "tools/primegen", "-o", binary)
    if code:
        return ok("the stopping copy builds", False, said)
    after = swap(("  title text", "  headline text was title")) + PEOPLE
    want = Project(tmp, "whole")
    want.run(BASE)
    want.run(after)
    want = picture(want.out)
    last = swap(("  title text", "  headline text was title"), ("  points int", "  points int\n  note text maybe")) + PEOPLE
    count = len(want) - 1  # everything but the first change file is written again
    points = [*range(count), *range(100, 100 + count)]

    def one(step):
        p = Project(tmp, f"stop{step}")
        p.run(BASE)
        code, _ = p.run(after, program=binary, STOP_AT=str(step))
        half = p.dir / "half"
        shutil.copytree(p.out, half)
        again, said = p.run(after)
        good = code == 9 and again == 0 and picture(p.out) == want
        # The same, but the declaration has moved on before the second run.
        shutil.rmtree(p.out)
        shutil.copytree(half, p.out)
        again, said2 = p.run(last)
        sql = "\n".join(p.sql(n) for n in p.files())
        good2 = again == 0 and sql.count("rename column") == 1 and sql.count('create table "people"') == 1 and sql.count('add column "note"') == 1
        twice = good2 and p.run(last)[0] == 0 and len(list(p.out.rglob("*.primegen-tmp"))) == 0
        return step, good and good2 and twice, (code, said, said2)

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(one, points))
    ok(f"stopped at each of {len(points)} file operations, then run again: same result", all(g for _, g, _ in results), [r for r in results if not r[1]])

    # Stopped while finishing off a stopped run.
    p = Project(tmp, "stopstop")
    p.run(BASE)
    a = p.run(after, program=binary, STOP_AT=str(100 + count - 1))[0]
    b = p.run(after, program=binary, STOP_AT="200")[0]
    code, said = p.run(after)
    ok("stopped again while finishing: same result", (a, b, code) == (9, 9, 0) and picture(p.out) == want and "finished the run that stopped after writing 0002_change_tables.sql" in said, (a, b, said))


def rules():
    code, said = run(ultra, "check", root / "tools/primegen")
    print(said.strip())
    ok("primegen's rules check completely", code == 0 and "exhaustive:true" in said, said)
    for name in ("rules", "script"):
        f = root / f"tools/primegen/{name}.ultra"
        want = len(re.findall(r"^test ", f.read_text(), re.M))
        code, said = run(ultra, "test", f)
        ok(f"{want} tests in {name}.ultra", code == 0 and want > 0 and f"{want} passed, 0 failed" in said, said)
    writes = re.compile(r"\b(file_write|file_append|path_rename|path_remove|dir_create|proc_exec)\b")
    talks = re.compile(r"^use .*lib/prime/lib\b|\b(tcp_|net_|proc_exec|fd_open)", re.M)
    code_of = lambda f: "\n".join(l.split("#")[0] for l in f.read_text().split("\n"))
    for f in sorted((root / "tools/primegen").glob("*.ultra")):
        both = {"writes files": f.name == "emit.ultra", "talks to Postgres": f.name == "apply.ultra"}
        got = {"writes files": bool(writes.search(code_of(f))), "talks to Postgres": bool(talks.search(code_of(f)))}
        same(f"{f.name}: only emit.ultra writes files and only apply.ultra talks to Postgres", both, got)


def main():
    with tempfile.TemporaryDirectory(prefix="primegen-changes.") as tmp:
        with ThreadPoolExecutor(8) as pool:
            for what, results in (("writes", list(pool.map(lambda x: written(tmp, *x), enumerate(WRITTEN)))),
                                  ("refuses", list(pool.map(lambda x: refused(tmp, *x), enumerate(REFUSED))))):
                for name, good, detail in results:
                    ok(f"{what}: {name}", good, detail)
        folder(tmp)
        older_project(tmp)
        nothing_to_do(tmp)
        odd_paths(tmp)
        stops(tmp)
        rules()
    print(f"changes: passed {passed}, failed {failed}")
    return failed != 0


if __name__ == "__main__":
    sys.exit(main())
