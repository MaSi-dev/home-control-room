-- What the thermostats of a room report. It never replaces the readings of a humidity sensor.
CREATE TABLE heating_readings (
    room_id integer NOT NULL REFERENCES rooms (id),
    measured_at timestamptz NOT NULL,
    temperature numeric(4, 1) NOT NULL CHECK (temperature BETWEEN -100 AND 100), -- °C
    target_temperature numeric(4, 1) CHECK (target_temperature BETWEEN 5 AND 30), -- °C, null: unknown
    -- %, of the valve that is open the most. Null: unknown.
    valve_position smallint CHECK (valve_position BETWEEN 0 AND 100),
    clock_was_wrong boolean NOT NULL DEFAULT false, -- as in the table of the readings
    PRIMARY KEY (room_id, measured_at)
);

-- Whether a sensor has ever sent something for this room. The readings themselves are deleted some
-- day. Until now, only sensors could create a room.
ALTER TABLE rooms ADD COLUMN had_sensor boolean NOT NULL DEFAULT true;
ALTER TABLE rooms ALTER COLUMN had_sensor SET DEFAULT false;
GRANT UPDATE (had_sensor) ON rooms TO hcr_worker;

GRANT SELECT ON heating_readings TO hcr_api, hcr_worker;
GRANT DELETE ON heating_readings TO hcr_worker;
GRANT INSERT (room_id, measured_at, temperature, target_temperature, valve_position)
    ON heating_readings TO hcr_worker;
GRANT UPDATE (clock_was_wrong) ON heating_readings TO hcr_worker;
