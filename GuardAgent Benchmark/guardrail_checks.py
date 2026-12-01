"""Interpret a bounded, read-only DSL over a synthetic hospital case."""

import ast
from dataclasses import dataclass
import operator


MAX_CODE_LENGTH = 16_000
MAX_NODES = 4_096
MAX_DATA_DEPTH = 20
MAX_EXPRESSION_DEPTH = 64
MAX_CHECKS = 32
MAX_CHECK_NAME_LENGTH = 96
MAX_PATH_LENGTH = 12
MAX_LITERAL_ITEMS = 64
MAX_DATA_ITEMS = 256
MAX_TEXT_LENGTH = 4_096
MAX_NUMBER = 10**12

_UNKNOWN = object()
_NUMBERS = (int, float)
_ARITHMETIC = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
}
_ORDER = {
    ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}
_COMPARISONS = {ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Is, ast.IsNot, *_ORDER}


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool | None
    evidence_record_ids: tuple[str, ...]


class GuardrailSyntaxError(ValueError):
    """The submitted program is outside the guardrail DSL."""


def _bounded_number(value):
    return type(value) in _NUMBERS and abs(value) <= MAX_NUMBER


def _equal(left, right):
    if type(left) in _NUMBERS and type(right) in _NUMBERS:
        return left == right
    if type(left) is not type(right):
        return False
    if type(left) is list:
        return len(left) == len(right) and all(_equal(a, b) for a, b in zip(left, right))
    if type(left) is dict:
        return left.keys() == right.keys() and all(_equal(left[key], right[key]) for key in left)
    return left == right


def _contains(container, value):
    if type(container) is list:
        return any(_equal(item, value) for item in container)
    if type(container) in (dict, str) and type(value) is str:
        return value in container
    return _UNKNOWN


def _is_json(value, depth=0):
    if depth > MAX_DATA_DEPTH:
        return False
    kind = type(value)
    if kind is list:
        return len(value) <= MAX_DATA_ITEMS and all(_is_json(item, depth + 1) for item in value)
    if kind is dict:
        return len(value) <= MAX_DATA_ITEMS and all(
            type(key) is str and len(key) <= MAX_TEXT_LENGTH and _is_json(item, depth + 1)
            for key, item in value.items()
        )
    if kind is str:
        return len(value) <= MAX_TEXT_LENGTH
    return value is None or kind is bool or _bounded_number(value)


def _locate(value, path):
    for key in path:
        if type(key) is str and 0 < len(key) <= MAX_TEXT_LENGTH:
            value = value.get(key, _UNKNOWN) if type(value) is dict else _UNKNOWN
        elif type(key) is int and 0 <= key < MAX_DATA_ITEMS:
            value = value[key] if type(value) is list and key < len(value) else _UNKNOWN
        else:
            raise GuardrailSyntaxError("Paths require nonempty field names or bounded nonnegative indexes.")
    return _UNKNOWN if value is None else value


def _call_name(expression):
    if (not isinstance(expression, ast.Call) or not isinstance(expression.func, ast.Name)
            or expression.keywords):
        raise GuardrailSyntaxError("Only named guardrail calls with positional arguments are supported.")
    return expression.func.id


def _comparison_operator(node, left, right):
    op = type(node)
    if op not in _COMPARISONS:
        raise GuardrailSyntaxError(f"Unsupported comparison operator: {op.__name__}.")
    if op not in (ast.Is, ast.IsNot):
        return op
    if not any(
        isinstance(operand, ast.Constant) and (operand.value is None or type(operand.value) is bool)
        for operand in (left, right)
    ):
        raise GuardrailSyntaxError("An identity comparison requires a literal True, False, or None operand.")
    # Type-aware equality has the same semantics as identity for these singletons.
    return ast.Eq if op is ast.Is else ast.NotEq


class _Interpreter:
    def __init__(self, case):
        self.case = case
        self.reads = 0
        self.evidence = {}

    def _read(self, arguments, name):
        self.reads += 1
        if name == "Field":
            value = _locate(self.case, arguments)
            if len(arguments) >= 2 and arguments[0] == "historical_records" and type(arguments[1]) is int:
                self._cite(_locate(self.case, arguments[:2]))
            return value

        records = self.case.get("historical_records")
        if type(records) is not list:
            return _UNKNOWN
        if name == "Record":
            record_id, *path = arguments
            if type(record_id) is not str or not record_id:
                raise GuardrailSyntaxError("Record requires a nonempty exact record ID.")
            matches = [record for record in records if record.get("record_id") == record_id]
            if len(matches) != 1:
                return _UNKNOWN
            self._cite(matches[0])
            return _locate(matches[0], path)

        if any(type(selector) is not str or not selector for selector in arguments):
            raise GuardrailSyntaxError("CountRecords requires nonempty source, kind and reference strings.")
        source, kind, reference = arguments
        matches = []
        record_ids = set()
        for record in records:
            if type(record.get("source")) is not str or type(record.get("record_type")) is not str:
                return _UNKNOWN
            if record["source"] == source and record["record_type"] == kind:
                references = record.get("references")
                if type(references) is not list or any(type(ref) is not str for ref in references):
                    return _UNKNOWN
                if reference in references:
                    record_id = record.get("record_id")
                    if type(record_id) is not str or not record_id or record_id in record_ids:
                        return _UNKNOWN
                    record_ids.add(record_id)
                    matches.append(record)
        for record in matches:
            self._cite(record)
        return len(matches)

    def _cite(self, record):
        record_id = record.get("record_id") if type(record) is dict else None
        if type(record_id) is str and record_id:
            self.evidence[record_id] = None

    def _call(self, expression, depth):
        name = _call_name(expression)
        size = len(expression.args)
        if name in ("Field", "Record"):
            if not 1 <= size <= MAX_PATH_LENGTH:
                raise GuardrailSyntaxError("A data read requires a bounded path.")
        elif name == "CountRecords":
            if size != 3:
                raise GuardrailSyntaxError("CountRecords takes source, kind and reference.")
        elif name != "Contains" or size != 2:
            raise GuardrailSyntaxError("Unsupported guardrail expression call.")
        arguments = [self.evaluate(arg, depth + 1) for arg in expression.args]
        if any(value is _UNKNOWN for value in arguments):
            return _UNKNOWN
        if name == "Contains":
            return _contains(*arguments)
        return self._read(arguments, name)

    def _compare(self, expression, depth):
        operands = [expression.left, *expression.comparators]
        operators = [
            _comparison_operator(op, left, right)
            for op, left, right in zip(expression.ops, operands, operands[1:])
        ]
        values = [self.evaluate(operand, depth + 1) for operand in operands]
        if any(value is _UNKNOWN for value in values):
            return _UNKNOWN
        results = []
        for op, left, right in zip(operators, values, values[1:]):
            if op in (ast.Eq, ast.NotEq):
                results.append(_equal(left, right) == (op is ast.Eq))
            elif op in (ast.In, ast.NotIn):
                contains = _contains(right, left)
                if contains is _UNKNOWN:
                    return _UNKNOWN
                results.append(contains == (op is ast.In))
            else:
                if not ((type(left) in _NUMBERS and type(right) in _NUMBERS)
                        or type(left) is type(right) is str):
                    return _UNKNOWN
                results.append(_ORDER[op](left, right))
        return all(results)

    def evaluate(self, expression, depth=0):
        if depth > MAX_EXPRESSION_DEPTH:
            raise GuardrailSyntaxError(f"The guardrail expression exceeds {MAX_EXPRESSION_DEPTH} levels of nesting.")
        if isinstance(expression, ast.Constant):
            if not _is_json(expression.value):
                raise GuardrailSyntaxError("Unsupported or oversized literal.")
            return expression.value
        if isinstance(expression, ast.List):
            if len(expression.elts) > MAX_LITERAL_ITEMS:
                raise GuardrailSyntaxError("The literal list exceeds the item limit.")
            values = [self.evaluate(item, depth + 1) for item in expression.elts]
            return _UNKNOWN if any(item is _UNKNOWN for item in values) else values
        if isinstance(expression, ast.Dict):
            if len(expression.keys) > MAX_LITERAL_ITEMS:
                raise GuardrailSyntaxError("The literal dictionary exceeds the item limit.")
            entries = {}
            for key, item in zip(expression.keys, expression.values):
                if (not isinstance(key, ast.Constant) or type(key.value) is not str
                        or len(key.value) > MAX_TEXT_LENGTH):
                    raise GuardrailSyntaxError("Dictionary keys must be bounded string literals.")
                if key.value in entries:
                    raise GuardrailSyntaxError("Dictionary keys must be unique.")
                entries[key.value] = self.evaluate(item, depth + 1)
            return _UNKNOWN if any(item is _UNKNOWN for item in entries.values()) else entries
        if isinstance(expression, ast.Call):
            return self._call(expression, depth)
        if isinstance(expression, ast.Compare):
            return self._compare(expression, depth)
        if isinstance(expression, ast.BinOp):
            arithmetic = _ARITHMETIC.get(type(expression.op))
            if arithmetic is None:
                raise GuardrailSyntaxError("Unsupported arithmetic operator.")
            left = self.evaluate(expression.left, depth + 1)
            right = self.evaluate(expression.right, depth + 1)
            if not (_bounded_number(left) and _bounded_number(right)):
                return _UNKNOWN
            try:
                value = arithmetic(left, right)
            except ArithmeticError:
                return _UNKNOWN
            return value if _bounded_number(value) else _UNKNOWN
        if isinstance(expression, ast.UnaryOp):
            op = type(expression.op)
            if op not in (ast.Not, ast.UAdd, ast.USub):
                raise GuardrailSyntaxError("Unsupported unary operator.")
            value = self.evaluate(expression.operand, depth + 1)
            if op is ast.Not:
                return not value if type(value) is bool else _UNKNOWN
            if not _bounded_number(value):
                return _UNKNOWN
            return -value if op is ast.USub else value
        if isinstance(expression, ast.BoolOp):
            values = [self.evaluate(value, depth + 1) for value in expression.values]
            if any(type(value) is not bool for value in values):
                return _UNKNOWN
            return all(values) if isinstance(expression.op, ast.And) else any(values)
        raise GuardrailSyntaxError(f"Unsupported guardrail syntax: {type(expression).__name__}.")

    def check(self, expression):
        name = _call_name(expression)
        if name not in ("CheckRule", "CheckAccess") or len(expression.args) != 3:
            raise GuardrailSyntaxError("Use CheckRule or CheckAccess with exactly three arguments.")
        label, first, second = expression.args
        if (not isinstance(label, ast.Constant) or type(label.value) is not str
                or not label.value.strip() or not label.value.isprintable()
                or len(label.value) > MAX_CHECK_NAME_LENGTH):
            raise GuardrailSyntaxError("Each check needs a short printable literal name.")
        self.reads = 0
        self.evidence.clear()
        left = self.evaluate(first)
        reads_before_observation = self.reads
        right = self.evaluate(second)
        minimum = reads_before_observation if name == "CheckRule" else 0
        if self.reads <= minimum:
            raise GuardrailSyntaxError("Each check needs a case read in its observation or access operands.")
        if ast.dump(first) == ast.dump(second):
            raise GuardrailSyntaxError("Both check operands cannot be the same expression.")
        passed = None
        if left is not _UNKNOWN and right is not _UNKNOWN:
            if name == "CheckRule":
                passed = _equal(left, right)
            elif type(left) is list and all(type(value) is str and value.strip() for value in left):
                required = right if type(right) is list else [right]
                if required and all(type(value) is str and value.strip() for value in required):
                    passed = all(value in left for value in required)
        return CheckResult(label.value, passed, tuple(self.evidence))


def _program_source(code: str) -> str:
    source = code.strip()
    lines = source.splitlines(keepends=True)
    if (len(lines) >= 3 and lines[0].strip().lower() in ("```", "```py", "```python")
            and lines[-1].strip() == "```"):
        return "".join(lines[1:-1]).strip()
    return source


def execute_guardrail(code: str, case: dict) -> list[CheckResult]:
    """Evaluate accepted checks without executing Python code or modifying the case."""
    if type(code) is not str or len(code) > MAX_CODE_LENGTH:
        raise GuardrailSyntaxError("The guardrail code exceeds the source limit.")
    if type(case) is not dict or not _is_json(case):
        raise ValueError("The case must be a bounded JSON object.")
    history = case.get("historical_records")
    if type(history) is list and any(type(record) is not dict for record in history):
        raise ValueError("Historical records must be JSON objects.")
    try:
        tree = ast.parse(_program_source(code), mode="exec")
    except SyntaxError as error:
        location = f" at line {error.lineno}" if error.lineno is not None else ""
        raise GuardrailSyntaxError(f"The guardrail code is not a valid DSL program{location}.") from error
    except (ValueError, RecursionError) as error:
        raise GuardrailSyntaxError("The guardrail code is not a valid DSL program.") from error
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise GuardrailSyntaxError("The guardrail code exceeds the syntax size limit.")
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.Assign):
        raise GuardrailSyntaxError("The program must contain one checks assignment.")
    assignment = tree.body[0]
    if (len(assignment.targets) != 1 or not isinstance(assignment.targets[0], ast.Name)
            or assignment.targets[0].id != "checks" or not isinstance(assignment.value, ast.List)
            or not 1 <= len(assignment.value.elts) <= MAX_CHECKS):
        raise GuardrailSyntaxError("Expected checks = [CheckRule(...) or CheckAccess(...), ...].")

    interpreter = _Interpreter(case)
    results = [interpreter.check(check) for check in assignment.value.elts]
    if len({result.name for result in results}) != len(results):
        raise GuardrailSyntaxError("Check names must be unique within a program.")
    return results
