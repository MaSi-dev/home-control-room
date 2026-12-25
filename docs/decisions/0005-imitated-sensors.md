# 0005: Protection against imitated sensors

Date: 2026-12-25. Status: proposed by the developer, open for the Product Owner.

Every device nearby can use the Bluetooth name of our sensors and send false readings.

| Decision | Why | Not chosen |
|---|---|---|
| Each sensor needs its address in the private config | Data counts only if name and address fit | Optional: half protected without a notice |
| Data from a wrong address is ignored before anything is remembered | A flood needs no memory and cannot push out the real sensor | A limited list of senders |
| Readings that jump too far are rejected | An address can be imitated too, with cheap tools | Trust the address alone |
| The server learns only the room, time and reason | No names, addresses or false values in the broker, database or logs | Store false readings with a mark |

## Limits for jumps

A reading must fit to **every accepted reading of the last 10 minutes**. It may differ from each of
them by **8 °C and 20 %**, plus **3 °C and 10 % for each minute since then**. So many small steps get
no further than one large step. To need little memory, only the highest and lowest values of each
10 seconds are kept.

- The maker promises a "2s responsive speed"
  ([product page](https://us.govee.com/products/govee-bluetooth-hygrometer-thermometer-h5075)).
  We have not measured how often the values really change. So the limits also allow one new value per
  minute, which then contains the change of a whole minute. We receive an advertisement about every
  2 seconds.
- We found no measured data for homes. The limits come from a model in the tests, in which a sensor
  follows a sudden change slowly. These changes are accepted: a shower (50 to 95 %, two thirds of it
  in 3 minutes), the time after it, and an open window in winter (21 to 0 °C in 4 minutes).
- **Moving a sensor between a room and a cold balcony is rejected** if the sensor is fast (two thirds
  of 24 to -8 °C in 4 minutes and of 90 to 20 % in one minute). The room is then paused for up to
  12 minutes in the model. Limits that allow this would also allow a false jump by 40 %.
- The limit does not grow while rejected data arrives. Otherwise an imitator would only have to wait.
- **Changed values that stay for 10 minutes** without a value near the old ones are the new state.
  So no real sensor is locked out for ever.

## Real and false readings at the same time

- **False values far away:** the readings that were there first win, and the others are rejected.
- **False values that move away in small steps:** as soon as they are too far from the real ones, one
  of the two is rejected. If the rejected reading is near the accepted ones of the last 10 minutes
  (up to 2 °C and 5 % outside of their range), two devices were mixed. Nobody can know which one is
  real, so **no reading counts** until one kind has been alone for 10 minutes.
- **After a start, or 10 minutes without data,** the first reading is accepted. If another one
  contradicts it within a minute, no reading counts either, as above.

## Known limits

- Somebody who imitates the address can send false values within the limits: up to 8 °C and 20 % away
  from the real ones, and a little more if we receive the real sensor rarely (10 % more for each
  minute between two real readings). This does not cause a warning.
- They can replace a sensor that is silent, for example with a jammer. Then false values can move by
  3 °C and 10 % per minute without a warning. After 10 minutes, every value is accepted. If the real
  sensor returns earlier, it is noticed. If their readings are the only ones in the first minute
  after a start, they count as the real ones.
- They can stop our readings for as long as they send, and for 10 minutes after that. The room is then
  `suspicious`. We prefer no values to false ones. A radio jammer could do the same.
- A real change that is faster than the limits pauses the room for about 10 minutes, see above.
- Data that BlueZ received under another name never counts, but data from before the name was known
  does.
- The search for addresses and sensor names in rooms finds mistakes, not every possible spelling.
- Other data than readings, such as a sensor error, is not checked for jumps.
- The limits should be checked with the real sensors.
