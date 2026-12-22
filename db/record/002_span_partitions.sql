-- Design note 150 §3: `record.spans` is partitioned by month, in UTC: one partition a month
-- from January 2026 (before the first recorded span) through December 2028, and a default
-- partition for anything outside. Retention drops whole months (B150.26).

DO $$
DECLARE
  month date := DATE '2026-01-01';
BEGIN
  WHILE month < DATE '2029-01-01' LOOP
    EXECUTE format(
      'CREATE TABLE record.%I PARTITION OF record.spans FOR VALUES FROM (%L) TO (%L)',
      'spans_' || to_char(month, 'YYYY_MM'),
      to_char(month, 'YYYY-MM-DD') || ' 00:00:00+00',
      to_char(month + INTERVAL '1 month', 'YYYY-MM-DD') || ' 00:00:00+00'
    );
    month := (month + INTERVAL '1 month')::date;
  END LOOP;
END
$$;
CREATE TABLE record.spans_default PARTITION OF record.spans DEFAULT;

-- Retention: the one way a span leaves the record. Control's role may not change a table's
-- definition, so dropping a month is this function, which runs as its owner (the
-- administrator) and does nothing else: it drops every monthly partition that ends at or
-- before `cutoff`, and returns their names. The default partition is never dropped.
CREATE FUNCTION record.drop_span_months(cutoff timestamptz) RETURNS text[]
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog
AS $$
DECLARE
  part text;
  ends timestamptz;
  dropped text[] := '{}';
BEGIN
  FOR part IN
    SELECT c.relname::text
    FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
    WHERE i.inhparent = 'record.spans'::regclass AND c.relname ~ '^spans_[0-9]{4}_[0-9]{2}$'
    ORDER BY c.relname
  LOOP
    ends := ((to_date(substring(part FROM 7), 'YYYY_MM') + INTERVAL '1 month')::date)::timestamp
            AT TIME ZONE 'UTC';
    IF ends <= cutoff THEN
      EXECUTE format('DROP TABLE record.%I', part);
      dropped := dropped || part;
    END IF;
  END LOOP;
  RETURN dropped;
END
$$;
REVOKE ALL ON FUNCTION record.drop_span_months(timestamptz) FROM PUBLIC;
