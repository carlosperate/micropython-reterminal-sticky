#!/usr/bin/env python3
# Writes the fonts package, lib/fonts/fonts/<face>/<style><px>.py, from the submodules in
# font-sources/: each font and size through micropython-font-to-py, with the font's licence at
# the top. With --check it writes nothing and fails if lib/fonts/fonts/ differs. Needs
# freetype-py (the dev group).

import argparse
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = os.path.join(ROOT, "font-sources")
OUT = os.path.join(ROOT, "lib", "fonts", "fonts")
FONT_TO_PY = "micropython-font-to-py/font_to_py.py"

# Face and style (the module's path), title, TTF and licence (in font-sources/), sizes in px.
FONTS = [
    (
        "atkinson",
        "bold",
        "Atkinson Hyperlegible Bold",
        "atkinson-hyperlegible/fonts/ttf/AtkinsonHyperlegible-Bold.ttf",
        "atkinson-hyperlegible/OFL.txt",
        (24, 32, 48, 64),
    ),
]


def commit(path):
    out = subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], check=True, capture_output=True)
    return out.stdout.decode().strip()


def font_to_py(ttf, size, name):
    # Run in a scratch folder (it takes only a bare output name). It records its command line,
    # so that becomes the same command run from font-sources/, which anyone can run again.
    args = [os.path.join(SOURCES, FONT_TO_PY), "-x", os.path.join(SOURCES, ttf), str(size), name]
    with tempfile.TemporaryDirectory() as scratch:
        subprocess.run([sys.executable, *args], cwd=scratch, check=True, stdout=subprocess.DEVNULL)
        with open(os.path.join(scratch, name)) as f:
            code = f.read()
    recorded = "# Cmd: %s\n" % " ".join(args)
    if code.count(recorded) != 1:
        sys.exit("font_to_py.py no longer records its command line as expected")
    return code.replace(recorded, "# Cmd: %s -x %s %d %s\n" % (FONT_TO_PY, ttf, size, name))


def modules():
    """{path in lib/fonts/fonts/: text} for every font and size."""
    tools = commit(os.path.join(SOURCES, "micropython-font-to-py"))
    out = {}
    for face, style, title, ttf, licence, sizes in FONTS:
        source = ttf.split("/", 1)[0]
        with open(os.path.join(SOURCES, licence)) as f:
            notice = "".join(("# " + line).rstrip() + "\n" for line in f)
        for size in sizes:
            name = "%s%d" % (style, size)
            header = (
                "# fonts.%s.%s: %s at %d px, made by tools/fonts.py from\n"
                "# font-sources/%s at %s\n"
                "# font-sources/micropython-font-to-py at %s\n"
                "# Don't edit: run `python make.py fonts`.\n"
                "#\n"
                % (face, name, title, size, source, commit(os.path.join(SOURCES, source)), tools)
            )
            code = font_to_py(ttf, size, name + ".py")
            out[face + "/" + name + ".py"] = header + notice + "\n" + code
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="write nothing, report differences")
    args = parser.parse_args()

    wanted = modules()
    errors = []
    for rel, text in wanted.items():
        path = os.path.join(OUT, rel)
        try:
            with open(path) as f:
                same = f.read() == text
        except OSError:
            same = False
        if same:
            continue
        if args.check:
            errors.append("lib/fonts/fonts/%s: stale, run python make.py fonts" % rel)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
            print("wrote lib/fonts/fonts/" + rel)
    # Left for a person to delete. An __init__.py is one too: none may import a font.
    for folder, _, files in os.walk(OUT):
        for file in files:
            rel = os.path.relpath(os.path.join(folder, file), OUT).replace(os.sep, "/")
            if rel not in wanted:
                errors.append("lib/fonts/fonts/%s: not made by tools/fonts.py" % rel)
    if errors:
        sys.exit("\n".join(errors))


if __name__ == "__main__":
    main()
