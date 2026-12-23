CREATE EXTENSION IF NOT EXISTS pgroonga;
CREATE SCHEMA kokusho;
SET search_path=kokusho,public;
CREATE TYPE review_state AS ENUM ('ocr_candidate','needs_review','image_checked','rejected');
CREATE TABLE source_volume (
 volume smallint PRIMARY KEY CHECK(volume BETWEEN 1 AND 9),
 kind text NOT NULL CHECK(kind IN ('main_catalog','author_index')),
 source_path text NOT NULL, sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
 page_count integer NOT NULL CHECK(page_count>0), bytes bigint NOT NULL CHECK(bytes>0), mtime_ns bigint NOT NULL,
 UNIQUE(sha256)
);
CREATE TABLE source_page (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 volume smallint NOT NULL REFERENCES source_volume(volume),
 pdf_page integer NOT NULL CHECK(pdf_page>0),
 printed_page_label text, page_kind text NOT NULL DEFAULT 'unknown' CHECK(page_kind IN ('unknown','front_matter','catalog','author_index','appendix','blank')),
 media_box jsonb NOT NULL, rotation integer NOT NULL,
 embedded_text text NOT NULL, embedded_search text NOT NULL,
 UNIQUE(volume,pdf_page)
);
CREATE TABLE ocr_run (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 engine text NOT NULL, identity jsonb NOT NULL, identity_sha256 text NOT NULL UNIQUE CHECK(identity_sha256 ~ '^[0-9a-f]{64}$')
);
CREATE TABLE page_ocr (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 page_id bigint NOT NULL REFERENCES source_page(id), run_id bigint NOT NULL REFERENCES ocr_run(id),
 raster_sha256 text NOT NULL CHECK(raster_sha256 ~ '^[0-9a-f]{64}$'), raster_width integer NOT NULL CHECK(raster_width>0),
 raster_height integer NOT NULL CHECK(raster_height>0), layout jsonb NOT NULL,
 state review_state NOT NULL DEFAULT 'ocr_candidate',
 created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(page_id,run_id),
 UNIQUE(id,page_id)
);
CREATE TABLE ocr_line (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 page_ocr_id bigint NOT NULL REFERENCES page_ocr(id), band integer NOT NULL CHECK(band>0),
 ordinal integer NOT NULL CHECK(ordinal>0), label text NOT NULL,
 x0 integer NOT NULL CHECK(x0>=0), y0 integer NOT NULL CHECK(y0>=0),
 x1 integer NOT NULL CHECK(x1>x0), y1 integer NOT NULL CHECK(y1>y0),
 raw_text text NOT NULL, search_text text NOT NULL,
 detector_confidence real CHECK(detector_confidence BETWEEN 0 AND 1),
 model_length integer, UNIQUE(page_ocr_id,band,ordinal)
);
CREATE FUNCTION check_ocr_line_bound() RETURNS trigger LANGUAGE plpgsql SET search_path = kokusho, pg_catalog AS $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM page_ocr WHERE id=NEW.page_ocr_id AND NEW.x1<=raster_width AND NEW.y1<=raster_height) THEN RAISE EXCEPTION 'OCR line outside page raster'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER ocr_line_bound BEFORE INSERT OR UPDATE ON ocr_line FOR EACH ROW EXECUTE FUNCTION check_ocr_line_bound();
CREATE INDEX source_page_embedded_pgroonga ON source_page USING pgroonga(embedded_search);
CREATE INDEX ocr_line_search_pgroonga ON ocr_line USING pgroonga(search_text);
CREATE VIEW ocr_search AS SELECT v.volume,p.pdf_page,p.printed_page_label,o.state,l.band,l.ordinal,l.label,l.raw_text,l.search_text,l.x0,l.y0,l.x1,l.y1,o.raster_width,o.raster_height,p.id AS page_id,l.id AS line_id FROM ocr_line l JOIN (SELECT DISTINCT ON(page_id) * FROM page_ocr WHERE state<>'rejected' ORDER BY page_id, CASE state WHEN 'image_checked' THEN 0 WHEN 'ocr_candidate' THEN 1 ELSE 2 END,id DESC) o ON o.id=l.page_ocr_id JOIN source_page p ON p.id=o.page_id JOIN source_volume v ON v.volume=p.volume;
