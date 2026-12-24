"""Read tables typed into a Python file, WITHOUT running it.

The file is parsed into a syntax tree (Python's `ast` module) and only plain values are read from it: numbers, text,
True/False, None, lists, tuples, dicts, and dates written as date(2024, 1, 31). Nothing in the file is executed, so a
file can't do anything harmful, but data the code calculates, downloads or reads from elsewhere can't be seen either.

Recognised tables (each one becomes a "sheet" you can pick, named after its variable):
    sales = {"region": ["UAE", "KSA"], "revenue": [100, 200]}          # columns
    sales = [{"region": "UAE", "revenue": 100}, ...]                    # one dict per row
    sales = [["region", "revenue"], ["UAE", 100], ...]                  # header row, then rows
    df = pd.DataFrame(sales) / pd.DataFrame([[...], ...], columns=[...])
"""

import ast
from dataclasses import dataclass
from datetime import date, datetime

import config


class NotPlain(Exception):
    """The code calculates this value, so it can't be read without running the file."""


@dataclass
class PyTable:
    name: str                   # the variable it's assigned to
    rows: list[tuple[int, list]]   # (row number, cells); the first row is the header
    numbered_by_line: bool      # True: row numbers are line numbers in the file


MISSING_NAMES = {"None", "nan", "NaN", "NA", "NaT"}     # None, np.nan, math.nan, pd.NA, pd.NaT
DATE_CALLS = {"date": date, "datetime": datetime}
FRAME_CALLS = {"DataFrame"}                              # pd.DataFrame, pandas.DataFrame, DataFrame


def _name(node: ast.AST) -> str:
    """'pd.DataFrame' -> 'DataFrame', 'np.nan' -> 'nan', 'x' -> 'x'."""
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def value(node: ast.AST, known: dict[str, object]):
    """The plain value a piece of syntax stands for. Raises NotPlain for anything that would need running."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, str, bool)) or node.value is None:
            return node.value
        raise NotPlain
    if isinstance(node, (ast.List, ast.Tuple)):
        return [value(n, known) for n in node.elts]
    if isinstance(node, ast.Dict):
        if any(k is None for k in node.keys):   # {**other}
            raise NotPlain
        return {value(k, known): value(v, known) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        number = value(node.operand, known)
        if isinstance(number, (int, float)) and not isinstance(number, bool):
            return -number if isinstance(node.op, ast.USub) else number
        raise NotPlain
    if isinstance(node, (ast.Name, ast.Attribute)):
        if _name(node) in MISSING_NAMES:
            return None
        if isinstance(node, ast.Name) and node.id in known:    # a table typed earlier in the file
            return known[node.id]
        raise NotPlain
    if isinstance(node, ast.Call) and not node.keywords:
        call = _name(node.func)
        args = [value(a, known) for a in node.args]
        if call in DATE_CALLS and args and all(isinstance(a, int) and not isinstance(a, bool) for a in args):
            try:
                return datetime(*datetime_parts(DATE_CALLS[call](*args)))   # as Excel gives dates
            except (TypeError, ValueError):
                # 30 February: kept as text like 2025-02-30, so the quality check reports a date that doesn't exist
                return "-".join(f"{a:02d}" for a in args[:3])
        if call == "float" and args in (["nan"], ["NaN"]):
            return None
    raise NotPlain


def datetime_parts(d: date) -> tuple[int, ...]:
    return (d.year, d.month, d.day) + ((d.hour, d.minute, d.second) if isinstance(d, datetime) else ())


def _lines(node: ast.AST) -> list[int]:
    """Line number of each element of a list/tuple/dict-of-lists node, for naming rows after file lines."""
    if isinstance(node, (ast.List, ast.Tuple)):
        return [n.lineno for n in node.elts]
    if isinstance(node, ast.Dict) and node.values and isinstance(node.values[0], (ast.List, ast.Tuple)):
        return [n.lineno for n in node.values[0].elts]
    return []


def _as_rows(data, columns: list | None) -> tuple[list, list[list]] | None:
    """(header, rows) for a table-shaped value, or None if it isn't one."""
    if isinstance(data, dict) and data and all(isinstance(v, list) for v in data.values()):
        lengths = {len(v) for v in data.values()}
        if len(lengths) != 1:
            return None                       # pandas would refuse it too
        header = list(data)
        return header, [list(r) for r in zip(*data.values())]
    if isinstance(data, list) and data and all(isinstance(r, dict) for r in data):
        header = list(dict.fromkeys(k for r in data for k in r))   # every key, in first-seen order
        return header, [[r.get(k) for k in header] for r in data]
    if isinstance(data, list) and data and all(isinstance(r, list) for r in data):
        if columns is not None:
            return list(columns), data
        first, rest = data[0], data[1:]
        if all(isinstance(v, str) for v in first) and rest and not all(all(isinstance(v, str) for v in r) for r in rest):
            return first, rest
        return [f"column {i}" for i in range(1, max(len(r) for r in data) + 1)], data   # no header row
    return None


def _table(name: str, node: ast.AST, known: dict[str, object]) -> tuple[PyTable | None, object]:
    """(table or None, the plain value) for the right-hand side of `name = ...`."""
    columns, data_node = None, node
    if isinstance(node, ast.Call) and _name(node.func) in FRAME_CALLS:
        if not node.args:
            raise NotPlain
        data_node = node.args[0]
        for keyword in node.keywords:
            if keyword.arg == "columns":
                columns = value(keyword.value, known)
            elif keyword.arg not in ("index", "dtype"):
                raise NotPlain
    data = value(data_node, known)
    shape = _as_rows(data, columns)
    if shape is None:
        return None, data
    header, body = shape
    if len(body) < 2 or len(header) < 2:
        return None, data                     # a single value or list isn't a table
    lines = _lines(data_node) if isinstance(data_node, (ast.List, ast.Tuple, ast.Dict)) else []
    if lines and isinstance(data, list) and header == data[0]:    # the header was the list's first element
        lines = lines[1:]
    head_line = node.lineno
    by_line = len(lines) == len(body) and len(set(lines)) == len(lines) and head_line < min(lines)
    numbers = lines if by_line else list(range(1, len(body) + 1))
    header = ["" if h is None else str(h) for h in header]
    rows = [(head_line if by_line else 0, header)] + [(n, list(r)) for n, r in zip(numbers, body)]
    return PyTable(name, rows, by_line), data


def find_tables(source: str) -> tuple[list[PyTable], list[str]]:
    """Every table typed into the file, and the names of assignments that are calculated (and so skipped)."""
    if len(source.encode()) > config.MAX_PYTHON_BYTES:
        raise ValueError(f"Python files over {config.MAX_PYTHON_BYTES // 1_000_000} MB aren't read. Save the data "
                         "as a CSV instead.")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise ValueError(f"This isn't valid Python, so it can't be read ({type(e).__name__}).") from None
    tables: dict[str, PyTable] = {}
    known: dict[str, object] = {}
    skipped: list[str] = []
    for statement in tree.body:              # only the top level: code inside functions only exists when run
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
            name, node = statement.targets[0].id, statement.value
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) and statement.value:
            name, node = statement.target.id, statement.value
        else:
            continue
        try:
            table, data = _table(name, node, known)
        except (NotPlain, RecursionError):
            known.pop(name, None)
            tables.pop(name, None)            # reassigned to something calculated: the old value no longer holds
            skipped.append(name)
            continue
        known[name] = data
        if table is not None:
            # df = pd.DataFrame(data): show it once, under the DataFrame's name
            if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Name):
                tables.pop(node.args[0].id, None)
            tables.pop(name, None)            # a later assignment wins, and moves to the end
            tables[name] = table
    return list(tables.values()), skipped
