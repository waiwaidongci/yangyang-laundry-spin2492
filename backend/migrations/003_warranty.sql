-- Warranty settlement for spin-dry repairs.
-- Observations are keyed by machine and collection time so that pre/post repair
-- scoring, untreated control drift and late repair records share one timeline.
CREATE TABLE warranty_observations (
    id text PRIMARY KEY,
    machine_id text NOT NULL,
    observed_at timestamptz NOT NULL,
    rms_mm_s double precision NOT NULL,
    amps double precision NOT NULL,
    spin_up_s double precision NOT NULL,
    load_kg double precision NOT NULL,
    checksum char(64) NOT NULL,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE warranty_repairs (
    id uuid PRIMARY KEY,
    machine_id text NOT NULL,
    repaired_at timestamptz NOT NULL,
    note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 600),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid REFERENCES users(id),
    UNIQUE (machine_id, repaired_at)
);

CREATE TABLE warranty_settlements (
    id uuid PRIMARY KEY,
    machine_id text NOT NULL,
    repaired_at timestamptz NOT NULL,
    repair_id uuid NOT NULL REFERENCES warranty_repairs(id),
    amount_cents bigint NOT NULL CHECK (amount_cents BETWEEN 0 AND 100000000000),
    parameters jsonb NOT NULL,
    verdict text NOT NULL DEFAULT 'indeterminate' CHECK (verdict IN ('pass','fail','indeterminate')),
    state text NOT NULL DEFAULT 'held' CHECK (state IN ('held','payable','paid','not_due','clawback_due')),
    revision integer NOT NULL DEFAULT 0 CHECK (revision >= 0),
    payable_cents bigint NOT NULL DEFAULT 0 CHECK (payable_cents >= 0),
    net_paid_cents bigint NOT NULL DEFAULT 0,
    outstanding_cents bigint NOT NULL DEFAULT 0,
    adjusted_improvement double precision,
    threshold double precision,
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    control_machines text[] NOT NULL DEFAULT '{}',
    control_through timestamptz,
    last_hold_reason text,
    last_hold_at timestamptz,
    basis jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (machine_id, repaired_at)
);

CREATE TABLE warranty_revisions (
    settlement_id uuid NOT NULL REFERENCES warranty_settlements(id),
    revision integer NOT NULL CHECK (revision >= 1),
    trigger text NOT NULL CHECK (trigger IN ('initial','recalculate','control_repair')),
    verdict text NOT NULL CHECK (verdict IN ('pass','fail','indeterminate')),
    adjusted_improvement double precision,
    threshold double precision,
    payable_cents bigint NOT NULL,
    net_paid_cents bigint NOT NULL,
    outstanding_cents bigint NOT NULL,
    basis jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (settlement_id, revision)
);

CREATE TABLE warranty_receipts (
    id uuid PRIMARY KEY,
    settlement_id uuid NOT NULL REFERENCES warranty_settlements(id),
    kind text NOT NULL CHECK (kind IN ('payment','clawback')),
    amount_cents bigint NOT NULL CHECK (amount_cents > 0),
    receipt_key text NOT NULL UNIQUE,
    revision integer NOT NULL,
    note text,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- A single receipt is applied to one settlement revision; replays with the same
-- key return the stored receipt and must not move the net paid amount again.
CREATE INDEX warranty_receipts_revision ON warranty_receipts (settlement_id, revision);
