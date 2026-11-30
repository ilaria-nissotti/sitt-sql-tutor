"""Few-shot with examples of the mistakes small models get wrong.

The original few_shot examples cover LEFT JOIN, HAVING and NULL. Llama 8B
mostly failed on other things: integer division, LIMIT with ties, conditions
checked per row instead of per group, COUNT without DISTINCT and wrong join
columns. These examples show good hints for exactly those mistakes, in the
"name the part, explain, ask" style.

Like few_shot, all examples use the SwissData practice database, so they never
overlap with the evaluation set (Fund Manager Awards).
"""

from sitt.strategies._improved import STRICT_RULES, clean_plain
from sitt.strategies.common import HintContext, describe_case

NAME = "few_shot_misconceptions"
DESCRIPTION = "Few-shot with 5 examples of typical mistakes (integer division, ties, per-row vs per-group, ...)."
GROUP = "improved"

INCLUDE_SOLUTION = True
SCHEMA = "relevant"

EXAMPLES = [
    {
        "exercise": "For each product, show the average quantity per order line (2 decimals).",
        "query": "SELECT product_id, ROUND(SUM(quantity) / COUNT(*), 2) FROM order_items GROUP BY product_id",
        "check": "Checker verdict: wrong_result\nExamples of rows the student's query returns but SHOULD NOT:\n"
                 "  (3, 2.0)\nExamples of rows the student's query is MISSING:\n  (3, 2.5)",
        "hint": "Look at `SUM(quantity) / COUNT(*)`: both sides are whole numbers, and in SQLite dividing two "
                "whole numbers cuts off the decimals before ROUND even runs. How could you make sure the "
                "division is done with decimal numbers?",
    },
    {
        "exercise": "Show the three best-paid employees. If several employees tie for third place, show all of them.",
        "query": "SELECT first_name, last_name, salary_chf FROM employees ORDER BY salary_chf DESC LIMIT 3",
        "check": "Checker verdict: wrong_result\nRows expected: 4, rows returned by the student: 3",
        "hint": "Look at `LIMIT 3`: it always stops after exactly three rows, even if the next employee earns "
                "the same as the third. How could you describe \"third place\" as a salary value instead of "
                "a number of rows?",
    },
    {
        "exercise": "List the customers that have never had an order with status 'cancelled'.",
        "query": "SELECT DISTINCT c.company_name FROM customers c JOIN orders o ON o.customer_id = c.customer_id "
                 "WHERE o.status <> 'cancelled'",
        "check": "Checker verdict: wrong_result\nRows expected: 4, rows returned by the student: 6\n"
                 "Examples of rows the student's query returns but SHOULD NOT:\n  ('Alpine Retail AG',)",
        "hint": "Look at `o.status <> 'cancelled'`: it checks each order on its own, so a customer with one "
                "cancelled and one completed order still shows up through the completed one. How can you check "
                "a condition across all orders of a customer at once?",
    },
    {
        "exercise": "For each customer, show how many different products they have bought.",
        "query": "SELECT o.customer_id, COUNT(oi.product_id) FROM orders o "
                 "JOIN order_items oi ON oi.order_id = o.order_id GROUP BY o.customer_id",
        "check": "Checker verdict: wrong_result\nExamples of rows the student's query returns but SHOULD NOT:\n"
                 "  (2, 7)\nExamples of rows the student's query is MISSING:\n  (2, 4)",
        "hint": "Look at `COUNT(oi.product_id)`: it counts every order line, so a product bought in three "
                "orders is counted three times. How can you make COUNT count each product only once?",
    },
    {
        "exercise": "List every order with the last name of the employee who handled it.",
        "query": "SELECT o.order_id, e.last_name FROM orders o JOIN employees e ON e.emp_id = o.customer_id",
        "check": "Checker verdict: wrong_result\nRows expected: 12, rows returned by the student: 9",
        "hint": "Look at `e.emp_id = o.customer_id`: it matches an employee number with a customer number, "
                "so the pairs are accidental. Which column of orders says who handled the order?",
    },
]


def _example_turns() -> list[dict]:
    turns = []
    for ex in EXAMPLES:
        turns.append({"role": "user", "content":
                      f"## Exercise\n{ex['exercise']}\n\n## Student's query\n```sql\n{ex['query']}\n```"
                      f"\n\n## Automatic check\n{ex['check']}\n\nWrite the hint now. Reply with the hint only."})
        turns.append({"role": "assistant", "content": ex["hint"]})
    return turns


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": STRICT_RULES
            + "\n\nThe first conversations are examples of good hints on a different database. Note how each "
              "hint quotes the wrong part of the student's query, explains what it does, and asks a question."},
        *_example_turns(),
        {"role": "user", "content": describe_case(ctx, include_solution=INCLUDE_SOLUTION, schema=SCHEMA)
                                    + "\n\nWrite the hint now. Reply with the hint only."},
    ]


def extract_hint(reply: str) -> str:
    return clean_plain(reply)
