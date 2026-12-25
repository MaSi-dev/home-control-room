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

A reading may differ from the last accepted one by **8 °C and 20 %**, plus **3 °C and 10 % for each
minute without data**.

- The maker promises a "2s responsive speed"
  ([product page](https://us.govee.com/products/govee-bluetooth-hygrometer-thermometer-h5075)).
  We have not measured how often the values really change. So the limits also allow one new value per minute, which then contains
  the change of a whole minute. We receive an advertisement about every 2 seconds.
- We found no measured data for homes. The limits come from a model in the tests, in which a sensor
  follows a sudden change slowly: a shower (50 to 95 %, two thirds of it in 3 minutes), an open
  window in winter (21 to 0 °C) and the way from the bathroom to the balcony (24 to -8 °C, 90 to
  20 %). The last one fits only with a refresh of a few seconds.
- The limit does not grow while rejected data arrives. Otherwise an imitator would only have to wait.
- **Changed values that stay for 10 minutes** without a value near the old ones are the new state.
  So no real sensor is locked out for ever. If real and false readings alternate, the real ones win.
- **After a start, or 10 minutes without data,** the first reading is accepted. If another one
  contradicts it within a minute, nobody can know who is real. Then no reading counts until one kind
  has been alone for 10 minutes.

## Known limits

- Somebody who imitates the address can send false values within the limits, or move them slowly.
  They can also replace a sensor that is silent. This is not a protection against a skilled attacker.
- They can also stop our readings, for example with false ones right after a start. The room is then
  `suspicious`. A radio jammer could do the same.
- A real change that is faster than the limits pauses the room for 10 minutes.
- Other data than readings, such as a sensor error, is not checked for jumps.
- The limits should be checked with the real sensors.
