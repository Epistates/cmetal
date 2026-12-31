"""Compile SQLite and its shell and exchange databases across mixed and fully linked builds."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLANG = ["xcrun", "clang", "-arch", "arm64"]
FLAGS = ["-D_GNU_SOURCE", "-DSQLITE_THREADSAFE=1", "-DSQLITE_OMIT_LOAD_EXTENSION",
         "-DSQLITE_WITHOUT_ZONEMALLOC", "-DHAVE_STDINT_H=1"]

CREATE = """
PRAGMA page_size=4096;
PRAGMA foreign_keys=ON;
PRAGMA journal_mode=WAL;
BEGIN IMMEDIATE;
CREATE TABLE site(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL) STRICT;
INSERT INTO site VALUES (0, 'Café'), (1, '東京'), (2, 'Sky'), (3, 'Col d''Or');
CREATE TABLE reading(
    id INTEGER PRIMARY KEY, site INTEGER NOT NULL REFERENCES site(id),
    value REAL NOT NULL, info TEXT NOT NULL CHECK(json_valid(info)), payload BLOB
) STRICT;
CREATE TABLE audit(id INTEGER PRIMARY KEY, previous REAL, current REAL);
CREATE TRIGGER changed AFTER UPDATE OF value ON reading BEGIN
    INSERT INTO audit VALUES (new.id,old.value,new.value);
END;
WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<4096)
INSERT INTO reading SELECT n,n%4,(n%271-71)/16.0,
    json_object('label',printf('ch-%04d',n),'code',n%13),
    CASE WHEN n%51=0 THEN x'00FF80EF' ELSE zeroblob(n%11) END FROM seq;
CREATE INDEX lookup ON reading(site, value DESC, id) WHERE value>0;
CREATE UNIQUE INDEX labels ON reading(json_extract(info,'$.label'));
SAVEPOINT undo;
UPDATE reading SET value=value+100 WHERE id<400;
DELETE FROM reading WHERE site=1;
ROLLBACK TO undo;
RELEASE undo;
INSERT INTO reading VALUES(86,2,-0.125,'{}',NULL)
    ON CONFLICT(id) DO UPDATE SET value=excluded.value;
UPDATE reading SET value=value*1.25 WHERE id%127=0;
DELETE FROM reading WHERE id%19=0;
COMMIT;
BEGIN;
DELETE FROM reading;
ROLLBACK;
PRAGMA wal_checkpoint(TRUNCATE);
PRAGMA journal_mode=DELETE;
VACUUM;
"""

READ = """
PRAGMA foreign_key_check;
PRAGMA integrity_check;
SELECT count(*),sum(id),printf('%.6f',sum(value)) FROM reading;
SELECT name,count(*),count(DISTINCT info->>'code'),printf('%!.15g',avg(value))
    FROM site s JOIN reading r ON s.id=r.site GROUP BY s.id ORDER BY s.id;
SELECT count(*),sum(id),min(previous),max(current) FROM audit;
SELECT id,site,value,hex(payload),info->>'code' FROM reading
    WHERE json_extract(info,'$.label')='ch-0255';
WITH ordered AS (
    SELECT site,id,row_number() OVER w AS rank, sum(value) OVER w AS running
    FROM reading INDEXED BY lookup WHERE value>0
    WINDOW w AS (PARTITION BY site ORDER BY value DESC,id ROWS UNBOUNDED PRECEDING)
) SELECT * FROM ordered WHERE rank IN (1,9,43,501) ORDER BY site,rank;
SELECT id, name, (SELECT max(r.value) FROM reading r WHERE r.site=s.id) FROM site s ORDER BY id;
SELECT json_group_array(value ORDER BY key) FROM json_each('[7,6.5,"é",null,false]');
SELECT datetime('2000-02-29 14:30:11','+754 days','-50 minutes'),
       printf('%016llx',9223372036854775807),quote(x'0001FF'),length('雪☃');
"""


def execute(binary, database, sql, readonly=False):
    args = [binary, "-batch", "-noheader", "-bail", "-init", os.devnull]
    if readonly:
        args.append("-readonly")
    p = subprocess.run([*args, database], cwd=binary.parent, env={**os.environ, "HOME": str(binary.parent)},
                       input=sql if isinstance(sql, bytes) else sql.encode(), capture_output=True, timeout=60)
    if p.returncode:
        raise SystemExit(f"{binary.name} on {database.name} exited {p.returncode}\n"
                         f"{p.stderr[:2048].decode(errors='replace')}")
    return p.stdout


def same(actual, expected, label):
    if actual != expected:
        at = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                  min(len(actual), len(expected)))
        raise SystemExit(f"{label} differs at byte {at}\n"
                         f"expected {expected[at:at+80]!r}\nreceived {actual[at:at+80]!r}")


def exchange(binaries):
    oracle = binaries[0]
    for writer in binaries:
        db = writer.with_suffix(".db")
        created = execute(writer, db, CREATE)
        same(created, b"wal\n0|0|0\ndelete\n", f"{writer.name} journal")
        image = db.read_bytes()
        dump = execute(writer, db, ".dump\n", readonly=True)
        if writer == oracle:
            reference = image
            expected_dump = dump
            expected = execute(oracle, db, READ, readonly=True)
            if not expected.startswith(b"ok\n3881|") or b"00FF80EF" not in expected:
                raise SystemExit(f"unexpected Clang query output {expected[:600]!r}")
        same(image, reference, f"{writer.name} database")
        same(dump, expected_dump, f"{writer.name} SQL dump")
        for reader in binaries:
            result = execute(reader, db, READ, readonly=True)
            same(result, expected, f"{reader.name} reading {db.name}")
        restored = writer.with_suffix(".restored")
        execute(writer, restored, expected_dump)
        same(execute(oracle, restored, READ, readonly=True), expected, f"{writer.name} SQL restore")
        print(f"ok   {writer.name} wrote {len(image)} identical bytes, {len(binaries)} readers, SQL dump and restore",
              flush=True)


def build(out, compiler, src):
    out.mkdir()
    subprocess.run([*compiler, *FLAGS, "-I", src, "-c", src / "sqlite3.c", src / "shell.c"],
                   cwd=out, check=True, timeout=600)
    names = subprocess.check_output(["xcrun", "nm", "-gjU", out / "sqlite3.o"], text=True, timeout=30)
    return sorted(names.splitlines())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cpu", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    src = Path(os.getenv("SQLITE_SRC", ROOT / "build/upstream/sqlite-amalgamation-3470200")).resolve()
    if not all((src / name).is_file() for name in ("sqlite3.c", "sqlite3.h", "shell.c")):
        parser.error(f"missing SQLite amalgamation at {src}. Run make fetch-sqlite or set SQLITE_SRC.")
    cc = Path(os.getenv("CMETAL", ROOT / "build/cmetal")).resolve()
    mode = "--verify" if args.verify else "--cpu"
    print(f"Testing {src} with {cc.name} {mode}", flush=True)
    with tempfile.TemporaryDirectory(prefix="cmetal-sqlite-") as tmp:
        root = Path(tmp)
        expected = build(root / "clang", [*CLANG, "-std=c99", "-O2"], src)
        actual = build(root / "cmetal", [cc, mode, "--repeat", "2"], src)
        if not expected or actual != expected:
            raise SystemExit(f"library exports differ: {sorted(set(actual) ^ set(expected))}")
        print(f"ok   SQLite amalgamation and shell, {len(actual)} exported definitions", flush=True)
        binaries = []
        for shell in ("clang", "cmetal"):
            for lib in ("clang", "cmetal"):
                binary = root / f"{shell}-{lib}"
                subprocess.run([*CLANG, root / shell / "shell.o", root / lib / "sqlite3.o", "-o", binary],
                               check=True, timeout=60)
                binaries.append(binary)
        binary = root / "metal-linked"
        subprocess.run([cc, mode, "-O2", "-fuse-ld=metal", *FLAGS, "-I", src, src / "sqlite3.c",
                        src / "shell.c", "-o", binary], check=True, timeout=480)
        subprocess.run(["xcrun", "dyld_info", "-validate_only", binary], check=True, timeout=30)
        binaries.append(binary)
        exchange(binaries)


if __name__ == "__main__":
    main()
