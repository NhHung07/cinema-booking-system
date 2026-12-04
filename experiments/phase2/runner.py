import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tarfile
import time
from urllib.parse import urlsplit

import httpx
import psycopg
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError, TimeoutError as RedisTimeoutError
from sqlalchemy import create_engine, text

from experiments.phase2.collect import ResourceSampler, metric_delta
from experiments.phase2.config import (
    BOOKING_CLIENT_TIMEOUT_SECONDS, BOOKING_USER_PERIOD_SECONDS, BOOKING_VARIANTS,
    IDEMPOTENCY_PROFILES, KEYED_BOOKING_VARIANT, SEAT_HOLD_PROFILES, SEAT_HOLD_SCENARIOS, SEAT_LOCKING_VARIANT,
    SHOWTIME_LOCKING_VARIANT,
    PROFILES, RunSpec, build_matrix, variant_environment, variant_runtime,
)
from experiments.phase2.dataset import DatasetSpec, build_manifest, database_fingerprint, seed_database, verify_bookings
from experiments.phase2.environment import inspect_environment, preflight, write_json
from experiments.phase2.results import experiment_summary, summarize_booking_commits
from experiments.phase2.runtime import DatabaseAdmin, Processes, free_port, local_postgres, start_redis
from experiments.phase2.source import ROOT, source_files


def sqlalchemy_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


def migrate(url: str, log: Path):
    env = dict(os.environ, DATABASE_URL=sqlalchemy_url(url))
    with log.open("wb") as output:
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT,
                       env=env, check=True, stdout=output, stderr=subprocess.STDOUT)


def wait_ready(host: str, process, timeout: float = 30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("API exited before readiness; inspect api.log")
        try:
            if httpx.get(host + "/ready", timeout=.5, trust_env=False).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(.1)
    raise RuntimeError("API readiness timed out; inspect api.log")


def check_redis(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "redis" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"} or parsed.query or parsed.fragment:
        raise ValueError("Redis must be a loopback service without URL overrides")
    with Redis.from_url(url, socket_timeout=.1, socket_connect_timeout=.1) as client:
        deadline = time.monotonic() + 5
        while True:
            try:
                version = client.info("server")["redis_version"]
                if version.split(".")[0] != "7":
                    raise RuntimeError("Redis 7 is required")
                return version
            except (RedisConnectionError, RedisTimeoutError, OSError):
                if time.monotonic() >= deadline:
                    raise RuntimeError("Redis startup failed") from None
                time.sleep(.1)


@contextmanager
def api_server(url: str, variant: str, directory: Path, secret: str, namespace: str,
               redis_url: str | None = None, *, trace_commits: bool = False, api_root: Path = ROOT):
    processes = Processes()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        env = dict(os.environ, **variant_environment(variant, namespace))
        env.pop("BOOKING_COMMIT_TRACE_DIR", None)
        if trace_commits:
            trace = directory / "booking-commit-trace"
            trace.mkdir()
            env["BOOKING_COMMIT_TRACE_DIR"] = str(trace.resolve())
        metrics = directory / "metrics"
        metrics.mkdir()
        env.update(DATABASE_URL=sqlalchemy_url(url), JWT_SECRET_KEY=secret,
                   PROMETHEUS_MULTIPROC_DIR=str(metrics.resolve()))
        redis_pid = None
        workers, cache = variant_runtime(variant)
        if cache:
            if redis_url is None:
                redis_url, redis_pid = start_redis(processes, directory)
            version = check_redis(redis_url)
            env["REDIS_URL"] = redis_url
            write_json(directory / "redis-version.json", {"version": version, "owned_process": redis_pid})
        port = free_port()
        host = f"http://127.0.0.1:{port}"
        process = processes.start([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                   "--port", str(port), "--workers", str(workers), "--no-access-log"],
                                  directory / "api.log", env, cwd=api_root)
        wait_ready(host, process)
        yield host, {"api": process.pid, "redis": redis_pid}
    finally:
        processes.close()


def source_fingerprints(root: Path = ROOT) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in source_files(root)}


def capture_source(directory: Path, root: Path = ROOT) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    fingerprints = source_fingerprints(root)
    write_json(directory / "source-manifest.json", fingerprints)
    with tarfile.open(directory / "source.tar.gz", "w:gz") as archive:
        for path in source_files(root):
            archive.add(path, arcname=str(path.relative_to(root)), recursive=False)
    return fingerprints


def prime(host: str, manifest: dict):
    with httpx.Client(base_url=host, timeout=5, trust_env=False) as client:
        paths = ["/movies"]
        for movie in range(1, min(50, manifest["spec"]["movies"]) + 1):
            paths.extend([f"/movies/{movie}", f"/showtimes?movie_id={movie}", f"/showtimes?movie_id={movie}&date=2030-01-01"])
        for path in paths:
            if client.get(path).status_code != 200:
                raise RuntimeError("Catalog priming failed")


def run_one(admin: DatabaseAdmin, snapshot: str, manifest: dict, fingerprint: dict,
            spec: RunSpec, directory: Path, redis_url: str | None, postgres_pid: int | None,
            *, trace_commits: bool = False, api_root: Path = ROOT) -> dict:
    directory.mkdir()
    write_json(directory / "spec.json", spec.to_dict())
    write_json(directory / "state.json", {"status": "running", "started_at": datetime.now(timezone.utc).isoformat()})
    database, engine = None, None
    result = dict(spec.to_dict(), valid=False)
    processes = Processes()
    try:
        database = admin.create("r" + directory.name, template=snapshot)
        url = admin.database_url(database)
        engine = create_engine(sqlalchemy_url(url))
        if database_fingerprint(engine) != fingerprint:
            raise RuntimeError("Snapshot fingerprint mismatch")
        engine.dispose()
        secret = secrets.token_hex(32)
        with api_server(url, spec.variant, directory, secret, f"{admin.owner}_{directory.name}", redis_url,
                        trace_commits=trace_commits, api_root=api_root) as (host, roots):
            if spec.scenario in {"R1", "R4"}:
                prime(host, manifest)
            result.update(_measure(host, roots, postgres_pid, url, spec, directory, processes, secret))
        integrity = verify_bookings(engine, manifest["spec"]["bookings"])
        acknowledged = result.get("acknowledged_bookings", 0)
        extra = integrity["new_bookings"] - acknowledged
        timeout_count = int(result.get("all_statuses", {}).get("0", 0))
        integrity["unacknowledged_commits"] = extra
        integrity["acknowledgements_consistent"] = 0 <= extra <= timeout_count
        if trace_commits:
            result.update(summarize_booking_commits(
                directory / "booking-commit-trace", result["measurement_start_monotonic"],
                result["measurement_end_monotonic"], integrity["new_bookings"]))
            integrity["valid"] = integrity["valid"] and result["commit_trace_valid"]
        if spec.scenario in SEAT_HOLD_SCENARIOS:
            timing = result["server_metrics"]["booking_timing"]
            integrity["hold_lock_metrics_present"] = all(
                timing.get(f"seat_hold_{stage}_lock:ok", {}).get("count", 0) > 0
                for stage in ("create", "confirm")
            )
            integrity["valid"] = integrity["valid"] and integrity["hold_lock_metrics_present"]
        if trace_commits and spec.scenario not in SEAT_HOLD_SCENARIOS:
            with engine.connect() as conn:
                count, pending, size = conn.execute(text(
                    "SELECT count(*), count(*) FILTER (WHERE booking_id IS NULL), "
                    "pg_total_relation_size('booking_idempotency') FROM booking_idempotency"
                )).one()
            expected = integrity["new_bookings"] if spec.variant == KEYED_BOOKING_VARIANT else 0
            integrity["idempotency_rows"] = count
            integrity["idempotency_pending"] = pending
            integrity["idempotency_bytes"] = size
            integrity["valid"] = integrity["valid"] and count == expected and pending == 0
        result["integrity"] = integrity
        result["valid"] = bool(result.get("valid")) and integrity["valid"] and integrity["acknowledgements_consistent"]
    except (Exception, KeyboardInterrupt) as exc:
        result.update(valid=False, infrastructure_error=type(exc).__name__)
        if isinstance(exc, KeyboardInterrupt):
            raise
    finally:
        result["cleanup_errors"] = []
        actions = [("processes", processes.close)]
        if engine is not None:
            actions.append(("engine", engine.dispose))
        if database is not None:
            actions.append(("database", lambda: admin.drop(database)))
        # Persist first: cleanup can fail independently (including a database outage).
        write_json(directory / "result.json", result)
        for name, action in actions:
            try:
                action()
            except Exception as exc:
                result["cleanup_errors"].append(f"{name}:{type(exc).__name__}")
                result["valid"] = False
        write_json(directory / "result.json", result)
        write_json(directory / "state.json", {"status": "complete" if result.get("valid") else "invalid",
                                               "finished_at": datetime.now(timezone.utc).isoformat()})
    return result


def _measure(host, roots, postgres_pid, url, spec, directory, processes, secret):
    env = dict(os.environ, JWT_SECRET_KEY=secret)
    load = processes.start([sys.executable, "-m", "experiments.phase2.load", "--host", host,
                            "--spec", str(directory / "spec.json"), "--manifest", str(directory.parent / "dataset.json"),
                            "--output", str(directory / "load.json")], directory / "load.log", env)
    sampler = ResourceSampler(dict(roots, postgres=postgres_pid, load=load.pid), url, directory / "resources.csv")
    sampler.start()
    try:
        load.wait(timeout=spec.warmup + spec.duration + spec.drain + 60)
        if load.returncode:
            raise RuntimeError("Load generator failed; inspect load.log")
    finally:
        sampler.stop()
    result = json.loads((directory / "load.json").read_text())
    result["server_metrics"] = metric_delta(result.pop("metrics_before"), result.pop("metrics_after"))
    # Keep raw metrics evidence independently of summary calculations.
    raw = json.loads((directory / "load.json").read_text())
    (directory / "metrics-before.txt").write_text(raw["metrics_before"])
    (directory / "metrics-after.txt").write_text(raw["metrics_after"])
    resources = sampler.summary(result["measurement_start_monotonic"], result["measurement_end_monotonic"])
    result["resources"] = resources
    if resources["errors"] or resources["generator_saturated"] or resources["api_process_changed"] or resources["required_service_missing"]:
        result["valid"] = False
    return result


def finalize_experiment(admin, output: Path, metadata: dict, rows: list[dict]) -> dict:
    errors = metadata.setdefault("cleanup_errors", [])
    if admin is not None:
        try:
            admin.close()
        except Exception as exc:
            errors.append("databases:" + type(exc).__name__)
    metadata["finished_at"] = datetime.now(timezone.utc).isoformat()
    summary = experiment_summary(metadata, rows)
    metadata["status"] = "complete" if summary["complete"] else "incomplete"
    write_json(output / "experiment.json", metadata)
    write_json(output / "summary.json", summary)
    return summary


def execute(args) -> int:
    if args.validation_only and args.profile not in {"smoke", "booking-smoke", "booking-diagnostic",
                                                    "idempotency-smoke", "seat-hold-smoke"}:
        raise ValueError("Validation mode is restricted to smoke and booking diagnostics")
    if (args.small_data or args.limit_runs) and not args.validation_only:
        raise ValueError("Reduced runs/data require explicit --validation-only")
    if args.limit_runs is not None and args.limit_runs < 1:
        raise ValueError("--limit-runs must be positive")
    baseline_root = getattr(args, "seat_hold_baseline_source", None)
    if (args.profile in SEAT_HOLD_PROFILES) != (baseline_root is not None):
        raise ValueError("Pass --seat-hold-baseline-source for seat hold profiles")
    if baseline_root is not None:
        baseline_root = baseline_root.resolve(strict=True)
        paths = ("app/application/services/seat_hold_service.py", "experiments/phase2/requirements.lock.txt")
        baseline_service, baseline_requirements = [(baseline_root / path).read_bytes() for path in paths]
        if baseline_service == (ROOT / paths[0]).read_bytes():
            raise ValueError("Baseline and candidate must have different seat hold services")
        if baseline_requirements != (ROOT / paths[1]).read_bytes():
            raise ValueError("Baseline and candidate must use the same dependency lock")
    external = os.environ.get("PHASE2_ADMIN_URL")
    redis_url = os.environ.get("PHASE2_REDIS_URL")
    if (external or redis_url) and not args.validation_only:
        raise ValueError("Canonical runs manage their own local PostgreSQL and Redis processes")
    environment = inspect_environment()
    preflight(environment, args.validation_only)
    output = args.output_root.resolve()
    if output.is_relative_to(ROOT):
        raise ValueError("Store experiment results outside the source repository")
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "environment.json", environment)
    source = capture_source(output)
    baseline_source = capture_source(output / "seat-hold-baseline-source", baseline_root) if baseline_root else None
    (output / "requirements.freeze.txt").write_text("\n".join(environment["packages"]) + "\n")
    if hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, environment["cpu_affinity"][:4])
    include_split_auth = not getattr(args, "without_split_auth", False)
    runs = build_matrix(args.profile, include_split_auth=include_split_auth)
    if args.limit_runs:
        runs = runs[:args.limit_runs]
    metadata = {"profile": args.profile, "canonical": not args.validation_only,
                "session_id": secrets.token_hex(16), "matrix": [r.to_dict() for r in runs],
                "dataset": "reduced-validation" if args.small_data else "standard",
                "started_at": datetime.now(timezone.utc).isoformat()}
    if baseline_source is not None:
        metadata["api_source_by_variant"] = {SHOWTIME_LOCKING_VARIANT: "seat-hold-baseline-source/source-manifest.json",
                                             SEAT_LOCKING_VARIANT: "source-manifest.json"}
    if any(spec.variant in BOOKING_VARIANTS for spec in runs):
        metadata["load_protocol"] = {"user_period_seconds": BOOKING_USER_PERIOD_SECONDS,
                                     "connection_timeout_seconds": BOOKING_CLIENT_TIMEOUT_SECONDS,
                                     "network_timeout_seconds": BOOKING_CLIENT_TIMEOUT_SECONDS}
    write_json(output / "experiment.json", metadata)
    rows = []
    try:
        with ExitStack() as stack:
            if external:
                admin_url, postgres_pid = external, None
            else:
                admin_url, postgres_pid = stack.enter_context(local_postgres(output))
            with psycopg.connect(admin_url) as connection:
                version = int(connection.execute("SHOW server_version_num").fetchone()[0])
                if not 160000 <= version < 170000:
                    raise RuntimeError("PostgreSQL 16 is required")
                metadata["postgres_version_num"] = version
            admin = DatabaseAdmin(admin_url, metadata["session_id"][:10])

            def close_databases():
                try:
                    admin.close()
                except Exception as exc:
                    metadata.setdefault("cleanup_errors", []).append("databases:" + type(exc).__name__)

            stack.callback(close_databases)
            snapshot = admin.create("snapshot")
            url = admin.database_url(snapshot)
            migrate(url, output / "migration.log")
            dataset = DatasetSpec(users=200, movies=50, rooms=5, seats_per_room=100, showtimes=500, bookings=1000) if args.small_data else DatasetSpec()
            manifest = build_manifest(dataset)
            write_json(output / "dataset.json", manifest)
            engine = create_engine(sqlalchemy_url(url))
            try:
                seed_database(engine, manifest)
                fingerprint = database_fingerprint(engine)
                write_json(output / "snapshot.json", fingerprint)
            finally:
                engine.dispose()
            for index, spec in enumerate(runs, 1):
                current = inspect_environment()
                if (current["packages_sha256"] != environment["packages_sha256"]
                    or current["cpu_quota"] != environment["cpu_quota"]
                    or current["cpu_model"] != environment["cpu_model"]
                    or current["cpu_affinity"] != environment["cpu_affinity"][:4]
                    or source_fingerprints() != source
                    or (baseline_root is not None and source_fingerprints(baseline_root) != baseline_source)):
                    raise RuntimeError("Experiment environment changed")
                print(f"[{index}/{len(runs)}] {spec.variant} {spec.scenario} users={spec.users} repeat={spec.repeat}", flush=True)
                row = run_one(admin, snapshot, manifest, fingerprint, spec, output / f"{index:03}", redis_url,
                              postgres_pid, trace_commits=args.profile in (*IDEMPOTENCY_PROFILES, *SEAT_HOLD_PROFILES),
                              api_root=baseline_root if baseline_root and spec.variant == SHOWTIME_LOCKING_VARIANT else ROOT)
                rows.append(row)
                write_json(output / "summary.json", experiment_summary(metadata, rows))
                if row.get("infrastructure_error") or row.get("cleanup_errors"):
                    break
    except KeyboardInterrupt:
        metadata["failure_type"] = "KeyboardInterrupt"
        raise
    except Exception as exc:
        metadata["failure_type"] = type(exc).__name__
        print(f"Experiment failed ({type(exc).__name__}); inspect the output logs.", file=sys.stderr)
    finally:
        summary = finalize_experiment(None, output, metadata, rows)
    return 0 if summary["complete"] else 1


def main():
    def terminate(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    parser = argparse.ArgumentParser(description="Controlled backend architecture experiment")
    parser.add_argument("--profile", choices=PROFILES, required=True)
    parser.add_argument("--output-root", type=Path, default=Path("/kaggle/working/phase2-results"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--validation-only", action="store_true")
    parser.add_argument("--small-data", action="store_true")
    parser.add_argument("--limit-runs", type=int)
    parser.add_argument("--seat-hold-baseline-source", type=Path,
                        help="Extracted benchmark-instrumented PR #4 source")
    parser.add_argument("--without-split-auth", action="store_true",
                        help="Compare D0 and admission-only in the booking smoke or follow-up")
    args = parser.parse_args()
    if args.without_split_auth and args.profile not in {"booking-smoke", "booking-followup"}:
        parser.error("--without-split-auth is only for booking-smoke and booking-followup")
    if args.dry_run:
        print(json.dumps([r.to_dict() for r in build_matrix(args.profile, include_split_auth=not args.without_split_auth)], indent=2))
        return
    raise SystemExit(execute(args))


if __name__ == "__main__":
    main()
