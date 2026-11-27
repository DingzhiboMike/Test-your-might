#!/usr/bin/env python3
"""Цена задачи — это потолок вызовов, а не расчёт по шагам: шаги заранее не известны.

  python3 scripts/cost_estimate.py tasks/<папка>            # строка ЦЕНА для ТЗ (диспетчер)
  python3 scripts/cost_estimate.py tasks/<папка> --left     # сколько потрачено и сколько осталось до потолка

Потолок по умолчанию берётся по тиру из ТЗ. Человек назвал своё число — впиши его в строку ЦЕНА («потолок N»):
скрипт его сохранит. Часть потолка держится в запасе: ранние проверки опорных выводов, проверка выводов перед сдачей
и сборка документа. Минут и токенов человеку не обещают; расход пишет трасса (tasks/<папка>/trace.jsonl).
"""
import csv
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trace_lib as tl  # noqa: E402

CEILING = 12               # потолок по умолчанию; своё число человек пишет в строке ЦЕНА
RESERVE = 4                # из них в запасе: две ранние проверки, проверка выводов перед сдачей, сборка документа
RESERVE_ROLES = {"meaning-review", "research-report", "brief-writer"}


def plural(n, one, few, many):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def calls_word(n):
    return "%d %s" % (n, plural(n, "вызов", "вызова", "вызовов"))


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def tz_field(tz, name):
    """Значение поля ТЗ вместе со строками продолжения (с отступом)."""
    m = re.search(r"^\**%s\**:?\**[ \t]*(.*(?:\n[ \t]+\S.*)*)" % re.escape(name), tz, re.M)
    return m.group(1).strip() if m else ""


def context_docs(task):
    """Документы контекста в реестре: всего и интервью."""
    docs = interviews = 0
    try:
        with open(os.path.join(task, "sources.csv"), encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("kind") in ("context", "interview", "from-tasks"):
                    docs += 1
                    interviews += r.get("kind") == "interview"
    except OSError:
        pass
    return docs, interviews


def ceiling_of(line):
    m = re.search(r"потолок\s+(\d+)", line)
    return int(m.group(1)) if m else None


def estimate(task):
    tz = read(os.path.join(task, "00-tz.md"))
    ceiling = ceiling_of(tz_field(tz, "ЦЕНА")) or CEILING
    docs, interviews = context_docs(task)
    return {"type": "задача", "docs": docs, "interviews": interviews,
            "calls": ceiling, "ceiling": ceiling, "reserve": min(RESERVE, ceiling)}


def price_line(e):
    return ("ЦЕНА:       потолок %d вызовов исполнителей, из них %d в запасе на проверки выводов и сборку; "
            "время и токены не обещаем" % (e["ceiling"], e["reserve"]))


def spent(task):
    """(вызовов, токенов, из них вызовов из запаса)."""
    rows = tl.load_trace(task)
    res = sum(1 for r in rows if r.get("role", "") in RESERVE_ROLES)
    return len(rows), sum(tl.total(r) for r in rows), res


def limits(tz):
    """(потолок, запас) из строки ЦЕНА; ТЗ прежней формы пишет «резерв N»."""
    line = tz_field(tz, "ЦЕНА")
    ceiling = ceiling_of(line)
    m = re.search(r"из них\s+(\d+)\s+в запасе", line) or re.search(r"резерв\s+(\d+)", line)
    return ceiling, int(m.group(1)) if m else None


def left(task):
    tz = read(os.path.join(task, "00-tz.md"))
    ceiling, reserve = limits(tz)
    n, tokens, res_done = spent(task)
    if not ceiling or reserve is None:
        print("Потрачено: %s, %s токенов; в ТЗ нет строки ЦЕНА с потолком и запасом — остаток не посчитать"
              % (calls_word(n), tl.k(tokens)))
        return 1
    ahead = max(0, reserve - res_done)
    free = ceiling - n - ahead
    msg = "Потрачено: %s, %s токенов; потолок %d; в запасе впереди %d" % (calls_word(n), tl.k(tokens), ceiling, ahead)
    if free <= 0:
        print(msg + " — свободных вызовов нет: дальше только проверки выводов и сборка")
    else:
        print(msg + " — свободных вызовов до потолка %d" % free)
    return 0


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.stderr.write(__doc__)
        return 2
    task = args[0].rstrip("/")
    if "--left" in sys.argv:
        return left(task)
    if not os.path.exists(os.path.join(task, "00-tz.md")):
        print("Нет 00-tz.md — цену не посчитать.")
        return 1
    print(price_line(estimate(task)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
