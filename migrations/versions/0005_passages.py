"""Passages, embeddings and superseded communications."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE EXTENSION IF NOT EXISTS vector;

        CREATE TABLE passage (
            passage_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source_type text NOT NULL CHECK (source_type IN
                ('document', 'communication', 'recall', 'investigation', 'complaint')),
            source_key text NOT NULL,
            page_number integer,
            ordinal integer NOT NULL,
            strategy text NOT NULL,
            text text NOT NULL,
            token_count integer NOT NULL,
            content_hash text NOT NULL,
            UNIQUE NULLS NOT DISTINCT (strategy, source_type, source_key, page_number, ordinal)
        );
        COMMENT ON COLUMN passage.source_key IS
            'nhtsa_id for documents and communications, otherwise the key of the source table';
        CREATE INDEX passage_content_hash ON passage (content_hash);

        CREATE TABLE embedding (
            model text NOT NULL,
            content_hash text NOT NULL,
            embedding vector(1536) NOT NULL,
            PRIMARY KEY (model, content_hash)
        );
        COMMENT ON TABLE embedding IS
            'Keyed by text, so repeated or re-indexed text is never paid for twice';

        CREATE TABLE communication_superseded (
            nhtsa_id bigint PRIMARY KEY
                REFERENCES communication DEFERRABLE INITIALLY DEFERRED,
            superseded_by bigint NOT NULL
                REFERENCES communication DEFERRABLE INITIALLY DEFERRED,
            basis text NOT NULL CHECK (basis IN ('number', 'statement')),
            CHECK (nhtsa_id <> superseded_by)
        );
        COMMENT ON COLUMN communication_superseded.basis IS
            'number: same bulletin number, later revision; statement: the newer text says so';
    """)


def downgrade() -> None:
    op.execute("DROP TABLE communication_superseded, embedding, passage;")
