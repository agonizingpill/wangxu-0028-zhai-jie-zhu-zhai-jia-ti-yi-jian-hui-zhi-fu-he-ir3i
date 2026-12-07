-- 加梯议事厅档位预约：旧楼巡查记录（区间/右删失）、达标日估计快照与档位预订。

CREATE TABLE patrol_buildings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    label text NOT NULL UNIQUE,
    note text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE building_inspections (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    building_id bigint NOT NULL REFERENCES patrol_buildings(id),
    inspection_day integer NOT NULL CHECK (inspection_day >= 1),
    reached boolean NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (building_id, inspection_day)
);
CREATE INDEX building_inspections_by_building ON building_inspections(building_id, inspection_day);

-- 新楼开访日（开访当天记为第 1 天）；一栋演练楼最多登记一次。
CREATE TABLE hall_targets (
    canvass_code text PRIMARY KEY REFERENCES elevator_canvasses(code),
    open_date date NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 每次重算留存一份建议快照；数据变化后未订的建议整体失效（superseded）。
CREATE TABLE hall_recommendations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    canvass_code text NOT NULL REFERENCES elevator_canvasses(code),
    evidence_digest text NOT NULL CHECK (length(evidence_digest)=64),
    sample_size integer NOT NULL CHECK (sample_size >= 1),
    status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','superseded','booked')),
    model jsonb NOT NULL CHECK (jsonb_typeof(model)='object'),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX hall_recommendations_active
    ON hall_recommendations(canvass_code) WHERE status='active';

-- 已订的日期和当时的把握照原单查：预订不可变，重算不影响原单。
CREATE TABLE hall_bookings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    canvass_code text NOT NULL REFERENCES elevator_canvasses(code),
    recommendation_id bigint NOT NULL,
    slot_day integer NOT NULL CHECK (slot_day >= 1),
    slot_kind text NOT NULL CHECK (slot_kind IN ('morning','evening')),
    reach_probability double precision NOT NULL
        CHECK (reach_probability BETWEEN 0 AND 1),
    expected_wait_days double precision NOT NULL CHECK (expected_wait_days >= 0),
    evidence_digest text NOT NULL CHECK (length(evidence_digest)=64),
    booked_by text NOT NULL REFERENCES users(username),
    booked_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (canvass_code, recommendation_id),
    FOREIGN KEY (canvass_code, recommendation_id)
        REFERENCES hall_recommendations(canvass_code, id)
);
CREATE UNIQUE INDEX hall_bookings_one_per_canvass
    ON hall_bookings(canvass_code);
