#!/usr/bin/env python3
"""Памятка о поиске для исполнителей и пробный поиск. Что сказать исполнителю про веб, решает не оркестратор, а
настройки машины: чем роли с сетью могут искать на самом деле.

  python3 scripts/search_note.py                      # памятка: вставляется в задание роли с сетью без изменений
  python3 scripts/search_note.py --check              # пробовали ли поиск при нынешних настройках (код 1 — нет)
  python3 scripts/search_note.py --probe              # задание на пробный поиск одному исполнителю
  python3 scripts/search_note.py --record "WebSearch=да" "findtool=нет: текст ошибки"   # записать, что он ответил

Хук (scripts/hooks/guard_writes.py) не пускает исполнителя с сетью в задачу без памятки дословно и с названиями
инструментов MCP: у подагентов их нет. Пробный поиск нужен после изменения настроек, а не перед каждой задачей;
итог лежит в .polygon-probe.local.json (в git не попадает). Скрипт не проверяет сеть сам: пробует исполнитель.
"""
import datetime
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import roles  # noqa: E402

PROBE_FILE = ".polygon-probe.local.json"
ENGINE_NOTES = os.path.join("methodology", "web-engines.local.md")
MARK = "ПАМЯТКА О ПОИСКЕ"
BUILTIN = ("WebSearch", "WebFetch")


def project_root(start=None):
    return start or os.path.dirname(HERE)


def commands(root):
    """Объявленные на этой машине поисковые команды терминала (сверх базовых curl и trafilatura)."""
    return [c for c in roles.web_commands(root) if c not in roles.WEB_COMMANDS]


def methods(root):
    return ["WebSearch"] + commands(root)


def note(root):
    lines = ["%s (вставляется в задание дословно)" % MARK,
             "- Ищи встроенными WebSearch и WebFetch."]
    for c in commands(root):
        lines.append("- Ещё есть команда терминала `%s`, запускай через Bash из корня проекта.%s" % (
            c, " Порядок работы с ней — %s, прочитай до поиска." % ENGINE_NOTES
            if os.path.exists(os.path.join(root, ENGINE_NOTES)) else ""))
    lines += ["- Инструменты с именами mcp__… тебе не выданы: не вызывай их и не жди.",
              "- Пожелание человека о поисковике — предпочтение, а не запрет остальных, если запрет не назван прямо.",
              "- Один способ не сработал — пробуй следующий. «Веба нет» говори, только когда не сработал ни один, и "
              "приведи текст ошибки каждого.",
              "- Страницу в реестр бери командой add_source.py с ключом --fetch. Передаёшь текст сам — назови, откуда "
              "он: --origin page (скачанная страница целиком) или --origin search (из поисковой выдачи)."]
    return "\n".join(lines)


def stamp(root):
    return hashlib.sha256(json.dumps(methods(root)).encode("utf-8")).hexdigest()[:12]


def load_probe(root):
    try:
        with open(os.path.join(root, PROBE_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def status(root):
    """(годен ли пробный поиск, строка о нём)."""
    p = load_probe(root)
    if not p:
        return False, "пробного поиска исполнителем ещё не было"
    if p.get("settings") != stamp(root):
        return False, "настройки поиска изменились после пробного поиска"
    ok = [m for m, r in p.get("results", {}).items() if r.startswith("да")]
    if not ok:
        return False, "при пробном поиске (%s) не сработал ни один способ" % p.get("date")
    failed = [m for m in methods(root) if m not in ok]
    return True, "пробный поиск %s: работает %s%s" % (p.get("date"), ", ".join(ok),
                                                     "; не работает " + ", ".join(failed) if failed else "")


def probe_task(root):
    return "\n".join(["Пробный поиск: проверяется доступ, а не тема. Файлов не пиши.",
                      "Каждым способом из памятки сделай один запрос «погода в Антарктиде»: " + ", ".join(methods(root))
                      + ".", "Ответь по строке на способ: «<способ>=да» или «<способ>=нет: <текст ошибки>».", "",
                      note(root)])


def record(root, items):
    got = {}
    for item in items:
        name, _, result = item.partition("=")
        if name.strip() in methods(root) and (result.strip() == "да" or result.strip().startswith("нет:")):
            got[name.strip()] = result.strip()
    missing = [m for m in methods(root) if m not in got]
    if missing:
        print("Не записано: по каждому способу нужно «=да» или «=нет: текст ошибки»; нет ответа по %s" % ", ".join(missing))
        return 2
    with open(os.path.join(root, PROBE_FILE), "w", encoding="utf-8") as f:
        json.dump({"date": datetime.date.today().isoformat(), "settings": stamp(root), "results": got}, f,
                  ensure_ascii=False, indent=1)
    print(status(root)[1])
    return 0


def main():
    root = project_root()
    a = sys.argv[1:]
    if not a:
        print(note(root))
        return 0
    if a[0] == "--check":
        ok, line = status(root)
        print("Поиск: " + line)
        return 0 if ok else 1
    if a[0] == "--probe":
        print(probe_task(root))
        return 0
    if a[0] == "--record":
        return record(root, a[1:])
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
