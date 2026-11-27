#!/usr/bin/env python3
"""Доска и финальная проверка. Обязательного списка шагов нет.

Доска — составляющие TO-BE из ТЗ (строки «— <составляющая>: что значит»). Без таких строк задача не заводится
(route.py init). Себе оценок оркестратор не ставит: готова ли часть, решает проверяющий. Скрипт проверяет форму:
- до шага названо, что он заполняет, и чего от него ждут (одной-несколькими строками --expects);
- сборку итогового документа не начать, пока опорные выводы из разбора не проверены не автором;
- финальная проверка идёт одним порядком: проверка → исправление → проверка только исправленного → сдача.
  Имена её файлов задаёт скрипт (route.py review), третьей проверки нет, правка оркестратора записывается
  (route.py fix) и вызова не стоит; после первой проверки других шагов нет;
- проверяющий по каждой части пишет «заполнено» (с фрагментом), «частично» или «нет»;
- всё неснятое и все незаполненные части названы в разделе сдачи «Не закрыто»; такая сдача выходит черновиком;
- опорные выводы и идеи, принесённые человеком, смотрит не автор; решения человека выполнены.
Держит ли фрагмент смысл, решает проверяющий; скрипт этого не знает.
"""
import csv
import difflib
import hashlib
import os
import re

FINALS = ("review-final.md", "review-final-2.md")  # первая проверка и узкая повторная; третьей нет
FINAL = FINALS[0]
REVIEWER = "meaning-review"
RECHECK_LIST = os.path.join("checks", "recheck.md")      # что смотрит повторная проверка
CHECKED_COPY = os.path.join("checks", "reviewed-doc.md")  # документ, каким его видела первая проверка
# Что заполняет шаг, если не составляющую: разбор и сбор сырья; проверка не автором; исправление по ней; сборка документа
SERVICE_FILLS = ("подготовка", "проверка", "исправление", "сборка")
MIN_EXPECT = 30
MIN_FRAGMENT = 20
ATTEMPTS = 2          # попыток на один круг финальной проверки: дальше — черновик с пометкой «не проверено»
OPEN_HEAD = re.compile(r"^#{1,4}\s*Не закрыто\b.*$", re.M | re.I)
BLOCKER = re.compile(r"^[ \t#*-]*(С-\d+)\s*\**\s*\[блок\]", re.M)
VERDICT = re.compile(r"^[ \t*-]*(С-\d+)\**\s*:\s*\**\s*(снято|осталось)\b(.*)$", re.M | re.I)
PART_LINE = re.compile(r"^[ \t*-]*ЧАСТЬ\s+«([^»]+)»\**\s*:\s*\**\s*(заполнено|частично|нет)\b[ \t—–:.-]*(.*)$", re.M | re.I)
ANCHOR = re.compile(r"^\W*ОПОРНЫЙ\s+(\d+)\s*:\s*\S", re.M)
MIN_REASON = 10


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
    """Что заполняет шаг: [{"fills", "expects"}]. Записи прежней формы читаются как одна часть."""
    if "parts" in step:
        return step["parts"]
    if not step.get("fills"):
        return []
    return [{"fills": step["fills"], "expects": [step.get("expects", "")]}]


def closed(st):
    return [s for s in st.get("steps", []) if s.get("status") != "running" and parts(s)]


def done_reviews(st):
    """{номер круга: шаг} по удавшимся финальным проверкам."""
    return {FINALS.index(s["artifact"]) + 1: s for s in closed(st)
            if s["role"] == REVIEWER and s["artifact"] in FINALS and s.get("status") == "done"}


def attempts(st, artifact):
    return sum(1 for s in st.get("steps", []) if s["artifact"] == artifact and s["role"] == REVIEWER)


def next_review(st):
    """(имя файла следующей проверки, причина отказа)."""
    done = done_reviews(st)
    if 2 in done:
        return None, ("обе проверки уже прошли, третьей нет: что осталось, перенеси в раздел сдачи «Не закрыто»")
    name = FINALS[1] if 1 in done else FINAL
    if 1 in done and not any(is_fix(s) and s["n"] > done[1]["n"] for s in closed(st)):
        return None, "после первой проверки ничего не исправлено: повторно проверять нечего (правку запиши route.py fix)"
    if attempts(st, name) >= ATTEMPTS:
        return None, ("%s не удалась %d раза: больше не зови, в разделе сдачи «Не закрыто» напиши, что это не проверено"
                      % (name, ATTEMPTS))
    return name, ""


def is_fix(step):
    return [p["fills"] for p in parts(step)] == ["исправление"] and step.get("status") == "done"


def assembles(artifact, asked_parts, names):
    """Шаг собирает документ для человека: по нему опорные выводы уже должны быть проверены."""
    filled = [p["fills"] for p in asked_parts]
    return artifact.startswith("06-") or "сборка" in filled or sum(f in names for f in filled) > 1


def check_start(task, st, names, artifact, asked):
    """asked — [(что заполняет, [чего ждём])]. Возвращает (части шага, ошибка)."""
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
            return None, ("--expects по «%s»: что должно появиться, чтобы идти дальше; не короче %d знаков: что именно, "
                          "по скольким объектам, чем видно" % (name, MIN_EXPECT))
        if any(p["fills"] == name for p in out):
            return None, "--fills «%s» названо дважды" % name
        out.append({"fills": name, "expects": points})
    if len(out) > 1 and any(p["fills"] not in names for p in out):
        return None, "несколько --fills — только составляющие TO-BE; служебный шаг заполняет что-то одно"
    if 1 in done_reviews(st) and [p["fills"] for p in out] != ["исправление"]:
        return None, ("после финальной проверки других шагов нет: только исправление (route.py fix или шаг "
                      "--fills исправление) и повторная проверка (route.py review)")
    if assembles(artifact, out, names):
        missing = anchor_errors(task, st)
        if missing:
            return None, "сборку документа не начинают, пока опорные выводы не проверены: %s" % "; ".join(missing)
    return out, ""


def digest(path):
    """Отпечаток документа без раздела «Не закрыто»: его дописывают после проверки, выводов он не меняет."""
    text = read(path)
    m = OPEN_HEAD.search(text)
    if m:
        nxt = re.search(r"^#{1,4}\s", text[m.end():], re.M)
        text = text[:m.start()] + (text[m.end() + nxt.start():] if nxt else "")
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def file_hash(path):
    return hashlib.sha256(read(path).encode("utf-8")).hexdigest()


def target_of(text):
    m = re.search(r"^Артефакт:\s*(\S+)", text, re.M)
    return m.group(1) if m else ""


def final_target(task):
    return target_of(read(os.path.join(task, FINAL)))


def take_delivered(argv):
    """(остальные аргументы, имя после --delivered): так проверкам называют документ на руки до первой проверки."""
    if "--delivered" not in argv:
        return list(argv), ""
    i = argv.index("--delivered")
    return argv[:i] + argv[i + 2:], argv[i + 1] if i + 1 < len(argv) else ""


def blockers(text):
    return list(dict.fromkeys(BLOCKER.findall(text)))


def part_verdicts(text, names):
    out = {}
    for name, word, rest in PART_LINE.findall(text):
        canon = match(name, names)
        if canon in names:
            out[canon] = (word.lower(), rest.strip())
    return out


def task_documents(task):
    """Тексты, из которых проверяющий вправе брать фрагмент о готовности части: документы задачи, а не проверки и лог."""
    texts = []
    for f in sorted(os.listdir(task)):
        if f.endswith(".md") and f not in ("log.md", "00-tz.md", "00-board.md") and not f.startswith("review-"):
            texts.append(read(os.path.join(task, f)))
    return norm("\n".join(texts))


def review_form(task, artifact, names):
    """Ошибки формы файла финальной проверки."""
    text, errors = read(os.path.join(task, artifact)), []
    target = target_of(text)
    if not target or not os.path.exists(os.path.join(task, target)):
        errors.append("%s: нет строки «Артефакт: <проверенный документ>» или файла нет" % artifact)
    verdicts = part_verdicts(text, names)
    docs = None
    for name in names:
        if name not in verdicts:
            if artifact == FINAL:
                errors.append("%s: по части «%s» нет строки «ЧАСТЬ «…»: заполнено, частично или нет»" % (artifact, name))
            continue
        word, rest = verdicts[name]
        if word == "заполнено":
            quote = re.search(r"«([^«»]+)»", rest)
            docs = task_documents(task) if docs is None else docs
            if not quote or len(norm(quote.group(1))) < MIN_FRAGMENT or norm(quote.group(1)) not in docs:
                errors.append("%s: «%s» — «заполнено» без дословного фрагмента из документов задачи (не короче %d знаков)"
                              % (artifact, name, MIN_FRAGMENT))
        elif len(rest) < MIN_REASON:
            errors.append("%s: «%s» — «%s» без объяснения, чего не хватает" % (artifact, name, word))
    if artifact == FINALS[1]:
        answered = {c.upper() for c, _, _ in VERDICT.findall(text)}
        for code in blockers(read(os.path.join(task, FINAL))):
            if code not in answered:
                errors.append("%s: по замечанию %s нет строки «снято» или «осталось»" % (artifact, code))
    return errors


def recheck_list(task):
    """Задание повторной проверке: блокирующие замечания и изменённые строки, а не весь документ."""
    first = read(os.path.join(task, FINAL))
    target = target_of(first)
    before = read(os.path.join(task, CHECKED_COPY)).split("\n")
    after = read(os.path.join(task, target)).split("\n")
    changed = [line for line in difflib.unified_diff(before, after, lineterm="", n=0)
               if line[:1] in "+-" and not line.startswith(("+++", "---"))]
    out = ["# Повторная проверка: только это", "", "Документ: %s" % target, "",
           "По каждому замечанию — строка «С-NN: снято» или «С-NN: осталось — почему».",
           "Новые замечания — только по изменённым строкам, с новыми номерами.", "",
           "## Блокирующие замечания первой проверки"]
    out += ["- %s" % c for c in blockers(first)] or ["- нет"]
    out += ["", "## Изменённые строки (- было, + стало)", "```"] + (changed or ["нет"]) + ["```"]
    return "\n".join(out) + "\n"


def unresolved(task, st):
    done = done_reviews(st)
    if 1 not in done:
        return []
    first = read(os.path.join(task, FINAL))
    if 2 not in done:
        return blockers(first)
    second = read(os.path.join(task, FINALS[1]))
    said = {c.upper(): w.lower() for c, w, _ in VERDICT.findall(second)}
    left = [c for c in blockers(first) if said.get(c) != "снято"]
    return left + [c for c in blockers(second) if c not in blockers(first)]


def states(task, st, names):
    """{составляющая: «заполнено» / «частично» / «нет» / «не оценено»} по проверкам не автором."""
    out = {n: ("не оценено", "") for n in names}
    for k in sorted(done_reviews(st)):
        out.update(part_verdicts(read(os.path.join(task, FINALS[k - 1])), names))
    return {n: v[0] for n, v in out.items()}


def open_section(task):
    text = read(os.path.join(task, "08-handoff.md"))
    m = OPEN_HEAD.search(text)
    if not m:
        return None
    nxt = re.search(r"^#{1,4}\s", text[m.end():], re.M)
    return text[m.end():m.end() + nxt.start()] if nxt else text[m.end():]


def disclosure(task, st, names):
    """(что обязано быть названо в «Не закрыто»: незаполненные части, неснятые замечания, непроверенное)."""
    done = done_reviews(st)
    not_full = [n for n, v in states(task, st, names).items() if v != "заполнено"]
    last = max((s["n"] for s in done.values()), default=0)
    unchecked = not done or any(is_fix(s) and s["n"] > last for s in closed(st))
    return not_full, unresolved(task, st), unchecked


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


SEARCH_NOTE = "текст из поисковой выдачи"  # пометка add_source.py --origin search
SEARCH_SAID = re.compile(r"поисков\w*\s+выдач", re.I)


def search_only(task):
    """id источников из поисковой выдачи, на которые опирается то, что получит человек."""
    try:
        with open(os.path.join(task, "sources.csv"), encoding="utf-8", newline="") as f:
            weak = {r["id"] for r in csv.DictReader(f) if SEARCH_NOTE in (r.get("note") or "")}
    except OSError:
        return []
    shown = "".join(read(os.path.join(task, f)) for f in dict.fromkeys(
        (final_target(task), "08-handoff.md", "final-trace.md", os.path.join("checks", "sources-used.json"))) if f)
    return sorted(i for i in weak if re.search(r"\b%s\b" % i, shown))


def ready_errors(task, st, tz):
    """Правила на выходе для задач с доской."""
    names = components(tz)
    if not names:
        return []
    errors = anchor_errors(task, st) + human_ideas_errors(task, st)
    done = done_reviews(st)
    if 1 not in done and attempts(st, FINAL) < ATTEMPTS:
        errors.append("перед сдачей выводы смотрит не автор: route.py review → %s" % FINAL)
    for k, step in sorted(done.items()):
        if step.get("review_hash") and step["review_hash"] != file_hash(os.path.join(task, FINALS[k - 1])):
            errors.append("%s менялся после того, как проверяющий его сдал" % FINALS[k - 1])
    if 1 in done:
        target = final_target(task)
        stamped = [s for s in closed(st) if s.get("target_hash")]
        if target and stamped and stamped[-1]["target_hash"] != digest(os.path.join(task, target)):
            errors.append("%s изменён после последней записи — запиши правку: route.py fix <папка> \"что исправлено\""
                          % target)
    not_full, left, unchecked = disclosure(task, st, names)
    thin = search_only(task)
    if not_full or left or unchecked or thin:
        section = open_section(task)
        if section is None:
            errors.append("в 08-handoff.md нет раздела «Не закрыто», а есть что в нём назвать")
        else:
            for name in not_full:
                if norm(name) not in norm(section):
                    errors.append("«Не закрыто»: не названа часть «%s», которая не заполнена" % name)
            for code in left:
                line = next((x for x in section.split("\n") if re.search(r"<!--\s*%s\s*-->" % code, x)), "")
                if len(re.sub(r"<!--.*?-->", "", line).strip(" -*•")) < MIN_FRAGMENT:
                    errors.append("«Не закрыто»: замечание %s не снято и не названо — строка словами и в её конце "
                                  "невидимая метка с его номером (<!-- номер -->)" % code)
            if unchecked and not re.search(r"не\s+провер", section, re.I):
                errors.append("«Не закрыто»: есть непроверенное (правки после проверки или самой проверки нет) — "
                              "это должно быть сказано словами «не проверено»")
            if thin and not SEARCH_SAID.search(section):
                errors.append("«Не закрыто»: выводы опираются на источники из поисковой выдачи (%s), страницы целиком "
                              "не читались — это должно быть сказано, со словами «поисковой выдачи»" % ", ".join(thin))
    chosen = decisions(tz)
    exists = lambda *f: any(os.path.exists(os.path.join(task, x)) for x in f)
    if chosen.get(PLAN_TESTS) == "да" and not exists("03-plan.md", "03-backlog.md"):
        errors.append("человек выбрал план живых тестов, а плана или бэклога нет")
    if chosen.get(SYNTHETIC) == "да" and not exists("03c-rehearsal.md"):
        errors.append("человек выбрал синтетические интервью, а 03c-rehearsal.md нет")
    return errors


def draft_notes(task, st, tz):
    """Почему сдача — черновик; пусто — всё заполнено, снято и проверено."""
    names = components(tz)
    if not names:
        return []
    not_full, left, unchecked = disclosure(task, st, names)
    out = []
    if not_full:
        out.append("не заполнены: " + ", ".join(not_full))
    if left:
        out.append("не сняты замечания: " + ", ".join(left))
    if unchecked:
        out.append("есть непроверенные правки или не было проверки")
    if search_only(task):
        out.append("часть опор только из поисковой выдачи: " + ", ".join(search_only(task)))
    return out


def summary(task, st, tz):
    """Строки доски для route.py next."""
    names = components(tz)
    if not names:
        return []
    verdicts = states(task, st, names)
    out = ["Составляющие TO-BE:"]
    for name in names:
        n = sum(1 for s in closed(st) if s.get("status") == "done" and any(p["fills"] == name for p in parts(s)))
        out.append("  — %s: шагов %d; по проверке — %s" % (name, n, verdicts[name]))
    done = done_reviews(st)
    if 1 not in done:
        out.append("Дальше перед сдачей: route.py review (первая проверка не автором)")
    elif 2 not in done:
        out.append("Проверка 1 из 2 прошла; неснятых замечаний %d. Дальше: исправление и route.py review, или сдача с "
                   "разделом «Не закрыто»" % len(unresolved(task, st)))
    else:
        out.append("Обе проверки прошли; неснятых замечаний %d. Дальше только сдача" % len(unresolved(task, st)))
    return out
