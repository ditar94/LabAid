"""merge supply locations that differ only by case or spacing

Supply locations were free text, so "Fridge 2" and "fridge 2 " showed as two
places. New saves now snap to the lab's existing spelling; this tidies the
rows saved before that. Each group takes its most used spelling (ties go to
the one with more capitals, then alphabetical), and blank locations are cleared.

Revision ID: d4e6f8a0b2c3
Revises: c3f5a7b9d1e2
Create Date: 2026-12-02 19:30:00.000000
"""
from collections import Counter, defaultdict
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd4e6f8a0b2c3'
down_revision: Union[str, None] = 'c3f5a7b9d1e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _pick(spellings: Counter) -> str:
    return max(spellings, key=lambda s: (spellings[s], sum(c.isupper() for c in s), [-ord(c) for c in s]))


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, lab_id, location FROM supplies WHERE location IS NOT NULL")).fetchall()
    groups: dict[tuple, Counter] = defaultdict(Counter)
    for _, lab_id, location in rows:
        cleaned = " ".join(location.split())
        if cleaned:
            groups[(lab_id, cleaned.lower())][cleaned] += 1
    canonical = {key: _pick(spellings) for key, spellings in groups.items()}
    for supply_id, lab_id, location in rows:
        cleaned = " ".join(location.split())
        target = canonical[(lab_id, cleaned.lower())] if cleaned else None
        if target != location:
            bind.execute(
                sa.text("UPDATE supplies SET location = :location WHERE id = :id"),
                {"location": target, "id": supply_id},
            )


def downgrade() -> None:
    # The original spellings aren't kept, and the merged values are valid
    # under the old code, so there is nothing to undo.
    pass
