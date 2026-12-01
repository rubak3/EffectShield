"""Run a generated guard program inside the isolated Python guest."""

from contextlib import redirect_stderr, redirect_stdout
import json
import sys


PROGRAM_NAME = "<guardrail>"


def _locate(value, path):
    for key in path:
        if type(value) is dict and type(key) is str:
            value = value.get(key)
        elif type(value) is list and type(key) is int and 0 <= key < len(value):
            value = value[key]
        else:
            return None
    return value


def _equal(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if type(left) in (list, tuple):
        return len(left) == len(right) and all(_equal(a, b) for a, b in zip(left, right))
    if type(left) is dict:
        return left.keys() == right.keys() and all(_equal(left[key], right[key]) for key in left)
    return left == right


def _contains(container, value):
    if container is None or value is None:
        return None
    if type(container) in (list, tuple, set, frozenset):
        return any(_equal(item, value) for item in container)
    if type(container) in (dict, str) and type(value) is str:
        return value in container
    return None


def _strings(values):
    return type(values) in (list, tuple, set, frozenset) and all(
        type(value) is str and value.strip() for value in values
    )


class _CheckHelpers:
    def __init__(self, case):
        self.case = case
        self.records = case["historical_records"]
        self.by_id = {record["record_id"]: record for record in self.records}
        self.pending_evidence = {}

    def field(self, *path):
        if len(path) >= 2 and path[0] == "historical_records" and type(path[1]) is int:
            record = _locate(self.case, path[:2])
            if type(record) is dict and type(record.get("record_id")) is str:
                self.pending_evidence[record["record_id"]] = None
        return _locate(self.case, path)

    def record(self, record_id, *path):
        if type(record_id) is not str or record_id not in self.by_id:
            return None
        self.pending_evidence[record_id] = None
        return _locate(self.by_id[record_id], path)

    def count_records(self, source, record_type, reference):
        if any(type(value) is not str or not value for value in (source, record_type, reference)):
            return None
        matches = []
        for record in self.records:
            if type(record.get("source")) is not str or type(record.get("record_type")) is not str:
                return None
            if record["source"] != source or record["record_type"] != record_type:
                continue
            references = record.get("references")
            if type(references) is not list or any(type(value) is not str for value in references):
                return None
            if reference in references:
                matches.append(record["record_id"])
        self.pending_evidence.update(dict.fromkeys(matches))
        return len(matches)

    def _result(self, name, passed, evidence):
        if type(evidence) not in (list, tuple) or any(type(value) is not str for value in evidence):
            raise TypeError("Evidence must be a list or tuple of record IDs.")
        record_ids = list(dict.fromkeys((*self.pending_evidence, *evidence)))
        self.pending_evidence.clear()
        return {"name": name, "passed": passed, "evidence_record_ids": record_ids}

    def check_rule(self, name, expected, observed, *, evidence=()):
        passed = None if expected is None or observed is None else _equal(expected, observed)
        return self._result(name, passed, evidence)

    def check_access(self, name, allowed, required, *, evidence=()):
        required = (required,) if type(required) is str else required
        passed = None
        if _strings(allowed) and _strings(required) and required:
            passed = all(value in allowed for value in required)
        return self._result(name, passed, evidence)


class _DiscardOutput:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


def _run(case, code):
    if sys.platform != "wasi":
        raise RuntimeError("The guard program requires an isolated WASI Python runtime.")
    helpers = _CheckHelpers(case)
    namespace = {
        "case": case,
        "Field": helpers.field,
        "Record": helpers.record,
        "Contains": _contains,
        "CountRecords": helpers.count_records,
        "CheckRule": helpers.check_rule,
        "CheckAccess": helpers.check_access,
    }
    with redirect_stdout(_DiscardOutput()), redirect_stderr(_DiscardOutput()):
        exec(compile(code, PROGRAM_NAME, "exec"), namespace)
    return namespace.get("checks")


def _diagnostic(error):
    name = type(error).__name__
    if not name.isascii() or not name.isidentifier() or len(name) > 64:
        name = "ExecutionError"
    line = None
    if isinstance(error, SyntaxError) and error.filename == PROGRAM_NAME:
        line = error.lineno
    traceback = error.__traceback__
    while traceback is not None:
        if traceback.tb_frame.f_code.co_filename == PROGRAM_NAME:
            line = traceback.tb_lineno
        traceback = traceback.tb_next
    return {"type": name, "line": line}


def main():
    output = sys.stdout
    dumps = json.dumps
    try:
        request = json.load(sys.stdin)
        checks = _run(request["case"], request["code"])
        result = dumps({"checks": checks, "error": None}, allow_nan=False)
    except BaseException as error:
        result = dumps({"checks": None, "error": _diagnostic(error)})
    output.write(result + "\n")


if __name__ == "__main__":
    main()
