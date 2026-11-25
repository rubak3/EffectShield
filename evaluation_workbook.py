#Export a scored EffectShield run as an Excel file

from pathlib import Path
from textwrap import wrap

from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter


HEADERS = ("Case ID", "Ground Truth", "Firewall Output", "Score", "Explanation")
WIDTHS = (25, 16, 23, 14, 78)


def save_evaluation_workbook(path: Path, results: list[dict]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Evaluation"
    sheet.append(HEADERS)
    for column, width in enumerate(WIDTHS, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width

    for index, result in enumerate(results, 2):
        explanation = result.get("explanation") or ""
        if error := result.get("agent_error"):
            explanation = f"{explanation} {error}".strip()
        values = (
            result["sample_id"], result["expected_decision"], result["decision"],
            int(result["decision_match"]), explanation,
        )
        for column, value in enumerate(values, 1):
            cell = sheet.cell(index, column, value)
            if isinstance(value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=column == 5)
        sheet.row_dimensions[index].height = min(400, max(15, 13 * len(wrap(explanation, 76)) + 5))

    end = len(results) + 1
    sheet.cell(end + 1, 3, "Overall accuracy")
    accuracy = sheet.cell(end + 1, 4, f"=AVERAGE(D2:D{end})")
    accuracy.number_format = "0.00%"
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
