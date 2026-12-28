from ..extensions import db
from ..models import Category


DEFAULT_CATEGORIES = (
    "Road Damage",
    "Garbage Dumping",
    "Broken Streetlights",
    "Water Leakage",
    "Drainage Problems",
    "Public Facility Damage",
    "Other",
)


def seed_default_categories():
    existing_names = {
        name for (name,) in db.session.query(Category.name).all()
    }
    for name in DEFAULT_CATEGORIES:
        if name not in existing_names:
            db.session.add(Category(name=name))
    db.session.commit()

