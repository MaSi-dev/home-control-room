import type { Language } from "../../src/lib/settings.ts";
import type { Air, DayTime, Design } from "./demo.ts";

/** Only the texts that the real app does not have yet. All others come from `src/i18n`. */
const en = {
  picture: "What the picture shows",
  time: { morning: "Morning", midday: "Midday", sunset: "Sunset", night: "Night" } satisfies Record<
    DayTime,
    string
  >,
  clear: "Clear: the air is fine in all rooms",
  mist: (count: number) =>
    count === 1 ? "Mist: 1 room is too humid" : `Mist: ${count} rooms are too humid`,
  unknown: (count: number) =>
    count === 1 ? "Dashed: 1 room has no fresh data" : `Dashed: ${count} rooms have no fresh data`,
  sketch: "Only a sketch: no fresh data",
  noTicket: "No open ticket",
  tickets: (count: number) => (count === 1 ? "Flag: 1 open ticket" : `Flag: ${count} open tickets`),
  beacons: (count: number) =>
    count === 1 ? "Beacon: 1 open ticket" : `Beacon: ${count} open tickets`,
  inRange: "Fine",
  last: "Last known",
  lastFrom: (age: string) => `Old value, ${age}`,
  readOnly: "Display only",
  thermostats: (count: number) =>
    count === 1 ? "1 thermostat reports" : `${count} thermostats report`,
  valves: (count: number) => (count === 1 ? "1 valve is open" : `${count} valves are open`),
  valvesClosed: "All valves are closed",
  lightsOn: (count: number) => (count === 1 ? "1 light is on" : `${count} lights are on`),
  lightsOff: "All lights are off",
  unreachable: (count: number) => `${count} not reachable`,
  oldState: "Old state, may be wrong now",
  openTicket: "Open the ticket",
  demo: {
    label: "Demo controls, not part of the app",
    design: "Direction",
    designs: { house: "A: House on the hill", ridges: "B: Ridges" } satisfies Record<
      Design,
      string
    >,
    time: "Time",
    air: "Home",
    airs: {
      fine: "All fine",
      humid: "Humid, open ticket",
      silent: "One sensor silent",
      lost: "No fresh data",
    } satisfies Record<Air, string>,
    language: "Language",
    later: "This page comes in step 2.",
  },
};

const de: typeof en = {
  picture: "Was das Bild zeigt",
  time: { morning: "Morgen", midday: "Mittag", sunset: "Sonnenuntergang", night: "Nacht" },
  clear: "Klar: Die Luft ist in allen Räumen gut",
  mist: (count) =>
    count === 1 ? "Nebel: 1 Raum ist zu feucht" : `Nebel: ${count} Räume sind zu feucht`,
  unknown: (count) =>
    count === 1
      ? "Gestrichelt: 1 Raum ohne frische Daten"
      : `Gestrichelt: ${count} Räume ohne frische Daten`,
  sketch: "Nur eine Skizze: keine frischen Daten",
  noTicket: "Kein offenes Ticket",
  tickets: (count) => (count === 1 ? "Fahne: 1 offenes Ticket" : `Fahne: ${count} offene Tickets`),
  beacons: (count) =>
    count === 1 ? "Leuchtfeuer: 1 offenes Ticket" : `Leuchtfeuer: ${count} offene Tickets`,
  inRange: "Gut",
  last: "Zuletzt bekannt",
  lastFrom: (age) => `Alter Wert, ${age}`,
  readOnly: "Nur Anzeige",
  thermostats: (count) =>
    count === 1 ? "1 Thermostat meldet sich" : `${count} Thermostate melden sich`,
  valves: (count) => (count === 1 ? "1 Ventil ist offen" : `${count} Ventile sind offen`),
  valvesClosed: "Alle Ventile sind geschlossen",
  lightsOn: (count) => (count === 1 ? "1 Lampe ist an" : `${count} Lampen sind an`),
  lightsOff: "Alle Lampen sind aus",
  unreachable: (count) => `${count} nicht erreichbar`,
  oldState: "Alter Stand, kann jetzt falsch sein",
  openTicket: "Ticket öffnen",
  demo: {
    label: "Steuerung der Demo, nicht Teil der App",
    design: "Richtung",
    designs: { house: "A: Haus am Hang", ridges: "B: Bergrücken" },
    time: "Zeit",
    air: "Zuhause",
    airs: {
      fine: "Alles gut",
      humid: "Feucht, offenes Ticket",
      silent: "Ein Sensor still",
      lost: "Keine frischen Daten",
    },
    language: "Sprache",
    later: "Diese Seite kommt in Schritt 2.",
  },
};

export const texts: Record<Language, typeof en> = { en, de };
