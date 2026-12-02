"""Run a sheet of questions through the service and write the search strings beside them.

  python -m api.batch questions.xlsx out.xlsx [--column Query] [--sheet 0]

The input workbook is only read. The output is a new workbook: the question, the four keyword
columns, the search string, and what each concept was recognised as.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .strings import COLUMNS, build

HEAD = ["Row", "Case Number", "Question", "Drug or Product", "Therapeutic Area/Indication", "Medical Procedure/Condition",
        "Miscellaneous", "Search string (every column joined with AND)", "Broad search string (drug AND any of the rest)",
        "Recognised", "Words not used", "Notes", "Read by", "What is asked",
        "Sub-query 1", "Sub-query 2", "Sub-query 3", "Sub-query 4"]
WIDTH = [6, 12, 60, 40, 40, 40, 40, 70, 70, 60, 30, 40, 9, 50, 55, 55, 55, 55]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("out")
    ap.add_argument("--column", default="Query")
    ap.add_argument("--id-column", default="Case Number")
    ap.add_argument("--sheet", type=int, default=0)
    ap.add_argument("--ignore-case", action="store_true", help="one lower-case string per term")
    ap.add_argument("--no-model", action="store_true", help="read the questions by rules even when a model is configured")
    ap.add_argument("--workers", type=int, default=6, help="questions read at the same time")
    args = ap.parse_args()

    ws = openpyxl.load_workbook(args.source, read_only=True, data_only=True).worksheets[args.sheet]
    rows = list(ws.iter_rows(values_only=True))
    header = [str(c).strip() if c else "" for c in rows[0]]
    q_col = header.index(args.column)
    id_col = header.index(args.id_column) if args.id_column in header else None

    wb = openpyxl.Workbook()
    out = wb.active
    out.title = "Search strings"
    out.append(HEAD)
    for cell in out[1]:
        cell.font = Font(name="Arial", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3864")
        cell.alignment = Alignment(vertical="top", wrap_text=True)
    asked = [(n, row) for n, row in enumerate(rows[1:], 2) if q_col < len(row) and row[q_col] and str(row[q_col]).strip()]

    def one(item):
        return build(str(item[1][q_col]), case_sensitive=not args.ignore_case, use_model=False if args.no_model else None)

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        results = list(pool.map(one, asked))
    for (n, row), res in zip(asked, results, strict=True):
        seen = "; ".join(f"{c['typed'] or '(implied)'} = {c['concept']} [{c['kind']}, {c['recognised_as']}]" for c in res["concepts"])
        out.append([n, row[id_col] if id_col is not None else "", res["question"], *(res["columns"][c] for c in COLUMNS),
                    res["search_string"], res["search_string_broad"], seen, ", ".join(res["words_not_used"]), " ".join(res["notes"]),
                    res["understood_by"], res["about"],
                    *([f"{q['angle']}\n{q['search_string']}" for q in res["sub_queries"][:4]] + [""] * 4)[:4]])
        for cell in out[out.max_row]:
            cell.data_type = "s" if isinstance(cell.value, str) else cell.data_type
            cell.font = Font(name="Arial", size=10)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        done += 1
    for i, w in enumerate(WIDTH, 1):
        out.column_dimensions[get_column_letter(i)].width = w
    out.freeze_panes = "D2"
    wb.save(args.out)
    print(f"{done} questions -> {args.out}")


if __name__ == "__main__":
    main()
