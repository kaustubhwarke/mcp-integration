#!/usr/bin/env python
"""Seed the sandbox with sample job descriptions and resumes.

Idempotent: safe to run repeatedly. Useful for a clean demo or a fresh checkout.

    python scripts/seed_data.py [--root ./data]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

JOB = """# Senior Backend Engineer — Payments Platform

Build and scale distributed, event-driven payment services. Stack: Python and Go on
AWS, PostgreSQL, and Kafka. Own services end to end with strong observability and
idempotency. 5+ years backend experience; payments/ledger background a plus.
"""

RESUMES: dict[str, str] = {
    "alice_backend.md": """# Alice Nguyen — Senior Backend Engineer
7 years Python and Go building distributed payment/ledger systems on AWS EKS, Kafka
reconciliation pipelines, PostgreSQL schema/query optimisation, gRPC + REST APIs,
Terraform IaC, idempotency, and full observability (metrics/tracing/logs).
""",
    "bob_frontend.md": """# Bob Carter — Frontend Engineer
6 years React, TypeScript, CSS, Redux, GraphQL, Webpack, WCAG accessibility and design
systems. Improved Core Web Vitals and shipped a cross-product component library.
""",
}

CAROL = {
    "name": "Carol Mendes",
    "title": "Platform / Backend Engineer",
    "skills": ["Python", "Go", "Kafka", "PostgreSQL", "AWS", "EKS", "Terraform", "gRPC", "observability"],
    "experience": [
        {
            "company": "StreamScale",
            "highlights": [
                "Async Kafka data pipelines in Python at billions of events",
                "PostgreSQL analytics schemas; AWS EKS with Terraform + CI/CD",
                "Prometheus metrics and OpenTelemetry tracing",
            ],
        }
    ],
}


def main() -> None:
    ap = argparse.ArgumentParser(description="Seed sample resumes and a job description.")
    ap.add_argument("--root", default="./data", help="sandbox root")
    args = ap.parse_args()

    root = Path(args.root)
    (root / "jobs").mkdir(parents=True, exist_ok=True)
    (root / "resumes").mkdir(parents=True, exist_ok=True)

    (root / "jobs" / "backend_engineer.md").write_text(JOB, encoding="utf-8")
    for name, text in RESUMES.items():
        (root / "resumes" / name).write_text(text, encoding="utf-8")
    (root / "resumes" / "carol_platform.json").write_text(json.dumps(CAROL, indent=2), encoding="utf-8")

    print(f"Seeded job + {len(RESUMES) + 1} resumes under {root.resolve()}")


if __name__ == "__main__":
    main()
