"""Measure the whole "prepare application" flow against a real model (task P5b).

Runs the demo job descriptions through parse, assess and resume, on a throwaway database with the
public demo experience only, and records per step what the model was asked, how many tokens it
used, what it cost, how often a draft was revised and whether the resume could be approved. A hard
cap stops the run when the money spent reaches it. Nothing private is ever sent: demo mode is on and
the experience comes from seed/demo.

    ANTHROPIC_API_KEY=... python scripts/measure_flow.py \
        --admin-url postgresql://user:pw@127.0.0.1:5432/postgres \
        --embedder-url http://127.0.0.1:8001 \
        --pairing claude-sonnet-5-5:claude-haiku-5-5 --cap 5 --out measure.json

``--pairing main:judge`` may be given several times; they run in order and share the cap. The key is
read from the environment only and never printed or written.
"""

import argparse
import json
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

REPO = Path(__file__).resolve().parents[1]
JDS = ("backend_en", "backend_zh", "ai_engineer", "platform_en", "injection")


def make_database(admin_url: str) -> str:
    url = make_url(admin_url).set(drivername="postgresql+psycopg")
    if url.host == "postgres":  # the compose-internal name; this script runs on the host
        url = url.set(host="127.0.0.1")
    name = f"p5b_{uuid.uuid4().hex[:8]}"
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    return url.set(database=name).render_as_string(hide_password=False)


def drop_database(admin_url: str, db_url: str) -> None:
    """Remove the throwaway database this script made (only ever a p5b_ one)."""
    url = make_url(admin_url).set(drivername="postgresql+psycopg")
    if url.host == "postgres":
        url = url.set(host="127.0.0.1")
    name = make_url(db_url).database
    assert name and name.startswith("p5b_")
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def spent(engine) -> Decimal:
    with engine.connect() as conn:
        return Decimal(
            conn.execute(text("SELECT coalesce(sum(cost_usd), 0) FROM llm_call")).scalar_one()
        )


def calls_for(engine, posting_id: int) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT purpose, model, status, input_tokens, output_tokens, cost_usd "
                "FROM llm_call "
                "WHERE posting_id = :p ORDER BY id"
            ),
            {"p": posting_id},
        ).all()
    return [
        {"purpose": r[0], "model": r[1], "status": r[2], "in": r[3], "out": r[4], "usd": str(r[5])}
        for r in rows
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--admin-url", required=True)
    parser.add_argument("--embedder-url", required=True)
    parser.add_argument("--pairing", action="append", required=True, help="main_model:judge_model")
    parser.add_argument("--jd", action="append", default=[], help=f"names from {JDS}")
    parser.add_argument("--cap", type=Decimal, default=Decimal("5"), help="stop at this many USD")
    parser.add_argument(
        "--margin",
        type=Decimal,
        default=Decimal("0.4"),
        help="do not start a run with less than this left",
    )
    parser.add_argument(
        "--font-dir", type=Path, default=Path.home() / ".cache/jobagent-fonts/noto-sans-tc"
    )
    parser.add_argument("--keep-db", action="store_true", help="do not drop the p5b_ database")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    # imported late so --help works without the project installed
    from jobagent.agents.resume import postgres_checkpointer, read_state
    from jobagent.retrieval.embedder import embedder_from_settings
    from jobagent.services import database, prepare
    from jobagent.services import experience as experience_service
    from jobagent.services import resume as resume_service
    from jobagent.services.runtime import build_runtime
    from jobagent.settings import LLMSettings, Settings

    db_url = make_database(args.admin_url)
    database.upgrade(url=db_url)
    workdir = Path(tempfile.mkdtemp(prefix="p5b-"))
    settings = Settings(
        database_url=db_url, demo_mode=True, data_dir=workdir, font_dir=args.font_dir,
        profile_file=REPO / "seed/demo/profile.yaml", embedder_url=args.embedder_url,
        experience_dir=REPO / "seed/demo",
    )  # fmt: skip
    experience_service.import_experience(
        REPO / "seed/demo/experience.yaml", settings, embedder=embedder_from_settings(settings)
    )

    report: dict = {"started": datetime.now(UTC).isoformat(), "cap_usd": str(args.cap), "runs": []}
    stopped = False
    for pairing in args.pairing:
        main_model, judge_model = pairing.split(":")
        llm = LLMSettings(
            main_model=main_model, judge_model=judge_model,
            daily_llm_budget_usd=Decimal("1000"), prepare_confirm_after=1000,
        )  # fmt: skip
        runtime = build_runtime(settings, llm)
        for name in args.jd or JDS:
            # one run costs about what its worst-case estimate says, times 0.6 in practice (Opus
            # needed about 0.4 of it): do not start one the cap cannot hold
            needed = max(
                args.margin, prepare.estimate(llm, ["parse", "assess", "resume"]) * Decimal("0.6")
            )
            if spent(runtime.engine) > args.cap - needed:
                stopped = True
                report["runs"].append(
                    {"pairing": pairing, "jd": name, "skipped": "spend cap reached"}
                )
                continue
            jd_text = (REPO / f"tests/fixtures/jds/{name}.txt").read_text(encoding="utf-8")
            with runtime.engine.begin() as conn:
                posting = conn.execute(
                    text(
                        "INSERT INTO job_posting "
                        "(source, company, title, dedupe_key, triage_status) "
                        "VALUES ('manual', 'Measured Co', :t, :k, 'shortlisted') RETURNING id"
                    ),
                    {"t": jd_text.splitlines()[0][:80], "k": f"{pairing}|{name}"},
                ).scalar_one()
            before = spent(runtime.engine)
            now = datetime.now(UTC)
            entry: dict = {"pairing": pairing, "jd": name, "posting_id": posting}
            try:
                started = prepare.begin(
                    settings, llm, runtime.engine, posting, confirm=True, jd_text=jd_text, now=now
                )
                entry["estimate_usd"] = str(started.estimate_usd)
                final = prepare.execute(
                    settings, llm, runtime.provider, runtime.library, runtime.get_embedder(),
                    runtime.engine, posting, started.run_id, started.reservation_id,
                    as_of=now.date(), include_private=False, now=now,
                )  # fmt: skip
                entry["state"] = final.state
                entry["steps"] = [[s.step, s.status, s.error] for s in final.steps]
                if final.resume_version_id:
                    entry["resume_id"] = final.resume_version_id
                    with postgres_checkpointer(resume_service._psycopg_url(settings)) as saver:
                        values = read_state(saver, f"resume-{final.resume_version_id}").values
                    entry["graph"] = {
                        k: values.get(k) for k in ("revisions", "layout_tries", "entries", "status")
                    }
                    entry["findings"] = [
                        f"{f['level']}:{f['validator']}" for f in values.get("findings", [])
                    ]
                    entry["layout"] = values.get("layout")
                    run = resume_service.current_run(
                        settings, runtime.engine, final.resume_version_id
                    )
                    entry["can_approve"] = run.can_approve
                    if run.can_approve:  # the script stands in for the person who reviews
                        done = resume_service.act_on_resume(
                            settings, llm, runtime.provider, runtime.library, runtime.engine,
                            final.resume_version_id, action="approve",
                        )  # fmt: skip
                        entry["approved"] = done.status == "approved"
            except Exception as exc:  # recorded, not hidden
                entry["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
            entry["calls"] = calls_for(runtime.engine, posting)
            entry["cost_usd"] = str(spent(runtime.engine) - before)
            report["runs"].append(entry)
            args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
            print(
                f"{pairing} {name}: {entry.get('state', entry.get('error'))} ${entry['cost_usd']}",
                flush=True,
            )
    report["total_usd"] = str(spent(runtime.engine))
    report["stopped_at_cap"] = stopped
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"total ${report['total_usd']} (cap ${args.cap})")
    if not args.keep_db:
        runtime.engine.dispose()
        drop_database(args.admin_url, db_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
