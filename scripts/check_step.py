#!/usr/bin/env python3
"""Все проверки после шага одной командой и одной строкой для лога.

  python3 scripts/check_step.py tasks/<папка> <артефакт> --since <время> [ключи check_artifact]

Запускает по очереди:
- check_artifact.py — с теми же аргументами (--since, --allow, --review, --contains; маска для пачки);
- check_quotes.py — по каждому файлу артефакта (маска раскрывается);
- check_fresh.py — старые веб-источники в артефакте стоят с годом в тексте;
- check_depth.py — длинные источники, процитированные только из начала (предупреждение, не ошибка);
- check_private.py — по задаче;
- check_numbers.py — по задаче, если есть numbers.csv;
- check_concrete.py --step — если шаг пишет 02c-validation.md (в том числе одиночный проход light-run): у «сузить»,
  «нет данных», «не держится» есть версия и путь к ответу;
- check_process.py — если шаг пишет 02-hypotheses.md или 02c-validation.md и в ТЗ «О ПРОЦЕССЕ: да»: слоты
  процесса без клиентских рамок, разброс по узлам и осям, строка «Перенос:» и планка вердикта по ступени опоры;
- check_refute.py — если шаг пишет 02c-validation.md или 02d-validation2.md: не меньше двух опровержений, засчитанное — из
  другого источника и сайта, без засчитанного уверенность только «низкая» (при validation=web|full);
- check_field.py — если шаг пишет src-field.md (разведка поля): ширина карты, домены, контраргумент из другого источника;
- trace_summary.py --since — строка «Расход: …» за шаг из трассы (хук scripts/hooks/trace.py).

Печатает строку «Проверки: …» — её и пиши в лог. У check_quotes в строке счётчики: цитат, без id, источников,
независимых корней — по ним видно, на скольких независимых опорах стоит артефакт. Ниже — полный вывод только тех
проверок, где есть ошибки.
Код возврата 1, если хоть одна проверка нашла ошибку: дальше — перезапрос по правилам оркестратора.
Ничего нового не проверяет: только запускает существующие скрипты.
"""
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def run(name, args):
    r = subprocess.run([sys.executable, os.path.join(HERE, name)] + args, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    last = next((l.strip() for l in reversed(out.splitlines()) if l.strip()), "")
    return r.returncode, last, out


def quote_counts(out):
    """Сводит счётчики из отчёта check_quotes по всем разделам артефактов."""
    n = sum(int(x) for x in re.findall(r"цитат проверено: (\d+)", out))
    loose = sum(int(x) for x in re.findall(r"цитат без id источника — (\d+)", out))
    src = sum(int(x) for x in re.findall(r"- источников: (\d+)", out))
    roots = sum(int(x) for x in re.findall(r"независимых корней: (\d+)", out))
    return "цитат %d, без id %d, источников %d, корней %d" % (n, loose, src, roots)


def main():
    if len(sys.argv) < 3:
        sys.stderr.write(__doc__)
        return 2
    task, artifact, rest = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3:]
    files = sorted(os.path.basename(p) for p in glob.glob(os.path.join(task, artifact))) or [artifact]
    checks = [("check_artifact", run("check_artifact.py", [task, artifact] + rest))]
    for f in files:
        checks.append(("check_quotes " + f if len(files) > 1 else "check_quotes", run("check_quotes.py", [task, f])))
    checks.append(("check_fresh", run("check_fresh.py", [task, artifact])))
    depth = run("check_depth.py", [task] + files)
    checks.append(("check_private", run("check_private.py", [task])))
    if os.path.exists(os.path.join(task, "numbers.csv")):
        checks.append(("check_numbers", run("check_numbers.py", [task])))
    c02 = os.path.join(task, "02c-validation.md")
    since_ = float(rest[rest.index("--since") + 1]) if "--since" in rest else 0
    if "02-hypotheses.md" in files or "02c-validation.md" in files:
        checks.append(("check_process", run("check_process.py", [task])))
    if "02c-validation.md" in files or "02d-validation2.md" in files:
        checks.append(("check_refute", run("check_refute.py", [task])))
    finals = [f for f in files if f.startswith("06-")]
    if finals:  # документ для человека без id: его числа и цитаты сверяются по final-trace.md
        checks.append(("check_trace", run("check_trace.py", [task] + finals)))
    if "src-field.md" in files:
        checks.append(("check_field", run("check_field.py", [task])))
    if "02c-validation.md" in files or "06-directions.md" in files or (os.path.exists(c02) and os.path.getmtime(c02) >= since_ > 0):
        checks.append(("check_concrete", run("check_concrete.py", [task, "--step"])))

    parts = []
    for n, (code, last, out) in checks:
        part = "%s — %s" % (n, "ок" if code == 0 else "ОШИБКИ")
        detail = [quote_counts(out)] if n.startswith("check_quotes") else []
        if code != 0:
            detail.append(last)
        parts.append(part + (" (%s)" % "; ".join(detail) if detail else ""))
    # дочитывание — предупреждение: в строку лога идут id, на код возврата не влияет
    unread = re.findall(r"^ДОЧИТАТЬ \[(F-\d+)\]", depth[2], re.M)
    if depth[0] != 0:
        parts.append("check_depth — не отработал")
    elif unread:
        parts.append("check_depth — дочитать: " + ", ".join(unread))
    print("Проверки: " + "; ".join(parts))
    if os.path.exists(os.path.join(task, "trace.jsonl")) and "--since" in rest:
        since = rest[rest.index("--since") + 1]
        print(run("trace_summary.py", [task, "--since", since])[1])
    elif "--since" in rest:
        art_kb = sum(os.path.getsize(f) for f in glob.glob(os.path.join(task, artifact)) if os.path.isfile(f)) // 1024
        task_kb = sum(os.path.getsize(os.path.join(b, n)) for b, _, fs in os.walk(task) for n in fs
                      if n not in ("state.json", ".DS_Store") and "sources" not in b.split(os.sep)
                      and "map" not in b.split(os.sep)) // 1024
        print("Расход: трассы нет (артефакт %d КБ, файлы задачи %d КБ)" % (art_kb, task_kb))
        print("Подсказка (в лог не копировать): хук трассы не сработал — открой Claude Code в корне проекта "
              "(там .claude/settings.json), проверь `python3 scripts/check_env.py`")
    failed = [(n, out) for n, (code, _, out) in checks if code != 0]
    for n, out in failed:
        print("\n== %s\n%s" % (n, out))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
