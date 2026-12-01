"""The SQLite test database must store UUIDs as text, whatever their digits."""

import uuid

from sqlalchemy import text

from app.models.models import Lab


def test_numeric_looking_uuid_round_trips(db):
    # All digits plus one "e": SQLite reads this as a float under NUMERIC affinity.
    lab_id = uuid.UUID("12345678123441238123123456789e12")
    db.add(Lab(id=lab_id, name="Numeric UUID Lab", is_active=True, settings={}))
    db.commit()
    db.expire_all()

    assert db.get(Lab, lab_id).id == lab_id
    assert db.execute(text("SELECT typeof(id) FROM labs WHERE name = 'Numeric UUID Lab'")).scalar() == "text"
