import type {
  AuditEntry,
  ErrorBody,
  ErrorCode,
  History,
  HistoryRange,
  LoginRequest,
  Page,
  PasswordChangeRequest,
  PasswordResetRequest,
  RoomList,
  Session,
  User,
  UserChangeRequest,
  UserCreateRequest,
  UserList,
} from "./types.ts";

/** `network`: no answer at all. `unexpected`: an answer that does not follow the contract. */
export type FailureCode = ErrorCode | "network" | "unexpected";

export class ApiError extends Error {
  readonly code: FailureCode;
  readonly fields: Record<string, string>;
  /** Seconds, only for `too_many_attempts`. */
  readonly retryAfter: number | null;

  constructor(
    code: FailureCode,
    fields: Record<string, string> = {},
    retryAfter: number | null = null,
  ) {
    super(code);
    this.name = "ApiError";
    this.code = code;
    this.fields = fields;
    this.retryAfter = retryAfter;
  }
}

interface Options {
  fetch: typeof fetch;
  /** The session changed (login, new password, fresh CSRF token) or is gone. */
  onSession: (session: Session | null, reason: "answer" | "expired") => void;
}

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

// The server is in the same home. If it needs longer than this, something is wrong.
const TIMEOUT = 15_000;

export function createClient({ fetch, onSession }: Options) {
  // Only in memory: the token must not be readable after the page is closed.
  let session: Session | null = null;

  function setSession(next: Session | null, reason: "answer" | "expired" = "answer") {
    session = next;
    onSession(next, reason);
  }

  async function send<Answer>(method: Method, path: string, body?: unknown): Promise<Answer> {
    const headers = new Headers({ Accept: "application/json" });
    if (body !== undefined) headers.set("Content-Type", "application/json");
    if (method !== "GET" && session) headers.set("X-CSRF-Token", session.csrf_token);
    let response: Response;
    let text: string;
    try {
      response = await fetch(`/api${path}`, {
        method,
        headers,
        body: body === undefined ? null : JSON.stringify(body),
        credentials: "same-origin",
        cache: "no-store",
        signal: AbortSignal.timeout(TIMEOUT),
      });
      text = await response.text();
    } catch {
      throw new ApiError("network");
    }
    if (response.ok) {
      if (response.status === 204) return undefined as Answer;
      try {
        return JSON.parse(text) as Answer;
      } catch {
        throw new ApiError("unexpected");
      }
    }
    throw toError(response, text);
  }

  /** Like `send`, but reacts to a lost session, an old CSRF token and a temporary password. */
  async function request<Answer>(method: Method, path: string, body?: unknown): Promise<Answer> {
    const before = session;
    try {
      return await send<Answer>(method, path, body);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      // A late answer to an old request must not end a session that is newer than the request.
      const current = before === session;
      if (error.code === "not_logged_in" && current) setSession(null, "expired");
      if (error.code === "password_change_required" && current) await loadSession();
      if (error.code === "csrf" && before) {
        // Another tab logged in again and got a new token. The server refused the request
        // before doing anything, so it is safe to send it once more, but only as the same user.
        const fresh = current ? await loadSession() : session;
        if (fresh?.user.id === before.user.id) return send<Answer>(method, path, body);
      }
      throw error;
    }
  }

  async function loadSession(): Promise<Session | null> {
    try {
      const answer = await send<Session>("GET", "/session");
      setSession(answer);
      return answer;
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== "not_logged_in") throw error;
      setSession(null, session ? "expired" : "answer");
      return null;
    }
  }

  return {
    loadSession,
    async login(body: LoginRequest) {
      setSession(await send<Session>("POST", "/session", body));
    },
    async logout() {
      try {
        await request("DELETE", "/session");
      } catch (error) {
        // Without a session we already are where we wanted to be.
        if (!(error instanceof ApiError) || error.code !== "not_logged_in") throw error;
      }
      setSession(null);
    },
    async changePassword(body: PasswordChangeRequest) {
      setSession(await request<Session>("PUT", "/me/password", body));
    },
    rooms: () => request<RoomList>("GET", "/rooms"),
    history: (room: number, range: HistoryRange) =>
      request<History>("GET", `/rooms/${room}/history?range=${range}`),
    users: () => request<UserList>("GET", "/users"),
    createUser: (body: UserCreateRequest) => request<User>("POST", "/users", body),
    changeUser: (id: number, body: UserChangeRequest) =>
      request<User>("PATCH", `/users/${id}`, body),
    resetPassword: (id: number, body: PasswordResetRequest) =>
      request<void>("PUT", `/users/${id}/password`, body),
    auditLog: (before: string | null) =>
      request<Page<AuditEntry>>(
        "GET",
        `/audit-log${before === null ? "" : `?before=${encodeURIComponent(before)}`}`,
      ),
  };
}

export type Client = ReturnType<typeof createClient>;

function toError(response: Response, text: string): ApiError {
  let body: Partial<ErrorBody>;
  try {
    body = JSON.parse(text) as Partial<ErrorBody>;
  } catch {
    // Not from our backend, for example the error page of a proxy.
    return new ApiError(response.status >= 500 ? "unavailable" : "unexpected");
  }
  if (!body?.error?.code) return new ApiError("unexpected");
  const seconds = Number(response.headers.get("Retry-After") ?? Number.NaN);
  return new ApiError(
    body.error.code,
    body.error.fields ?? {},
    Number.isFinite(seconds) ? seconds : null,
  );
}
