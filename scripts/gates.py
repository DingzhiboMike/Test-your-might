#!/usr/bin/env python3
"""Доска и ворота: следующий шаг выбирается по тому, что дал прошлый. Обязательного списка шагов нет.

Доска — составляющие TO-BE из ТЗ (строки «— <составляющая>: что значит»). Без таких строк задача не заводится
(route.py init). Скрипт проверяет форму, а не смысл:
- до шага названо, что он заполняет, и ожидание по пунктам; после запуска оно не меняется (оно в state.json);
- один шаг может заполнять несколько составляющих (сборка документа): у каждой свои пункты и свой ответ ворот;
- пока по прошлому шагу нет ответа ворот по каждой составляющей, следующий не начать;
- «дал» принимается только с фрагментом на каждый пункт ожидания; фрагменты дословно есть в результате шага,
  разные, и в пределах шага один фрагмент не доказывает два пункта;
- после «частично» и «не дал» следующий шаг добирает то же место или называет дыру, с которой идёт дальше (--gap);
  третьей попытки на то же место без «дал» нет — место помечается на доске «нечем»;
- опорные выводы из разбора и идеи, принесённые человеком, смотрит не автор;
- проверяющий перед сдачей оценивает каждое «дал»: «слабо» место на доске не закрывает;
- перед сдачей доска закрыта, выводы после последней правки смотрел не автор, решения человека выполнены.
Выполнено ли ожидание по существу, решает оркестратор.
"""
import hashlib
import os
import re

BOARD = "00-board.md"
FINAL = "review-final.md"
# Что заполняет шаг, если не составляющую: разбор и сбор сырья; проверка не автором; исправление по ней; сборка документа
SERVICE_FILLS = ("подготовка", "проверка", "исправление", "сборка")
ANSWERS = ("дал", "частично", "не дал")
MIN_EXPECT = 30
MIN_FRAGMENT = 20
GATES_LIST = os.path.join("checks", "gates.md")  # ответы «дал» для проверяющего перед сдачей
# строка проверяющего по каждому «дал»: «Ворота 3: отвечает» или «Ворота 3: слабо — почему»
RATING = re.compile(r"^\W*Ворота\s+(\d+(?:\.\d+)?)\s*:\s*(отвечает|слабо)\b[ \t—–:.-]*(.*)$", re.I | re.M)
ANCHOR = re.compile(r"^\W*ОПОРНЫЙ\s+(\d+)\s*:\s*\S", re.M)
MIN_REASON = 10
TRIES = 3  # третьей попытки на то же место после двух ответов без «дал» подряд нет


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def norm(s):
    s = re.sub(r"[*_`#>|]", " ", s.lower().replace("ё", "е"))
    return re.sub(r"\s+", " ", s).strip()


def components(tz):
    """Составляющие TO-BE: названия строк «— <название>: …» внутри поля TO-BE."""
    m = re.search(r"^\**TO-BE\**:?\**[ \t]*(.*(?:\n[ \t]+\S.*)*)", tz, re.M)
    if not m:
        return []
    return [x.strip().strip("*").strip() for x in re.findall(r"^[ \t]+[—–-][ \t]+([^:\n]+?)[ \t]*:", m.group(1), re.M)]


def match(fills, names):
    """Название составляющей или служебное слово по тому, что передано в --fills; нет такого — None."""
    f = norm(fills)
    for n in tuple(names) + SERVICE_FILLS:  # составляющая человека важнее служебного слова
        if norm(n) == f:
            return n
    return None


def parts(step):
    """Что заполняет шаг: [{"fills", "expects": [пункты], "gate"}]. Шаги, записанные до появления частей, — одна часть."""
    if "parts" in step:
        return step["parts"]
    if not step.get("fills"):
        return []
    old = {"fills": step["fills"], "expects": [step.get("expects", "")], "gate": step.get("gate")}
    if old["gate"] and "fragments" not in old["gate"]:
        old["gate"] = dict(old["gate"], fragments=[old["gate"].get("fragment", "")])
    return [old]


def part_id(step, k):
    """Номер ответа ворот: «3», а когда частей несколько — «3.1», «3.2»."""
    return str(step["n"]) if len(parts(step)) == 1 else "%d.%d" % (step["n"], k + 1)


def closed(st):
    return [s for s in st.get("steps", []) if s.get("status") != "running" and parts(s)]


def answered(st, names=None):
    """(шаг, номер части, часть) с ответом ворот, по порядку шагов; names — только эти составляющие."""
    return [(s, k, p) for s in closed(st) for k, p in enumerate(parts(s))
            if p.get("gate") and (names is None or p["fills"] in names)]


def ungated(st):
    return [s for s in closed(st) if s.get("status") == "done" and any(not p.get("gate") for p in parts(s))]


def misses(st, name):
    """Сколько последних ответов ворот по этой составляющей подряд — не «дал»."""
    n = 0
    for _, _, p in reversed(answered(st, [name])):
        if p["gate"]["answer"] == "дал":
            break
        n += 1
    return n


def last_missed(st, names):
    """(шаг, составляющие без «дал») по последнему шагу, который заполнял составляющие TO-BE."""
    got = answered(st, names)
    if not got:
        return None, []
    step = max(got, key=lambda x: x[0]["n"])[0]
    return step, [p["fills"] for s, _, p in got if s is step and p["gate"]["answer"] != "дал"]


def check_start(st, names, asked, gap):
    """asked — [(что заполняет, [пункты ожидания])]. Возвращает (части шага, ошибка)."""
    if not asked:
        return None, "--fills: что заполняет шаг — составляющая TO-BE (%s) или %s; после неё --expects" % (
            "; ".join(names), ", ".join(SERVICE_FILLS))
    out = []
    for fills, points in asked:
        name = match(fills or "", names)
        if not name:
            return None, "--fills «%s»: что заполняет шаг — составляющая TO-BE (%s) или %s" % (
                fills, "; ".join(names), ", ".join(SERVICE_FILLS))
        points = [x.strip() for x in points if x and x.strip()]
        if not points or any(len(x) < MIN_EXPECT for x in points):
            return None, ("--expects по «%s»: что должно появиться, чтобы идти дальше, — так, чтобы на это можно было "
                          "ответить «нет»; каждый пункт не короче %d знаков: что именно, по скольким объектам, чем видно"
                          % (name, MIN_EXPECT))
        if any(";" in x for x in points):
            return None, ("--expects по «%s»: в пункте несколько ожиданий через «;» — раздели на отдельные --expects: "
                          "каждому нужен свой фрагмент" % name)
        if any(p["fills"] == name for p in out):
            return None, "--fills «%s» названо дважды: пункты одной составляющей идут подряд после одного --fills" % name
        out.append({"fills": name, "expects": points, "gate": None})
    if len(out) > 1 and any(p["fills"] not in names for p in out):
        return None, "несколько --fills — только составляющие TO-BE; служебный шаг заполняет что-то одно"
    waiting = ungated(st)
    if waiting:
        left = [p["fills"] for p in parts(waiting[0]) if not p.get("gate")]
        return None, ("у шага %d нет ответа ворот по «%s»: python3 scripts/route.py gate <папка> %d "
                      "дал|частично|\"не дал\"" % (waiting[0]["n"], "», «".join(left), waiting[0]["n"]))
    for p in out:
        if p["fills"] in names and misses(st, p["fills"]) >= TRIES - 1:
            return None, "по «%s» уже %d ответа без «дал» подряд — пометь на доске «нечем» с версией и следующим шагом" % (
                p["fills"], misses(st, p["fills"]))
    prev, missed = last_missed(st, names)  # служебный шаг между ними промах по составляющей не снимает
    now = [p["fills"] for p in out]
    exempt = all(x not in names and x in ("проверка", "исправление") for x in now)
    dropped = [x for x in missed if x not in now]
    if dropped and not exempt and len((gap or "").strip()) < MIN_FRAGMENT:
        return None, ("ворота шага %d не ответили «дал» по «%s»: добери это место или назови дыру, с которой идёшь дальше "
                      "(--gap \"что не получено и почему идём дальше\")" % (prev["n"], "», «".join(dropped)))
    return out, ""


def step_text(task, step):
    files = [step["artifact"]] + [p for p in step.get("changed", []) if p.endswith(".md")]
    return "\n".join(read(os.path.join(task, f)) for f in dict.fromkeys(files) if f != "log.md")


def check_gate(task, step, answer, fragments, note, only=None):
    """Возвращает (номер части, ошибка). only — составляющая из --for; нужна, когда частей без ответа несколько."""
    if answer not in ANSWERS:
        return None, "ответ ворот: %s" % ", ".join(ANSWERS)
    todo = [k for k, p in enumerate(parts(step)) if not p.get("gate")]
    if only:
        todo = [k for k in todo if norm(parts(step)[k]["fills"]) == norm(only)]
        if not todo:
            return None, "по «%s» у шага %d ответа не ждут: такой части нет или ответ уже есть" % (only, step["n"])
    if not todo:
        return None, "у шага %d ответы уже есть — они не переписываются" % step["n"]
    if len(todo) > 1:
        return None, "шаг заполняет несколько составляющих — ответь по каждой отдельно: --for \"%s\"" % (
            "\" | \"".join(parts(step)[k]["fills"] for k in todo))
    k = todo[0]
    part = parts(step)[k]
    if answer != "дал":
        if len((note or "").strip()) < MIN_FRAGMENT:
            return k, "при «%s» напиши, чего не хватило (--note)" % answer
        return k, ""
    points = part["expects"]
    frags = [norm(f.strip("«» ")) for f in fragments or []]
    if len(frags) != len(points):
        return k, ("«дал» по «%s»: пунктов ожидания %d, фрагментов %d — на каждый пункт свой --fragment в том же "
                   "порядке. Нет фрагмента на пункт — это «частично»:\n%s" % (
                       part["fills"], len(points), len(frags),
                       "\n".join("  %d. %s" % (i + 1, x) for i, x in enumerate(points))))
    if any(len(f) < MIN_FRAGMENT for f in frags):
        return k, "«дал» принимается только с фрагментами из результата (каждый не короче %d знаков)" % MIN_FRAGMENT
    text = norm(step_text(task, step))
    if any(f not in text for f in frags):
        bad = next(i for i, f in enumerate(frags) if f not in text)
        return k, "фрагмента для пункта %d в результате шага нет — приведи дословно из %s" % (bad + 1, step["artifact"])
    used = [norm(f.strip("«» ")) for j, p in enumerate(parts(step)) if j != k and p.get("gate")
            for f in p["gate"].get("fragments", [])]
    for i, f in enumerate(frags):
        if any(f in other or other in f for other in frags[:i] + used):
            return k, ("фрагмент для пункта %d уже доказывает другой пункт этого шага — один фрагмент не закрывает "
                       "два" % (i + 1))
    return k, ""


def digest(path):
    return hashlib.sha256(read(path).encode("utf-8")).hexdigest()


def final_target(task):
    m = re.search(r"^Артефакт:\s*(\S+)", read(os.path.join(task, FINAL)), re.M)
    return m.group(1) if m else ""


def passed(st, names, before=None):
    """(шаг, номер части, часть), где оркестратор ответил «дал» (при before — только раньше этого шага)."""
    return [x for x in answered(st, names)
            if x[2]["gate"]["answer"] == "дал" and (before is None or x[0]["n"] < before)]


def gates_list(st, names):
    """Список для проверяющего: что ждали по пунктам и какой фрагмент привели на каждый."""
    out = ["# Ответы «дал» на проверку не автором", "",
           "По каждому номеру — строка в review-final.md: «Ворота N: отвечает» или «Ворота N: слабо — почему».",
           "Вопрос один: показывает ли каждый фрагмент, что случилось именно то, что ждали в его пункте. "
           "Слаб хотя бы один пункт — «слабо».", ""]
    for s, k, p in passed(st, names):
        out += ["## Ворота %s — %s (%s)" % (part_id(s, k), p["fills"], s["artifact"])]
        for i, (point, frag) in enumerate(zip(p["expects"], p["gate"]["fragments"])):
            out += ["%d. Ждали: %s" % (i + 1, point), "   Фрагмент: «%s»" % frag.strip("«» ")]
        out.append("")
    return "\n".join(out) + "\n"


def ratings(task):
    return {n: (word.lower(), why.strip()) for n, word, why in RATING.findall(read(os.path.join(task, FINAL)))}


def unrated(task, st, names, final_n):
    """Ошибки формы: по какому «дал» проверяющий не ответил."""
    got, errors = ratings(task), []
    for s, k, _ in passed(st, names, before=final_n):
        n = part_id(s, k)
        if n not in got:
            errors.append("%s: нет строки «Ворота %s: отвечает» или «Ворота %s: слабо — почему»" % (FINAL, n, n))
        elif got[n][0] == "слабо" and len(got[n][1]) < MIN_REASON:
            errors.append("%s: «Ворота %s: слабо» без объяснения" % (FINAL, n))
    return errors


def anchor_errors(task, st):
    """Опорные выводы, названные в разборе, проверены не автором. Когда именно — скрипт не судит."""
    if not any(s["artifact"] == "01-review.md" and s.get("status") == "done" for s in closed(st)):
        return []
    text = read(os.path.join(task, "01-review.md"))
    head = re.search(r"^\W*ОПОРНЫЕ ВЫВОДЫ\b(.*)$", text, re.M)
    if not head:
        return ["01-review.md: нет раздела «ОПОРНЫЕ ВЫВОДЫ»"]
    numbers = sorted({int(n) for n in ANCHOR.findall(text)})
    if not numbers:
        rest = head.group(1) + "\n" + text[head.end():].lstrip("\n").split("\n")[0]
        return [] if re.search(r"\bнет\b", rest, re.I) else [
            "01-review.md, «ОПОРНЫЕ ВЫВОДЫ»: ни строк «ОПОРНЫЙ N: …», ни «нет» с причиной"]
    checked = {s["artifact"] for s in closed(st) if s["role"] == "meaning-review" and s.get("status") == "done"}
    return ["опорный вывод %d не проверен: нет шага meaning-review → review-anchor-%d.md" % (n, n)
            for n in numbers if "review-anchor-%d.md" % n not in checked]


def human_ideas_errors(task, st):
    """Человек принёс свои идеи на проверку — их разбирает не автор, проверкой по сути."""
    if not any(os.path.exists(os.path.join(task, f)) for f in ("00-hypotheses-in.md", "06-validation.md")):
        return []
    if any(s["role"] == "hypothesis-validator" and s["artifact"].startswith(("02c", "02d"))
           and s.get("status") == "done" and os.path.exists(os.path.join(task, s["artifact"])) for s in closed(st)):
        return []
    return ["человек принёс свои идеи на проверку, а проверки по сути нет: нужен шаг hypothesis-validator → "
            "02c-validation.md"]


PLAN_TESTS, SYNTHETIC = "план живых тестов", "синтетические интервью"
DECIDED = "РЕШЕНО ВАМИ"  # поле ТЗ с двумя решениями, которые принимает только человек


def decisions(tz):
    """{решение: «да» / «нет» / «?»} из поля «РЕШЕНО ВАМИ»."""
    m = re.search(r"^\**%s\**:?\**[ \t]*(.*(?:\n[ \t]+\S.*)*)" % DECIDED, tz, re.M)
    line = m.group(1) if m else ""
    out = {}
    for name in (PLAN_TESTS, SYNTHETIC):
        got = re.search(name + r"\s*[—:-]\s*(да|нет|\?)", line)
        if got:
            out[name] = got.group(1)
    return out


def board_rows(task):
    return [line for line in read(os.path.join(task, BOARD)).splitlines() if line.lstrip().startswith("|")]


def ready_errors(task, st, tz):
    """Правила на выходе для задач с доской."""
    names = components(tz)
    if not names:
        return []
    errors = []
    finals = [s for s in closed(st) if s["role"] == "meaning-review" and s["artifact"] == FINAL
              and s.get("status") == "done"]
    weak = {n for n, (word, _) in ratings(task).items() if word == "слабо"} if finals else set()
    if not board_rows(task):
        errors.append("нет доски %s с таблицей по составляющим TO-BE" % BOARD)
    for name in names:
        row = next((r for r in board_rows(task) if norm(name) in norm(r)), None)
        cells = [c.strip() for c in row.strip().strip("|").split("|")] if row else []
        state = next((norm(c) for c in cells if norm(c) in ("пусто", "частично", "заполнено", "нечем")), "")
        if not row or state not in ("заполнено", "нечем"):
            errors.append("доска: «%s» не закрыта — нужно «заполнено» или «нечем»%s"
                          % (name, " (сейчас «%s»)" % state if state else ""))
        elif state == "заполнено" and not passed(st, [name]):
            errors.append("доска: «%s» помечена «заполнено», а ни один шаг по ней не прошёл ворота с «дал»" % name)
        elif state == "заполнено" and all(part_id(s, k) in weak for s, k, _ in passed(st, [name])):
            errors.append("доска: «%s» помечена «заполнено», а проверяющий счёл «дал» слабым — добери и проверь заново "
                          "или пометь «нечем» с версией и шагом" % name)
        elif state == "нечем" and not ("версия" in norm(row) and "шаг" in norm(row)):
            errors.append("доска: «%s» — «нечем» без лучшей версии и следующего шага человека в той же строке" % name)
    for s in ungated(st):
        errors.append("у шага %d нет ответа ворот" % s["n"])
    errors += anchor_errors(task, st) + human_ideas_errors(task, st)
    if not finals:
        errors.append("перед сдачей выводы смотрит не автор: нет шага meaning-review → %s" % FINAL)
    else:
        final = finals[-1]
        errors += unrated(task, st, names, final["n"])
        if final.get("review_hash") and final["review_hash"] != digest(os.path.join(task, FINAL)):
            errors.append("%s менялся после того, как проверяющий его сдал" % FINAL)
        later = [s for s in closed(st) if s["n"] > final["n"]]
        for s in later:
            if [x["fills"] for x in parts(s)] != ["исправление"]:
                errors.append("после проверки выводов шёл шаг %d («%s») — выводы менялись, проверь заново" % (
                    s["n"], "», «".join(x["fills"] for x in parts(s))))
        target = final_target(task)
        seen = (later[-1] if later else final).get("target_hash")
        if not target or not os.path.exists(os.path.join(task, target)):
            errors.append("%s: нет строки «Артефакт: <итоговый файл>» или файла нет" % FINAL)
        elif seen and seen != digest(os.path.join(task, target)):
            errors.append("%s менялся после проверки выводов не шагом «исправление»" % target)
    chosen = decisions(tz)
    exists = lambda *f: any(os.path.exists(os.path.join(task, x)) for x in f)
    if chosen.get(PLAN_TESTS) == "да" and not exists("03-plan.md", "03-backlog.md"):
        errors.append("человек выбрал план живых тестов, а плана или бэклога нет")
    if chosen.get(SYNTHETIC) == "да" and not exists("03c-rehearsal.md"):
        errors.append("человек выбрал синтетические интервью, а 03c-rehearsal.md нет")
    return errors


def summary(task, st, tz):
    """Строки доски для route.py next: составляющие и последний ответ ворот по каждой, счёт ответов."""
    names = components(tz)
    if not names:
        return []
    out = ["Составляющие TO-BE:"]
    for name in names:
        got = answered(st, [name])
        out.append("  — %s: %s" % (name, "шаг %d, ворота «%s»" % (got[-1][0]["n"], got[-1][2]["gate"]["answer"])
                                   if got else "шагов не было"))
    for s in ungated(st):
        out.append("Ждёт ответа ворот: шаг %d (%s) — %s" % (
            s["n"], s["role"], ", ".join(p["fills"] for p in parts(s) if not p.get("gate"))))
    answers = [p["gate"]["answer"] for _, _, p in answered(st)]
    out.append("Ворота: " + ", ".join("%s %d" % (a, answers.count(a)) for a in ANSWERS))
    if not any(s["artifact"] == FINAL and s.get("status") == "done" for s in closed(st)):
        out.append("Перед сдачей: проверка выводов не автором → %s" % FINAL)
    return out
