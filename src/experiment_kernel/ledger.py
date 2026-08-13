"""SQLite-backed transactional ledger for reproducible job execution."""
from dataclasses import dataclass
import re
import sqlite3
from pathlib import Path

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


class LedgerConflictError(RuntimeError):
    pass


@dataclass(frozen=True)
class JobClaim:
    job_id: int
    attempt_id: int
    attempt_number: int
    run_id: str
    stage: str
    logical_input_digest: str
    lease_expires_at: float


class JobLedger:
    def __init__(self, path):
        self.path = str(Path(path))
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self):
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, state TEXT NOT NULL, seal_digest TEXT);
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
                    stage TEXT NOT NULL, logical_input_digest TEXT NOT NULL, state TEXT NOT NULL,
                    result_digest TEXT, current_attempt_id INTEGER,
                    UNIQUE(run_id, stage, logical_input_digest));
                CREATE TABLE IF NOT EXISTS attempts (
                    attempt_id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(job_id),
                    attempt_number INTEGER NOT NULL, worker_id TEXT NOT NULL, state TEXT NOT NULL,
                    claimed_at REAL NOT NULL, lease_expires_at REAL NOT NULL, result_digest TEXT,
                    UNIQUE(job_id, attempt_number));
                CREATE TABLE IF NOT EXISTS publications (
                    job_id INTEGER PRIMARY KEY REFERENCES jobs(job_id), result_digest TEXT NOT NULL);
            """)
        finally:
            connection.close()

    def seal_run(self, run_id, seal_digest):
        run_id, seal_digest = self._id(run_id, "run_id"), self._digest(seal_digest)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT seal_digest FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                connection.execute("INSERT INTO runs(run_id,state,seal_digest) VALUES (?,'pending',?)", (run_id, seal_digest))
            elif row[0] != seal_digest:
                raise LedgerConflictError("run seal is immutable")
            connection.commit()
        except Exception:
            connection.rollback(); raise
        finally: connection.close()

    @staticmethod
    def _id(value, field):
        if not isinstance(value, str) or not _ID.fullmatch(value):
            raise ValueError("invalid " + field)
        return value

    @staticmethod
    def _digest(value):
        if not isinstance(value, str) or not _DIGEST.fullmatch(value):
            raise ValueError("invalid sha256 digest")
        return value

    def add_job(self, run_id, stage, logical_input_digest):
        run_id, stage = self._id(run_id, "run_id"), self._id(stage, "stage")
        logical_input_digest = self._digest(logical_input_digest)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT INTO runs(run_id, state) VALUES (?, 'pending') ON CONFLICT(run_id) DO NOTHING", (run_id,))
            connection.execute("INSERT INTO jobs(run_id, stage, logical_input_digest, state) VALUES (?, ?, ?, 'pending') ON CONFLICT(run_id, stage, logical_input_digest) DO NOTHING", (run_id, stage, logical_input_digest))
            row = connection.execute("SELECT job_id FROM jobs WHERE run_id=? AND stage=? AND logical_input_digest=?", (run_id, stage, logical_input_digest)).fetchone()
            connection.commit()
            return row[0]
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def claim(self, worker_id, now, lease_seconds):
        worker_id = self._id(worker_id, "worker_id")
        if not isinstance(now, (int, float)) or not isinstance(lease_seconds, (int, float)) or lease_seconds <= 0:
            raise ValueError("invalid claim timing")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("UPDATE attempts SET state='incomplete' WHERE state='running' AND lease_expires_at <= ?", (now,))
            connection.execute("""UPDATE jobs SET state='pending', current_attempt_id=NULL
                WHERE state='running' AND current_attempt_id IN
                (SELECT attempt_id FROM attempts WHERE state='incomplete')""")
            row = connection.execute("SELECT job_id, run_id, stage, logical_input_digest FROM jobs WHERE state='pending' ORDER BY job_id LIMIT 1").fetchone()
            if row is None:
                connection.commit()
                return None
            attempt_number = connection.execute("SELECT COALESCE(MAX(attempt_number), 0) + 1 FROM attempts WHERE job_id=?", (row[0],)).fetchone()[0]
            cursor = connection.execute("INSERT INTO attempts(job_id, attempt_number, worker_id, state, claimed_at, lease_expires_at) VALUES (?, ?, ?, 'running', ?, ?)", (row[0], attempt_number, worker_id, now, now + lease_seconds))
            attempt_id = cursor.lastrowid
            connection.execute("UPDATE jobs SET state='running', current_attempt_id=? WHERE job_id=?", (attempt_id, row[0]))
            connection.execute("UPDATE runs SET state='running' WHERE run_id=? AND state='pending'", (row[1],))
            connection.commit()
            return JobClaim(row[0], attempt_id, attempt_number, row[1], row[2], row[3], now + lease_seconds)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def claim_job(self, job_id, worker_id, now, lease_seconds):
        """Claim exactly one pending job; never steal unrelated run work."""
        if not isinstance(job_id, int) or job_id < 1: raise ValueError("invalid job_id")
        worker_id = self._id(worker_id, "worker_id")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            # A crashed worker's named lease is reclaimed transactionally;
            # callers never need to fall back to an unrelated global claim.
            connection.execute("UPDATE attempts SET state='incomplete' WHERE job_id=? AND state='running' AND lease_expires_at<=?", (job_id, now))
            connection.execute("UPDATE jobs SET state='pending',current_attempt_id=NULL WHERE job_id=? AND state='running' AND current_attempt_id IN (SELECT attempt_id FROM attempts WHERE state='incomplete')", (job_id,))
            row = connection.execute("SELECT run_id, stage, logical_input_digest FROM jobs WHERE job_id=? AND state='pending'", (job_id,)).fetchone()
            if row is None: connection.commit(); return None
            number = connection.execute("SELECT COALESCE(MAX(attempt_number),0)+1 FROM attempts WHERE job_id=?", (job_id,)).fetchone()[0]
            attempt_id = connection.execute("INSERT INTO attempts(job_id,attempt_number,worker_id,state,claimed_at,lease_expires_at) VALUES (?,?,?,'running',?,?)", (job_id, number, worker_id, now, now + lease_seconds)).lastrowid
            connection.execute("UPDATE jobs SET state='running',current_attempt_id=? WHERE job_id=?", (attempt_id, job_id))
            connection.commit()
            return JobClaim(job_id, attempt_id, number, row[0], row[1], row[2], now + lease_seconds)
        except Exception:
            connection.rollback(); raise
        finally:
            connection.close()

    def requeue(self, job_id):
        """Make an infrastructure-incomplete job eligible for another sealed attempt."""
        if not isinstance(job_id, int) or job_id < 1: raise ValueError("invalid job_id")
        connection = self._connect()
        try:
            connection.execute("UPDATE jobs SET state='pending',current_attempt_id=NULL WHERE job_id=? AND state='incomplete'", (job_id,))
            return connection.total_changes == 1
        finally:
            connection.close()

    def _finish(self, attempt_id, state, result_digest=None):
        if not isinstance(attempt_id, int) or attempt_id < 1:
            raise ValueError("invalid attempt_id")
        if result_digest is not None:
            result_digest = self._digest(result_digest)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT a.job_id, j.run_id, j.current_attempt_id, j.state, j.result_digest FROM attempts a JOIN jobs j ON j.job_id=a.job_id WHERE a.attempt_id=?", (attempt_id,)).fetchone()
            if row is None or row[2] != attempt_id or row[3] != 'running':
                raise LedgerConflictError("attempt is not current")
            if row[4] is not None and row[4] != result_digest:
                raise LedgerConflictError("terminal result is immutable")
            connection.execute("UPDATE attempts SET state=?, result_digest=? WHERE attempt_id=?", (state, result_digest, attempt_id))
            connection.execute("UPDATE jobs SET state=?, result_digest=? WHERE job_id=?", (state, result_digest, row[0]))
            states = {item[0] for item in connection.execute("SELECT state FROM jobs WHERE run_id=?", (row[1],))}
            run_state = "running" if "running" in states else "pending" if "pending" in states else "failed" if "failed" in states else "incomplete" if "incomplete" in states else "succeeded"
            connection.execute("UPDATE runs SET state=? WHERE run_id=?", (run_state, row[1]))
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def complete(self, attempt_id, result_digest): self._finish(attempt_id, 'succeeded', result_digest)
    def fail(self, attempt_id): self._finish(attempt_id, 'failed')
    def mark_incomplete(self, attempt_id): self._finish(attempt_id, 'incomplete')

    def publish(self, job_id, result_digest):
        if not isinstance(job_id, int) or job_id < 1: raise ValueError("invalid job_id")
        result_digest = self._digest(result_digest)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            job = connection.execute("SELECT state, result_digest FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is None or job[0] != 'succeeded' or job[1] != result_digest:
                raise LedgerConflictError("only the terminal job result can be published")
            existing = connection.execute("SELECT result_digest FROM publications WHERE job_id=?", (job_id,)).fetchone()
            if existing is not None:
                if existing[0] != result_digest: raise LedgerConflictError("publication is immutable")
                connection.commit(); return False
            connection.execute("INSERT INTO publications(job_id, result_digest) VALUES (?, ?)", (job_id, result_digest))
            connection.commit(); return True
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def job_state(self, job_id):
        if not isinstance(job_id, int) or job_id < 1: raise ValueError("invalid job_id")
        connection = self._connect()
        try:
            row = connection.execute("SELECT state FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None: raise KeyError(job_id)
            return row[0]
        finally:
            connection.close()

    def find_job(self, run_id, stage, logical_input_digest):
        """Return immutable job metadata, if this exact sealed job exists."""
        run_id, stage = self._id(run_id, "run_id"), self._id(stage, "stage")
        logical_input_digest = self._digest(logical_input_digest)
        connection = self._connect()
        try:
            row = connection.execute("SELECT job_id, state, result_digest FROM jobs WHERE run_id=? AND stage=? AND logical_input_digest=?", (run_id, stage, logical_input_digest)).fetchone()
            return None if row is None else {"job_id": row[0], "state": row[1], "result_digest": row[2]}
        finally:
            connection.close()

    def is_published(self, job_id):
        if not isinstance(job_id, int) or job_id < 1: raise ValueError("invalid job_id")
        connection = self._connect()
        try:
            return connection.execute("SELECT 1 FROM publications WHERE job_id=?", (job_id,)).fetchone() is not None
        finally:
            connection.close()

    def latest_stage_result(self, run_id, stage):
        run_id, stage = self._id(run_id, "run_id"), self._id(stage, "stage")
        connection = self._connect()
        try:
            row = connection.execute("SELECT job_id, state, result_digest FROM jobs WHERE run_id=? AND stage=? ORDER BY job_id DESC LIMIT 1", (run_id, stage)).fetchone()
            return None if row is None else {"job_id": row[0], "state": row[1], "result_digest": row[2], "published": self.is_published(row[0])}
        finally:
            connection.close()
