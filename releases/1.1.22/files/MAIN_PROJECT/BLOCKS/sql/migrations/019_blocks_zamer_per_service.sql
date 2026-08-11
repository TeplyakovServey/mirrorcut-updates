-- Per-service assignment/status/payment + delivery cache; NOTIFY on mirror_order_items.

ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS assigned_measure_login VARCHAR(128) NOT NULL DEFAULT '';
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS assigned_install_login VARCHAR(128) NOT NULL DEFAULT '';
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS assigned_delivery_login VARCHAR(128) NOT NULL DEFAULT '';
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS assigned_measure_at TIMESTAMPTZ NULL;
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS assigned_install_at TIMESTAMPTZ NULL;
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS assigned_delivery_at TIMESTAMPTZ NULL;
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS status_measure VARCHAR(20) NOT NULL DEFAULT 'new';
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS status_install VARCHAR(20) NOT NULL DEFAULT 'new';
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS status_delivery VARCHAR(20) NOT NULL DEFAULT 'new';
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS payment_delivery_paid BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS payment_delivery_amount NUMERIC(12,2) NULL;
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS delivery_price_rub INTEGER NULL;
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS delivery_distance_km NUMERIC(10,2) NULL;
ALTER TABLE blocks_zamer ADD COLUMN IF NOT EXISTS address_original TEXT NOT NULL DEFAULT '';

-- Legacy rows: copy global assignee/status into per-service fields when empty.
UPDATE blocks_zamer SET
    assigned_measure_login = COALESCE(NULLIF(BTRIM(assigned_measure_login), ''), NULLIF(BTRIM(assigned_to_login), '')),
    assigned_install_login = COALESCE(NULLIF(BTRIM(assigned_install_login), ''), NULLIF(BTRIM(assigned_to_login), '')),
    assigned_delivery_login = COALESCE(NULLIF(BTRIM(assigned_delivery_login), ''), NULLIF(BTRIM(assigned_to_login), '')),
    assigned_measure_at = COALESCE(assigned_measure_at, assigned_at),
    assigned_install_at = COALESCE(assigned_install_at, assigned_at),
    assigned_delivery_at = COALESCE(assigned_delivery_at, assigned_at),
    status_measure = CASE WHEN is_measure THEN COALESCE(NULLIF(BTRIM(status_measure), ''), status, 'new') ELSE status_measure END,
    status_install = CASE WHEN is_install THEN COALESCE(NULLIF(BTRIM(status_install), ''), status, 'new') ELSE status_install END,
    status_delivery = CASE WHEN is_delivery THEN COALESCE(NULLIF(BTRIM(status_delivery), ''), status, 'new') ELSE status_delivery END,
    address_original = CASE WHEN BTRIM(address_original) = '' THEN BTRIM(address) ELSE address_original END
WHERE TRUE;

CREATE OR REPLACE FUNCTION mc_notify_mirror_orders_list() RETURNS TRIGGER AS $$
DECLARE
  payload text;
  oid bigint;
BEGIN
  IF TG_TABLE_NAME = 'mirror_orders' THEN
    IF TG_OP = 'DELETE' THEN
      payload := 'mo:delete:' || OLD.id;
    ELSIF TG_OP = 'INSERT' THEN
      payload := 'mo:insert:' || NEW.id;
    ELSE
      payload := 'mo:update:' || NEW.id;
    END IF;
  ELSIF TG_TABLE_NAME = 'mirror_order_items' THEN
    oid := COALESCE(NEW.order_id, OLD.order_id);
    payload := 'mo:update:' || oid;
  ELSIF TG_TABLE_NAME = 'mirror_sales_orders' THEN
    IF TG_OP = 'DELETE' THEN
      payload := 'ms:delete:' || OLD.id;
    ELSIF TG_OP = 'INSERT' THEN
      payload := 'ms:insert:' || NEW.id;
    ELSE
      payload := 'ms:update:' || NEW.id;
    END IF;
  ELSIF TG_TABLE_NAME = 'mirror_clients' THEN
    IF TG_OP = 'DELETE' THEN
      payload := 'cl:delete:' || OLD.id;
    ELSIF TG_OP = 'INSERT' THEN
      payload := 'cl:insert:' || NEW.id;
    ELSE
      payload := 'cl:update:' || NEW.id;
    END IF;
  ELSIF TG_TABLE_NAME = 'mirror_production_events' THEN
    oid := COALESCE(NEW.order_id, OLD.order_id);
    payload := 'pe:' || lower(TG_OP) || ':' || oid;
  ELSIF TG_TABLE_NAME = 'blocks_zamer' THEN
    oid := COALESCE(NEW.mirror_order_id, OLD.mirror_order_id);
    payload := 'bz:' || oid;
  ELSIF TG_TABLE_NAME = 'blocks_zamer_file' THEN
    SELECT z.mirror_order_id INTO oid
    FROM blocks_zamer z
    WHERE z.id = COALESCE(NEW.zamer_id, OLD.zamer_id);
    payload := 'bz:' || COALESCE(oid, 0);
  ELSE
    payload := 'refresh';
  END IF;
  PERFORM pg_notify('mirror_orders_list', payload);
  RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_mirror_order_items_list_notify ON mirror_order_items;
CREATE TRIGGER trg_mirror_order_items_list_notify
  AFTER INSERT OR UPDATE OR DELETE ON mirror_order_items
  FOR EACH ROW
  EXECUTE PROCEDURE mc_notify_mirror_orders_list();
