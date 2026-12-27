/**
 * The types of docs/api.md, and nothing else. Names and order follow the contract, so this file
 * is easy to compare with docs/openapi.json, or to replace when the backend delivers it.
 */

/** UTC in ISO 8601. */
export type Time = string;

export type ErrorCode =
  | "bad_request"
  | "not_logged_in"
  | "wrong_login"
  | "forbidden"
  | "csrf"
  | "password_change_required"
  | "not_found"
  | "username_taken"
  | "last_admin"
  | "conflict"
  | "room_has_open_ticket"
  | "invalid"
  | "too_many_attempts"
  | "unavailable";

export interface ErrorBody {
  error: { code: ErrorCode; message: string; fields?: Record<string, string> };
}

export type Role = "resident" | "admin";

// Session and own account

export interface LoginRequest {
  username: string;
  password: string;
}

export interface PasswordChangeRequest {
  current_password: string;
  new_password: string;
}

export interface Session {
  user: SessionUser;
  csrf_token: string;
}

export interface SessionUser {
  id: number;
  username: string;
  display_name: string;
  role: Role;
  must_change_password: boolean;
}

// Rooms and readings

export type RoomStatus = "ok" | "silent" | "suspicious" | "no_data";

export interface Reading {
  measured_at: Time;
  temperature: number;
  humidity: number;
  battery: number;
  rssi: number;
}

export type MouldRisk = "low" | "medium" | "high";

export interface Climate {
  dew_point: number | null;
  absolute_humidity: number | null;
  known_hours: number | null;
  damp_hours: number | null;
  surface_humidity: number | null;
  mould_risk: MouldRisk | null;
}

/** What the thermostats report. It is separate from the humidity sensor of the room. */
export interface Heating {
  measured_at: Time;
  temperature: number;
  target_temperature: number | null;
  valve_position: number | null;
  status: HeatingStatus;
}

export type HeatingStatus = "ok" | "silent";

export interface Light {
  name: string;
  measured_at: Time;
  reachable: boolean;
  /** Null: unknown, because the light is not reachable. */
  on: boolean | null;
  brightness: number | null;
  status: LightStatus;
}

export type LightStatus = "ok" | "silent";

export interface HumidityLimits {
  open_above: number;
  close_below: number;
  minutes: number;
}

export interface Room {
  id: number;
  name: string;
  status: RoomStatus;
  /** Whether a humidity sensor has ever sent something for this room. */
  had_sensor: boolean;
  latest: Reading | null;
  climate: Climate;
  heating: Heating | null;
  lights: Light[];
  limits: HumidityLimits;
  open_ticket: { id: number; number: string } | null;
}

export interface RoomList {
  items: Room[];
  server_time: Time;
}

export type HistoryRange = "24h" | "7d" | "30d";

export interface HistoryPoint {
  time: Time;
  temperature: number;
  temperature_min: number;
  temperature_max: number;
  humidity: number;
  humidity_min: number;
  humidity_max: number;
}

export interface History {
  range: HistoryRange;
  from: Time;
  to: Time;
  step_seconds: number;
  points: HistoryPoint[];
}

// Tickets

export type TicketState = "open" | "closed" | "all";

export type TicketStatus = "new" | "in_progress" | "on_hold" | "closed";

export type Priority = "critical" | "high" | "medium" | "low";

export interface TicketRoom {
  id: number;
  name: string;
}

export interface TicketDetails extends HumidityLimits {
  highest_humidity: number;
}

export interface Ticket {
  id: number;
  number: string;
  kind: "humidity";
  room: TicketRoom;
  status: TicketStatus;
  priority: Priority;
  assignee: Person | null;
  opened_at: Time;
  due_at: Time;
  overdue: boolean;
  /** The last time, or `null` if it never happened. The target time counts from here. */
  reopened_at: Time | null;
  closed_at: Time | null;
  version: number;
  details: TicketDetails;
}

export interface TicketEntry {
  id: number;
  time: Time;
  /** `null` is the system. */
  actor: Person | null;
  kind: "opened" | "changed" | "comment" | "closed" | "reopened";
  /** The old and the new value of each field. */
  changes: Record<string, (string | null)[]>;
  /** What a person has typed. Never show it as HTML. */
  text: string | null;
}

export interface TicketWithHistory extends Ticket {
  history: TicketEntry[];
}

export interface TicketChangeRequest {
  version: number;
  status?: TicketStatus;
  priority?: Priority;
  assignee_id?: number | null;
}

export interface CommentRequest {
  text: string;
}

export interface ReopenRequest {
  version: number;
  reason: string;
}

// Users

export interface Person {
  id: number;
  display_name: string;
}

export interface PersonList {
  items: Person[];
}

export interface User {
  id: number;
  username: string;
  display_name: string;
  role: Role;
  active: boolean;
  must_change_password: boolean;
  created_at: Time;
  last_login_at: Time | null;
}

export interface UserList {
  items: User[];
}

export interface UserCreateRequest {
  username: string;
  display_name: string;
  role: Role;
  password: string;
}

export interface UserChangeRequest {
  display_name?: string;
  role?: Role;
  active?: boolean;
}

export interface PasswordResetRequest {
  password: string;
}

// Audit log

export interface AuditEntry {
  id: number;
  time: Time;
  /** `null` is the system or the command line. */
  actor: Person | null;
  /** For example `user.created`. New actions can appear at any time, so this is only text. */
  action: string;
  /** For example `user:2`. */
  target: string | null;
  details: Record<string, unknown>;
}

export interface Page<Item> {
  items: Item[];
  next: string | null;
}
