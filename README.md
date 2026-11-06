# SITT: SQL Intelligent Tutoring Tool

SITT is an AI-powered tutor that helps students learn SQL. Instead of giving students the answer, it gives them hints that guide them to their own solution.

> **Status:** Work in progress. This project is being developed as a group project for the UZH course *Prompt Engineering: Innovation through Generative AI* (Prof. Dr. Thiemo Wambsganss, autumn 2026).

## Why SITT?

In our interviews with 7 students and 5 experts at the University of Zurich, students rated their own SQL skills low (4.6/10 on average), and most expected to need SQL in their future work. Students also learn in very different ways, and many study mainly right before exams.

SITT is designed around these findings.

## What SITT will do

SITT is built on three pillars:

- **Theory:** Short concept explanations and visual walkthroughs of how a query is built (planned).
- **Tasks:** New practice examples until the student understands the topic. Hints guide students step by step, and feedback helps them fix their query without revealing the solution (core feature, in development).
- **Gamification:** Streaks and XP for regular practice, badges, and a leaderboard. XP rewards consistent practice and independent solving, not speed (planned).

SITT is built on UZH course material, including lecture slides, lecture videos, and exercises. Course content will only be used with permission.

## Design principles

- **Hints, not solutions.** The tutor guides students toward the answer and never writes the full correct query.
- **Practice over speed.** Rewards favour regular, independent practice.
- **Transparent evaluation.** Prompt variants and the hint quality are tested against a gold standard of ideal solutions before they reach students.

## Tech stack

To be finalised. Planned: a web interface, a connection to a large language model API for hints, and a sample database for checking student queries.

## Getting started

```bash
# Clone the repository
git clone <repository-url>
cd sitt-sql-tutor

# Install dependencies (once requirements.txt is added)
pip install -r requirements.txt
```

## Team

- Ilaria Nissotti Revel
- Linus Frick
- Louise Wille
- Anja Fischer

## Acknowledgements

Developed in the course *Prompt Engineering: Innovation through Generative AI* at the University of Zurich, under the supervision of Prof. Dr. Thiemo Wambsganss.
