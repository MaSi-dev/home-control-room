/**
 * The types of docs/api.md, and nothing else. Names and order follow the contract, so this file
 * is easy to compare with docs/openapi.json, or to replace when the backend delivers it.
 * Tickets are part 5 and still missing here.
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

export interface HumidityLimits {
  open_above: number;
  close_below: number;
  minutes: number;
}

export interface Room {
  id: number;
  name: string;
  status: RoomStatus;
  latest: Reading | null;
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

// Users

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

export interface Actor {
  id: number;
  display_name: string;
}

export interface AuditEntry {
  id: number;
  time: Time;
  /** `null` is the system or the command line. */
  actor: Actor | null;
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
