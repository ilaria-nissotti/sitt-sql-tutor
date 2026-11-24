"""Few-shot: show the LLM worked examples of good hints before the real case.

The examples are hand-written on the *SwissData* practice database, so they
never overlap with the evaluation set (Fund Manager Awards database). That way
an example can't give away the answer to an evaluation task.

To improve this strategy, edit or add entries in EXAMPLES.
"""

from sitt.strategies.common import SYSTEM_RULES, HintContext, describe_case

NAME = "few_shot"
DESCRIPTION = "Rules + 3 hand-written example hints (SwissData DB) + the student's attempt."

INCLUDE_SOLUTION = True

# How much of the database schema to send: "relevant" (fewest tokens), "compact", "full" or "none".
SCHEMA = "relevant"

# Each example: an exercise, a wrong query, what the checker said, and a good hint.
EXAMPLES = [
    {
        "exercise": "List all customers and the number of orders they placed, "
                    "including customers without any order.",
        "query": "SELECT c.company_name, COUNT(*) FROM customers c "
                 "JOIN orders o ON c.customer_id = o.customer_id GROUP BY c.company_name",
        "check": "Checker verdict: wrong_result\nRows expected: 7, rows returned by the student: 6\n"
                 "Examples of rows the student's query is MISSING:\n  ('Bergbau Holding', 0)",
        "hint": "Your grouping and counting are on the right track. But look at the customer that is "
                "missing from your result: it has no orders at all. Think about what your type of "
                "join does with rows that have no partner in the other table.",
    },
    {
        "exercise": "Show the average salary per department, but only for departments with more "
                    "than two employees.",
        "query": "SELECT department, AVG(salary_chf) FROM employees "
                 "WHERE COUNT(*) > 2 GROUP BY department",
        "check": "Checker verdict: error\nChecker message: Error: misuse of aggregate: COUNT()",
        "hint": "The error comes from where you put the condition on COUNT(*). WHERE filters single "
                "rows before any groups exist, so it can't count anything yet. Which clause filters "
                "whole groups after they have been formed?",
    },
    {
        "exercise": "Find all employees whose salary is not yet recorded (NULL).",
        "query": "SELECT first_name, last_name FROM employees WHERE salary_chf = NULL",
        "check": "Checker verdict: wrong_result\nRows expected: 1, rows returned by the student: 0",
        "hint": "Your query runs but finds nobody, although one salary is missing. In SQL, comparing "
                "anything with NULL using = is never true, not even NULL = NULL. Look up the special "
                "operator SQL provides for testing missing values.",
    },
]


def _example_turns() -> list[dict]:
    """Turn EXAMPLES into alternating user/assistant messages."""
    turns = []
    for ex in EXAMPLES:
        turns.append({"role": "user", "content":
                      f"## Exercise\n{ex['exercise']}\n\n## Student's query\n```sql\n{ex['query']}\n```"
                      f"\n\n## Automatic check\n{ex['check']}\n\nWrite the hint now. Reply with the hint only."})
        turns.append({"role": "assistant", "content": ex["hint"]})
    return turns


def build_messages(ctx: HintContext) -> list[dict]:
    return [
        {"role": "system", "content": SYSTEM_RULES
            + "\n\nThe first conversations are examples of good hints on a different database."},
        *_example_turns(),
        {"role": "user", "content": describe_case(ctx, include_solution=INCLUDE_SOLUTION, schema=SCHEMA)
                                    + "\n\nWrite the hint now. Reply with the hint only."},
    ]
