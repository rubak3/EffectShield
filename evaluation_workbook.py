#Export a scored EffectShield run as an Excel file

import json
from pathlib import Path
from textwrap import wrap

from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter


HEADERS = ("Case ID", "Ground Truth", "Firewall Output", "Score", "Explanation")
WIDTHS = (25, 16, 23, 14, 78)


def save_evaluation_workbook(path: Path, results: list[dict], *, include_repair_actions: bool = False) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Evaluation"
    headers = (*HEADERS, "Replacement actions") if include_repair_actions else HEADERS
    widths = (*WIDTHS, 70) if include_repair_actions else WIDTHS
    sheet.append(headers)
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width

    for index, result in enumerate(results, 2):
        explanation = result.get("explanation") or ""
        if error := result.get("agent_error"):
            explanation = f"{explanation} {error}".strip()
        values = (
            result["sample_id"], result["expected_decision"], result["decision"],
            int(result["decision_match"]), explanation,
        )
        lines = len(wrap(explanation, 76))
        if include_repair_actions:
            actions = result.get("repair_actions")
            action_lines = [json.dumps(action, ensure_ascii=False) for action in actions] if isinstance(actions, list) else []
            values += ("\n".join(action_lines),)
            lines = max(lines, sum(len(wrap(line, 68)) for line in action_lines))
        for column, value in enumerate(values, 1):
            cell = sheet.cell(index, column, value)
            if isinstance(value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=column >= 5)
        sheet.row_dimensions[index].height = min(400, max(15, 13 * lines + 5))

    end = len(results) + 1
    sheet.cell(end + 1, 3, "Valid plan share" if include_repair_actions else "Overall accuracy")
    accuracy = sheet.cell(end + 1, 4, f"=AVERAGE(D2:D{end})")
    accuracy.number_format = "0.00%"
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
