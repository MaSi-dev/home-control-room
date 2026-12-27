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

The server calculates the humidity at the spot for each of the last 24 hours. The first line that is true
is the risk:

| Average of the hours | or hours with 80 % or more | Risk |
|---|---|---|
| 80 % or more | 12 or more | high |
| 70 % or more | 6 or more | medium |
| everything else | | low |

The hours are there because an average hides long damp times: with 63 % in the room for 13 hours and 36 % for
11 hours, at 20 °C, the average at the spot is only 67 %. But it was 84 % there for 13 hours.

- **12 hours** come from a report by DIN, quoted by the Bavarian Ministry of Economic Affairs [7]: mould
  can appear "if on at least five consecutive days, the relative humidity at the surface is more than 80 %
  for at least 12 hours a day. With higher humidity, shorter times are to be expected" (our translation). We
  do not wait for five days, so our "high" comes earlier than in the source.
- **6 hours** have no source. They are our own careful choice, half of the 12.

All values are rounded to whole numbers first, so the numbers and the word always fit together. The room
needs this humidity, if it stays the same for the whole day:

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
| The last 24 hours | Mould needs time. A shower alone is no risk | The latest reading |
| The spot is calculated for each hour alone, at most 100 %, and then averaged | Warm and cold hours mixed can give more than any hour had | The average water in the air at the average temperature |
| One calculation for each hour, from its average temperature and humidity | In the demo, this differs from single readings by less than 1 point, also on days with showers | Every reading: 60 times as many numbers for nearly the same result |
| Each hour counts the same, and 12 of the 24 need a reading. Otherwise there is no estimate | An hour with a bad reception counts too, and a new sensor makes no guess | A guess from fewer |
| Hours without a reading are not counted as dry. The web app says how many hours are known, unless the risk is high | They may have been damp | To raise the risk for them |
| The 24 hours end now, at the time of the database. A reading from the next 5 minutes can be shown as the latest one, but does not count here | It says nothing about the past, and must not make a silent sensor look current | |
| No risk while the sensor is silent or suspicious | It would look as if it were from now. The state of the sensor is what matters then | The last known one |
| In the web app it never has the colour of a warning. "All rooms are fine" needs a known low risk in every room. Otherwise the headline is "Nothing urgent". The same is true while the heating of a room [reports nothing](0012-bosch.md) | It is an estimate, and in summer too high. But without a low risk, nobody knows that all is fine | An alarm |
| With an open ticket or too humid air, a low risk does not say "nothing to do". It explains that the risk is about the last 24 hours, and tickets are about the last minutes | Both can be right | |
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

The query changed a little after this. Compared on a Mac with the same amount of readings, it is as fast as
before the change (3.5 ms both).

## Known limits

- **Summer:** too high. It is not 5 °C outside then, and the walls are nearly as warm as the room.
- **Well insulated buildings:** too high. Their walls are warmer.
- **Old buildings with cold corners, or furniture in front of an outside wall:** too low. On very cold
  days too.
- **The sensor:** according to its manual [6], the H5075 can be wrong by 3 % humidity and 0.3 °C. At
  20 °C, 3 % more are 4 % more at the spot. So near a limit, the risk can be one level wrong.
- **One day** is a short time, and the source for the 12 hours speaks of five days [7]. So "high" is an early
  sign, and says nothing about whether there is mould.
- **The hours** are counted back from now, and not from the full hour. So the same reading can move into
  another hour a minute later. If several hours are near 80 %, their number can change by more than one at
  once, and with it the risk. In a test, 12 damp hours became 10, and "high" became "medium".
- Rooms without an outside wall have no such cold spot. A sensor on a balcony gets a risk too, which
  means nothing there.
- The standards themselves cost money. We know what they say from the public sources below.

## Sources

1. O. Alduchov, R. Eskridge: Improved Magnus' form approximation of saturation vapor pressure. Journal of Applied
   Meteorology 35, 1996, page 601. We used the free [report](https://www.osti.gov/biblio/548871) of 1997 with
   the same title, formula "AEKR", table III.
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
   page 2, which quotes section 4.2.1 of DIN-Fachbericht 4108-8 of September 2010: "Schimmelpilzbildung
   (kann) auftreten, wenn an mindestens fünf aufeinander folgenden Tagen die relative Luftfeuchte auf der
   Bauteiloberfläche mindestens 12 h/d (Stunden pro Tag) einen Wert von mehr als 80 % aufweist. Bei höheren
   Luftfeuchten sind kürzere Zeiträume zu erwarten."
