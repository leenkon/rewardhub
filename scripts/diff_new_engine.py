"""在桌面 points 库副本上按新引擎重算，输出新旧账目逐笔差异。不写回原库。"""
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

DESKTOP = Path(r"C:\Users\leenk\Desktop\points.db")


def snapshot(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT r.id, a.display_name AS child, COALESCE(s.name, r.title) AS item,
                  r.date, r.amount, r.quantity, r.source, r.item_kind, r.title
           FROM records r
           LEFT JOIN accounts a ON a.id = r.account_id
           LEFT JOIN score_items s ON s.id = r.item_id AND r.item_kind = 'earn'
           ORDER BY r.id"""
    ).fetchall()
    data = [dict(r) for r in rows]
    conn.close()
    return data


def main():
    tmp = tempfile.TemporaryDirectory()
    copy = Path(tmp.name) / "points.db"
    shutil.copy2(DESKTOP, copy)
    before = snapshot(copy)

    os.environ["DATA_DIR"] = tmp.name
    os.environ["DATABASE_PATH"] = str(copy)
    os.environ["ADMIN_USERNAME"] = "admin"
    os.environ["ADMIN_PASSWORD"] = "admin123"
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import app as A

    A.DATA_DIR = Path(tmp.name)
    A.DATABASE_PATH = copy
    A.init_db()

    # 新引擎：对每条数量录入所在窗口重排得分（模拟重算迁移）。
    with A.connection() as conn:
        qty_rows = conn.execute(
            """SELECT DISTINCT account_id, item_id, date FROM records
               WHERE item_kind = 'earn' AND quantity > 0 AND source IN ('earn','manual')"""
        ).fetchall()
        for row in qty_rows:
            candidate = conn.execute(
                "SELECT * FROM score_items WHERE direction = 'earn' AND id = ?", (row["item_id"],)
            ).fetchone()
            if candidate is not None and A.is_quantity(candidate):
                eff = A.effective_item(conn, "earn", candidate, row["account_id"])
                A.rebalance_quantity_window(conn, row["account_id"], eff, row["date"])
        # 全量自动结算：与 state_payload 首次访问一致，补齐所有已闭合窗口。
        child_ids = [int(r["id"]) for r in conn.execute("SELECT id FROM accounts WHERE role='child' AND active=1")]
        A.settle_target_rules(conn, child_ids, A.AUTO_SETTLE_UNITS)
        A.settle_streaks(conn, child_ids, A.AUTO_SETTLE_UNITS)

    after = snapshot(copy)
    before_by_id = {r["id"]: r for r in before}
    print(f"记录数：{len(before)} → {len(after)}")
    print("逐笔变化（仅列出 amount 变化的记录）：")
    changed = 0
    for row in after:
        old = before_by_id.get(row["id"])
        if old is None or old["amount"] != row["amount"]:
            changed += 1
            print(
                f"  id={row['id']} {row['child']} {row['item']} {row['date']} "
                f"qty={row['quantity']} amount: {old['amount'] if old else '(新)'} → {row['amount']}"
            )
    if not changed:
        print("  （无）")
    old_sum = sum(r["amount"] for r in before)
    new_sum = sum(r["amount"] for r in after)
    print(f"账目合计：{old_sum} → {new_sum}（净变化 {new_sum - old_sum:+d}）")
    conn = sqlite3.connect(copy)
    print(f"结算水位行数：{conn.execute('select count(*) from weekly_settlements').fetchone()[0]}")
    conn.close()


if __name__ == "__main__":
    main()
