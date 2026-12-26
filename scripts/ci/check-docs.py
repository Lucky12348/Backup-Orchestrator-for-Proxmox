#!/usr/bin/env python3
"""Checks of the documentation: every relative link leads somewhere, and the
installation commands name files that a release really publishes.

    python3 scripts/ci/check-docs.py
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
COMMANDS = ("README.md", "docs/INSTALLATION.md")
FENCE = re.compile(r"^\s*(```|~~~).*?^\s*\1\s*$", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(<?([^)\s>]+)>?[^)]*\)|\b(?:src|href|srcset)=\"([^\"]+)\"")
RELEASE_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/releases/(latest/download|download/([^/\s]+))/([^\s`\"')]+)")


def text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def anchors(path: Path) -> set[str]:
    """The anchors GitHub makes from the titles."""
    found: dict[str, int] = {}
    result = set()
    for title in re.findall(r"^#{1,6}\s+(.+?)\s*#*$", FENCE.sub("", text_of(path)), re.MULTILINE):
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).replace("`", "").lower()
        slug = "".join(char for char in title if char.isalnum() or char in " -_").replace(" ", "-")
        count = found.get(slug, 0)
        found[slug] = count + 1
        result.add(f"{slug}-{count}" if count else slug)
    return result | set(re.findall(r"<a (?:id|name)=\"([^\"]+)\"", text_of(path)))


def broken_links(page: Path) -> list[str]:
    problems = []
    prose = re.sub(r"(`+)(?!`).+?(?<!`)\1(?!`)", "", FENCE.sub("", text_of(page)))
    for match in LINK.finditer(prose):
        link = match[1] or match[2]
        if re.match(r"[a-z][a-z0-9+.-]*:", link):
            continue
        name, _, anchor = unquote(link).partition("#")
        # GitHub's own pages, reached from the root of the repository.
        if re.match(r"(\.\./)+(security|issues|releases)(/|$)", name):
            continue
        target = (page.parent / name).resolve() if name else page
        if not target.exists():
            problems.append(f"{link}: no such file")
        elif anchor and target.suffix == ".md" and anchor not in anchors(target):
            problems.append(f"{link}: no such title")
    return problems


def wrong_commands(page: Path, repository: str, newest: str) -> list[str]:
    problems = []
    text = text_of(page)
    if "raw.githubusercontent.com" in "".join(line for line in text.splitlines() if "pbo-install.sh" in line):
        problems.append("pbo-install.sh must come from a release, not from a branch")
    urls = list(RELEASE_URL.finditer(text))
    if not urls:
        problems.append("no installation command")
    for match in urls:
        found, tag, file = match[1], match[3], match[4]
        published = subprocess.run(
            [shutil.which("bash") or "bash", "scripts/ci/release.sh", "files", tag or newest], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.split()
        if found != repository:
            problems.append(f"{match[0]}: the installer uses {repository}")
        if file not in published:
            problems.append(f"{match[0]}: a release publishes {', '.join(published)}")
        if tag and tag != newest:
            problems.append(f"{match[0]}: the newest version of CHANGELOG.md is {newest}")
        if tag and "-" in tag and "bash pbo-install.sh --channel beta" not in text[match.end() : match.end() + 200]:
            problems.append(f"{match[0]}: a preview is installed with --channel beta")
    return problems


def main() -> int:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    pages = [ROOT / name for name in sorted(set(listed)) if (ROOT / name).is_file()]
    versions = re.findall(r"^## (\d\S*)", text_of(ROOT / "CHANGELOG.md"), re.MULTILINE)
    newest = f"v{versions[0]}" if versions else "v0.0.0"
    installer = text_of(ROOT / "scripts/install/pbo-install.sh")
    repository = re.search(r'^PBO_DEFAULT_REPO="([^"]+)"', installer, re.MULTILINE)[1]  # type: ignore[index]
    problems = [f"{page.relative_to(ROOT).as_posix()}: {problem}" for page in pages for problem in broken_links(page)]
    for name in COMMANDS:
        problems += [f"{name}: {problem}" for problem in wrong_commands(ROOT / name, repository, newest)]
    print("\n".join(problems) or f"documentation: OK ({len(pages)} pages)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
