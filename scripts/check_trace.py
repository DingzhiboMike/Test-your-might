#!/usr/bin/env python3
"""Опоры итогового документа: он написан для человека, без id источников, поэтому check_quotes проходит по нему вхолостую.
Здесь у каждого числа и каждой длинной цитаты такого документа должна быть опора.

  python3 scripts/check_trace.py tasks/<папка> [<итоговый документ> …]      # без имён — все, что есть в папке
                                              [--delivered <файл>]             # документ на руки с любым именем

Документ на руки — тот, что идёт на финальную проверку (route.py review): он проверяется под любым именем. До первой
проверки его называет --delivered, после — строка «Артефакт:» в review-final.md.

Опора — либо цитата с id на той же строке документа («…» [F-007], и число есть в цитате), либо строка в final-trace.md:

  - «фраза из документа дословно» ← «фрагмент источника дословно» [F-007]
  - «фраза из документа дословно» ← расчёт N-3
  - «фраза из документа дословно» ← наш выбор: почему такое значение
  - «фраза из документа дословно» ← оценка: на чём стоит

Что сверяется: фраза есть в документе; фрагмент источника есть в сыром тексте и содержит то же число (процент — со
знаком %); расчёт есть в numbers.csv с тем же значением; «наш выбор» и «оценка» принимаются, только когда читатель
видит это в самой строке документа (слова «оценка», «наш», «порог», «план», «предлагаем», «выбор»). В 06-* и в
документе на руки должна быть хотя бы одна опора на источник, если источники в реестре есть.

Чисел считается: все проценты, дроби и числа из двух и более цифр. Не считаются: годы, номера пунктов и id, одиночные
цифры без знака процента, цифры в именах файлов. Не сверяется: утверждения без чисел и цитат, и держит ли фрагмент смысл фразы — это работа
проверки не автором (ей отдают final-trace.md). Код возврата 1 — есть ошибки. Отчёт: checks/trace.md.
"""
import csv
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_quotes import QUOTE_RE, found_in_order, load_registry, norm, parts  # noqa: E402
import gates  # noqa: E402

TRACE = "final-trace.md"
DOCS = ("06-directions.md", "06-validation.md", "06-research.md", "08-handoff.md")
ROW = re.compile(r"^\s*[-*•]\s*«(.+)»\s*(?:←|<-)\s*(.+?)\s*$", re.M)
SOURCE = re.compile(r"^«(.+)»\s*\[(F-\d{3,})\]")
CALC = re.compile(r"^расч[её]т\w*\s*:?\s*(N-\d+)", re.I)
OWN = re.compile(r"^(?:наш\w*\s+выбор|оценка)\s*[:—-]\s*(.*)$", re.I)
VISIBLE = re.compile(r"оценк|\bнаш|порог|\bплан|предлагаем|выбор", re.I)
NUMBER = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)(\s*(?:%|п\.\s?п\.|процент\w*))?")
NOISE = re.compile(r"`[^`]*`|https?://\S+|\[F-\d+\]|[\w.-]*[\w-]\.(?:md|csv|json|py|txt|pdf|docx|xlsx|pptx|html)\b|\b(?:F|С|П|У|Г|D|N|Н|GAP|НП|M|М)[- ]?\d+(?:\.\d+)?", re.I)
LONG_QUOTE_WORDS = 6
MIN_REASON = 8


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def squeeze(s):
    """«36 000» — одно число."""
    return re.sub(r"(?<=\d)[   ](?=\d{3}(?!\d))", "", s)


def numbers(s, strict=True):
    """[(значение, это процент)]. strict — только то, что требует опоры."""
    out = []
    for m in NUMBER.finditer(squeeze(NOISE.sub(" ", s))):
        raw, unit = m.group(1).replace(",", "."), (m.group(2) or "").strip().lower()
        percent = unit.startswith(("%", "процент"))
        if strict and not unit and "." not in raw:
            if len(raw) < 2 or re.fullmatch(r"(?:19|20)\d\d", raw):
                continue
        out.append((raw, percent))
    return out


def has_number(text, value, percent):
    return any(v == value and (p or not percent) for v, p in numbers(text, strict=False))


def body_lines(text):
    """Строки документа, где числа требуют опоры: без заголовков, номеров пунктов и служебного хвоста."""
    for i, line in enumerate(text.split("\n"), 1):
        if re.match(r"#+\s*(?:Служебн|Отметки об исправлениях)", line, re.I):
            return
        if line.startswith("#") or re.fullmatch(r"[\s|:-]*", line):
            continue
        yield i, re.sub(r"^\s*(?:\d+[.)]|[-*•])\s+", "", line)


def source_problem(task, reg, quote, sid, cache):
    r = reg.get(sid)
    if not r:
        return "%s нет в реестре" % sid
    if r.get("read") == "abstract":
        return "%s: прочитана только аннотация, опорой она не служит" % sid
    if r.get("read") == "not-read" or r.get("method") == "summary":
        return "%s: сырого текста нет, опорой быть не может" % sid
    if sid not in cache:
        cache[sid] = norm(read(os.path.join(task, "sources", "raw", sid + ".txt")))
    missing = found_in_order(parts(quote), cache[sid])
    return "фрагмента нет в тексте %s: «%s»" % (sid, missing[:60]) if missing else ""


def calc_values(task):
    try:
        with open(os.path.join(task, "numbers.csv"), encoding="utf-8", newline="") as f:
            return {r.get("id", ""): r.get("value", "") for r in csv.DictReader(f)}
    except OSError:
        return {}


def trace_rows(task, reg, errors, cache):
    """[(фраза, вид, довесок)]; негодная строка — ошибка и в опоры не идёт."""
    rows = []
    for phrase, support in ROW.findall(read(os.path.join(task, TRACE))):
        short = phrase[:50]
        src, calc, own = SOURCE.match(support), CALC.match(support), OWN.match(support)
        if src:
            problem = source_problem(task, reg, src.group(1), src.group(2), cache)
            if problem:
                errors.append("%s, «%s»: %s" % (TRACE, short, problem))
            else:
                rows.append((phrase, "источник", src.group(1)))
        elif calc:
            value = calc_values(task).get(calc.group(1))
            if value is None:
                errors.append("%s, «%s»: расчёта %s нет в numbers.csv" % (TRACE, short, calc.group(1)))
            else:
                rows.append((phrase, "расчёт", value))
        elif own and len(own.group(1).strip()) >= MIN_REASON:
            rows.append((phrase, "своё", own.group(1)))
        else:
            errors.append("%s, «%s»: опора после стрелки не распознана или без причины. Видов четыре: фрагмент источника "
                          "с его id, расчёт из реестра чисел, свой выбор, оценка; формат — в начале scripts/check_trace.py"
                          % (TRACE, short))
    return rows


def calc_matches(stored, value, percent):
    try:
        got, want = float(str(stored).replace(",", ".")), float(value)
    except ValueError:
        return False
    digits = len(value.split(".")[1]) if "." in value else 0
    return any(round(x, digits) == want for x in ([got, got * 100] if percent else [got]))


def covers(kind, extra, value, percent, line):
    if kind == "источник":
        return has_number(extra, value, percent)
    if kind == "расчёт":
        return calc_matches(extra, value, percent)
    return bool(VISIBLE.search(line))


def check_doc(task, name, rows, reg, cache, errors, counts, delivered=""):
    asked = norm(read(os.path.join(task, "00-tz.md")))  # слова человека из задания — не цитата источника
    text = read(os.path.join(task, name))
    sourced = 0
    for i, line in body_lines(text):
        flat = norm(squeeze(line))
        here = [r for r in rows if norm(squeeze(r[0])) in flat]
        inline = [(q, sid) for q, sid in QUOTE_RE.findall(line) if not source_problem(task, reg, q, sid, cache)]
        sourced += len(inline) + sum(1 for r in here if r[1] == "источник")
        for value, percent in numbers(line):
            shown = value.replace(".", ",") + ("%" if percent else "")
            if any(has_number(q, value, percent) for q, _ in inline):
                counts["источник"] += 1
                continue
            found = [r for r in here if has_number(r[0], value, percent) and covers(r[1], r[2], value, percent, line)]
            if found:
                best = min(found, key=lambda r: ("источник", "расчёт", "своё").index(r[1]))
                counts[best[1]] += 1
                continue
            counts["без опоры"] += 1
            mine = any(r[1] == "своё" and has_number(r[0], value, percent) for r in here)
            errors.append("%s, строка %d: у числа %s нет опоры%s" % (
                name, i, shown, " — «наш выбор» и «оценка» должны быть названы в самой строке документа" if mine else ""))
        for q in re.findall(r"«([^«»]+)»", line):
            if len(q.split()) >= LONG_QUOTE_WORDS and norm(q) not in asked and not any(norm(q) in norm(s) for s, _ in inline) and not any(
                    r[1] == "источник" and norm(q) in norm(r[2]) for r in here):
                errors.append("%s, строка %d: цитата «%s…» без опоры на фрагмент источника" % (name, i, q[:50]))
    if (name.startswith("06-") or (name == delivered and name != "08-handoff.md")) and reg and not sourced:
        errors.append("%s: ни одной опоры на источник — проверка прошла бы вхолостую" % name)


def main():
    argv, delivered = gates.take_delivered(sys.argv[1:])
    args = [a for a in argv if not a.startswith("--")]
    if not args or not os.path.isdir(args[0]):
        sys.stderr.write(__doc__)
        return 2
    task = args[0].rstrip("/")
    delivered = delivered or gates.final_target(task)
    docs = DOCS + ((delivered,) if delivered and delivered not in DOCS else ())
    names = [n for n in (args[1:] or docs) if n in docs and os.path.exists(os.path.join(task, n))]
    if not names:
        print("Опоры итогового документа: проверять нечего.")
        return 0
    reg, cache, errors = load_registry(task), {}, []
    counts = {"источник": 0, "расчёт": 0, "своё": 0, "без опоры": 0}
    rows = trace_rows(task, reg, errors, cache)
    everything = norm(squeeze(" ".join(read(os.path.join(task, n)) for n in docs)))
    for phrase, _, _ in rows:
        if norm(squeeze(phrase)) not in everything:
            errors.append("%s: фразы «%s» нет ни в одном итоговом документе" % (TRACE, phrase[:50]))
    for name in names:
        check_doc(task, name, rows, reg, cache, errors, counts, delivered)
    total = sum(counts.values())
    summary = ("чисел %d: с источником %d, расчётом %d, помечено своим выбором или оценкой %d, без опоры %d"
               % (total, counts["источник"], counts["расчёт"], counts["своё"], counts["без опоры"]))
    os.makedirs(os.path.join(task, "checks"), exist_ok=True)
    with open(os.path.join(task, "checks", "trace.md"), "w", encoding="utf-8") as f:
        f.write("# Опоры итогового документа\n\n%s: %s\n\n## Ошибки\n%s\n" % (
            ", ".join(names), summary, "\n".join("- " + e for e in errors) or "- нет"))
    for e in errors:
        print("опоры: " + e)
    print("Опоры итогового документа (%s): %s; ошибок %d." % (", ".join(names), summary, len(errors)))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
