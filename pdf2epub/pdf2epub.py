#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pdftext==0.7.1", "pypdfium2==5.10.1", "pillow==10.4.0"]
# ///
"""Convert a text-based PDF book to EPUB: marker for the text, the PDF itself for code blocks and the table of contents."""

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pypdfium2
from pdftext.extraction import dictionary_output

MONO_FONT = re.compile(r"courier|mono|consol|menlo|code", re.I)
MD_ESCAPABLE = set("\\`*_{}[]()#+-.!|<>~$")
ANCHOR = re.compile(r'<span id="[^"]*"></span>')
BOLD_HEADING = re.compile(r"#{1,6} (?=\*\*)")
HEADING = re.compile(r"(#{1,6}) (.*)")
NUMBERED = re.compile(r"(\d+(?:\.\d+)*)\.? ")
SEARCH_WINDOW = 20000
SHORT_KEY = 20
MIN_TEXT_PAGE_SHARE = 0.1
# Publishers' ebook editions printed to PDF carry these.
ARTIFACT_LINKS = re.compile(
    r"^#*\s*\[Click here to view code image\]\([^)]*\)\s*$|\[Click here to view code image\]\([^)]*\)\s*", re.M
)
TRAILING_SECTIONS = ("Code Snippets",)


def is_code_line(line):
    spans = [s for s in line["spans"] if s["text"].strip()]
    return bool(spans) and all(MONO_FONT.search(s["font"]["name"]) for s in spans)


def char_pitch(line):
    spans = [s for s in line["spans"] if s["text"].strip()]
    if len(spans) < 2:
        return None
    chars = spans[-1]["char_start_idx"] - spans[0]["char_start_idx"]
    return (spans[-1]["bbox"][0] - spans[0]["bbox"][0]) / chars if chars else None


def extract_code_runs(pages):
    runs, current, pitches = [], [], []
    for page in pages:
        for block in page["blocks"]:
            for line in block["lines"]:
                if not is_code_line(line):
                    if current:
                        runs.append(current)
                    current = []
                    continue
                pitch = char_pitch(line)
                if pitch:
                    pitches.append(pitch)
                text = "".join(s["text"] for s in line["spans"]).rstrip("\n").strip()
                current.append((line["bbox"][0], text))
    if current:
        runs.append(current)
    return runs, pitches


def indent_runs(runs, pitch):
    blocks = []
    for run in runs:
        left = min(x for x, _ in run)
        blocks.append("\n".join(" " * round((x - left) / pitch) + text for x, text in run))
    return blocks


def code_blocks(pdf):
    runs, pitches = extract_code_runs(dictionary_output(str(pdf)))
    if not runs:
        return []
    if not pitches:
        raise ValueError("found monospace lines but none long enough to measure character spacing")
    return indent_runs(runs, sorted(pitches)[len(pitches) // 2])


def normalize(md):
    out, idx, i = [], [], 0
    while i < len(md):
        if md.startswith("**", i):
            i += 2
            continue
        anchor = ANCHOR.match(md, i)
        if anchor:
            i = anchor.end()
            continue
        if i == 0 or md[i - 1] == "\n":
            bold_heading = BOLD_HEADING.match(md, i)
            if bold_heading:
                i = bold_heading.end()
                continue
        c = md[i]
        if c == "\\" and i + 1 < len(md) and md[i + 1] in MD_ESCAPABLE:
            i += 1
            c = md[i]
        if not c.isspace():
            out.append(c)
            idx.append(i)
        i += 1
    return "".join(out), idx


def at_line_start(md, start):
    return re.fullmatch(r"[#\s*]*", md[md.rfind("\n", 0, start) + 1:start]) is not None


def find_block(md, norm, idx, key, search_from):
    end = search_from + SEARCH_WINDOW
    pos = norm.find(key, search_from, end)
    while pos >= 0 and len(key) < SHORT_KEY and not at_line_start(md, idx[pos]):
        pos = norm.find(key, pos + 1, end)
    return pos


def replace_code(md, blocks, lang=""):
    norm, idx = normalize(md)
    pieces, last_md, search_from, missed = [], 0, 0, []
    for code in blocks:
        key = re.sub(r"\s+", "", code)
        pos = find_block(md, norm, idx, key, search_from)
        if pos < 0:
            missed.append(code)
            continue
        start, end = idx[pos], idx[pos + len(key) - 1] + 1
        while md.startswith("**", end):
            end += 2
        if at_line_start(md, start):
            start = md.rfind("\n", 0, start) + 1
        line_end = md.find("\n", end)
        line_end = len(md) if line_end < 0 else line_end
        if re.fullmatch(r"[\s*]*", md[end:line_end]):
            end = line_end
        if start < last_md:
            missed.append(code)
            continue
        anchors = "".join(ANCHOR.findall(md, start, end))
        pieces.append(md[last_md:start])
        pieces.append(f"\n{anchors}\n```{lang}\n{code}\n```\n")
        last_md, search_from = end, pos + len(key)
    pieces.append(md[last_md:])
    return "".join(pieces), missed


def drop_trailing_sections(md):
    for title in TRAILING_SECTIONS:
        heading = re.search(rf"^#+ .*{re.escape(title)}", md, re.M)
        if heading:
            md = md[:heading.start()]
    return md


def heading_key(title):
    title = re.sub(r"\\(.)", lambda m: m.group(1) if m.group(1) in MD_ESCAPABLE else m.group(0), title)
    return re.sub(r"\s+", " ", title).strip().casefold()


def heading_level(title, marker_level, bookmark_levels, used):
    if bookmark_levels:
        key = heading_key(title)
        if key in bookmark_levels and key not in used:
            used.add(key)
            return min(bookmark_levels[key] + 1, 6)
        return None
    if not marker_level:
        return None
    number = NUMBERED.match(title)
    if number:
        return min(number.group(1).count(".") + 1, 3)
    return 1 if marker_level == 1 else None


def fix_headings(md, bookmarks):
    bookmark_levels = {}
    for level, title in bookmarks:
        bookmark_levels.setdefault(heading_key(title), level)
    used, out, in_code = set(), [], False
    for line in md.split("\n"):
        if line.startswith("```"):
            in_code = not in_code
        if in_code or line.startswith("```"):
            out.append(line)
            continue
        heading = HEADING.match(line)
        body = heading.group(2) if heading else line
        anchors = "".join(ANCHOR.findall(body))
        title = ANCHOR.sub("", body).replace("**", "").strip()
        level = heading_level(title, heading and len(heading.group(1)), bookmark_levels, used)
        if level:
            out.append(f"{'#' * level} {anchors}{title}")
        elif heading:
            out.append(f"{anchors}{title}")
        else:
            out.append(line)
    return "\n".join(out), len(used)


def check_text_layer(doc):
    with_text = sum(1 for page in doc if len(page.get_textpage().get_text_range().strip()) > 20)
    if with_text < MIN_TEXT_PAGE_SHARE * len(doc):
        sys.exit(f"only {with_text} of {len(doc)} pages have text: a scanned PDF needs OCR, which this tool does not do")
    if with_text < len(doc):
        print(f"warning: {len(doc) - with_text} of {len(doc)} pages have no text (pictures or scans); "
              "anything on them is missing from the EPUB")


def run_marker(pdf, out_dir):
    result = subprocess.run(
        ["marker_single", str(pdf), "--mode", "fast", "--disable_ocr", "--output_dir", str(out_dir), "--disable_tqdm"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        sys.exit(f"marker failed:\n{result.stderr[-3000:]}")
    md_path = out_dir / pdf.stem / f"{pdf.stem}.md"
    if not md_path.exists():
        sys.exit(f"marker finished but wrote no {md_path}")
    return md_path


def convert(pdf, out, title, author, code_lang):
    for tool in ("marker_single", "pandoc"):
        if not shutil.which(tool):
            sys.exit(f"{tool} not found on PATH")
    doc = pypdfium2.PdfDocument(str(pdf))
    try:
        check_text_layer(doc)
        meta = doc.get_metadata_dict()
        title = title or meta.get("Title") or pdf.stem
        author = author or meta.get("Author")
        bookmarks = [(b.level, b.get_title()) for b in doc.get_toc()]
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            doc[0].render(scale=2).to_pil().convert("RGB").save(tmp / "cover.jpg", quality=90)
            md_path = run_marker(pdf, tmp)

            md = ARTIFACT_LINKS.sub("", md_path.read_text(encoding="utf-8"))
            blocks = code_blocks(pdf)
            md, missed = replace_code(md, blocks, code_lang)
            md = drop_trailing_sections(md)
            md, matched_headings = fix_headings(md, bookmarks)
            book_md = md_path.parent / "book.md"
            book_md.write_text(md, encoding="utf-8")

            cmd = ["pandoc", str(book_md), "-f", "markdown-yaml_metadata_block", "-o", str(out),
                   "--resource-path", str(md_path.parent), "--toc", "--toc-depth=2", "--split-level=1",
                   "--epub-cover-image", str(tmp / "cover.jpg"), "--metadata", f"title={title}"]
            if author:
                cmd += ["--metadata", f"author={author}"]
            subprocess.run(cmd, check=True)
    finally:
        doc.close()

    print(f"wrote {out}")
    print(f"code blocks: {len(blocks)} found in the PDF, {len(blocks) - len(missed)} restored, "
          f"{len(missed)} left as marker wrote them (mostly table cells)")
    if bookmarks:
        print(f"headings: {matched_headings} of {len(bookmarks)} bookmarks found in the text")
    else:
        print("headings: no bookmarks in the PDF, levels taken from section numbers")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="default: the PDF's name with .epub")
    parser.add_argument("--title", help="default: the PDF's metadata, else its file name")
    parser.add_argument("--author", help="default: the PDF's metadata")
    parser.add_argument("--code-lang", default="", help="language for syntax highlighting, e.g. python")
    parser.add_argument("--force", action="store_true", help="overwrite an existing output file")
    args = parser.parse_args()

    pdf = args.pdf.resolve()
    if not pdf.is_file():
        sys.exit(f"no such file: {pdf}")
    out = (args.output or pdf.with_suffix(".epub")).resolve()
    if out.exists() and not args.force:
        sys.exit(f"{out} exists; pass --force to overwrite it")
    convert(pdf, out, args.title, args.author, args.code_lang)


if __name__ == "__main__":
    main()
