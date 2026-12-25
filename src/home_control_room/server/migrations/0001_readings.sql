-- The first reading of a room creates it.
CREATE TABLE rooms (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE CHECK (length(name) BETWEEN 1 AND 100),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- The primary key makes sure that a message that arrives twice is stored once.
CREATE TABLE readings (
    room_id integer NOT NULL REFERENCES rooms (id),
    measured_at timestamptz NOT NULL,
    temperature numeric(4, 1) NOT NULL CHECK (temperature BETWEEN -100 AND 100), -- °C
    humidity numeric(4, 1) NOT NULL CHECK (humidity BETWEEN 0 AND 100), -- %
    battery smallint NOT NULL CHECK (battery BETWEEN 0 AND 100), -- %
    rssi smallint NOT NULL, -- dBm
    PRIMARY KEY (room_id, measured_at)
);

-- Name each table and right. The audit log of a later part must stay append-only.
GRANT USAGE ON SCHEMA hcr TO hcr_app;
GRANT SELECT, INSERT ON rooms TO hcr_app;
GRANT SELECT, INSERT, DELETE ON readings TO hcr_app;
