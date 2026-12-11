"""Isolated Docker regression for Sprint 6 backup/restore hardening.
Uses disposable containers/volumes only; no production database, API or LLM.
Run: python scripts/qa/test_dr_safety_isolated.py
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
suffix = uuid.uuid4().hex[:10]
prefix = "atc-dr-safety-" + suffix
pg, minio, restored, edge, be, ai = [prefix + "-" + x for x in ("pg", "minio", "restored", "edge", "be", "ai")]
network = prefix + "-net"
source_vol, target_vol, dirty_vol = [prefix + "-" + x for x in ("src", "dst", "dirty")]
containers = [pg, minio, restored, edge, be, ai]
volumes = [source_vol, target_vol, dirty_vol]
checks = []
git = shutil.which("git")
bash = str(Path(git).resolve().parents[1] / "bin" / "bash.exe") if os.name == "nt" and git else shutil.which("bash")
if not bash or not Path(bash).exists():
    bash = shutil.which("bash")
assert bash, "Bash required"
env = {**os.environ, "POSTGRES_CONTAINER": pg, "MINIO_CONTAINER": minio,
       "NGINX_CONTAINER": edge, "BACKEND_CONTAINER": be, "AI_CONTAINER": ai,
       "POSTGRES_DB": "fixture", "POSTGRES_USER": "tester",
       "RESTORE_MINIO": "true", "MINIO_TARGET_VOLUME": target_vol,
       "MSYS_NO_PATHCONV": "1", "ALLOW_MAINTENANCE_DOWNTIME": "true"}

def run(*args, ok=True, env_override=None, input=None):
    p = subprocess.run(args, cwd=ROOT, env=env_override or env,
                       input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    if ok and p.returncode:
        raise RuntimeError(f"{args[:3]} rc={p.returncode}: {p.stderr.decode(errors='replace')[-1200:]}")
    return p

def docker(*args, **kwargs):
    return run("docker", *args, **kwargs)

def check(name, condition):
    assert condition, name
    checks.append(name)
    print("PASS", name, flush=True)

def wait(call):
    for _ in range(60):
        if call().returncode == 0:
            return
        time.sleep(1)
    raise RuntimeError("Service did not become ready")

def sql(db, query):
    return docker("exec", pg, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-U", "tester", "-d", db, "-Atc", query).stdout.strip()

def mc(command, ok=True):
    return docker("run", "--rm", "--network", network, "--entrypoint", "/bin/sh", "minio/mc:latest", "-ec", command, ok=ok)

def alias(name, password="fixture-secret-123"):
    return f"mc alias set local http://{name}:9000 fixture-user {password} >/dev/null; "

def script(name, *args, ok=True, **changes):
    return run(bash, "scripts/backup/" + name, *args, ok=ok, env_override={**env, **changes})

try:
    docker("network", "create", network)
    for v in volumes:
        docker("volume", "create", v)
    docker("run", "-d", "--name", pg, "--network", network,
           "-e", "POSTGRES_USER=tester", "-e", "POSTGRES_PASSWORD=fixture-password-123",
           "-e", "POSTGRES_DB=fixture", "pgvector/pgvector:pg16")
    wait(lambda: docker("exec", "-e", "PGPASSWORD=fixture-password-123", pg, "psql", "-h", "127.0.0.1", "-U", "tester", "-d", "fixture", "-c", "SELECT 1", ok=False, env_override=env))
    sql("fixture", "CREATE EXTENSION vector; " + " ".join(
        f"CREATE TABLE {t}(id int PRIMARY KEY); INSERT INTO {t} VALUES (1);"
        for t in ("users", "workspaces", "documents", "document_chunks", "generated_contents", "content_citations")
    ) + " ALTER TABLE document_chunks ADD COLUMN embedding vector(3); UPDATE document_chunks SET embedding='[1,2,3]'; CREATE INDEX fixture_hnsw ON document_chunks USING hnsw (embedding vector_cosine_ops);")
    docker("run", "-d", "--name", minio, "--network", network, "-v", source_vol + ":/data",
           "-e", "MINIO_ROOT_USER=fixture-user", "-e", "MINIO_ROOT_PASSWORD=fixture-secret-123",
           "minio/minio:latest", "server", "/data")
    wait(lambda: mc(alias(minio) + "mc ls local", ok=False))
    # Check that fail-fast shell behavior rejects failed auth/bucket operations.
    init = 'mc mb --ignore-existing local/documents; mc mb --ignore-existing local/exports; mc ls local/documents >/dev/null; mc ls local/exports >/dev/null'
    check("MinIO init rejects invalid credentials", mc(alias(minio, "wrong-password-123") + init, ok=False).returncode != 0)
    mc(alias(minio) + init)
    check("MinIO init is idempotent", mc(alias(minio) + init).returncode == 0)
    mc(alias(minio) + "printf 'isolated-fixture' | mc pipe local/documents/fixture.txt")
    for c in (edge, be, ai):
        docker("run", "-d", "--name", c, "alpine:3.20", "sh", "-c", "trap \"exit 0\" TERM INT; while :; do sleep 1; done")
    # Repository-relative temp dir avoids Windows/Git Bash path conversion.
    with tempfile.TemporaryDirectory(prefix=".dr-safety-", dir=ROOT) as tmp:
        rel = Path(tmp).name
        check("Backup rejects unapproved downtime", script("backup_db.sh", "./" + rel, ok=False, ALLOW_MAINTENANCE_DOWNTIME="false").returncode != 0)
        check("Backup succeeds with quiescence", script("backup_db.sh", "./" + rel).returncode == 0)
        for c in (edge, be, ai, minio):
            assert docker("inspect", "-f", "{{.State.Running}}", c).stdout.strip() == b"true"
        check("Previously running services restarted", True)
        runs = [p for p in Path(tmp).iterdir() if p.is_dir() and not p.name.startswith(".")]
        assert len(runs) == 1
        backup = "./" + rel + "/" + runs[0].name
        manifest = json.loads((runs[0] / "backup_manifest.json").read_text())
        check("Manifest contains six consistent counts", list(manifest["row_counts"].values()) == [1] * 6)
        check("Missing target rejected", script("restore_db.sh", backup, ok=False).returncode != 0)
        check("Existing DB rejected", script("restore_db.sh", backup, "fixture", ok=False, RESTORE_MINIO="false").returncode != 0)
        check("Attached source volume rejected", script("restore_db.sh", backup, "blocked_source", ok=False, MINIO_TARGET_VOLUME=source_vol).returncode != 0)
        docker("run", "--rm", "-v", dirty_vol + ":/data", "alpine:3.20", "sh", "-c", "touch /data/occupied")
        check("Nonempty target volume rejected", script("restore_db.sh", backup, "blocked_dirty", ok=False, MINIO_TARGET_VOLUME=dirty_vol).returncode != 0)
        checksum_file = runs[0] / "backup_manifest.json"
        original = checksum_file.read_bytes()
        checksum_file.write_bytes(original + b"\n")
        check("Corrupt manifest rejected", script("restore_db.sh", backup, "blocked_checksum", ok=False).returncode != 0)
        checksum_file.write_bytes(original)
        check("Rejected restores did not create DBs", sql("postgres", "SELECT count(*) FROM pg_database WHERE datname LIKE 'blocked_%'") == b"0")
        check("Isolated restore succeeds", script("restore_db.sh", backup, "recovered").returncode == 0)
        check("Database rows preserved", sql("recovered", "SELECT count(*) FROM users") == b"1")
        check("Vector HNSW preserved", sql("recovered", "SELECT count(*) FROM pg_indexes WHERE indexname='fixture_hnsw'") == b"1")
        docker("run", "-d", "--name", restored, "--network", network, "-v", target_vol + ":/data",
               "-e", "MINIO_ROOT_USER=fixture-user", "-e", "MINIO_ROOT_PASSWORD=fixture-secret-123",
               "minio/minio:latest", "server", "/data")
        wait(lambda: mc(alias(restored) + "mc ls local", ok=False))
        data = mc(alias(restored) + "mc cat local/documents/fixture.txt").stdout
        check("Object SHA-256 preserved", hashlib.sha256(data).digest() == hashlib.sha256(b"isolated-fixture").digest())
        check("Original database untouched", sql("fixture", "SELECT count(*) FROM users") == b"1")
    print(json.dumps({"passed": len(checks), "checks": checks}), flush=True)
finally:
    for c in reversed(containers):
        docker("rm", "-f", c, ok=False)
    for v in volumes:
        docker("volume", "rm", v, ok=False)
    docker("network", "rm", network, ok=False)
