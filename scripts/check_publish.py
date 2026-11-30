#!/usr/bin/env python3
"""Не даёт отправить на GitHub данные проектов: имена, партнёров, внутренние коды, слова из задач.

  python3 scripts/check_publish.py --all       # текущая ветка целиком: файлы и сообщения всех её коммитов
  python3 scripts/check_publish.py --pre-push  # из git-хука pre-push: только то, что сейчас уходит
  python3 scripts/check_publish.py --added [база]  # всё добавленное после базы (origin/main) — прочитать глазами

Кроме слов, останавливают отправку служебные ссылки (всё, кроме веток и тегов) и файлы, не похожие на части системы
(разрешить конкретный путь — строкой в локальном .publish-allow-files). Прохождение проверки не значит, что данных нет:
цифры и фразы из задач по списку слов не находятся.

Слова берутся из локальных файлов, которые в репозиторий не попадают:
- tasks/*/private.txt и tasks/*/closed-web.txt — имена, партнёры, коды из задач;
- .publish-stopwords в корне — свои слова, по одному в строке (названия продуктов, компаний); строки с # — комментарии;
- .publish-allow в корне — слова, которые не останавливают отправку, хотя стоят в списках выше: открытое название
  системы или репозитория, обычное слово, совпавшее с закрытым названием. Файл тоже локальный: по нему видно,
  какие слова закрыты.
Списки читаются из всех рабочих папок репозитория (`git worktree list`): корня и папок экспериментов. Иначе
отправка из папки эксперимента сверяется только с задачами этой папки.

Проверка только локальная: слова проектов не должны попадать на GitHub ни в каком виде, в том числе в секреты
репозитория для CI.

Совпадение — без учёта регистра и ё/е, целым словом с падежным окончанием: у имён ищется основа без окончания
(как в check_private.py), поэтому падежная форма имени найдётся, а обычное слово, которое начинается с той же основы, — нет.
Найдено — код возврата 1 и список мест: отправка не проходит, пока слово не убрано или не заменено нейтральным примером.

Подключить хук в копии репозитория (один раз):  git config core.hooksPath scripts/git-hooks
"""
import glob
import os
import re
import subprocess
import sys

ZERO = "0" * 40
ENDINGS = r"(?:а|я|у|ю|е|и|ы|о|ой|ей|ом|ем|ью|ам|ям|ами|ями|ах|ях|ов|ев|ы|ий|ая|ое|ые)?"


def git(*args, root="."):
    return subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True).stdout


def norm(s):
    return s.replace("ё", "е").replace("Ё", "Е").lower()


def stem(term):
    t = term.strip()
    if len(t) >= 4 and t[-1].lower() in "аяйь":
        t = t[:-1]
    return t


def checkouts(root):
    """Корень и все рабочие папки того же репозитория."""
    out = [root]
    for line in git("worktree", "list", "--porcelain", root=root).splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
            if os.path.isdir(path) and os.path.realpath(path) not in map(os.path.realpath, out):
                out.append(path)
    return out


def read_terms(paths):
    terms = set()
    for path in paths:
        if not os.path.exists(path):
            continue
        for line in open(path, encoding="utf-8"):
            t = line.strip()
            if t and not t.startswith("#"):
                terms.add(stem(t))
    return terms


def load_terms(root):
    files, allow = [], []
    for d in checkouts(root):
        files += glob.glob(os.path.join(d, "tasks", "*", "private.txt")) + \
            glob.glob(os.path.join(d, "tasks", "*", "closed-web.txt")) + [os.path.join(d, ".publish-stopwords")]
        allow.append(os.path.join(d, ".publish-allow"))
    allowed = {norm(t) for t in read_terms(allow)}
    terms = {t for t in read_terms(files) if norm(t) not in allowed}
    rx = []
    for t in sorted(terms, key=len, reverse=True):
        body = re.escape(norm(t))
        # основа + падежное окончание, дальше граница слова: падеж ловится, длинное слово с той же основой — нет
        pattern = r"(?<![\w])" + body + ENDINGS + r"(?![\w])"
        rx.append((t, re.compile(pattern)))
    return rx


def find(rx, text, where, hits):
    low = norm(text)
    for term, r in rx:
        for m in r.finditer(low):
            line = low.count("\n", 0, m.start()) + 1
            hits.append("%s:%d — «%s»" % (where, line, term))
            break


def scan_tree(rx, ref, root, hits):
    for f in git("ls-tree", "-r", "--name-only", ref, root=root).splitlines():
        if f.lower().endswith((".png", ".jpg", ".jpeg", ".pdf", ".bundle")):
            continue
        find(rx, git("show", "%s:%s" % (ref, f), root=root), f, hits)


def scan_messages(rx, rev_range, root, hits):
    out = git("log", "--format=%h%x00%B%x01", *rev_range, root=root)
    for block in out.split("\x01"):
        if "\x00" in block:
            h, body = block.strip().split("\x00", 1)
            find(rx, body, "сообщение коммита " + h, hits)


def scan_range(rx, local, remote, root, hits):
    if remote == ZERO:
        scan_tree(rx, local, root, hits)
        scan_messages(rx, [local, "--not", "--remotes"], root, hits)
        return
    diff = git("diff", "-U0", remote, local, root=root)
    cur = None
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]
        elif line.startswith("+") and not line.startswith("+++") and cur:
            find(rx, line[1:], cur, hits)
    scan_messages(rx, ["%s..%s" % (remote, local)], root, hits)


# Система состоит из этих папок, файлов и типов. Всё остальное похоже на рабочий файл, попавший в репозиторий по ошибке
SYSTEM_DIRS = (".claude", ".github", "docs", "evals", "methodology", "scripts")
SYSTEM_FILES = (".gitignore", "AGENTS.md", "CLAUDE.md", "INFRASTRUCTURE.md", "LICENSE", "README.md", "requirements.txt",
                "system-notes.md", "context/README.md", "context/from-tasks/.gitkeep", "tasks/README.md",
                "scripts/git-hooks/pre-push")
TEXT_TYPES = (".py", ".md", ".json", ".html", ".yml")
TYPES_BY_DIR = {".csv": ("methodology", "evals"), ".txt": ("evals",), ".png": ("docs",)}
ALLOW_FILES = ".publish-allow-files"  # локальный: пути, которые человек разрешил отправить
SENT_REFS = ("refs/heads/", "refs/tags/")
KEPT_LOCAL = ("refs/backup/", "refs/original/", "refs/stash")
READ_FIRST = ("scripts/selftest.py", "scripts/polygon.py", "evals/", "docs/")


def unusual_path(path):
    if path in SYSTEM_FILES:
        return False
    top, ext = path.split("/")[0], os.path.splitext(path)[1].lower()
    if top not in SYSTEM_DIRS:
        return True
    return not (ext in TEXT_TYPES or top in TYPES_BY_DIR.get(ext, ()))


def allowed_files(root):
    out = set()
    for d in checkouts(root):
        path = os.path.join(d, ALLOW_FILES)
        if os.path.exists(path):
            out |= {l.strip() for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")}
    return out


def sent_paths(local, remote, root):
    """Пути, добавленные или изменённые любым из уходящих коммитов: файл, удалённый позже, остаётся в истории."""
    rev = [local, "--not", "--remotes"] if remote == ZERO else ["%s..%s" % (remote, local)]
    out = git("-c", "core.quotepath=false", "log", "-m", "--format=", "--name-only", "--no-renames",
              "--diff-filter=AMT", *rev, root=root)
    return {l for l in out.splitlines() if l}


def tree_paths(ref, root):
    return set(git("-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", ref, root=root).splitlines())


def added(base, root):
    """Всё, что коммиты после base добавили, — для чтения человеком перед отправкой. Смысла скрипт не проверяет."""
    out = git("-c", "core.quotepath=false", "log", "-p", "-m", "--no-renames", "--format=%x01%h %s%n%b%x02", "-U0",
              "%s..HEAD" % base, root=root)
    files, messages, binary, path = {}, [], set(), ""
    for block in out.split("\x01")[1:]:
        message, _, patch = block.partition("\x02")
        messages.append(message.strip())
        for line in patch.splitlines():
            if line.startswith("diff --git "):
                path = line.split(" b/", 1)[-1]
            elif line.startswith("Binary files "):
                binary.add(path)
            elif line.startswith("+") and not line.startswith("+++ ") and line[1:].strip():
                files.setdefault(path, {})[line[1:]] = None  # порядок сохраняется, повторы между коммитами — один раз
    first = lambda p: (not p.startswith(READ_FIRST), p)
    print("Прочитай до отправки. Скрипт ничего здесь не проверяет: цифры и фразы из задач он не узнаёт.")
    print("\n=== Сообщения коммитов\n" + "\n\n".join(messages))
    for p in sorted(files, key=first):
        print("\n=== %s (%d строк)" % (p, len(files[p])))
        print("\n".join(files[p]))
    print("\n=== Картинки и другие нетекстовые файлы — открой каждый: %s" % (", ".join(sorted(binary)) or "нет"))
    print("Итого файлов с добавленными строками: %d." % len(files))
    return 0


def main():
    root = git("rev-parse", "--show-toplevel").strip() or "."
    if "--added" in sys.argv:
        i = sys.argv.index("--added")
        return added(sys.argv[i + 1] if len(sys.argv) > i + 1 else "origin/main", root)
    rx = load_terms(root)
    hits, refs, paths = [], [], set()
    if "--pre-push" in sys.argv:
        for line in sys.stdin.read().splitlines():
            parts = line.split()
            if len(parts) != 4 or parts[1] == ZERO:  # удаление ссылки на сервере ничего туда не несёт
                continue
            if not parts[2].startswith(SENT_REFS) or parts[0].startswith(KEPT_LOCAL):
                refs.append("%s → %s" % (parts[0], parts[2]))
                continue
            paths |= sent_paths(parts[1], parts[3], root)
            if rx:
                scan_range(rx, parts[1], parts[3], root, hits)
    else:
        paths = tree_paths("HEAD", root)
        if rx:
            scan_tree(rx, "HEAD", root, hits)
            scan_messages(rx, ["HEAD"], root, hits)
    odd = sorted(p for p in paths - allowed_files(root) if unusual_path(p))
    if refs:
        print("Отправка остановлена: на GitHub уходят только ветки и теги, а не служебные ссылки (в них бывает старая "
              "история). Не используй --mirror:")
        for r in refs:
            print("  - " + r)
    if odd:
        print("Отправка остановлена: файлы не похожи на части системы:")
        for p in odd:
            print("  - " + p)
        print("Убери файл из всех уходящих коммитов. Он действительно часть системы и прочитан — впиши путь строкой в "
              "локальный %s." % ALLOW_FILES)
    if hits:
        print("Данные проектов в том, что уходит на GitHub — отправка остановлена:")
        for h in sorted(set(hits)):
            print("  - " + h)
        print("Замени нейтральным примером (правка файла или git commit --amend) и отправь снова.")
    if refs or odd or hits:
        return 1
    if not rx:
        print("Слов для проверки нет: tasks/*/private.txt, tasks/*/closed-web.txt и .publish-stopwords пусты.")
        return 0
    print("Слов из списков не найдено (в списке: %d). Это не значит, что данных нет: добавленное читает человек — "
          "python3 scripts/check_publish.py --added." % len(rx))
    return 0


if __name__ == "__main__":
    sys.exit(main())
