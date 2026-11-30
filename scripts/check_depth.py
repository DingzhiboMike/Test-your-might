#!/usr/bin/env python3
"""Дочитывание: какие длинные источники процитированы только из начала.

  python3 scripts/check_depth.py tasks/<папка> [артефакт.md …]

Сохранить страницу целиком — не значит дочитать её. Скрипт смотрит веб-источники с --read full длиной от LONG знаков,
процитированные в артефакте: если все найденные цитаты из источника кончаются в первых START его сырого текста,
источник назван в отчёте. Цитаты считаются по всем перечисленным артефактам вместе.

Это предупреждение, а не ошибка (код 0): скрипт видит место цитаты, а не чтение. Главное может стоять в начале,
а конец — быть списком литературы или комментариями. Держит ли начало вывод, решают исполнитель и проверка смысла
(web-protocol.md, 2а). Ошибка вызова — код 2.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_quotes as cq  # noqa: E402

LONG = 15000   # знаков: короче — страница читается за один заход
START = 0.25   # доля текста, дальше которой должна быть хотя бы одна цитата


def shallow(task, names):
    """[(id, длина, докуда дошли цитаты долей)] по источникам, процитированным только из начала."""
    reg = cq.load_registry(task)
    furthest, size = {}, {}
    for name in names:
        path = os.path.join(task, name)
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for quote, sid in cq.QUOTE_RE.findall(text):
            r = reg.get(sid)
            if not r or r.get("kind") != "web" or r.get("read") != "full":
                continue
            raw = os.path.join(task, "sources", "raw", sid + ".txt")
            if not os.path.exists(raw):
                continue
            with open(raw, encoding="utf-8") as f:
                body = cq.norm(f.read())
            pieces = cq.parts(quote)
            if len(body) < LONG or not pieces or cq.found_in_order(pieces, body) is not None:
                continue  # короткий источник или цитата не найдена (это ловит check_quotes)
            # самое дальнее место, где встречается последний кусок цитаты: повтор из аннотации в выводах засчитан
            end = body.rfind(pieces[-1]) + len(pieces[-1])
            size[sid] = len(body)
            furthest[sid] = max(furthest.get(sid, 0), end)
    return [(s, size[s], furthest[s] / size[s]) for s in sorted(furthest) if furthest[s] <= START * size[s]]


def main():
    if len(sys.argv) < 2 or not os.path.isdir(sys.argv[1]):
        sys.stderr.write(__doc__)
        return 2
    task = sys.argv[1].rstrip("/")
    names = sys.argv[2:] or sorted(n for n in os.listdir(task) if n.endswith(".md") and n not in cq.SKIP)
    found = shallow(task, names)
    for sid, length, share in found:
        print("ДОЧИТАТЬ [{}]: {} знаков, цитаты не дальше первых {}% (сырой текст: sources/raw/{}.txt)".format(
            sid, length, max(1, round(share * 100)), sid))
    print("Дочитывание: длинных источников, процитированных только из начала, — {}".format(len(found)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
