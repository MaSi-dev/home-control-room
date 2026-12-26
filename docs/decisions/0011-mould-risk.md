# 0011: Risk of mould

Date: 2026-12-26. Status: ordered by the Product Owner. The details are proposed by the lead developer
and a developer.

Ordered: dew point and absolute humidity from temperature and humidity, a risk of mould for each room,
a documented formula, honest advice about airing, and no tickets from this value yet.

## Formulas

`T` is the temperature in °C, and `RH` the relative humidity in %. The code is in
[climate.py](../../src/home_control_room/server/climate.py).

| Value | Formula |
|---|---|
| Saturation pressure, hPa | `es(T) = 6.1094 * exp(17.625 * T / (243.04 + T))` |
| Vapour pressure, hPa | `e = RH / 100 * es(T)` |
| Dew point, °C | `x = ln(e / 6.1094)`, then `243.04 * x / (17.625 - x)` |
| Absolute humidity, g/m³ | `216.679 * e / (T + 273.15)` |
| Assumed cold spot, °C | `Ts = T - 0.30 * (T - 5)`, but never warmer than the room |
| Humidity at this spot, % | `100 * e / es(Ts)`, at most 100 |

The first one is the Magnus formula with the numbers of Alduchov and Eskridge [1]. According to
them, its error is at most 0.4 % from -40 to 50 °C. The absolute humidity follows from the law for
ideal gases. The tests compare both with a published table [2].

The dew point is the one over liquid water, also below 0 °C. Frost forms a little above it. Air with 0 %
has no dew point, so the value is `null`.

## From the humidity to the risk

Mould needs a humid surface, and the coldest spot of a wall is the most humid one. The mould guide of the
Umweltbundesamt [3] says about the humidity directly at the surface: below about 70 %, nothing grows. From
80 %, many kinds that are common in rooms can grow. In between, it is less likely.

| Humidity at the spot | Risk |
|---|---|
| below 70 % | low |
| 70 to 79 % | medium |
| 80 % or more | high |

It is rounded to whole numbers first, so the number and the word always fit together. The room needs
this humidity, if it stays the same for the whole day:

| Room | medium from | high from |
|---|---|---|
| 5 °C | 70 % | 80 % |
| 10 °C | 63 % | 72 % |
| 14 °C | 59 % | 67 % |
| 16 °C | 57 % | 65 % |
| 18 °C | 55 % | 62 % |
| 20 °C | 53 % | 60 % |
| 22 °C | 51 % | 58 % |
| 24 °C | 49 % | 57 % |
| 26 °C | 48 % | 55 % |

| Decision | Why | Not chosen |
|---|---|---|
| The spot is 70 % of the way from the outside to the room (`fRsi` = 0.70) | The lowest value that DIN 4108-2 allows for new corners [4] | A value for old buildings, which nobody knows |
| 5 °C outside, a mild winter day | The standard calculates with -5 °C [5]. Then a room with 20 °C would be "high" from 50 % on, all the year. That is right for its purpose, the planning of buildings, but it would warn nearly everyone | -5 °C, or the weather from the internet |
| The average of the last 24 hours | Mould needs time. A shower alone is no risk | The latest reading |
| The average is that of the vapour pressure, calculated for each hour | Relative humidity changes with the temperature alone. In the demo, hours and single readings differ by 0.01 points | Every reading: 60 times as many numbers for the same result |
| Each hour counts the same, and 12 of the 24 need a reading. Otherwise there is no estimate | An hour with a bad reception counts too, and a new sensor makes no guess | A guess from fewer |
| No risk while the sensor is silent or suspicious | It would look as if it were from now. The state of the sensor is what matters then | The last known one |
| In the web app it never has the colour of a warning. A high one only changes "All rooms are fine" to "Nothing urgent" | It is an estimate, and in summer too high | An alarm |
| No ticket, no entry in the audit log | Ordered | |
| The advice says when airing helps, and not that it helps now | Nobody measures the air outside | "Open the window now" |

## Cost

The app asks every 30 seconds. Measured on 2026-12-26 on a virtual Debian 13 arm64 machine, with the
settings of `compose.yaml` and invented readings of 6 rooms for one year (3.15 million):

| Query of `GET /api/rooms` | Before | Now |
|---|---|---|
| Normally | 0.3 ms | 2.3 ms |
| First one after a restart, with nothing in memory | 0.7 ms | 8.5 ms |

The first one reads about 1 MB. A Pi with an SD card is slower. So nothing is stored or kept in memory.

## Known limits

- **Summer:** too high. It is not 5 °C outside then, and the walls are nearly as warm as the room.
- **Well insulated buildings:** too high. Their walls are warmer.
- **Old buildings with cold corners, or furniture in front of an outside wall:** too low. On very cold
  days too.
- **The sensor:** according to its manual [6], the H5075 can be wrong by 3 % humidity and 0.3 °C. At
  20 °C, 3 % more are 4 % more at the spot. So near a limit, the risk can be one level wrong.
- **One day** is a short time. A report by DIN expects mould when more than 80 % at the surface last for at
  least 12 hours a day on five days in a row [7]. So "high" is an early sign, and says nothing about whether
  there is mould.
- Rooms without an outside wall have no such cold spot. A sensor on a balcony gets a risk too, which
  means nothing there.
- The standards themselves cost money. We know what they say from the public sources below.

## Sources

1. O. Alduchov, R. Eskridge: Improved Magnus' form approximation of saturation vapor pressure, 1996.
   [Report](https://www.osti.gov/biblio/548871), formula "AEKR", table III.
2. HyperPhysics, Georgia State University:
   [Saturated vapor pressure and density](http://hyperphysics.phy-astr.gsu.edu/hbase/Kinetic/watvap.html)
3. Umweltbundesamt:
   [Leitfaden zur Vorbeugung, Erfassung und Sanierung von Schimmelbefall in Gebäuden](https://www.umweltbundesamt.de/publikationen/leitfaden-zur-vorbeugung-erfassung-sanierung-von),
   2017, version of 2024. Pages 23 and 24 for the limits, 52 for furniture, 55 for laundry, and 75 to 78
   for airing.
4. Baunetz Wissen:
   [Wärmeschutz: Oberflächentemperatur](https://www.baunetzwissen.de/fassade/fachwissen/bauphysik/waermeschutz-oberflaechentemperatur-154555)
5. Verbraucherzentrale:
   [Führt Wärmedämmung zu Schimmel?](https://www.verbraucherzentrale-rlp.de/node/93859), note 2
6. [Manual of the Govee H5075](https://www.manualslib.com/manual/3614559/Govee-H5075.html), "Specifications"
7. Bavarian Ministry of Economic Affairs:
   [Feuchte Wände und Schimmelbildung](https://www.stmwi.bayern.de/fileadmin/user_upload/stmwi/Energie/Energiewende/Energieeffizienz/08_Hinweise_Energiesparen_Feuchte_Waende_und_Schimmelbildung_gesichert.pdf),
   page 2, which quotes DIN-Fachbericht 4108-8
