"""
QA-038: Live Database (PostgreSQL + pgvector) & MinIO Backup Integrity and Disaster Recovery Restoration Test.
Executes `scripts/backup/backup_db.sh` and `scripts/backup/restore_db.sh` against the live `atc-prod` stack:
  1. Seeds real curriculum document + 768-dim Gemini pgvector embeddings + Gemini Lesson Plan + Citations via https://localhost/api.
  2. Runs `backup_db.sh` to create compressed `.sql.gz`, `minio_objects_*.tar.gz`, `SHA256SUMS.txt`, and `backup_manifest.json`.
  3. Runs `restore_db.sh` into a brand-new clean database `aiteachercopilot_dr_verify` and dedicated empty MinIO volume.
  4. Verifies 100% row count match, pgvector HNSW index presence & cosine similarity query accuracy, and restored MinIO object SHA-256 match.
"""

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ROOT_DIR = Path(__file__).resolve().parents[2]
HTTPS_API = "https://localhost/api"


def find_bash() -> str:
    git_bin = shutil.which("git")
    candidates = []
    if git_bin:
        git_root = Path(git_bin).resolve().parents[1]
        candidates.extend([git_root / "bin" / "bash.exe", git_root / "usr" / "bin" / "bash.exe"])
    candidates.extend([
        Path(r"C:\Program Files\Git\bin\bash.exe"),
        Path(r"C:\Program Files\Git\usr\bin\bash.exe"),
    ])
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return str(candidate)
    which_bash = shutil.which("bash")
    if which_bash and "system32" not in which_bash.lower():
        return which_bash
    raise RuntimeError("Git Bash not found on host")


def psql_query(db: str, sql: str) -> str:
    res = subprocess.run(
        ["docker", "exec", "atc-prod-postgres", "psql", "-U", "aiteacher", "-d", db, "-Atc", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def run_qa038() -> dict:
    bash_bin = find_bash()
    checks = []

    def record(cid: str, passed: bool, detail: str):
        checks.append({"check_id": cid, "passed": passed, "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {cid}: {detail}")

    suffix = uuid.uuid4().hex[:8]
    email = f"qa038.dr.{suffix}@aiteacher.edu.vn"
    password = "Qa038!Password2026"
    dr_db = f"atc_dr_verify_{suffix}"
    ephem_vol = f"atc_dr_vol_{suffix}"
    ephem_minio = f"atc-dr-minio-{suffix}"
    rel_backup_dir = f".qa038_tmp_backup_{suffix}"
    tmp_backup_root = ROOT_DIR / rel_backup_dir
    tmp_backup_root.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Seed real data via Production HTTPS Nginx -> Backend -> MinIO + FastAPI Gemini + pgvector
        reg = requests.post(
            f"{HTTPS_API}/auth/register",
            json={
                "email": email,
                "password": password,
                "fullName": "Giao Vien QA038 DR",
                "schoolName": "THPT Phan Chau Trinh",
                "subject": "Vat ly",
            },
            verify=False,
            timeout=15,
        )
        assert reg.status_code in (200, 201), reg.text
        psql_query("aiteachercopilot", f"UPDATE users SET is_active = true WHERE email = '{email}';")

        login = requests.post(
            f"{HTTPS_API}/auth/login",
            json={"email": email, "password": password},
            verify=False,
            timeout=15,
        )
        assert login.status_code == 200, login.text
        token = (login.json().get("data") or login.json()).get("token")
        headers = {"Authorization": f"Bearer {token}"}

        ws = requests.post(
            f"{HTTPS_API}/workspaces",
            headers=headers,
            json={"name": f"Vat Ly 10 DR {suffix}", "subject": "Vat ly", "gradeLevel": "Lop 10"},
            verify=False,
            timeout=15,
        )
        assert ws.status_code in (200, 201), ws.text
        ws_id = (ws.json().get("data") or ws.json())["id"]

        doc_bytes = (
            "CHUONG 2: DONG LUC HOC CHAT DIEM - VAT LY LOP 10\n"
            "Dinh luat II Newton: Gia toc cua mot vat cung huong voi luc tac dung len vat. "
            "Do lon cua gia toc ti le thuan voi do lon cua luc va ti le nghich voi khoi luong cua vat: a = F / m.\n"
            "Vi du: Mot vat co khoi luong m = 2 kg chiu tac dung cua luc F = 10 N thi gia toc a = 5 m/s^2.\n"
        ).encode("utf-8")
        expected_file_sha = hashlib.sha256(doc_bytes).hexdigest()

        up = requests.post(
            f"{HTTPS_API}/workspaces/{ws_id}/documents",
            headers=headers,
            files={"file": ("dinh_luat_newton_ly10.txt", io.BytesIO(doc_bytes), "text/plain")},
            data={"subject": "Vat ly", "gradeLevel": "Lop 10", "topic": "Dinh luat II Newton"},
            verify=False,
            timeout=20,
        )
        assert up.status_code in (200, 201), up.text
        doc_id = (up.json().get("data") or up.json())["id"]

        st = None
        for _ in range(30):
            r_docs = requests.get(f"{HTTPS_API}/workspaces/{ws_id}/documents", headers=headers, verify=False, timeout=10)
            for d in r_docs.json().get("data", []):
                if d["id"] == doc_id:
                    st = d.get("processingStatus")
            if st in ("READY", "FAILED"):
                break
            time.sleep(1.5)
        record("DR-01_seed_pgvector_and_minio", st == "READY", f"doc_id={doc_id}, status={st}")

        # 2. Execute backup_db.sh
        env = os.environ.copy()
        env["ALLOW_MAINTENANCE_DOWNTIME"] = "true"
        env["POSTGRES_CONTAINER"] = "atc-prod-postgres"
        env["MINIO_CONTAINER"] = "atc-prod-minio"
        env["POSTGRES_DB"] = "aiteachercopilot"
        env["POSTGRES_USER"] = "aiteacher"

        b_res = subprocess.run(
            [bash_bin, "scripts/backup/backup_db.sh", f"./{rel_backup_dir}"],
            cwd=str(ROOT_DIR),
            env=env,
            capture_output=True,
            text=True,
        )
        run_dirs = [p for p in tmp_backup_root.iterdir() if p.is_dir()]
        record(
            "DR-02_backup_script_execution",
            b_res.returncode == 0 and len(run_dirs) == 1,
            f"rc={b_res.returncode}, run_dir={run_dirs[0].name if run_dirs else None}, err={b_res.stderr.strip()[:160] if b_res.returncode != 0 else 'ok'}",
        )
        assert b_res.returncode == 0 and run_dirs, f"Backup failed: {b_res.stdout}\n{b_res.stderr}"
        run_dir = run_dirs[0]
        manifest = json.loads((run_dir / "backup_manifest.json").read_text(encoding="utf-8"))

        # 3. Restore to an explicit new database and unattached empty volume.
        subprocess.run(["docker", "volume", "create", ephem_vol], check=True, capture_output=True)
        env["MINIO_TARGET_VOLUME"] = ephem_vol
        env["RESTORE_MINIO"] = "true"
        # Reject ambiguous targets before performing any database writes.
        rejected = subprocess.run(
            [bash_bin, "scripts/backup/restore_db.sh", f"./{rel_backup_dir}/{run_dir.name}"],
            cwd=str(ROOT_DIR), env=env, capture_output=True, text=True,
        )
        record("DR-07_missing_target_rejected", rejected.returncode != 0, f"rc={rejected.returncode}")
        r_res = subprocess.run(
            [bash_bin, "scripts/backup/restore_db.sh", f"./{rel_backup_dir}/{run_dir.name}", dr_db],
            cwd=str(ROOT_DIR),
            env=env,
            capture_output=True,
            text=True,
        )
        record(
            "DR-03_restore_script_and_sha256_verify",
            r_res.returncode == 0,
            f"rc={r_res.returncode}, stderr={r_res.stderr[:120] if r_res.returncode != 0 else 'ok'}",
        )

        assert r_res.returncode == 0, r_res.stderr
        repeated = subprocess.run(
            [bash_bin, "scripts/backup/restore_db.sh", f"./{rel_backup_dir}/{run_dir.name}", dr_db],
            cwd=str(ROOT_DIR), env={**env, "RESTORE_MINIO": "false"}, capture_output=True, text=True,
        )
        record("DR-08_existing_database_rejected", repeated.returncode != 0, f"rc={repeated.returncode}")

        # 4. Compare 100% row counts between source manifest and restored database
        restored_csv = psql_query(
            dr_db,
            "SELECT (SELECT COUNT(*) FROM users) || ',' || "
            "(SELECT COUNT(*) FROM workspaces) || ',' || "
            "(SELECT COUNT(*) FROM documents) || ',' || "
            "(SELECT COUNT(*) FROM document_chunks) || ',' || "
            "(SELECT COUNT(*) FROM generated_contents) || ',' || "
            "(SELECT COUNT(*) FROM content_citations);",
        )
        ru, rw, rd, rc_cnt, rg, rcit = [int(x) for x in restored_csv.split(",")]
        expected_counts = manifest["row_counts"]
        counts_match = (
            ru == expected_counts["users"]
            and rw == expected_counts["workspaces"]
            and rd == expected_counts["documents"]
            and rc_cnt == expected_counts["document_chunks"]
            and rg == expected_counts["generated_contents"]
            and rcit == expected_counts["content_citations"]
            and rc_cnt >= 1
        )
        record(
            "DR-04_row_counts_100pct_match",
            counts_match,
            f"expected={expected_counts}, restored=({ru},{rw},{rd},{rc_cnt},{rg},{rcit})",
        )

        # 5. Verify pgvector HNSW index & 768-dim cosine similarity query on restored DB
        hnsw_idx = psql_query(
            dr_db,
            "SELECT COUNT(*) FROM pg_indexes WHERE tablename='document_chunks' AND indexdef ILIKE '%hnsw%';",
        )
        vec_self_dist = psql_query(
            dr_db,
            f"SELECT ROUND((embedding <=> embedding)::numeric, 6) || '|' || vector_dims(embedding) "
            f"FROM document_chunks WHERE document_id = '{doc_id}' LIMIT 1;",
        )
        record(
            "DR-05_pgvector_hnsw_and_768dim_integrity",
            int(hnsw_idx) >= 1 and vec_self_dist == "0.000000|768",
            f"hnsw_indexes={hnsw_idx}, self_dist_and_dim={vec_self_dist}",
        )

        # 6. Boot an ephemeral clean MinIO server from the restored archive and verify S3 object SHA-256
        minio_key = psql_query(dr_db, f"SELECT minio_object_key FROM documents WHERE id = '{doc_id}';")
        restored_sha = ""
        try:
            subprocess.run(
                [
                    "docker", "run", "-d", "--name", ephem_minio,
                    "-v", f"{ephem_vol}:/data",
                    "-e", "MINIO_ROOT_USER=minioadmin",
                    "-e", "MINIO_ROOT_PASSWORD=dr_verify_secret_123",
                    "minio/minio:latest", "server", "/data",
                ],
                check=True,
                capture_output=True,
            )
            time.sleep(3)
            mc_cat = subprocess.run(
                [
                    "docker", "run", "--rm", "--entrypoint", "sh", "--network", f"container:{ephem_minio}",
                    "minio/mc:latest", "-c",
                    f"mc alias set dr http://127.0.0.1:9000 minioadmin dr_verify_secret_123 >/dev/null 2>&1 && mc cat 'dr/documents/{minio_key}'",
                ],
                capture_output=True,
            )
            if mc_cat.returncode == 0 and mc_cat.stdout:
                restored_sha = hashlib.sha256(mc_cat.stdout).hexdigest()
        finally:
            subprocess.run(["docker", "rm", "-f", ephem_minio], capture_output=True)
            subprocess.run(["docker", "volume", "rm", "-f", ephem_vol], capture_output=True)

        record(
            "DR-06_minio_clean_server_s3_sha256_integrity",
            restored_sha == expected_file_sha,
            f"expected_sha={expected_file_sha[:16]}..., restored_sha={restored_sha[:16]}...",
        )

        all_passed = all(c["passed"] for c in checks)
        return {"total_checks": len(checks), "all_passed": all_passed, "manifest": manifest, "checks": checks}
    finally:
        subprocess.run(
            ["docker", "exec", "atc-prod-postgres", "psql", "-U", "aiteacher", "-d", "postgres", "-c", f'DROP DATABASE IF EXISTS "{dr_db}";'],
            capture_output=True,
        )
        subprocess.run(["docker", "rm", "-f", ephem_minio], capture_output=True)
        subprocess.run(["docker", "volume", "rm", "-f", ephem_vol], capture_output=True)
        shutil.rmtree(tmp_backup_root, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, help="Optional JSON output path")
    args = parser.parse_args()
    report = run_qa038()
    if args.evidence:
        args.evidence.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== QA-038 SUMMARY ===")
    print(json.dumps({"total_checks": report["total_checks"], "all_passed": report["all_passed"]}, indent=2))
    sys.exit(0 if report["all_passed"] else 1)
