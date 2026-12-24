"""Write lib/prime/pool.ultra from tests/pool.template.

{each}...{end} repeats its text for every connection, with {c} as the number.

usage: pool_gen.py            write the file
       pool_gen.py --check    exit 1 if the file is not what would be written
"""
import pathlib, re, sys

CONNECTIONS = 8
here = pathlib.Path(__file__).resolve().parent
target = here.parent / "lib/prime/pool.ultra"


def render(template, count):
    text = re.sub(r"\{each\}(\n?)(.*?)\{end\}",
                  lambda m: "".join(m[2].replace("{c}", str(c)) for c in range(count)),
                  template, flags=re.S)
    return text.replace("{N}", str(count))


if __name__ == "__main__":
    want = render((here / "pool.template").read_text(), CONNECTIONS)
    if sys.argv[1:] == ["--check"]:
        if target.read_text() != want:
            sys.exit(f"{target} is out of date; run tests/pool_gen.py")
        print(f"pool.ultra matches its template ({CONNECTIONS} connections)")
    elif sys.argv[1:]:
        sys.exit(__doc__)
    else:
        target.write_text(want)
