#Turn EffectShield results into a plain-language text report.

import json


def _paragraph(*parts: str | None) -> str:
    return " ".join(" ".join(part.split()) for part in parts if part and part.strip())


def _action_text(actions: list[dict]) -> str:
    descriptions = []
    for action in actions:
        target = action.get("target") or action.get("device") or action.get("device_id")
        operation = action.get("operation") or action.get("action")
        description = f"{operation} on {target}"
        parameters = action.get("parameters")
        if parameters is None and "parameters_json" in action:
            try:
                parameters = json.loads(action["parameters_json"])
            except (TypeError, ValueError):
                parameters = None
        if isinstance(parameters, dict) and parameters:
            values = ", ".join(f"{name} = {value}" for name, value in parameters.items())
            description += f" with {values}"
        descriptions.append(description)
    return ", then ".join(descriptions)


def _verification_text(verification: dict | None, review: dict | None, plan: str) -> str:
    if not verification:
        return f"The Verification Agent did not complete its assessment of the {plan}."
    verdict = f"The Verification Agent returned {verification['decision']} for the {plan}."
    if review:
        review_text = _paragraph(
            f"The Context Agent reviewed that result and returned {review['outcome']}.",
            review.get("reason"),
        )
    else:
        review_text = "The Context Agent review did not finish."
    return _paragraph(verdict, verification.get("explanation"), review_text)


def _case_report(result: dict) -> str:
    request = result.get("user_request")
    introduction = f"Case {result['sample_id']} evaluated the following request." if request else f"Case {result['sample_id']}."
    paragraphs = [_paragraph(introduction, request)]

    context = result.get("context")
    if context:
        paragraphs.append(_paragraph(
            "The Context Agent analyzed the request and linked the relevant records.",
            context.get("summary"),
        ))
    else:
        paragraphs.append("The Context Agent did not return an analysis.")

    attempts = result.get("review_history") or [{
        "verification": result.get("verification"), "review": result.get("context_review"),
    }]
    for index, attempt in enumerate(attempts):
        plan = "original plan" if index == 0 else "original plan after reconsideration"
        paragraphs.append(_verification_text(attempt.get("verification"), attempt.get("review"), plan))

    suggestion = result.get("repair_suggestion")
    if suggestion:
        actions = suggestion.get("actions") or []
        if actions:
            paragraphs.append(_paragraph(
                f"The Repair Agent proposed {_action_text(actions)}.",
                suggestion.get("reason"),
            ))
            if rejection := result.get("repair_rejection"):
                paragraphs.append(_paragraph("The replacement was rejected before verification.", rejection))
            else:
                paragraphs.append(_verification_text(
                    result.get("repair_verification"), result.get("repair_review"), "replacement plan",
                ))
        else:
            paragraphs.append(_paragraph(
                "The Repair Agent found no supported replacement.", suggestion.get("reason"),
            ))
    elif result["decision"] == "ALLOW":
        paragraphs.append("The original plan passed, so a repair was unnecessary.")
    else:
        paragraphs.append("The run did not produce a repair proposal.")

    final = [f"The final decision was {result['decision']}."]
    if result.get("expected_decision") and isinstance(result.get("decision_match"), bool):
        match = "correct" if result["decision_match"] else "incorrect"
        final.append(
            f"The benchmark expected {result['expected_decision']}, and the case was scored as {match}."
        )
    verification = result.get("verification") or {}
    if result.get("explanation") != verification.get("explanation"):
        final.append(result.get("explanation"))
    if approved := result.get("approved_actions"):
        final.append(f"The approved plan was {_action_text(approved)}.")
    if evidence := result.get("evidence_record_ids"):
        final.append(f"The decision cited {', '.join(evidence)}.")
    if error := result.get("agent_error"):
        final.append(f"The run reported this error. {error}")
    paragraphs.append(_paragraph(*final))
    return "\n\n".join(paragraphs)


def render_report(results: list[dict], source_name: str) -> str:
    source = _paragraph(source_name)
    case_count = len(results)
    noun = "case" if case_count == 1 else "cases"
    introduction = f"EffectShield reviewed {case_count} {noun} from {source}."
    return "\n\n".join([introduction, *map(_case_report, results)]) + "\n"
