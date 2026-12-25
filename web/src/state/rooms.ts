import { ApiError, type FailureCode } from "../api/client.ts";
import type { History, HistoryRange, Room } from "../api/types.ts";
import { createStore } from "../lib/store.ts";
import { api } from "./session.ts";

export const REFRESH = 30_000;

/** After this time without an answer, the values count as old: two refreshes were missed. */
export const OLD_AFTER = 75_000;

export interface RoomsState {
  rooms: Room[] | null;
  /** The time of the server at the last answer, and when this device got it. */
  serverTime: number;
  receivedAt: number;
  /** The problem of the last try. The values from before stay visible. */
  problem: FailureCode | null;
}

const NOTHING: RoomsState = { rooms: null, serverTime: 0, receivedAt: 0, problem: null };

export const roomsState = createStore<RoomsState>(NOTHING);

export interface LoadedHistory {
  history: History;
  /** The time of the server when it was loaded. */
  at: number;
}

/** Charts that were already seen, so that changing the range back and forth does not flicker. */
const histories = new Map<string, LoadedHistory>();

let generation = 0;

export function clearRooms() {
  generation += 1;
  roomsState.set(NOTHING);
  histories.clear();
}

export async function loadRooms() {
  const started = generation;
  try {
    const list = await api.rooms();
    if (started !== generation) return;
    roomsState.set({
      rooms: list.items,
      serverTime: Date.parse(list.server_time),
      receivedAt: Date.now(),
      problem: null,
    });
  } catch (error) {
    if (started !== generation) return;
    const problem = error instanceof ApiError ? error.code : "unexpected";
    roomsState.set({ ...roomsState.get(), problem });
  }
}

export function knownHistory(room: number, range: HistoryRange): LoadedHistory | null {
  return histories.get(`${room} ${range}`) ?? null;
}

export async function loadHistory(room: number, range: HistoryRange): Promise<LoadedHistory> {
  const started = generation;
  const history = await api.history(room, range);
  const loaded = { history, at: serverNow(roomsState.get(), Date.now()) };
  if (started === generation) histories.set(`${room} ${range}`, loaded);
  return loaded;
}

/** The time of the server now. The clock of the phone can be wrong, but not its seconds. */
export function serverNow(state: RoomsState, now: number): number {
  return state.serverTime + Math.max(0, now - state.receivedAt);
}

export function isOld(state: RoomsState, now: number): boolean {
  return state.rooms !== null && (state.problem !== null || now - state.receivedAt > OLD_AFTER);
}
