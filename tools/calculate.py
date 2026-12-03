"""calculate: arithmetic and unit conversion (pure, local, deterministic; D58).

The fast model gets sums wrong (O46: an 18% tip right in 1 of 6, BAC wrong in 6 of 6), so every
piece of arithmetic goes through this tool. One argument, `expression`:

- arithmetic: `86.40 * 0.18`, `18% of 86.40`, `(4 * 14) / (70 * 0.68 * 1000) * 100`, `2^10`,
  `sqrt(2)`; functions abs, round, min, max, sqrt, log (natural), log10, exp, floor, ceil,
  sin/cos/tan (radians); constants pi, e. Thousands commas (`1,200`) are accepted.
- unit conversion: `<amount> <unit> to|in <unit>`, e.g. `5 miles to km`, `350 F to C`,
  `2.5 cups in ml`. The amount may itself be arithmetic (`3 * 330 ml to fl oz`).

Expressions are parsed with `ast` and walked node by node: names, attributes, calls other than
the listed functions, and anything else raise ValueError. Powers and results are bounded.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import JsonValue

from core.interfaces.types import ToolSpec
from policy.dispatcher import Tool

SPEC = ToolSpec(
    name="calculate",
    description=(
        "Do arithmetic or convert units exactly. Use it for any math: sums, percentages, tips, "
        "splits, rates, doses per kilo, unit conversions. Examples: '86.40 * 0.18', "
        "'18% of 86.40', '(1200 / 3) * 2', '5 miles to km', '350 F to C', '2.5 cups to ml'."
    ),
    parameters={
        "type": "object",
        "properties": {
            "expression": {
                "type": "string",
                "description": "An arithmetic expression, or '<amount> <unit> to <unit>'.",
            }
        },
        "required": ["expression"],
    },
)

MAX_CHARS = 300
MAX_EXPONENT = 1000
MAX_ABS = 1e100
SIG_DIGITS = 12

_BIN: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_FUNCS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "log": math.log,
    "ln": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "floor": math.floor,
    "ceil": math.ceil,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
}
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        if isinstance(node.value, bool):
            raise ValueError("not a number: a boolean")
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        v = _eval(node.operand)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > MAX_EXPONENT or abs(left) > MAX_ABS):
            raise ValueError("power too large")
        try:
            v = _BIN[type(node.op)](left, right)
        except ZeroDivisionError:
            raise ValueError("division by zero") from None
        except OverflowError:
            raise ValueError("result out of range") from None
        return _check(v)
    if isinstance(node, ast.Name) and node.id.lower() in _CONSTS:
        return _CONSTS[node.id.lower()]
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id.lower() in _FUNCS
        and not node.keywords
    ):
        name = node.func.id.lower()
        args: list[float | int] = [_eval(a) for a in node.args]
        if name == "round" and len(args) == 2:
            args[1] = int(args[1])
        try:
            return _check(float(_FUNCS[name](*args)))
        except (TypeError, OverflowError) as e:
            raise ValueError(f"{name}(): {e}") from None
    raise ValueError(f"unsupported expression part: {ast.dump(node)[:60]}")


def _check(v: float | complex) -> float:
    if isinstance(v, complex) or math.isnan(v) or math.isinf(v) or abs(v) > MAX_ABS:
        raise ValueError("result out of range")
    return float(v)


_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")
_PCT_OF = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*of\s+", re.I)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_TIMES = re.compile(r"(?<=[\d)\s])[x\u00d7]\s*(?=[\d(])", re.I)


def normalize(expr: str) -> str:
    s = expr.strip().rstrip("=?").strip()
    s = s.replace("$", "").replace("£", "").replace("€", "").replace("÷", "/").replace("^", "**")
    s = _THOUSANDS.sub("", s)
    s = _PCT_OF.sub(r"(\1/100)*", s)
    s = _PCT.sub(r"(\1/100)", s)
    s = _TIMES.sub("*", s)
    return s


def evaluate(expr: str) -> float:
    if len(expr) > MAX_CHARS:
        raise ValueError(f"expression longer than {MAX_CHARS} characters")
    s = normalize(expr)
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError:
        raise ValueError(f"not an arithmetic expression: {expr!r}") from None
    return _eval(tree)


# --- units --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Unit:
    name: str
    kind: str
    factor: float  # to the kind's base unit; temperature uses offsets below


def _units() -> dict[str, Unit]:
    table: list[tuple[str, str, float, tuple[str, ...]]] = [
        # length (metre)
        ("m", "length", 1.0, ("meter", "meters", "metre", "metres")),
        ("km", "length", 1000.0, ("kilometer", "kilometers", "kilometre", "kilometres", "kms")),
        ("cm", "length", 0.01, ("centimeter", "centimeters", "centimetre", "centimetres")),
        ("mm", "length", 0.001, ("millimeter", "millimeters", "millimetre", "millimetres")),
        ("mi", "length", 1609.344, ("mile", "miles")),
        ("yd", "length", 0.9144, ("yard", "yards")),
        ("ft", "length", 0.3048, ("foot", "feet")),
        ("in", "length", 0.0254, ("inch", "inches")),
        ("nmi", "length", 1852.0, ("nautical mile", "nautical miles")),
        # mass (kilogram)
        ("kg", "mass", 1.0, ("kilogram", "kilograms", "kilo", "kilos", "kgs")),
        ("g", "mass", 0.001, ("gram", "grams", "gr")),
        ("mg", "mass", 1e-6, ("milligram", "milligrams")),
        ("lb", "mass", 0.45359237, ("lbs", "pound", "pounds")),
        ("oz", "mass", 0.028349523125, ("ounce", "ounces")),
        ("st", "mass", 6.35029318, ("stone", "stones")),
        ("t", "mass", 1000.0, ("tonne", "tonnes", "metric ton", "metric tons")),
        # volume (litre)
        ("l", "volume", 1.0, ("liter", "liters", "litre", "litres", "ltr")),
        ("ml", "volume", 0.001, ("milliliter", "milliliters", "millilitre", "millilitres")),
        ("cl", "volume", 0.01, ("centiliter", "centiliters", "centilitre", "centilitres")),
        ("gal", "volume", 3.785411784, ("gallon", "gallons", "us gallon", "us gallons")),
        ("imp gal", "volume", 4.54609, ("imperial gallon", "imperial gallons")),
        ("qt", "volume", 0.946352946, ("quart", "quarts")),
        ("pt", "volume", 0.473176473, ("pint", "pints", "us pint", "us pints")),
        ("uk pt", "volume", 0.56826125, ("uk pint", "uk pints", "imperial pint")),
        ("cup", "volume", 0.2365882365, ("cups",)),
        ("fl oz", "volume", 0.0295735295625, ("floz", "fluid ounce", "fluid ounces")),
        ("tbsp", "volume", 0.01478676478125, ("tablespoon", "tablespoons")),
        ("tsp", "volume", 0.00492892159375, ("teaspoon", "teaspoons")),
        ("m3", "volume", 1000.0, ("cubic meter", "cubic meters", "cubic metre", "cubic metres")),
        # speed (m/s)
        ("m/s", "speed", 1.0, ("meters per second", "metres per second", "mps")),
        ("km/h", "speed", 1 / 3.6, ("kph", "kmh", "kilometers per hour", "kilometres per hour")),
        ("mph", "speed", 0.44704, ("miles per hour",)),
        ("kn", "speed", 1852 / 3600, ("knot", "knots", "kt")),
        # time (second)
        ("s", "time", 1.0, ("sec", "secs", "second", "seconds")),
        ("min", "time", 60.0, ("mins", "minute", "minutes")),
        ("h", "time", 3600.0, ("hr", "hrs", "hour", "hours")),
        ("day", "time", 86400.0, ("days",)),
        ("week", "time", 604800.0, ("weeks", "wk", "wks")),
        # data (byte)
        ("B", "data", 1.0, ("byte", "bytes")),
        ("KB", "data", 1e3, ("kilobyte", "kilobytes")),
        ("MB", "data", 1e6, ("megabyte", "megabytes")),
        ("GB", "data", 1e9, ("gigabyte", "gigabytes")),
        ("TB", "data", 1e12, ("terabyte", "terabytes")),
        ("KiB", "data", 1024.0, ("kibibyte", "kibibytes")),
        ("MiB", "data", 1024.0**2, ("mebibyte", "mebibytes")),
        ("GiB", "data", 1024.0**3, ("gibibyte", "gibibytes")),
        ("TiB", "data", 1024.0**4, ("tebibyte", "tebibytes")),
        # energy (joule)
        ("J", "energy", 1.0, ("joule", "joules")),
        ("kJ", "energy", 1000.0, ("kilojoule", "kilojoules")),
        ("cal", "energy", 4.184, ("calorie", "calories")),
        ("kcal", "energy", 4184.0, ("kilocalorie", "kilocalories", "food calories")),
        ("kWh", "energy", 3.6e6, ("kilowatt hour", "kilowatt hours", "kilowatt-hour")),
        # area (square metre)
        ("m2", "area", 1.0, ("sq m", "square meter", "square meters", "square metre",
                             "square metres")),
        ("km2", "area", 1e6, ("sq km", "square kilometer", "square kilometers",
                              "square kilometre", "square kilometres")),
        ("ft2", "area", 0.09290304, ("sq ft", "square foot", "square feet")),
        ("acre", "area", 4046.8564224, ("acres",)),
        ("ha", "area", 1e4, ("hectare", "hectares")),
        # pressure (pascal)
        ("Pa", "pressure", 1.0, ("pascal", "pascals")),
        ("kPa", "pressure", 1000.0, ("kilopascal", "kilopascals")),
        ("bar", "pressure", 1e5, ("bars",)),
        ("psi", "pressure", 6894.757293168, ("pounds per square inch",)),
        ("atm", "pressure", 101325.0, ("atmosphere", "atmospheres")),
        # temperature (handled by offsets)
        ("C", "temperature", 1.0, ("°c", "celsius", "centigrade", "degrees c", "degrees celsius")),
        ("F", "temperature", 1.0, ("°f", "fahrenheit", "degrees f", "degrees fahrenheit")),
        ("K", "temperature", 1.0, ("kelvin", "kelvins")),
    ]  # fmt: skip
    out: dict[str, Unit] = {}
    for name, kind, factor, aliases in table:
        u = Unit(name, kind, factor)
        for key in (name, *aliases):
            out[key.lower()] = u
    return out


UNITS = _units()
# case matters only where lower-casing would merge two units (mB vs MB never occur in speech)
_CASED = {"B": "B", "Mb": "MB", "Gb": "GB"}
_CONVERT = re.compile(
    r"^(?P<amount>.+?)\s*(?P<src>[^\d()*/+\-\s][^\d()*+]*?)\s+(?:to|in|into|as)\s+(?P<dst>.+)$",
    re.I,
)


def find_unit(text: str) -> Unit | None:
    t = text.strip().rstrip(".?").strip()
    if t in _CASED:
        t = _CASED[t]
    return UNITS.get(t.lower())


def _to_celsius(v: float, u: str) -> float:
    return {"C": v, "F": (v - 32) * 5 / 9, "K": v - 273.15}[u]


def _from_celsius(v: float, u: str) -> float:
    return {"C": v, "F": v * 9 / 5 + 32, "K": v + 273.15}[u]


def convert(amount: float, src: Unit, dst: Unit) -> float:
    if src.kind != dst.kind:
        raise ValueError(f"cannot convert {src.name} ({src.kind}) to {dst.name} ({dst.kind})")
    if src.kind == "temperature":
        return _from_celsius(_to_celsius(amount, src.name), dst.name)
    return amount * src.factor / dst.factor


def tidy(v: float) -> float | int:
    r = float(f"{v:.{SIG_DIGITS}g}")
    return int(r) if r.is_integer() and abs(r) < 1e15 else r


def calculate(expression: str) -> dict[str, JsonValue]:
    m = _CONVERT.match(expression.strip())
    if m:
        src, dst = find_unit(m["src"]), find_unit(m["dst"])
        if src is not None and dst is not None:
            amount = evaluate(m["amount"])
            v = tidy(convert(amount, src, dst))
            return {
                "expression": f"{tidy(amount)} {src.name} to {dst.name}",
                "result": v,
                "unit": dst.name,
            }
        if src is not None or dst is not None:
            bad = m["dst"] if src is not None else m["src"]
            raise ValueError(f"unknown unit: {bad.strip()!r}")
    return {"expression": normalize(expression), "result": tidy(evaluate(expression))}


def make_calculate() -> Tool:
    async def run(args: Mapping[str, JsonValue]) -> JsonValue:
        expr = args.get("expression")
        if not isinstance(expr, str) or not expr.strip():
            raise ValueError("expression must be a non-empty string")
        return calculate(expr)

    return Tool(SPEC, run)
