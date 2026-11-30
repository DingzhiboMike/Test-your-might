#!/usr/bin/env python3
"""Регистрирует число в реестре чисел задачи: tasks/<задача>/numbers.csv.

Число, на котором стоит вывод, живёт с паспортом: что измерено, где, за какой период, от какой базы,
кто произвёл. В артефакте рядом с числом ставится его id: «12 тыс. компаний [N-003]».

Факт из источника — фрагмент с числом должен найтись в сыром тексте источника:
  python3 scripts/add_number.py --task tasks/<папка> --kind fact --key smb_count \
      --what "число компаний в сегменте" --value 12400 --unit "компаний" --as-written "12,4 тыс." \
      --scope "<рынок, сегмент>" --period 2025-12 --source F-007 --fragment "насчитывалось 12,4 тыс. организаций"

Производное — только формулой из других чисел реестра, скрипт пересчитывает сам. Допустимы + - * / ** (степень — числом),
sqrt, ln, exp, phi (функция нормального распределения), ppf (обратная к ней):
  python3 scripts/add_number.py --task tasks/<папка> --kind derived --key need_clients \
      --what "нужно клиентов под цель" --formula "N-001 / N-002" --value 834 --unit "клиентов"

Допущение — без источника, с причиной:
  python3 scripts/add_number.py --task tasks/<папка> --kind assumption --key share \
      --what "доля сегмента за год" --value 0.03 --unit "доля" --note "нет внутренней конверсии"

Печатает id. Ошибка — код 2 и причина.
"""
import argparse
import ast
import csv
import math
import operator
import os
import re
import sys
from statistics import NormalDist

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_quotes import norm  # noqa: E402

FIELDS = ["id", "key", "kind", "what", "value", "unit", "as_written", "scope", "period", "base",
          "source", "fragment", "formula", "note"]
KINDS = {"fact", "derived", "assumption"}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
# функции формул: sqrt, ln, exp, phi (функция нормального распределения), ppf (её обратная)
FUNCS = {"sqrt": math.sqrt, "ln": math.log, "exp": math.exp,
         "phi": lambda x: NormalDist().cdf(x), "ppf": lambda p: NormalDist().inv_cdf(p)}
MAX_POWER = 10
TOLERANCE = 0.01  # 1%: округление при записи


def fail(msg):
    sys.stderr.write("add_number: " + msg + "\n")
    sys.exit(2)


def read(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def evaluate(formula, values):
    """Безопасный пересчёт: только числа, N-id и + - * / со скобками."""
    expr = re.sub(r"N-(\d{3,})", r"N_\1", formula)
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        raise ValueError("формула не разбирается: " + formula)

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Pow):
            if not (isinstance(n.right, ast.Constant) and isinstance(n.right.value, (int, float))
                    and abs(n.right.value) <= MAX_POWER):
                raise ValueError("степень — только число не больше {} по модулю: N-001 ** 2, N-001 ** 0.5".format(MAX_POWER))
            try:
                res = ev(n.left) ** n.right.value
            except (ZeroDivisionError, OverflowError):
                raise ValueError("степень не определена при таком основании")
            if isinstance(res, complex):
                raise ValueError("степень даёт комплексное число — основание должно быть неотрицательным")
            return res
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCS and len(n.args) == 1 and not n.keywords:
            try:
                return FUNCS[n.func.id](ev(n.args[0]))
            except (ValueError, ZeroDivisionError, OverflowError):
                raise ValueError("функция {} не определена при таком аргументе".format(n.func.id))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.Name) and n.id.startswith("N_"):
            nid = "N-" + n.id[2:]
            if nid not in values:
                raise ValueError("в формуле {} нет в реестре чисел".format(nid))
            return values[nid]
        raise ValueError("в формуле допустимы только числа, N-id, + - * / **, sqrt, ln, exp, phi, ppf")
    return ev(tree)


def close(a, b):
    return abs(a - b) <= TOLERANCE * max(abs(a), abs(b), 1e-9)


# Число целиком: разряды через пробел, запятую или точку, дробная часть, знак. «-» — знак, только если стоит
# вплотную к цифре и не соединяет её с предыдущим словом или числом («2-3» — диапазон). Цифра после буквы — не число (B2B).
NUMBER_RE = re.compile(
    r"(?:(?<![\w%.,)\-])-(?=\d))?(?<![^\W_])(?<!\d[.,])"
    r"(?:\d{1,3}(?: \d{3})+(?!\d)(?:[.,]\d+)?|\d+(?:[.,]\d+)*)")
SCALES = ((1e3, r"тыс(?:яч\w*)?(?!\w)|thousand"), (1e6, r"млн|миллион\w*|million|mln"),
          (1e9, r"млрд|миллиард\w*|billion|bn(?!\w)"), (1e12, r"трлн|триллион\w*|trillion"))
# однобуквенный суффикс принимается только вплотную и неоднозначен («100m» — и метры), поэтому годятся оба прочтения
LETTERS = {"k": 1e3, "к": 1e3, "m": 1e6, "b": 1e9}
WORDS = {"половина": 0.5, "треть": 1 / 3, "четверть": 0.25, "half": 0.5, "third": 1 / 3, "quarter": 0.25}
for _i, _pair in enumerate(("один one", "два two", "три three", "четыре four", "пять five", "шесть six",
                            "семь seven", "восемь eight", "девять nine", "десять ten"), 1):
    WORDS.update({w: _i for w in _pair.split()})
DOWN_RE = re.compile(r"ниже|меньше|снижени|снизи|сниже|паден|упал|сократи|сокращ|убыл|lower|less|down|decreas|declin|fell|drop")


def numtext(s):
    """Как norm, но длинное тире не превращается в минус."""
    return norm(s.replace("—", " ¦ ").replace("―", " ¦ "))


def uncut(needle, hay):
    """Вхождения needle в hay (пробелы необязательны), которые не режут ни одно число на части."""
    chars = [c for c in needle if not c.isspace()]
    if not chars:
        return
    pattern = re.compile("(?=(" + r"\s*".join(map(re.escape, chars)) + "))")
    spans = [m.span() for m in NUMBER_RE.finditer(hay)]
    for m in pattern.finditer(hay):
        start, end = m.span(1)
        if all(b <= start or a >= end or (start <= a and b <= end) for a, b in spans):
            yield start, end


def scale_of(tail):
    for mult, pattern in SCALES:
        if re.match(r"\s*(?:" + pattern + ")", tail):
            return mult
    return None


def readings(token):
    """«43,100» читается и как 43100, и как 43.1; «318,4» — только как дробь."""
    t = token.replace(" ", "")
    out = set()
    if re.match(r"^-?\d+(?:[.,]\d+)?$", t):
        out.add(float(t.replace(",", ".")))
    for sep, dec in ((",", "."), (".", ",")):
        if re.match(r"^-?\d{1,3}(?:%s\d{3})+(?:%s\d+)?$" % (re.escape(sep), re.escape(dec)), t):
            out.add(float(t.replace(sep, "").replace(dec, ".")))
    return out


def number_matches(value, unit, hay, start, end):
    """Даёт ли запись hay[start:end] значение value. Множитель и знак % берутся из фрагмента, даже если они за записью."""
    written = hay[start:end]
    unit = unit.strip().lower()
    unit_scale = scale_of(unit)
    down = value < 0 and DOWN_RE.search(written)
    target = -value if down else value
    for m in NUMBER_RE.finditer(hay):
        if m.start() < start or m.end() > end:
            continue
        tail = hay[m.end():]
        span = re.match(r"\s*-\s*" + NUMBER_RE.pattern, tail)  # «2-3 млн»: множитель общий для обоих концов
        if span:
            tail = tail[span.end():]
        mult = scale_of(tail)
        percent = re.match(r"\s*(?:%|п\. ?п|процент|percent)", tail)
        for x in readings(m.group()):
            options = []
            if mult:
                options.append(x * mult / (unit_scale or 1))
            else:
                letter = re.match(r"([kкmb])(?!\w)", tail)
                if letter:
                    options.append(x * LETTERS[letter.group(1)] / (unit_scale or 1))
                options.append(x)
            if unit == "доля":
                scaled = [o / 100 for o in options]
                options = scaled if percent else options + scaled
            if any(close(o, target) for o in options):
                return True
    for word, x in WORDS.items():
        m = re.search(r"(?<!\w)" + word + r"(?!\w)", written)
        if m:
            mult = scale_of(hay[start + m.end():])
            if abs((x * mult / (unit_scale or 1) if mult else x) - target) <= 0.015 * abs(x * (mult or 1) / (unit_scale or 1)):
                return True
    return False


def fact_problem(value, unit, as_written, fragment, raw):
    """Почему число не держится фрагментом источника; None — держится. Общее для записи и check_numbers.py."""
    frag = numtext(fragment)
    if not next(uncut(frag, numtext(raw)), None):
        return "фрагмент обрезает число или тире в нём не как в источнике: «{}»".format(fragment[:80])
    written = as_written or "{:.15g}".format(value)
    found = list(uncut(numtext(written), frag))
    if not found:
        return ("во фрагменте нет числа «{}» целиком (часть другого числа или потерянный знак не считаются) — "
                "укажи --as-written так, как оно записано".format(written))
    if not any(number_matches(value, unit, frag, s, e) for s, e in found):
        return "значение {:.15g} {} не следует из записи «{}» во фрагменте".format(value, unit, written)
    return None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--task", required=True)
    p.add_argument("--kind", required=True, choices=sorted(KINDS))
    p.add_argument("--key", required=True, help="короткий ключ показателя латиницей: одинаковый у одного и того же показателя из разных источников")
    p.add_argument("--what", required=True, help="что именно измерено, словами")
    p.add_argument("--value", required=True, type=float, help="значение числом, без пробелов: 12400, 0.03")
    p.add_argument("--unit", required=True, help="единица: компаний, руб., %%, доля, руб./год")
    p.add_argument("--as-written", default="", help="как число записано в источнике, если не совпадает с --value: «12,4 тыс.»")
    p.add_argument("--scope", default="", help="где: страна, регион, сегмент")
    p.add_argument("--period", default="", help="к какому периоду или дате относятся данные: 2025, 2025-Q3, 2025-12")
    p.add_argument("--base", default="", help="от чего доля или с чем сравнение: «от всех компаний сегмента», «к прошлому году»")
    p.add_argument("--source", default="", help="id источника из sources.csv (для fact)")
    p.add_argument("--fragment", default="", help="дословный фрагмент источника с этим числом (для fact)")
    p.add_argument("--formula", default="", help="для derived: выражение из N-id, например N-001 / N-002 * 100")
    p.add_argument("--note", default="")
    a = p.parse_args()

    if not os.path.isdir(a.task):
        fail("папки задачи нет: " + a.task)
    if not re.match(r"^[a-z0-9_]+$", a.key):
        fail("--key — латиница, цифры и _: smb_count, avg_check")
    path = os.path.join(a.task, "numbers.csv")
    rows = read(path)
    values = {r["id"]: float(r["value"]) for r in rows}

    if a.kind == "fact":
        if not a.source or not a.fragment:
            fail("для fact нужны --source и --fragment")
        if a.formula:
            fail("у fact нет формулы — это derived")
        sources = {r["id"]: r for r in read(os.path.join(a.task, "sources.csv"))}
        src = sources.get(a.source)
        if not src:
            fail("источника {} нет в sources.csv — сначала add_source.py".format(a.source))
        if src.get("read") == "abstract":
            fail("у источника {} прочитана только аннотация — число из неё опорой не будет".format(a.source))
        if src.get("read") == "not-read" or src.get("method") == "summary":
            fail("источник {} не прочитан или есть только пересказ — число из него опорой не будет".format(a.source))
        raw_path = os.path.join(a.task, "sources", "raw", a.source + ".txt")
        raw = open(raw_path, encoding="utf-8").read() if os.path.exists(raw_path) else ""
        if norm(a.fragment) not in norm(raw):
            fail("фрагмента нет в сыром тексте {}: «{}»".format(a.source, a.fragment[:80]))
        problem = fact_problem(a.value, a.unit, a.as_written, a.fragment, raw)
        if problem:
            fail(problem)
        if not a.period:
            sys.stderr.write("add_number: внимание — нет --period: к какой дате относятся данные? (D3)\n")
    elif a.kind == "derived":
        if not a.formula:
            fail("для derived нужна --formula из N-id")
        if a.source or a.fragment:
            fail("у derived нет источника — его опора в формуле")
        try:
            got = evaluate(a.formula, values)
        except (ValueError, ZeroDivisionError) as e:
            fail(str(e))
        if not close(got, a.value):
            fail("по формуле {} получается {:g}, а не {:g}".format(a.formula, got, a.value))
    else:
        if a.source or a.formula:
            fail("у допущения нет источника и формулы")
        if not a.note:
            fail("у допущения нужен --note: почему допущение и что заменило бы его фактом")

    if a.unit.strip() in ("%", "доля") and not a.base:
        sys.stderr.write("add_number: внимание — доля без --base: от чего она посчитана? (D4)\n")

    nums = [int(r["id"][2:]) for r in rows if r["id"].startswith("N-")]
    nid = "N-{:03d}".format(max(nums) + 1 if nums else 1)
    row = {k: "" for k in FIELDS}
    row.update(id=nid, key=a.key, kind=a.kind, what=a.what, value="%g" % a.value, unit=a.unit,
               as_written=a.as_written, scope=a.scope, period=a.period, base=a.base, source=a.source,
               fragment=a.fragment, formula=a.formula, note=a.note)
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    print(nid)


if __name__ == "__main__":
    main()
