"""SITT - SQL Intelligent Tutoring Tool.

Package layout:

    paths.py      locations of config/, data/, output/
    database.py   practice databases (structure in code, rows from Excel), sandboxed copies
    checker.py    compares a student's query with the correct one (no LLM)
    tasks.py      loads tasks and typical wrong answers from the Excel workbooks
    llm.py        talks to the LLM chosen in config/models.toml
    hints.py      builds a hint with a prompting strategy and checks it for leaks
    strategies/   one file per prompting strategy (zero_shot, few_shot, ...)
"""

__version__ = "0.1.0"
