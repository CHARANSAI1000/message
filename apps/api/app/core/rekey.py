"""Re-encrypt every encrypted column with the newest data key (key rotation).

How to rotate (e.g. if a key may have leaked):
  1. Add a new version to DATA_ENCRYPTION_KEYS, keeping the old one:   "1:<old>,2:<new>"
  2. Restart the app (new data now uses version 2; old data still decrypts with version 1)
  3. Run from apps/api:   .venv/bin/python -m app.core.rekey --dry-run   (counts)  then without --dry-run
  4. When it reports 0 values on old keys, remove "1:<old>" from DATA_ENCRYPTION_KEYS and restart.
Safe to re-run; works in batches.
"""

import logging
import sys

from sqlalchemy import LargeBinary, cast, select
from sqlalchemy.orm.attributes import flag_modified

import app.all_models  # noqa: F401  (register every model)
from app.core import crypto
from app.core.database import SessionLocal
from app.core.encrypted_types import ENCRYPTED_TYPES
from app.core.orm import Base

log = logging.getLogger("rekey")
BATCH = 500


def encrypted_columns() -> list[tuple[type, list[str]]]:
    """[(model, [attribute names of encrypted columns])] for every model that has any."""
    out = []
    for mapper in Base.registry.mappers:
        cols = [a.key for a in mapper.column_attrs if isinstance(a.columns[0].type, ENCRYPTED_TYPES)]
        if cols:
            out.append((mapper.class_, cols))
    return out


def rekey(dry_run: bool = False) -> dict[str, int]:
    """Rewrite every value that isn't on the newest key version. Returns {table: values (to be) rewritten}."""
    current = crypto.current_key_version()
    report: dict[str, int] = {}
    for model, cols in encrypted_columns():
        table = model.__table__
        pk = next(iter(table.primary_key.columns))
        # Raw ciphertext (cast to plain bytes so the column type doesn't decrypt it)
        raw_cols = [cast(table.c[model.__mapper__.get_property(c).columns[0].name], LargeBinary) for c in cols]
        count, last = 0, None
        with SessionLocal() as db:
            while True:
                q = select(pk, *raw_cols).order_by(pk).limit(BATCH)
                if last is not None:
                    q = q.where(pk > last)
                rows = db.execute(q).all()
                if not rows:
                    break
                stale: dict[object, list[str]] = {}
                for row in rows:
                    for name, blob in zip(cols, row[1:]):
                        if blob is not None and crypto.key_version(bytes(blob)) != current:
                            stale.setdefault(row[0], []).append(name)
                count += sum(len(v) for v in stale.values())
                if stale and not dry_run:
                    for obj in db.scalars(select(model).where(pk.in_(list(stale)))):
                        for name in stale[getattr(obj, pk.key)]:
                            flag_modified(obj, name)  # rewritten → encrypted with the newest key
                    db.commit()
                last = rows[-1][0]
        report[table.name] = count
    return report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    dry = "--dry-run" in sys.argv
    result = rekey(dry_run=dry)
    for name, n in result.items():
        log.info("%-20s %d value(s) %s", name, n, "on old keys" if dry else "re-encrypted")
    log.info("Done: %d value(s) %s (newest key version %d)", sum(result.values()),
             "need re-encrypting" if dry else "re-encrypted", crypto.current_key_version())
