#!/usr/bin/env python3
"""Какой адрес можно открывать: только http и https и только внешний. Общая проверка для add_source.py и хука
guard_writes.py.

Скрипт (resolve=True) смотрит, во что разрешается имя, и повторяет проверку на каждой переадресации. Хук
(resolve=False) в сеть не ходит: проверяет схему, имя и адрес, записанный числами. Это не изоляция сети: имя может
сменить адрес между проверкой и запросом, а переадресацию внутри curl эта проверка не видит.
"""
import ipaddress
import re
import socket
from urllib.parse import urlsplit

SCHEMES = ("http", "https")
LOCAL_NAMES = ("localhost", "localdomain")
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


def _internal(ip):
    ip = ipaddress.ip_address(ip.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return not ip.is_global or ip.is_multicast


def check_url(url, resolve=True):
    """Причина отказа или None."""
    try:
        parts = urlsplit(str(url).strip())
        host, port = (parts.hostname or "").rstrip(".").lower(), parts.port
    except ValueError:
        return "адрес не разбирается"
    if parts.scheme.lower() not in SCHEMES:
        return "открываются только адреса http и https"
    if not host:
        return "в адресе нет имени сайта"
    if "\\" in parts.netloc or parts.username is not None or parts.password is not None:
        return "в адресе логин, пароль или обратная черта"
    if host in LOCAL_NAMES or host.endswith(LOCAL_SUFFIXES):
        return "локальный или внутренний адрес"
    try:
        return "локальный или внутренний адрес" if _internal(host) else None
    except ValueError:
        pass  # не число — имя
    if "." not in host or re.fullmatch(r"(0x[0-9a-f]+|\d+)(\.(0x[0-9a-f]+|\d+))*", host):
        return "локальный или внутренний адрес"  # имя без точки и адрес в необычной числовой записи
    if not resolve:
        return None
    try:
        found = socket.getaddrinfo(host, port or 443, proto=socket.IPPROTO_TCP)
    except OSError as e:
        return "имя сайта не разрешается ({})".format(e)
    if any(_internal(item[4][0]) for item in found):
        return "имя сайта ведёт на локальный или внутренний адрес (бывает и из-за VPN с подменой адресов)"
    return None
