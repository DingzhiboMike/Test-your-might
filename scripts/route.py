#!/usr/bin/env python3
"""Состояние маршрута в коде: какой шаг идёт, что он изменил, какие обязательные шаги впереди, готова ли сдача.

  python3 scripts/route.py init   tasks/<папка>                        # перед первым шагом: state.json из ТЗ
  python3 scripts/route.py start  tasks/<папка> <роль> <артефакт> [--allow <маска> …]   # перед вызовом
  python3 scripts/route.py done   tasks/<папка> [<номер шага>]          # после вызова: периметр, проверки, расход
  python3 scripts/route.py next   tasks/<папка>                         # доска, ждущие ответа ворота и остаток до потолка
  python3 scripts/route.py ready  tasks/<папка>                         # готовность: артефакты и проверки типа
  python3 scripts/route.py status tasks/<папка>                         # продолжение после обрыва
  python3 scripts/route.py start  tasks/<папка> <роль> <артефакт> --fills "<составляющая>" --expects "<пункт>" [--expects "<пункт>" …]
                                  [--fills "<ещё составляющая>" --expects "<пункт>" …] [--gap "…"]
  python3 scripts/route.py gate   tasks/<папка> <номер шага> дал --fragment "<на пункт 1>" [--fragment "<на пункт 2>" …] [--for "<составляющая>"]
  python3 scripts/route.py gate   tasks/<папка> <номер шага> частично|"не дал" --note "…" [--for "<составляющая>"]
  python3 scripts/route.py retry  tasks/<папка>                         # перезапрос: заново открыть последний шаг с ошибками (та же роль и артефакт)
  python3 scripts/route.py waive  tasks/<папка> <номер шага> <причина>   # принять упавший шаг с оговоркой (причина видна в готовности)
  python3 scripts/route.py recheck tasks/<папка> <номер шага> <что поправлено>   # перепроверить упавший шаг после правки
                                                                        # оркестратора, без нового шага и без исполнителя

state.json пишет только этот скрипт. Шаг — роль, артефакт (имя или маска для пачки), хэши всех файлов задачи до
вызова. `done` сверяет хэши после: изменилось что-то кроме артефакта, масок --allow и служебного (log.md,
реестр источников и чисел, checks/, map/, трасса, модель предмета) — ошибка периметра, по содержимому, а не по
времени файла. Не ошибка: артефакты соседних шагов, шедших одновременно (даже закрытых раньше), и файлы, которые
во время шага правила основная сессия через Write/Edit (след хука в checks/orchestrator-writes.jsonl) — их `done`
печатает отдельной строкой. Затем запускает check_step.py по артефакту и печатает его строки «Проверки» и «Расход» для лога.

Пока шаг идёт, хук записи пускает подагента только в артефакт и маски этого шага; хук остановки подагента
прогоняет check_step и один раз возвращает исполнителю ошибки, чтобы он исправил артефакт сам (не для пачек).

Обязательного списка шагов нет: задачу ведут доска и ворота (scripts/gates.py): --fills и --expects у start, ответ ворот командой gate. Решения, какой источник звать, остаются
за оркестратором: скрипт проверяет только допустимость и полноту. Код возврата 1 — ошибки.
"""
import csv
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from check_effort import tz_field  # noqa: E402
import gates  # noqa: E402

STATE = "state.json"
OS_JUNK = (".DS_Store", "Thumbs.db", "desktop.ini")  # служебные файлы ОС: не артефакты и не нарушение периметра
SERVICE = ("log.md", "state.json", "state.json.tmp", "trace.jsonl", "trace.jsonl.tmp", "trace-main.json",
           "trace-main.json.tmp", "sources.csv", "numbers.csv", "sources/*", "sources/*/*", "checks/*", "map/*",
           "00m-model.md", "00m-model.json", "00i-impact.md", "00d-map.md")

# Обязательного списка шагов нет: следующий шаг выбирается по доске и ответу ворот (scripts/gates.py).
# Проверки готовности включаются по тому, что появилось в папке задачи: (скрипт, аргументы, артефакты; пусто — всегда)
READY_BY_ARTIFACT = [
    ("check_path.py", [], ("01-review.md",)),
    ("check_log_sources.py", [], ("02-hypotheses.md",)),
    ("check_long_list.py", [], ("02-long-list.md",)),
    ("check_forecast.py", [], ("02f-forecast.md",)),
    ("check_ideas.py", [], ("02g-ideas-check.md",)),
    ("check_effort.py", [], ()),
    ("check_trace.py", [], ("06-directions.md", "06-validation.md", "06-research.md", "08-handoff.md")),
    ("check_readable.py", [], ("02e-position.md", "03-backlog.md", "06-validation.md", "06-research.md",
                               "06-directions.md", "07a-analyst.md", "08-handoff.md")),
    ("check_rehearsal.py", [], ("03c-rehearsal.md",)),
    ("audit_sample.py", ["--check"], ("audit-plan.md",)),
]


def ready_checks(task):
    return [(script, args) for script, args, need in READY_BY_ARTIFACT
            if not need or any(os.path.exists(os.path.join(task, f)) for f in need)]


COMMON_CHECKS = [("check_quotes.py", []), ("check_private.py", []), ("check_concrete.py", []),
                 ("check_refute.py", []),  # refute: опровержение из другого источника, если есть 02c/02d
                 ("check_process.py", [])]  # process: форма гипотез при «О ПРОЦЕССЕ: да»; concrete: «нет данных» и тупики сдачи

def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def load(task):
    try:
        with open(os.path.join(task, STATE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save(task, st):
    tmp = os.path.join(task, STATE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(task, STATE))


def snapshot(task):
    out = {}
    for base, _, files in os.walk(task):
        for name in files:
            if name in OS_JUNK:
                continue
            p = os.path.join(base, name)
            rel = os.path.relpath(p, task)
            if rel.startswith(STATE):
                continue
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 16), b""):
                    h.update(chunk)
            out[rel] = h.hexdigest()
    return out


def matches(rel, masks):
    return any(fnmatch.fnmatch(rel, m) for m in masks)


def running(st):
    return [s for s in (st or {}).get("steps", []) if s.get("status") == "running"]


def allowed_writes(task):
    """Маски, куда подагент может писать сейчас; None — маршрута в коде нет (state.json не заведён)."""
    st = load(task)
    if st is None:
        return None
    masks = []
    for s in running(st):
        masks += [s["artifact"]] + s.get("allow", [])
    return masks


def orchestrator_writes(task, since):
    """Файлы задачи, которые основная сессия правила через Write/Edit с момента since (след хука guard_writes.py в
    checks/orchestrator-writes.jsonl). Хука не было — следа нет, и периметр остаётся строгим."""
    out = set()
    try:
        with open(os.path.join(task, "checks", "orchestrator-writes.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("t", 0) >= since and rec.get("path"):
                    out.add(rec["path"])
    except OSError:
        pass
    return out


def tests_in_context(task):
    """Сколько отчётов о тестах (ctx_type=result) зарегистрировано источниками контекста."""
    try:
        with open(os.path.join(task, "sources.csv"), encoding="utf-8", newline="") as f:
            return sum(1 for r in csv.DictReader(f) if r.get("ctx_type") == "result" and r.get("kind") in ("context", "from-tasks"))
    except OSError:
        return 0


def cmd_init(task):
    tz = read(os.path.join(task, "00-tz.md"))
    if not re.search(r"^\W*СОГЛАСОВАНО", tz, re.M):
        print("Шаги не заведены: в 00-tz.md нет строки СОГЛАСОВАНО.")
        return 1
    names = gates.components(tz)
    if not names:
        print("Шаги не заведены: в TO-BE нет составляющих — по ним строится доска. Пересобери ТЗ у диспетчера.")
        return 1
    st = load(task) or {"type": "задача", "created": round(time.time()), "steps": []}
    st["price"] = tz_field(tz, "ЦЕНА")
    save(task, st)
    print("Задача заведена: составляющих на доске %d, шагов записано %d." % (len(names), len(st["steps"])))
    return 0


def cmd_retry(task):
    """Перезапрос исполнителя после ошибок проверок: одной командой открывает заново последний шаг со статусом failed
    (та же роль, тот же артефакт и маски). Закрывай `done` только после возврата исполнителя."""
    st = load(task)
    if st is None:
        print("Нет state.json: сначала python3 scripts/route.py init %s" % task)
        return 1
    if running(st):
        print("Шаг %d ещё идёт: дождись возврата исполнителя и закрой его (route.py done)." % running(st)[0]["n"])
        return 1
    failed = [s for s in st.get("steps", []) if s.get("status") == "failed" and not superseded(st, s)]
    if not failed:
        print("Нет шага с ошибками: перезапрашивать нечего.")
        return 1
    last = failed[-1]
    # то же место и то же ожидание: перезапрос не новый шаг по смыслу
    return cmd_start(task, last["role"], last["artifact"], last.get("allow", []),
                     [(x["fills"], x["expects"]) for x in gates.parts(last)],
                     last.get("gap") or "перезапрос того же шага после ошибок проверок")


def cmd_waive(task, n, reason):
    """Принять упавший шаг с оговоркой: причина обязательна, пишется в state.json и печатается в готовности.
    Для случаев, когда проверка шага ошиблась или ошибку нельзя исправить (state.json руками не правится)."""
    st = load(task)
    if st is None:
        print("Нет state.json: сначала python3 scripts/route.py init %s" % task)
        return 1
    step = next((s for s in st.get("steps", []) if s["n"] == n), None)
    if step is None or step.get("status") != "failed":
        print("Шага %d с ошибками нет." % n)
        return 1
    if len(reason.strip()) < 15:
        print("Нужна причина (не короче 15 знаков): почему ошибку принимаем и что она значит для результата.")
        return 2
    step["waived"] = reason.strip()
    save(task, st)
    print("Шаг %d (%s) принят с оговоркой: %s" % (n, step["role"], step["waived"]))
    return 0


def cmd_recheck(task, n, what):
    """Перепроверка упавшего шага после правки оркестратора (ложное срабатывание проверки, строка лога, усечённая
    цитата): проверки шага запускаются заново по тому же артефакту, без нового номера шага и без вызова исполнителя.
    Прошли — шаг становится done, прежняя строка проверок и что поправлено сохраняются в state.json.
    Ошибку периметра так не снять: исполнитель тронул чужой файл — это retry или waive."""
    st = load(task)
    if st is None:
        print("Нет state.json: сначала python3 scripts/route.py init %s" % task)
        return 1
    step = next((s for s in st.get("steps", []) if s["n"] == n), None)
    if step is None or step.get("status") != "failed" or superseded(st, step):
        print("Шага %d с ошибками нет (или он уже снят перезапросом / waive)." % n)
        return 1
    if step["artifact"] == gates.FINAL:
        print("Проверку выводов не автором оркестратор не правит и не перепроверяет — только route.py retry.")
        return 1
    if step.get("errors"):
        print("У шага %d ошибка периметра (%s): перепроверка её не снимает — route.py retry или waive."
              % (n, "; ".join(step["errors"])))
        return 1
    if len(what.strip()) < 15:
        print("Нужно описание правки (не короче 15 знаков): что поправлено и почему проверка теперь должна пройти.")
        return 2
    r = subprocess.run([sys.executable, os.path.join(HERE, "check_step.py"), task, step["artifact"],
                        "--since", str(step["started"]), "--allow", "*"], capture_output=True, text=True)
    lines = [l for l in r.stdout.splitlines() if l.startswith(("Проверки:", "Расход:"))]
    if r.returncode:
        print("Шаг %d — перепроверка: ОШИБКИ остались" % n)
        for l in lines:
            print(l)
        print("\n".join(l for l in r.stdout.splitlines() if not l.startswith(("Проверки:", "Расход:"))).strip())
        return 1
    step.setdefault("recheck", []).append({"ts": round(time.time()), "fixed": what.strip(),
                                           "checks_before": step.get("checks", "")})
    step.update(status="done", checks=lines[0] if lines else "")
    save(task, st)
    print("Шаг %d — %s: ок после перепроверки (%s)" % (n, step["role"], what.strip()))
    for l in lines:
        print(l)
    return 0


def cmd_start(task, role, artifact, allow, asked=None, gap=None):
    st = load(task)
    if st is None:
        print("Нет state.json: сначала python3 scripts/route.py init %s" % task)
        return 1
    names = gates.components(read(os.path.join(task, "00-tz.md")))
    parts = None
    if names:
        parts, problem = gates.check_start(st, names, asked, gap)
        if problem:
            print("Шаг не начат: " + problem)
            return 1
    n = len(st["steps"]) + 1
    if artifact == gates.FINAL and names:
        # пишется до снимка папки: список — вход проверяющего, а не изменение его шага
        os.makedirs(os.path.join(task, "checks"), exist_ok=True)
        with open(os.path.join(task, gates.GATES_LIST), "w", encoding="utf-8") as f:
            f.write(gates.gates_list(st, names))
        print("Проверяющему отдай и %s — по каждому «дал» нужна его оценка" % gates.GATES_LIST)
    step = {"n": n, "role": role, "artifact": artifact, "allow": allow, "status": "running",
            "started": round(time.time()), "before": snapshot(task)}
    if parts:
        step["parts"] = parts
        if gap:
            step["gap"] = gap.strip()
    st["steps"].append(step)
    save(task, st)
    print("Шаг %d: %s → %s%s; --since %d" % (n, role, artifact, " (+ %s)" % ", ".join(allow) if allow else "",
                                            st["steps"][-1]["started"]))
    return 0


def cmd_done(task, n=None):
    st = load(task)
    run_ = running(st)
    step = next((s for s in run_ if n is None or s["n"] == n), None) if run_ else None
    if step is None:
        print("Нет идущего шага%s: route.py start перед вызовом." % ("" if n is None else " %d" % n))
        return 1
    after = snapshot(task)
    before = step.pop("before", {})
    changed = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
    masks = [step["artifact"]] + step.get("allow", [])
    # соседние шаги, шедшие одновременно с этим (идут сейчас или закрылись уже после его старта): их артефакты —
    # не нарушение, даже если соседа закрыли раньше
    others = [s for s in st["steps"] if s is not step
              and (s.get("status") == "running" or s.get("finished", 0) >= step["started"])]
    foreign = [p for p in changed if not matches(p, masks) and not matches(p, SERVICE)
               and not any(matches(p, [o["artifact"]] + o.get("allow", [])) for o in others)]
    by_orch = sorted(set(foreign) & orchestrator_writes(task, step["started"]))
    foreign = [p for p in foreign if p not in by_orch]
    produced = [p for p in changed if matches(p, masks)]
    errors = []
    if foreign:
        errors.append("изменено вне периметра шага: " + ", ".join(foreign))
    if not produced:
        errors.append("артефакт шага %s не создан и не изменён" % step["artifact"])
    r = subprocess.run([sys.executable, os.path.join(HERE, "check_step.py"), task, step["artifact"],
                        "--since", str(step["started"]), "--allow", "*"],  # периметр уже сверен по хэшам
                       capture_output=True, text=True)
    lines = [l for l in r.stdout.splitlines() if l.startswith(("Проверки:", "Расход:"))]
    unrated = []
    if step["artifact"] == gates.FINAL and produced:
        names = gates.components(read(os.path.join(task, "00-tz.md")))
        unrated = gates.unrated(task, st, names, step["n"])
        errors += unrated
    step.update(status="failed" if errors or r.returncode else "done", finished=round(time.time()),
                changed=changed, checks=lines[0] if lines else "", errors=errors)
    if by_orch:
        step["orchestrator_writes"] = by_orch
    if step["artifact"] == gates.FINAL:
        step["review_hash"] = gates.digest(os.path.join(task, gates.FINAL))
    # отпечаток итогового файла на момент проверки выводов и после исправления по ней
    if step["artifact"] == gates.FINAL or [x["fills"] for x in gates.parts(step)] == ["исправление"]:
        target = gates.final_target(task)
        if target:
            step["target_hash"] = gates.digest(os.path.join(task, target))
    save(task, st)
    print("Шаг %d — %s: %s" % (step["n"], step["role"], "ок" if step["status"] == "done" else "ОШИБКИ"))
    for e in errors:
        print(("Оценка ворот: " if e in unrated else "Периметр: ") + e)
    if by_orch:
        print("Периметр: во время шага файлы правил оркестратор (не нарушение): " + ", ".join(by_orch))
    for l in lines:
        print(l)
    if r.returncode:
        print("\n".join(l for l in r.stdout.splitlines() if not l.startswith(("Проверки:", "Расход:"))).strip())
    return 0 if step["status"] == "done" else 1


def superseded(st, s):
    """Упавший шаг снят, если позже тот же артефакт сдан успешно (перезапрос) или шаг принят с оговоркой (waive)."""
    if s.get("waived"):
        return True
    return any(x["n"] > s["n"] and x.get("status") == "done" and x["artifact"] == s["artifact"]
               for x in st.get("steps", []))


def done_artifacts(st):
    return {s["artifact"] for s in st.get("steps", []) if s.get("status") == "done"}


def cmd_gate(task, n, answer, fragments, note, only=None):
    st = load(task)
    step = next((x for x in (st or {}).get("steps", []) if x["n"] == n), None)
    if step is None or step.get("status") == "running":
        print("Ворота: шага %d нет или он ещё идёт (сначала route.py done)." % n)
        return 1
    if not gates.parts(step):
        print("Ворота: у шага %d нет ожидания — задача без доски или шаг начат без --fills." % n)
        return 1
    k, problem = gates.check_gate(task, step, answer, fragments, note, only)
    if problem:
        print("Ворота: " + problem)
        return 1
    step["parts"] = gates.parts(step)  # шаг прежней записи получает части при первом ответе
    step["parts"][k]["gate"] = {"answer": answer, "fragments": [f.strip() for f in fragments or []],
                                "note": (note or "").strip(), "at": time.time()}
    save(task, st)
    print("Ворота шага %d, «%s»: %s." % (n, step["parts"][k]["fills"], answer))
    for line in gates.summary(task, st, read(os.path.join(task, "00-tz.md"))):
        print(line)
    return 0


def cmd_next(task):
    st = load(task)
    if st is None:
        print("Нет state.json: сначала route.py init.")
        return 1
    for s in running(st):
        print("Идёт: шаг %d — %s → %s" % (s["n"], s["role"], s["artifact"]))
    for line in gates.summary(task, st, read(os.path.join(task, "00-tz.md"))):
        print(line)
    r = subprocess.run([sys.executable, os.path.join(HERE, "cost_estimate.py"), task, "--left"],
                       capture_output=True, text=True)
    if r.stdout.strip():
        print(r.stdout.strip())
    return 0


def cmd_ready(task):
    st = load(task) or {"steps": []}
    tz = read(os.path.join(task, "00-tz.md"))
    errors = gates.ready_errors(task, st, tz)
    for s in running(st):
        errors.append("шаг %d (%s) не закрыт: route.py done" % (s["n"], s["role"]))
    for s in st.get("steps", []):
        for rc in s.get("recheck", []):
            print("Перепроверен после правки оркестратора: шаг %d (%s) — %s" % (s["n"], s["role"], rc["fixed"]))
        if s.get("status") == "failed":
            if s.get("waived"):
                print("Принято с оговоркой: шаг %d (%s) — %s" % (s["n"], s["role"], s["waived"]))
            elif not superseded(st, s):
                errors.append("шаг %d (%s) закрыт с ошибками: %s" % (s["n"], s["role"], "; ".join(s.get("errors") or [])
                                                                      or s.get("checks", "")))
    checks = ready_checks(task) + list(COMMON_CHECKS)
    if re.search(r"^\**(?:TO-BE|ЦЕНА)\**:", tz, re.M):
        checks.append(("check_path.py", ["--tz"]))
    if os.path.exists(os.path.join(task, "src-field.md")):
        checks.append(("check_field.py", []))
    if os.path.exists(os.path.join(task, "00k-knowledge.md")):
        checks.append(("check_knowledge.py", []))
        checks.append(("check_carry.py", []))
    if os.path.exists(os.path.join(task, "numbers.csv")):
        checks.append(("check_numbers.py", []))
    for script, args in checks:
        r = subprocess.run([sys.executable, os.path.join(HERE, script), task] + args, capture_output=True, text=True)
        if r.returncode:
            last = next((l for l in reversed(r.stdout.splitlines()) if l.strip()), "")
            errors.append("%s — ошибки: %s" % (script, last[:200]))
    for e in errors:
        print("Готовность: " + e)
    if not errors:
        print("Готовность: правила на выходе и проверки без ошибок.")
    print("Содержательные пункты чек-листа (например, «у каждой гипотезы есть опровергающее наблюдение») сверяет "
          "оркестратор по реестру.")
    return 1 if errors else 0


def cmd_status(task):
    st = load(task)
    if st is None:
        print("Нет state.json.")
        return 1
    print("Маршрут: %s; %s" % (st.get("type"), st.get("price") or "строки ЦЕНА нет"))
    for s in st.get("steps", []):
        print("Шаг %d — %s → %s: %s%s" % (s["n"], s["role"], s["artifact"], s["status"],
                                         ("; " + s["checks"]) if s.get("checks") else ""))
    return cmd_next(task)


def opt(args, name):
    return next((args[i + 1] for i, x in enumerate(args) if x == name and i + 1 < len(args)), None)


def opts(args, name):
    return [args[i + 1] for i, x in enumerate(args) if x == name and i + 1 < len(args)]


def asked_parts(args):
    """[(--fills, [его --expects …])] в порядке командной строки: пункты относятся к ближайшему --fills перед ними."""
    out, loose = [], []
    for i, x in enumerate(args[:-1]):
        if x == "--fills":
            out.append((args[i + 1], []))
        elif x == "--expects":
            (out[-1][1] if out else loose).append(args[i + 1])
    if out and loose:
        out[0][1][:0] = loose
    return out


def main():
    a = sys.argv[1:]
    if len(a) < 2:
        sys.stderr.write(__doc__)
        return 2
    cmd, task = a[0], a[1].rstrip("/")
    if cmd == "init":
        return cmd_init(task)
    if cmd == "start":
        if len(a) < 4:
            sys.stderr.write(__doc__)
            return 2
        allow = [a[i + 1] for i, x in enumerate(a) if x == "--allow" and i + 1 < len(a)]
        return cmd_start(task, a[2], a[3], allow, asked_parts(a), opt(a, "--gap"))
    if cmd == "gate":
        if len(a) < 4 or not a[2].isdigit():
            sys.stderr.write(__doc__)
            return 2
        return cmd_gate(task, int(a[2]), a[3], opts(a, "--fragment"), opt(a, "--note"), opt(a, "--for"))
    if cmd == "done":
        return cmd_done(task, int(a[2]) if len(a) > 2 else None)
    if cmd == "next":
        return cmd_next(task)
    if cmd == "ready":
        return cmd_ready(task)
    if cmd == "status":
        return cmd_status(task)
    if cmd == "retry":
        return cmd_retry(task)
    if cmd == "waive":
        if len(a) < 4 or not a[2].isdigit():
            sys.stderr.write(__doc__)
            return 2
        return cmd_waive(task, int(a[2]), " ".join(a[3:]))
    if cmd == "recheck":
        if len(a) < 4 or not a[2].isdigit():
            sys.stderr.write(__doc__)
            return 2
        return cmd_recheck(task, int(a[2]), " ".join(a[3:]))
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
