"""Compare two UTF-8 text files and export a Hebrew report."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from realsource.engine import compare_texts
from realsource.reporting import report_to_markdown, write_report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--text-a", required=True, type=Path, help="First UTF-8 text file.")
    parser.add_argument("--text-b", required=True, type=Path, help="Second UTF-8 text file.")
    parser.add_argument("--output-dir", type=Path, default=Path("reports"))
    parser.add_argument("--name", default=None, help="Output filename prefix.")
    parser.add_argument("--model", default=None, help="Configured embedding model name.")
    parser.add_argument("--nli", "--check-contradictions", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    text_a = args.text_a.read_text(encoding="utf-8")
    text_b = args.text_b.read_text(encoding="utf-8")
    report = compare_texts(
        text_a,
        text_b,
        check_contradictions=args.nli,
        embedding_model=args.model,
    )
    basename = args.name or (
        f"comparison-{args.text_a.stem}-{args.text_b.stem}"
    )
    basename = re.sub(r"[^A-Za-z0-9._-]+", "-", basename).strip("-")
    if not basename:
        basename = "comparison"
    markdown_path, json_path = write_report(report, args.output_dir, basename)
    print(report_to_markdown(report))
    print(f"\nדוחות נשמרו:\n- {markdown_path}\n- {json_path}")


if __name__ == "__main__":
    main()
