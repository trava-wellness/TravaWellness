#!/usr/bin/env python3
"""
Copy data from the legacy SQLite file (default: database/site.db) into PostgreSQL.

Requires:
  - DATABASE_URL pointing at Neon (or any Postgres). sslmode=require is added by config if missing.
  - Target schema already created (run the app once against DATABASE_URL, or use bootstrap with DATABASE_URL set).

Usage:
  export DATABASE_URL='postgresql://user:pass@ep-xxx.region.aws.neon.tech/neondb?sslmode=require'
  python scripts/migrate_sqlite_to_postgres.py

Optional:
  export SQLITE_PATH=/absolute/path/to/site.db
  python scripts/migrate_sqlite_to_postgres.py --truncate   # empty target tables first (CASCADE)
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text

# Repo root (parent of scripts/)
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _require_pg_url() -> str:
    load_dotenv(ROOT / ".env")
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url.startswith("postgresql"):
        print(
            "ERROR: DATABASE_URL must be set to a postgresql:// connection string (Neon).",
            file=sys.stderr,
        )
        sys.exit(1)
    return url


def _sqlite_path() -> Path:
    raw = (os.environ.get("SQLITE_PATH") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (ROOT / "database" / "site.db").resolve()


def _reset_id_sequence(sess, table: str) -> None:
    mx = sess.execute(text(f"SELECT MAX(id) FROM {table}")).scalar()
    seq = sess.execute(
        text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": table}
    ).scalar()
    if not seq:
        return
    # Sequence name is server-generated; safe to embed after pg_get_serial_sequence.
    if mx is None:
        sess.execute(text(f"SELECT setval('{seq}', 1, false)"))
    else:
        sess.execute(text(f"SELECT setval('{seq}', :mx, true)"), {"mx": int(mx)})


def _sqlite_has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def _coerce_bool_fields(payload: dict, *fields: str) -> dict:
    for field in fields:
        if field in payload and payload[field] is not None:
            payload[field] = bool(payload[field])
    return payload


def _truncate_target(sess) -> None:
    # FK-safe wipe; RESTART IDENTITY clears serial state
    sess.execute(
        text(
            """
            TRUNCATE TABLE
                cms_blog_posts,
                services,
                service_categories,
                booking,
                contact_message,
                blog_post,
                testimonial,
                about_pages,
                admin_users
            RESTART IDENTITY CASCADE
            """
        )
    )
    sess.commit()


def main() -> None:
    _require_pg_url()
    sqlite_file = _sqlite_path()
    if not sqlite_file.is_file():
        print(f"ERROR: SQLite file not found: {sqlite_file}", file=sys.stderr)
        sys.exit(1)

    parser = argparse.ArgumentParser(description="Migrate SQLite data to PostgreSQL")
    parser.add_argument(
        "--truncate",
        action="store_true",
        help="Truncate all app tables on Postgres before copying (destructive).",
    )
    args = parser.parse_args()

    # Import after env is validated — initializes PG schema via db.create_all()
    from app import app, db  # noqa: E402

    src = sqlite3.connect(str(sqlite_file))
    src.row_factory = sqlite3.Row

    with app.app_context():
        if args.truncate:
            _truncate_target(db.session)

        # --- admin_users
        if _sqlite_has_table(src, "admin_users"):
            for row in src.execute("SELECT * FROM admin_users"):
                payload = _coerce_bool_fields(dict(row), "is_active")
                db.session.execute(
                    text(
                        """
                        INSERT INTO admin_users (
                            id, email, password_hash, is_active, created_at, updated_at
                        ) VALUES (
                            :id, :email, :password_hash, :is_active, :created_at, :updated_at
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    payload,
                )

        # --- service_categories
        if _sqlite_has_table(src, "service_categories"):
            for row in src.execute("SELECT * FROM service_categories"):
                payload = _coerce_bool_fields(dict(row), "is_active")
                db.session.execute(
                    text(
                        """
                        INSERT INTO service_categories (
                            id, name, slug, sort_order, is_active, created_at, updated_at
                        ) VALUES (
                            :id, :name, :slug, :sort_order, :is_active, :created_at, :updated_at
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    payload,
                )

        # --- services (ServiceItem table name)
        if _sqlite_has_table(src, "services"):
            for row in src.execute("SELECT * FROM services"):
                payload = _coerce_bool_fields(dict(row), "is_active")
                db.session.execute(
                    text(
                        """
                        INSERT INTO services (
                            id, category_id, name, slug, price_30, price_60, price_90,
                            description, sort_order, is_active, created_at, updated_at
                        ) VALUES (
                            :id, :category_id, :name, :slug, :price_30, :price_60, :price_90,
                            :description, :sort_order, :is_active, :created_at, :updated_at
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    payload,
                )

        # --- about_pages
        if _sqlite_has_table(src, "about_pages"):
            for row in src.execute("SELECT * FROM about_pages"):
                db.session.execute(
                    text(
                        """
                        INSERT INTO about_pages (
                            id, title, subtitle, hero_image_url, intro_html, mission_html,
                            vision_html, section_json, updated_at
                        ) VALUES (
                            :id, :title, :subtitle, :hero_image_url, :intro_html, :mission_html,
                            :vision_html, :section_json, :updated_at
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    dict(row),
                )

        # --- booking (map legacy message/status into notes)
        cols = (
            {r[1] for r in src.execute("PRAGMA table_info(booking)").fetchall()}
            if _sqlite_has_table(src, "booking")
            else set()
        )
        if _sqlite_has_table(src, "booking"):
            for row in src.execute("SELECT * FROM booking"):
                d = dict(row)
                notes = d.get("notes")
                msg = d.get("message") if "message" in cols else None
                status = d.get("status") if "status" in cols else None
                extra = []
                if msg and not (notes or "").strip():
                    notes = msg
                elif msg and msg not in (notes or ""):
                    extra.append(f"[legacy message] {msg}")
                if status and status not in (notes or ""):
                    extra.append(f"[legacy status] {status}")
                if extra:
                    notes = (notes or "").strip()
                    if notes:
                        notes = notes + "\n" + "\n".join(extra)
                    else:
                        notes = "\n".join(extra)
                d.pop("message", None)
                d.pop("status", None)
                d["notes"] = notes
                db.session.execute(
                    text(
                        """
                        INSERT INTO booking (
                            id, name, email, phone, location, category, service,
                            date, time, selected_room, notes, created_at
                        ) VALUES (
                            :id, :name, :email, :phone, :location, :category, :service,
                            :date, :time, :selected_room, :notes, :created_at
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    d,
                )

        # --- contact_message
        if _sqlite_has_table(src, "contact_message"):
            for row in src.execute("SELECT * FROM contact_message"):
                db.session.execute(
                    text(
                        """
                        INSERT INTO contact_message (
                            id, name, email, subject, message, created_at
                        ) VALUES (
                            :id, :name, :email, :subject, :message, :created_at
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    dict(row),
                )

        # Legacy "contact" table (optional columns); map to contact_message
        if _sqlite_has_table(src, "contact"):
            max_cm = src.execute("SELECT COALESCE(MAX(id), 0) FROM contact_message").fetchone()[0]
            next_id = int(max_cm) + 1
            for row in src.execute("SELECT * FROM contact"):
                d = dict(row)
                subj = d.get("subject") or ""
                db.session.execute(
                    text(
                        """
                        INSERT INTO contact_message (
                            id, name, email, subject, message, created_at
                        ) VALUES (
                            :id, :name, :email, :subject, :message, :created_at
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    {
                        "id": next_id,
                        "name": d["name"],
                        "email": d["email"],
                        "subject": subj,
                        "message": d["message"],
                        "created_at": d.get("created_at"),
                    },
                )
                next_id += 1

        # --- blog_post (legacy SQLite may use "image" / nullable excerpt)
        if _sqlite_has_table(src, "blog_post"):
            for row in src.execute("SELECT * FROM blog_post"):
                d = dict(row)
                if d.get("image_url") is None:
                    d["image_url"] = d.get("image")
                d.pop("image", None)
                d["excerpt"] = d.get("excerpt") or ""
                d["category"] = d.get("category") or "general"
                d.pop("updated_at", None)
                d.pop("view_count", None)
                d = _coerce_bool_fields(d, "is_published")
                db.session.execute(
                    text(
                        """
                        INSERT INTO blog_post (
                            id, title, slug, excerpt, content, image_url, author,
                            category, created_at, is_published
                        ) VALUES (
                            :id, :title, :slug, :excerpt, :content, :image_url, :author,
                            :category, :created_at, :is_published
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    d,
                )

        # --- testimonial (legacy SQLite: name/position/image)
        if _sqlite_has_table(src, "testimonial"):
            for row in src.execute("SELECT * FROM testimonial"):
                d = dict(row)
                if "client_name" not in d:
                    d["client_name"] = d.pop("name", "") or ""
                else:
                    d.pop("name", None)
                if "client_title" not in d:
                    d["client_title"] = d.pop("position", None)
                else:
                    d.pop("position", None)
                d.pop("image", None)
                if "service_category" not in d:
                    d["service_category"] = None
                d = _coerce_bool_fields(d, "is_featured")
                db.session.execute(
                    text(
                        """
                        INSERT INTO testimonial (
                            id, client_name, client_title, content, rating,
                            service_category, created_at, is_featured
                        ) VALUES (
                            :id, :client_name, :client_title, :content, :rating,
                            :service_category, :created_at, :is_featured
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    d,
                )

        # --- cms_blog_posts
        if _sqlite_has_table(src, "cms_blog_posts"):
            for row in src.execute("SELECT * FROM cms_blog_posts"):
                db.session.execute(
                    text(
                        """
                        INSERT INTO cms_blog_posts (
                            id, title, slug, description, content_html, featured_image_url,
                            status, published_at, created_by, created_at, updated_at
                        ) VALUES (
                            :id, :title, :slug, :description, :content_html, :featured_image_url,
                            :status, :published_at, :created_by, :created_at, :updated_at
                        )
                        ON CONFLICT (id) DO NOTHING
                        """
                    ),
                    dict(row),
                )

        db.session.commit()

        for tbl in (
            "admin_users",
            "service_categories",
            "services",
            "about_pages",
            "booking",
            "contact_message",
            "blog_post",
            "testimonial",
            "cms_blog_posts",
        ):
            _reset_id_sequence(db.session, tbl)
        db.session.commit()

    src.close()
    print("Migration finished.")


if __name__ == "__main__":
    main()
