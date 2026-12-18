"""Standalone runnable demonstration of ChronoGraph durable checkpoints & Time-Travel Fork."""

from __future__ import annotations

import asyncio
import json

from chronograph.db.session import dispose_engine, get_session_factory, init_db
from chronograph.engine.orchestrator import DurableOrchestrator
from chronograph.seed import seed_workflows


async def main() -> None:
    db_url = "sqlite+aiosqlite:///:memory:"
    await init_db(db_url)
    factory = get_session_factory(db_url)
    orchestrator = DurableOrchestrator()

    try:
        async with factory() as session:
            await seed_workflows(session)

            # 1. Run high-risk PR workflow (pauses at human security gate)
            run = await orchestrator.start_and_run(
                session,
                "pr-security-review",
                {
                    "pr_number": 900,
                    "repository": "core/auth-gateway",
                    "files_changed": ["src/auth/jwt_middleware.py", "src/db/sql_queries.py"],
                    "dependencies_changed": ["pyjwt==2.9.0"],
                    "diff_summary": "Added raw SQL fallback in auth verification.",
                    "has_tests": False,
                },
            )
            print(f"[1] Parent run {run.run_id} -> status={run.status}")

            # 2. Approve and complete parent run
            completed = await orchestrator.approve_run(
                session,
                run.run_id,
                reviewer="principal-sec@chronograph.dev",
                comment="Reviewed and cleared for release.",
            )
            print(
                f"[2] Approved run {completed.run_id} -> status={completed.status}, "
                f"executed={completed.executed_steps}, replayed={completed.replayed_steps}"
            )

            # 3. Time-travel fork from risk_router with lowered composite_risk
            forked = await orchestrator.fork_run(
                session,
                source_run_id=completed.run_id,
                from_node_id="risk_router",
                state_patch={"composite_risk": 18},
            )
            forked_state = json.loads(forked.state_json)
            print(
                f"[3] Forked run {forked.run_id} (parent={forked.parent_run_id}) -> "
                f"status={forked.status}, replayed={forked.replayed_steps}, "
                f"executed={forked.executed_steps}, merge_decision={forked_state.get('merge_decision')}"
            )
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
