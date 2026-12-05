# pdf2epub

Turns a PDF book with real text (not a scan) into an EPUB, keeping code
examples as properly indented code blocks.

```sh
~/configs/pdf2epub/pdf2epub.py book.pdf --code-lang python
```

Writes `book.epub` next to the PDF (`-o` to choose, `--force` to overwrite).
Title and author come from the PDF's metadata unless you pass `--title` /
`--author`. A 500-page book takes about 2 minutes on a MacBook Air M2.

## Needs

- [uv](https://docs.astral.sh/uv/): runs the script and installs its few
  libraries on first use.
- marker: `uv tool install marker-pdf --with six` (marker 2.1.0 uses `six`
  without declaring it).
- pandoc: `brew install pandoc`.

## How it works

1. marker's quick mode (OCR off) turns the PDF into Markdown. Prose, headings
   and tables come out well; code comes out as run-on lines with no indentation.
2. Code blocks are read straight from the PDF: lines set in a monospace font
   (Courier, Menlo, …), indentation from each line's position. Each one replaces
   marker's run-on version.
3. Headings are rebuilt from the PDF's bookmarks, so the table of contents
   matches the book. Without bookmarks, levels come from section numbers
   (`2.`, `2.1`, `2.1.3`).
4. Leftovers of publishers' ebook editions ("Click here to view code image",
   a trailing "Code Snippets" section) are removed.
5. pandoc builds the EPUB, with page 1 as the cover.

## Limits

- Scanned PDFs are refused: there is no text to read without OCR.
- Pages that are only pictures are left out, and the tool says how many.
- Code is found by its font: code set in the body font stays as text.
- marker sometimes drops a line, and then that code block can't be matched; the
  tool reports how many blocks it left as marker wrote them (mostly table
  cells, which is expected).

## Tests

```sh
cd ~/configs/pdf2epub
uv run --with pytest --with pdftext==0.7.1 --with pypdfium2==5.10.1 --with pillow==10.4.0 python -m pytest -q
```
