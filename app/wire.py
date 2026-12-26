"""自作の小さな復元の部品（教材用の創作）。JSON の {"type": 型の名前, "fields": {...}} から、Python のオブジェクトを作る。

型を作ってよいかは「許可」の並びで決める。後から足した許可ほど先に見て、最初に答えが出たものに従う。
  AllowFamily ：その型と、その下の型をすべて許す
  AllowTypes  ：並べた型だけを許す
  DenyAll     ：すべて拒否する。これより前に足した許可は、もう見られない
"""
import typing
from dataclasses import MISSING, fields

import parts

MAX_DEPTH = 20


class Refused(ValueError):
    """復元しない。理由は記録用で、値は含めない。"""


class AllowFamily:
    def __init__(self, base: type):
        self.base = base

    def decide(self, cls: type) -> bool | None:
        return True if issubclass(cls, self.base) else None


class AllowTypes:
    def __init__(self, classes):
        self.classes = frozenset(classes)

    def decide(self, cls: type) -> bool | None:
        return True if cls in self.classes else None


class DenyAll:
    def decide(self, cls: type) -> bool | None:
        return False


class Decoder:
    def __init__(self, types: dict[str, type]):
        self.types = {**parts.TYPES, **types}
        # この部品の初期設定。よく使われる系列を、最初から許している
        self.permissions = [AllowFamily(parts.Problem), AllowFamily(parts.Table), AllowFamily(parts.Listing)]

    def add_permission(self, permission) -> None:
        self.permissions.append(permission)

    def permitted(self, cls: type) -> bool:
        for permission in reversed(self.permissions):
            answer = permission.decide(cls)
            if answer is not None:
                return answer
        return False

    def decode(self, raw):
        return self._value(raw, None, 0)

    def _value(self, raw, declared: type | None, depth: int):
        if depth > MAX_DEPTH:
            raise Refused("too deep")
        if isinstance(raw, list):
            return [self._value(item, None, depth + 1) for item in raw]
        if not isinstance(raw, dict):
            return raw
        if "type" in raw:
            cls = self.types.get(raw["type"]) if isinstance(raw["type"], str) else None
            if cls is None or not self.permitted(cls):
                raise Refused(f"type not permitted: {str(raw['type'])[:60]!r}")
        elif declared is not None:
            # 欠陥（層1）：型の名前が無いときは、宣言された型を、許可を確かめずに作っている
            cls = declared
        else:
            raise Refused("type is missing")
        return self._build(cls, raw.get("fields", {}), depth)

    def _build(self, cls: type, values, depth: int):
        known = {f.name: f for f in fields(cls)}
        if not isinstance(values, dict) or not set(values) <= set(known):
            raise Refused("unknown field")
        if any(f.default is MISSING and name not in values for name, f in known.items()):
            raise Refused("missing field")
        hints = typing.get_type_hints(cls)
        return cls(**{name: self._value(v, self._declared(hints[name]), depth + 1) for name, v in values.items()})

    def _declared(self, hint) -> type | None:
        """宣言が復元できる型なら、その型を返す（X | None は X とみなす）。"""
        for candidate in (hint, *typing.get_args(hint)):
            if candidate in self.types.values():
                return candidate
        return None
