"""Check local Markdown links, example commands and release metadata offline."""
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BACKTICK = chr(96)
FENCE = BACKTICK * 3
INLINE = re.compile(BACKTICK + r"([^" + BACKTICK + r"]*)" + BACKTICK)
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


def slug(title):
    title = LINK.sub(r"\1", title).lower()
    return re.sub(r"[^\w -]", "", title).replace(" ", "-")


def main():
    docs = sorted([*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md")])
    anchors = {doc: set() for doc in docs}
    links, errors = [], []
    makefile = (ROOT / "Makefile").read_text()
    targets = {name for line in makefile.splitlines() if line.startswith(".PHONY:")
               for name in line.split()[1:]}
    commands = 0
    for doc in docs:
        block = None
        for number, line in enumerate(doc.read_text().splitlines(), 1):
            where = f"{doc.relative_to(ROOT)}:{number}"
            if line.startswith(FENCE):
                block = None if block is not None else line[len(FENCE):].strip()
                continue
            if block is not None:
                if block == "sh" and line.startswith("make "):
                    commands += 1
                    for arg in line.split()[1:]:
                        if arg.startswith("#") or arg in ("&&", "||", "\\"):
                            break
                        if "=" in arg or arg.startswith("-"):
                            continue
                        if arg not in targets and not arg.startswith("build/"):
                            errors.append(f"{where}: unknown make target {arg}")
                continue
            if re.match(r"^#+ ", line):
                base = slug(line.split(" ", 1)[1])
                anchor, n = base, 0
                while anchor in anchors[doc]:
                    n += 1
                    anchor = f"{base}-{n}"
                anchors[doc].add(anchor)
            for _, dest in LINK.findall(INLINE.sub("code", line)):
                parsed = urlsplit(dest)
                if parsed.scheme in ("http", "https", "mailto"):
                    continue
                path = (doc.parent / unquote(parsed.path)).resolve() if parsed.path else doc
                links.append((where, dest, path, unquote(parsed.fragment)))
        if block is not None:
            errors.append(f"{doc.relative_to(ROOT)}: unclosed code fence")

    for where, dest, path, anchor in links:
        if ROOT not in path.parents or not path.exists():
            errors.append(f"{where}: missing local file {dest}")
        elif anchor and anchor not in anchors.get(path, set()):
            errors.append(f"{where}: missing heading {dest}")

    version = re.search(r'Version = "([^"]+)"', (ROOT / "src/version.h").read_text())[1]
    copyright_line = next(line for line in (ROOT / "LICENSE-MIT").read_text().splitlines()
                          if line.startswith("Copyright (c) "))
    for name in ("README.md", "NOTICE.md"):
        body = (ROOT / name).read_text()
        for value in (copyright_line, "MIT OR Apache-2.0", "(LICENSE-MIT)", "(LICENSE-APACHE)"):
            if value not in body:
                errors.append(f"{name}: expected {value}")
    for name in ("README.md", "CHANGELOG.md", "docs/releasing.md"):
        if version not in (ROOT / name).read_text():
            errors.append(f"{name}: missing version {version}")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"ok   {len(docs)} documents, {len(links)} local links, "
          f"{commands} make commands, MetalC {version} and license notices")


if __name__ == "__main__":
    main()
