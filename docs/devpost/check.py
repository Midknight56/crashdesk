"""Check the entry draft from any working directory."""

import re
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[2]
FIELDS = (
    "Judging criteria at a glance",
    "In short",
    "What it does",
    "How it was built",
    "Challenges",
    "What we learned",
    "What is next",
    "Built with",
    "Upstream project URL",
    "Pull request URL",
    "Codelab",
    "Video guide",
)
LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
CRITERION = re.compile(r"^\*\*(.+?)\.\*\* (.+)$", re.MULTILINE)
URL = re.compile(r"\bhttps?://[^\s<>)\]]+")
# "AI", "model" and "agent" may describe the product. Tool and vendor names and our process words may not.
BANNED = re.compile(r"\b(?:workers?|lanes?|leads?|co[d]ex|clau[d]e|chatg[p]t)\b", re.I)
OPENING_BANNED = re.compile(r"\b(?:simulated|sample|fake|test\s+data)\b", re.I)
WORD_DASH = re.compile(r"[^\W\d_][\-\u2010-\u2015][^\W\d_]")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def prose(text):
    """Keep link labels while leaving paths, URLs and code out of prose checks."""
    text = LINK.sub(r"\1", text)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"`[^`\s]*/[^`\s]+`", "", text)
    return URL.sub("", text)


def local_file(target):
    link = urlsplit(target)
    if link.scheme or link.netloc or not link.path:
        return False
    path = unquote(link.path)
    if path.startswith(("/", "\\")):
        return False
    file = (ROOT / "docs" / "devpost" / path).resolve()
    return file.is_relative_to(ROOT) and file.is_file()


def check(text, readme):
    if not text.strip():
        return ["draft is empty"]

    errors = []
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    opening = parts[0].strip().splitlines()
    headings = parts[1::2]
    sections = dict(zip(headings, parts[2::2]))
    if headings != list(FIELDS):
        errors.append("fields are missing, repeated or out of order")
    for name in FIELDS:
        if not prose(sections.get(name, "")).strip() and name != "Codelab":
            errors.append(f"missing field: {name}")

    if not re.fullmatch(r"# (?!.*QNX)(?!.*working name).+", opening[0] if opening else ""):
        errors.append("missing title, or the title names QNX")
    tagline = next((line.strip() for line in opening[1:] if line.strip()), "")
    if not tagline or tagline.startswith("<!--") or len(tagline) >= 200:
        errors.append("tagline must have 1 to 199 characters")
    details = [line.strip() for line in opening[1:] if line.strip()]
    if details != [tagline, f"<!-- {len(tagline)} characters -->"]:
        errors.append("tagline character count is missing or incorrect")

    criteria = sections.get(FIELDS[0], "")
    expected = re.search(r"^## Judging criteria at a glance\n(.*?)(?=^## |\Z)", readme, re.M | re.S)
    names = [name for name, _ in CRITERION.findall(expected[1])] if expected else []
    rows = CRITERION.findall(criteria)
    if len(names) != 4 or [name for name, _ in rows] != names:
        errors.append("criteria names or order differ from README.md")
    for name, paragraph in rows:
        links = [target for label, target in LINK.findall(paragraph) if label == "Check it"]
        if len(links) != 1 or not local_file(links[0]):
            errors.append(f"{name}: Check it must link to a file in this repository")
        if len(re.findall(r"\b\d+(?:,\d{3})*\b", prose(paragraph))) != 1:
            errors.append(f"{name}: expected one number")

    for label, target in LINK.findall(text):
        scheme = urlsplit(target).scheme
        if label == "Check it" or not scheme:
            if not local_file(target):
                errors.append(f"missing or invalid repository path: {target}")
        elif scheme not in {"http", "https"}:
            errors.append(f"external link needs HTTP or HTTPS: {target}")

    criteria_prose = prose(criteria)
    for name in names:
        criteria_prose = re.sub(rf"^\*\*{re.escape(name)}\.\*\*", "", criteria_prose, count=1, flags=re.M)
    plain = prose(text.replace(criteria, "", 1)) + criteria_prose if criteria else prose(text)
    if match := BANNED.search(plain):
        errors.append(f"banned word: {match[0]}")
    if match := OPENING_BANNED.search(prose("\n".join(opening) + "\n" + criteria)):
        errors.append(f"banned opening word: {match[0]}")
    if WORD_DASH.search(plain):
        errors.append("dash between words")

    if sections.get("Pull request URL", "").strip() != "N/A":
        errors.append("pull request field must say N/A")
    codelab = LINK.fullmatch(sections.get("Codelab", "").strip())
    if not codelab or not local_file(codelab[2]):
        errors.append("codelab must link to a file in this repository")

    urls = list(dict.fromkeys(URL.findall(text)))
    if sections.get("Upstream project URL", "").strip() != "N/A":
        errors.append("upstream project field must say N/A (our own project)")
    if len(urls) > 10:
        errors.append("more than 10 external links")
    if errors:
        return errors

    opener = build_opener(NoRedirect())
    for url in urls:
        try:
            with opener.open(Request(url, method="HEAD"), timeout=15) as response:
                if response.status != 200:
                    errors.append(f"{url}: HTTP {response.status}")
        except (URLError, TimeoutError, ValueError) as error:
            errors.append(f"{url}: {error}")
    return errors


def main():
    draft = ROOT / "docs/devpost/DRAFT.md"
    text = draft.read_text(encoding="utf-8") if draft.exists() else ""
    errors = check(text, (ROOT / "README.md").read_text(encoding="utf-8"))
    for error in errors:
        print(f"FAIL: {error}")
    if errors:
        return 1
    print("PASS: draft fields, wording and links")
    return 0


if __name__ == "__main__":
    sys.exit(main())
