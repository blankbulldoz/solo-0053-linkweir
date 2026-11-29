import re


class InputError(ValueError):
    """A request violates a documented model boundary."""


def record(value, label):
    if not isinstance(value, dict):
        raise InputError(f"{label} 必须是对象")
    return value


def entries(value, label, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise InputError(f"{label} 必须为数组，最多 {limit} 项")
    return value


def code(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", value):
        raise InputError(f"{label} 需要由字母、数字、连字符或下划线组成")
    return value


def text(value, label):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 72 or any(ord(c) < 32 for c in value):
        raise InputError(f"{label} 必须为 1–72 个可显示字符")
    return value.strip()


def integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise InputError(f"{label} 必须为 {low}–{high} 的整数")
    return value


def reference(value, label, allowed):
    result = code(value, label)
    if result not in allowed:
        raise InputError(f"{label} 引用了不存在的对象 {result}")
    return result


def unique(items, label):
    ids = {item['id'] for item in items}
    if len(ids) != len(items):
        raise InputError(f"{label} ID 不能重复")
    return ids
