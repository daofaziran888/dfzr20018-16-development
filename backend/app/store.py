"""Durable module records; a write transaction holds its snapshot through validation.

Provides cross-module reference checking for data integrity across the 18 business modules.
"""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from app.seed import SEED_ROWS

# 同车批量装车的内部运行期集合：不对外作为独立业务模块展示，
# 由 app.services.loading 统一维护其状态流转。
RUNTIME_COLLECTIONS = frozenset({"loading_batch", "loading_receipt", "carrier_order"})

# Cross-module reference integrity map: (source_module, ref_field) -> target_module
_CROSS_REFS: dict[str, dict[str, str]] = {
    "cultivation": {"关联地块": "plot"},
    "pesticide": {"关联地块": "plot"},
    "fertilizer": {"关联地块": "plot"},
    "irrigation": {"关联地块": "plot"},
    "growth": {"关联地块": "plot"},
    "harvest": {"关联地块": "plot", "种源编号": "seed_source"},
    "processing": {"关联采收批次": "harvest"},
    "quality_test": {"关联采收批次": "harvest", "关联加工批次": "processing"},
    "warehouse": {"关联检测报告": "quality_test"},
    "trace_code": {"关联仓储批次": "warehouse", "关联检测报告": "quality_test"},
    "purchase": {"关联仓储批次": "warehouse"},
    "shipment": {"关联订单": "purchase", "关联仓储批次": "warehouse"},
    "return_order": {"关联发运单": "shipment", "关联订单": "purchase"},
    "annual_output": {"关联采收批次": "harvest", "关联地块": "plot"},
}


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def transaction(self):
        """跨模块根事务：一次业务可同时回写多个模块/运行期集合。

        已在事务中时作为嵌套区段直接复用外层快照，不重复加锁，
        由最外层统一把全部被改动集合写回 modules 表。
        """
        existing = self.active.get()
        if existing is not None:
            yield
            return
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            snapshots: dict[str, list] = {}

            def snapshot_for(module):
                if module not in snapshots:
                    snapshots[module] = self.read(db, module)
                return snapshots[module]

            token = self.active.set((db, None, snapshots, snapshot_for))
            try:
                yield
                for module, records in snapshots.items():
                    encoded = json.dumps(records, ensure_ascii=False)
                    cursor = db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (encoded, module),
                    )
                    if cursor.rowcount == 0:
                        # 运行期首次出现的集合：modules 表中尚无该行。
                        db.execute("INSERT INTO modules VALUES (?,?)", (module, encoded))
            finally:
                self.active.reset(token)

    @contextmanager
    def edit(self, module):
        active = self.active.get()
        if active is not None and len(active) == 4:
            # 已在跨模块根事务中：复用同一快照，提交由根事务负责。
            db, _root, snapshots, snapshot_for = active
            records = snapshot_for(module)
            token = self.active.set((db, module, records))
            try:
                yield
            finally:
                self.active.reset(active)
            return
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
        # 运行期新增集合（如装车批、回执、承运单）首次访问时按空表处理。
        return json.loads(row[0]) if row else []

    def module_names(self):
        # 仅暴露 18 个种子业务模块；运行期集合（装车批/回执/承运单）由专用服务管理。
        return sorted(name for name in SEED_ROWS if name not in RUNTIME_COLLECTIONS)

    def rows(self, module):
        active = self.active.get()
        if active:
            if len(active) == 4:
                db, _root, snapshots, snapshot_for = active
                if module in snapshots:
                    return snapshots[module]
                return snapshot_for(module)
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def find_by_field(self, module: str, field: str, value: str) -> dict[str, Any] | None:
        """Find a record in a module by a specific field value."""
        rows = self.rows(module)
        for row in rows:
            if str(row.get(field, "")) == str(value):
                return row
        return None

    def validate_cross_ref(self, module: str, values: dict[str, Any]) -> list[str]:
        """Validate that cross-module reference fields point to existing records."""
        errors = []
        refs = _CROSS_REFS.get(module, {})
        for field, target_module in refs.items():
            ref_value = values.get(field)
            if ref_value and isinstance(ref_value, str) and ref_value.strip():
                target = self.find_by_field(target_module, "登记编号", ref_value)
                if target is None:
                    errors.append(f"{field}={ref_value} 在 {target_module} 模块中不存在")
        return errors

    def get_cross_ref_targets(self, module: str) -> dict[str, str]:
        """Get the cross-reference targets for a given module."""
        return _CROSS_REFS.get(module, {})

    def get_referencing_modules(self, target_module: str) -> list[tuple[str, str]]:
        """Find all modules and fields that reference the given target module."""
        result = []
        for src_module, refs in _CROSS_REFS.items():
            for field, tgt in refs.items():
                if tgt == target_module:
                    result.append((src_module, field))
        return result

    def modules_exist(self, *names: str) -> dict[str, bool]:
        """Check whether each named module has any records."""
        result = {}
        for name in names:
            result[name] = len(self.rows(name)) > 0
        return result

    def query_cross_module(self, source_module: str, source_id: int,
                           target_module: str, link_field: str) -> list[dict[str, Any]]:
        """Query records in target_module that reference the given source entry via link_field.

        For example: find all harvest records that reference a specific plot.
        """
        source_entry = self.find(source_module, source_id)
        if source_entry is None:
            return []
        source_id_value = source_entry.get("登记编号") or str(source_entry.get("id", ""))
        target_rows = self.rows(target_module)
        return [row for row in target_rows
                if str(row.get(link_field, "")) == str(source_id_value)]

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for name, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                if name in RUNTIME_COLLECTIONS:
                    continue
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=name,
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
