"""Load fictional demo shelters and found cats from data/demo_cats/<folder>/.

Usage (from the repository root):
    docker compose exec api python /app/scripts/seed_demo.py

Safe to run twice: cats that already exist are skipped. The running worker embeds the photos.
"""

import datetime as dt
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import get_session_factory  # noqa: E402
from app.models import (  # noqa: E402
    Cat,
    CatSex,
    CoatPattern,
    Photo,
    Shelter,
)
from app.services.storage import media_url, validate_image, write_media_file  # noqa: E402

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "demo_cats"

SHELTERS = {
    "riverside": ("Riverside Cat Rescue (demo)", "12 River Rd", "555-0101", 40.71, -74.00),
    "hillcrest": ("Hillcrest Animal Shelter (demo)", "48 Hill St", "555-0102", 40.78, -73.97),
}


@dataclass(frozen=True)
class DemoCat:
    """One fictional found cat, described to match its photo."""

    folder: str
    name: str
    shelter: str
    sex: CatSex
    pattern: CoatPattern
    days_ago: int


CATS = (
    DemoCat("cat01", "Domino", "riverside", CatSex.UNKNOWN, CoatPattern.TUXEDO, 3),
    DemoCat("cat03", "Marmalade", "riverside", CatSex.MALE, CoatPattern.TABBY, 9),
    DemoCat("cat05", "Shadow", "hillcrest", CatSex.FEMALE, CoatPattern.SOLID, 5),
    DemoCat("cat06", "Sparkle", "hillcrest", CatSex.FEMALE, CoatPattern.TABBY, 12),
    DemoCat("cat07", "Pebble", "riverside", CatSex.UNKNOWN, CoatPattern.TABBY, 2),
    DemoCat("cat08", "Biscuit", "hillcrest", CatSex.MALE, CoatPattern.BICOLOR, 7),
    DemoCat("cat09", "Rusty", "riverside", CatSex.MALE, CoatPattern.TABBY, 15),
    DemoCat("cat10", "Oreo", "hillcrest", CatSex.MALE, CoatPattern.BICOLOR, 4),
    DemoCat("cat11", "Snowball", "riverside", CatSex.FEMALE, CoatPattern.SOLID, 6),
    DemoCat("cat12", "Whiskers", "hillcrest", CatSex.UNKNOWN, CoatPattern.TABBY, 10),
)


def _get_shelter(session: Session, key: str) -> Shelter:
    name, address, phone, lat, lon = SHELTERS[key]
    shelter = session.scalar(select(Shelter).where(Shelter.name == name))
    if shelter is None:
        shelter = Shelter(name=name, address=address, phone=phone, lat=lat, lon=lon)
        session.add(shelter)
        session.flush()
    return shelter


def _add_cat(session: Session, demo: DemoCat, shelter: Shelter) -> None:
    """Insert one cat and its photos. The database trigger queues the embedding jobs."""
    cat = Cat(
        shelter_id=shelter.shelter_id,
        intake_name=demo.name,
        sex=demo.sex,
        pattern=demo.pattern,
        found_date=dt.date.today() - dt.timedelta(days=demo.days_ago),
        found_lat=shelter.lat,
        found_lon=shelter.lon,
    )
    session.add(cat)
    session.flush()
    for path in sorted((DATA_DIR / demo.folder).iterdir()):
        image = validate_image(path.read_bytes())
        relative_path = f"cats/{cat.cat_id}/{uuid.uuid4()}.{image.extension}"
        write_media_file(get_settings().media_root, relative_path, image.data)
        session.add(
            Photo(
                cat_id=cat.cat_id,
                storage_url=media_url(relative_path),
                sha256=image.sha256,
                mime_type=image.mime_type,
                width_px=image.width,
                height_px=image.height,
            )
        )
    session.flush()


def main() -> int:
    """Create whatever demo data is missing and report how many cats were added."""
    added = 0
    with get_session_factory()() as session:
        for demo in CATS:
            shelter = _get_shelter(session, demo.shelter)
            exists = session.scalar(
                select(Cat.cat_id).where(
                    Cat.shelter_id == shelter.shelter_id, Cat.intake_name == demo.name
                )
            )
            if exists is None:
                _add_cat(session, demo, shelter)
                added += 1
        session.commit()
    print(f"Added {added} demo cats. {len(CATS) - added} were already there.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
