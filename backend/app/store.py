"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS
from app.crew.seed_data import CREW_COLLECTIONS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            seed_rows = [
                (name, json.dumps(rows, ensure_ascii=False))
                for name, rows in SEED_ROWS.items()
            ]
            # 班组可兑现排期锁定的领域集合与示例场景随库一起初始化。
            seed_rows.extend(
                (name, json.dumps(rows, ensure_ascii=False))
                for name, rows in CREW_COLLECTIONS.items()
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                seed_rows,
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    @contextmanager
    def edit_many(self, modules):
        """一个 SQLite 事务内同时装载并写回多个集合，保证跨集合领域操作原子。"""
        names = list(modules)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            collections = {name: self.read(db, name) for name in names}
            token = self.active.set((db, "__many__", collections))
            try:
                yield collections
                for name, records in collections.items():
                    db.execute(
                        "INSERT INTO modules(name, records) VALUES (?, ?) "
                        "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                        (name, json.dumps(records, ensure_ascii=False)),
                    )
            finally:
                self.active.reset(token)

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                # crew_* 是班组锁定领域的内部集合，不作为 18 个业务模块上墙。
                if key.startswith("crew_"):
                    continue
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
