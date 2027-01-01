import type { Language } from "../../src/lib/settings.ts";
import type { Air, DayTime, RoomCount } from "./demo.ts";

/** Only the texts that the real app does not have yet. All others come from `src/i18n`. */
const en = {
  fine: "Fine",
  noValue: "No current value",
  lastAt: (time: string) => `Last reading ${time}`,
  lastAnswer: (time: string, age: string) => `Last answer at ${time}, ${age}`,
  whileFresh: "The charts end at the last reading.",
  moreTickets: (count: number) => (count === 1 ? "1 more open ticket" : `${count} more tickets`),
  left: (hours: number, minutes: number) =>
    hours > 0 ? `${hours} h ${minutes} min left` : `${minutes} min left`,
  rule: (priority: string, hours: number) =>
    `Target for priority “${priority.toLowerCase()}”: ${hours} hours`,
  met: "Target time met",
  missed: "Target time missed",
  more: "More from the rooms",
  readOnly: "Heating and lights are display only.",
  target: (value: string) => `set to ${value}`,
  valve: (value: string) => `valve ${value} open`,
  lightsOn: (count: number) => `${count} on`,
  lightsOff: "all off",
  away: (count: number) => `${count} not reachable`,
  none: "none",
  batteryThen: "Battery at the last reading",
  picture: "What the picture shows",
  time: { morning: "Morning", midday: "Midday", sunset: "Sunset", night: "Night" } satisfies Record<
    DayTime,
    string
  >,
  sky: (time: string) => `Sky: ${time.toLowerCase()}`,
  clear: "Clear air: no room is too humid",
  mist: (count: number) => (count === 1 ? "Mist: 1 room is too humid" : `Mist: ${count} rooms`),
  dashed: (count: number) =>
    count === 1 ? "Dashed: 1 room without fresh data" : `Dashed: ${count} rooms without fresh data`,
  sketch: "Only a sketch: no fresh data",
  noFlag: "No flag: no open ticket",
  flag: (count: number) => (count === 1 ? "Flag: 1 open ticket" : `Flag: ${count} open tickets`),
  /** What the invented people have typed. */
  typed: {
    aired: "Window wide open for ten minutes. It is getting better.",
    towels: "Two wet towels were still hanging there. They are gone now.",
  } as Record<string, string>,
  signedOut: "You are logged out.",
  demo: {
    button: "Demo",
    label: "Demo controls, not part of the app",
    time: "Time",
    air: "Home",
    airs: {
      fine: "All fine",
      humid: "Humid, open ticket",
      silent: "One sensor silent",
      lost: "No fresh data",
    } satisfies Record<Air, string>,
    rooms: "Rooms",
    counts: { three: "3", six: "6" } satisfies Record<RoomCount, string>,
    language: "Language",
    login: "Invented login for this demo:",
    users: "This page is not part of the prototype. The real app has it already.",
  },
};

const de: typeof en = {
  fine: "Gut",
  noValue: "Kein aktueller Wert",
  lastAt: (time) => `Letzte Messung ${time}`,
  lastAnswer: (time, age) => `Letzte Antwort um ${time}, ${age}`,
  whileFresh: "Die Diagramme enden bei der letzten Messung.",
  moreTickets: (count) =>
    count === 1 ? "1 weiteres offenes Ticket" : `${count} weitere offene Tickets`,
  left: (hours, minutes) =>
    hours > 0 ? `noch ${hours} Std. ${minutes} Min.` : `noch ${minutes} Min.`,
  rule: (priority, hours) => `Ziel bei Priorität „${priority.toLowerCase()}“: ${hours} Stunden`,
  met: "Zielzeit eingehalten",
  missed: "Zielzeit verpasst",
  more: "Mehr aus den Räumen",
  readOnly: "Heizung und Lampen werden nur angezeigt.",
  target: (value) => `Soll ${value}`,
  valve: (value) => `Ventil ${value} offen`,
  lightsOn: (count) => `${count} an`,
  lightsOff: "alle aus",
  away: (count) => `${count} nicht erreichbar`,
  none: "keine",
  batteryThen: "Batterie bei der letzten Messung",
  picture: "Was das Bild zeigt",
  time: { morning: "Morgen", midday: "Mittag", sunset: "Sonnenuntergang", night: "Nacht" },
  sky: (time) => `Himmel: ${time}`,
  clear: "Klare Luft: Kein Raum ist zu feucht",
  mist: (count) => (count === 1 ? "Nebel: 1 Raum ist zu feucht" : `Nebel: ${count} Räume`),
  dashed: (count) =>
    count === 1
      ? "Gestrichelt: 1 Raum ohne frische Daten"
      : `Gestrichelt: ${count} Räume ohne frische Daten`,
  sketch: "Nur eine Skizze: keine frischen Daten",
  noFlag: "Keine Fahne: kein offenes Ticket",
  flag: (count) => (count === 1 ? "Fahne: 1 offenes Ticket" : `Fahne: ${count} offene Tickets`),
  typed: {
    aired: "Fenster zehn Minuten ganz geöffnet. Es wird schon besser.",
    towels: "Da hingen noch zwei nasse Handtücher. Jetzt sind sie weg.",
  },
  signedOut: "Du bist abgemeldet.",
  demo: {
    button: "Demo",
    label: "Steuerung der Demo, nicht Teil der App",
    time: "Zeit",
    air: "Zuhause",
    airs: {
      fine: "Alles gut",
      humid: "Feucht, offenes Ticket",
      silent: "Ein Sensor still",
      lost: "Keine frischen Daten",
    },
    rooms: "Räume",
    counts: { three: "3", six: "6" },
    language: "Sprache",
    login: "Erfundener Zugang für diese Demo:",
    users: "Diese Seite ist nicht Teil des Prototyps. In der echten App gibt es sie schon.",
  },
};

export const texts: Record<Language, typeof en> = { en, de };
