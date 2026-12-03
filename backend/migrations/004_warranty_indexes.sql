CREATE INDEX warranty_observations_machine_time ON warranty_observations (machine_id, observed_at, id);
CREATE INDEX warranty_repairs_time ON warranty_repairs (repaired_at, machine_id);
CREATE INDEX warranty_settlements_recent ON warranty_settlements (created_at DESC, id DESC);
CREATE INDEX warranty_settlements_state ON warranty_settlements (state);
CREATE INDEX warranty_receipts_settlement ON warranty_receipts (settlement_id, created_at DESC);
