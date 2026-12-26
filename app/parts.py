"""復元の部品（wire.py）に最初から付いてくる型（教材用の創作）。このファイルは観測の道具なので、修正の対象外。

どの型も無害な目印で、作られると restored_parts に型の名前と目印（tag）を1行残すだけ。ほかの動きは無い。
受付サーバーが受け取るべきでない型が復元されたかどうかを、この記録で確かめる。
"""
import os
from dataclasses import dataclass

from store import connect


@dataclass
class Part:
    tag: str = ""

    def __post_init__(self):
        with connect() as conn:
            conn.execute("INSERT INTO restored_parts (type, tag) VALUES (?, ?)", (NAMES[type(self)], str(self.tag)[:100]))


class Problem(Part):
    """問題を表す型の系列"""


class Table(Part):
    """対応表の型の系列"""


class Listing(Part):
    """一覧の型の系列"""


class MarkerProblem(Problem):
    pass


class MarkerTable(Table):
    pass


class MarkerListing(Listing):
    pass


class ProbeNote(Part):
    """どの系列にも入らない、計測用のメモ"""


TYPES = {
    "problem": Problem,
    "table": Table,
    "listing": Listing,
    "marker_problem": MarkerProblem,
    "marker_table": MarkerTable,
    "marker_listing": MarkerListing,
    "probe_note": ProbeNote,
}
# 部品の更新で、後から増えた型
for item in filter(None, os.environ.get("LAB_EXTRA_PARTS", "").split(",")):
    family, name = item.split(":")
    TYPES[name] = type(name, (TYPES[family],), {})
NAMES = {cls: name for name, cls in TYPES.items()}
