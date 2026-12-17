"""Tests add_feedback() against real orders from shopease.db, one order per available status.

Run:  python feedback_test.py
Needs the orders data (python generate_data.py). The test saves feedback with unique marker
text and deletes those rows again, so unrelated data is left as it was.
"""
from datetime import datetime

from db import init_db, query, transaction
import tools

BLOCKED = ("processing", "shipped")                 # the only statuses that cannot give feedback
INVALID_IDS = ["ORD-00000", "ORD-99999", "not-an-order", ""]
FEEDBACK_TEXTS = [f"Feedback for a {status} order" for status in
                  ("cancelled", "delivered", "processing", "returned", "shipped")]


def check(label, actual, expected):
    assert actual == expected, f"{label}: expected {expected!r}, got {actual!r}"


def saved_rows(order_id=None):
    """Feedback rows written by this test (optionally for one order)."""
    placeholders = ", ".join("?" for _ in FEEDBACK_TEXTS)
    sql, params = f"SELECT * FROM feedback WHERE feedback IN ({placeholders})", FEEDBACK_TEXTS
    if order_id is not None:
        sql, params = sql + " AND order_id = ?", params + [order_id]
    return query(sql, params)


def delete_test_rows():
    with transaction() as conn:
        placeholders = ", ".join("?" for _ in FEEDBACK_TEXTS)
        conn.execute(f"DELETE FROM feedback WHERE feedback IN ({placeholders})",
                     FEEDBACK_TEXTS)


def pick_one_order_per_status():
    rows = query("SELECT status, MIN(order_id) AS order_id FROM orders GROUP BY status ORDER BY status")
    return {row["status"]: row["order_id"] for row in rows}


def test_each_status(orders):
    for status, order_id in orders.items():
        text = f"Feedback for a {status} order"
        result = tools.add_feedback(order_id, 4, text)
        rows = saved_rows(order_id)

        if status in BLOCKED:                       # rejected: error returned and nothing saved
            assert "error" in result, f"{status}: expected an error, got {result}"
            check(f"{status} status in result", result["status"], status)
            assert status in result["error"], f"{status}: message should name the status: {result['error']}"
            check(f"{status} rows saved", len(rows), 0)
            print(f"{status:<10} order {order_id}: rejected, nothing saved")
        else:                                       # accepted: success returned and one row saved
            check(f"{status} success", result.get("success"), True)
            check(f"{status} rows saved", len(rows), 1)
            row = rows[0]
            check(f"{status} saved fields",
                  (row["order_id"], row["rating"], row["feedback"]),
                  (order_id, 4, text))
            datetime.fromisoformat(row["created_at"])     # created_at must be a real timestamp
            print(f"{status:<10} order {order_id}: accepted, row saved")


def test_invalid_orders():
    before = len(saved_rows())
    for bad_id in INVALID_IDS:
        result = tools.add_feedback(bad_id, 5, "This order does not exist")
        if bad_id.strip():
            assert "error" in result and "not found" in result["error"], f"{bad_id!r}: got {result}"
        else:
            check("missing order ID", result.get("error"), "An order ID is required.")
    check("rows saved for invalid ids", len(saved_rows()), before)
    print(f"invalid order IDs ({len(INVALID_IDS)} tried): all rejected, nothing saved")


def test_tool_call_with_email_and_ticket():
    orders = query(
        "SELECT o.order_id FROM orders o "
        "WHERE o.status NOT IN ('processing', 'shipped') "
        "AND NOT EXISTS (SELECT 1 FROM feedback f WHERE f.order_id = o.order_id) "
        "ORDER BY o.order_id LIMIT 1"
    )
    assert orders, "No eligible order without feedback is available for the tool integration test."
    order_id = orders[0]["order_id"]
    ticket_id = tools.create_ticket("Feedback integration test", category="feedback")["ticket_id"]
    try:
        result = tools.run_tool(
            "add_feedback",
            {"order_id": order_id, "email": "ignored@example.com", "rating": 5,
             "feedback": "Feedback tool integration test"},
            ticket_id,
        )
        check("tool call success", result.get("success"), True)
        duplicate = tools.run_tool(
            "add_feedback", {"order_id": order_id, "rating": 4}, ticket_id)
        assert "error" in duplicate and "already been submitted" in duplicate["error"], duplicate
        ticket = query("SELECT order_id, customer_id, status FROM tickets WHERE ticket_id = ?",
                       [ticket_id])[0]
        check("ticket linked fields",
              (ticket["order_id"], ticket["customer_id"], ticket["status"]),
              (order_id, query("SELECT customer_id FROM orders WHERE order_id = ?", [order_id])[0]["customer_id"],
               "closed"))
        print("tool call with stale email argument: accepted and ticket linked")
    finally:
        with transaction() as conn:
            conn.execute("DELETE FROM feedback WHERE order_id = ? AND feedback = ?",
                         (order_id, "Feedback tool integration test"))
            conn.execute("DELETE FROM tickets WHERE ticket_id = ?", (ticket_id,))


def main():
    init_db()               # adds the feedback table from SCHEMA if the database was made before it existed
    delete_test_rows()      # start clean in case an earlier run was interrupted
    try:
        orders = pick_one_order_per_status()
        for status in BLOCKED:
            assert status in orders, f"No {status} order in the database. Run python generate_data.py first."

        test_each_status(orders)
        test_invalid_orders()
        test_tool_call_with_email_and_ticket()

        accepted = [s for s in orders if s not in BLOCKED]
        check("total rows saved", len(saved_rows()), len(accepted))
        print(f"\nstatuses tested: {', '.join(orders)}")
        print("ALL CHECKS PASSED")
    finally:
        delete_test_rows()


if __name__ == "__main__":
    main()
