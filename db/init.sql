CREATE EXTENSION IF NOT EXISTS vector;


-- Bronze idempotency indexes
CREATE UNIQUE INDEX IF NOT EXISTS uq_nodal_settlements_utr_number
  ON bronze.nodal_settlements (utr_number)
  WHERE utr_number IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_gateway_webhooks_payload_md5
  ON bronze.gateway_webhooks (md5(raw_payload::text));
